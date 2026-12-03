# Touchstone

**A sealed-prompt bounty on GenLayer where the validators run the prompts.**

A funder escrows a bounty for a classification task and commits to a hidden test suite. Contestants
seal prompts behind a bond. When the sealed window closes, the suite and the prompts are revealed,
and GenLayer's validators do the two things a normal chain cannot: they **read** the suite with an
LLM to check the funder was honest, and they **execute** every contestant's prompt with an LLM
against that suite. Deterministic code turns the answers into scores, ranks the prompts, and pays
out. The model never decides who gets paid; it only produces a bounded vector of labels that the
contract scores itself.

```
funder                        contestants                       validators (LLM under consensus)
  │ escrow bounty                  │ bond + seal a prompt                │
  │ commit hash(hidden tests)      │ commit hash(prompt, salt)           │
  ├────────────── entry window closes ──────────────────────────────────┤
  │ reveal tests ──────────────────┤ reveal prompts                      │
  ├────────────── reveal window closes ─────────────────────────────────┤
  │                                │                                     │ AUDIT: label the items from the
  │                                │                                     │ public brief alone; must reach
  │                                │                                     │ the pass score, or the suite is
  │                                │                                     │ unsound and the funder pays
  │                                │ ask for grading ───────────────────►│ EXECUTE: run each prompt on every
  │                                │                                     │ item; code scores vs hidden labels
  └──────────────── anyone finalizes: rank, pay, refund ────────────────┘
```

## Why this needs GenLayer

A prompt is a program, and the only machine that can run it is a language model. Putting that run
on a normal chain means trusting whoever runs the model. Here every validator runs it, and the
contract only accepts a score that independent runs agree on:

| Where the model is used | What it does | What stays deterministic |
| --- | --- | --- |
| **Audit** of the funder's ground truth | Labels the revealed items from the *public brief only*. If that independent reading does not reach the pass score, the suite is rigged or mislabelled and the funder compensates the contestants. | The threshold, the verdict handling, the compensation. |
| **Execution engine** for each prompt | Applies the contestant's text to every item, seeing only the allowed labels, never the brief or the answers. | Scoring against the hidden labels, ranking, payouts. |
| **Consensus rule** | Validators agree when their scores are within one item *and* on the same side of the pass score. | Everything else. |

The model never sees the brief while running a prompt, so a prompt has to carry the task knowledge
itself. That makes the contest about compressing a specification into a prompt, and rewards the
shortest prompt that still passes.

## Rules in one table

| Situation | Outcome |
| --- | --- |
| Best prompts pass the suite | 70% of the pool to the top prompt, 30% to the runner-up (all of it if only one passes). Pool = bounty + forfeited bonds. Ranking: highest score, then **shortest prompt**, then earliest sealed entry. |
| No prompt reaches the pass score | The funder gets the pool back. |
| The audit says the suite contradicts the brief | The funder pays 20% of the bounty to the contestants who revealed, split equally. Nobody is graded. |
| The audit never produced a reading after 8 attempts | Treated as unsound: a suite no independent run can read gets no free pass. |
| The funder never reveals the tests | Same compensation as an unsound suite. |
| Nobody ran the audit before the grading deadline | Everything is returned, no penalty. |
| A contestant never reveals | The bond is forfeited into the prize pool (never to the funder). |
| A prompt quotes a hidden test item verbatim | Disqualified without running the model; bond forfeited. |
| A contestant revealed | Bond refunded, win or lose. |

Constant answers cannot win: `reveal_tests` rejects any suite where a single label alone would
reach the pass score.

## Quick start (GitHub Codespace)

```bash
python -m pip install -r requirements.txt
python scripts/preflight.py --write-schema      # lint, ABI schema, every Direct Mode test
bash scripts/run_live_e2e.sh --deploy           # deploy to Studionet and run the live scenario
```

`run_live_e2e.sh` (run it with `bash`) also works with `--address 0x...` for an existing deployment. A run takes about
75 minutes of real Studionet time and writes `reports/live-e2e-*.md` and `.json`. Nothing has to be
pushed or hosted first: every input lives on-chain.

Targets: Studio v0.123 (Consensus v0.6), chain ID 61999, GenVM v0.4 runner `v0.6.0-rc16`,
`genlayer-py==0.19.0`, `genlayer-test==0.30.0`, `genvm-linter==0.11.0`.

## Running a contest

Write the suite as `label|item` lines (4 to 8 items), then check it and compute the commitment:

```bash
python scripts/touchstone_tools.py check-suite --tests-file suite.txt --labels t1,t2,t3 --items 6 --pass-percent 80
python scripts/touchstone_tools.py salt
python scripts/touchstone_tools.py task-commitment --funder 0xYou --contest-id C-1 --tests-file suite.txt --salt <salt>
```

1. `deposit_credit` (payable), then `open_contest(...)` with the brief, labels, pass percent, bounty,
   bond, deadlines and the task commitment.
2. After the entry window: `reveal_tests(contest_id, tests_text, salt)`.
3. If the model has been audited and graded, anyone calls `finalize_contest`.

## Entering a contest

```bash
python scripts/touchstone_tools.py entry-commitment --funder 0xFunder --contest-id C-1 \
    --entrant 0xYou --prompt-file prompt.txt --salt <salt>
```

`deposit_credit` the bond, `commit_entry(funder, contest_id, commitment)`, then after the entry
window `reveal_entry(funder, contest_id, prompt, salt)`. Once the tests are revealed,
`preview_prompt(funder, contest_id, yourAddress)` returns the exact text validators will send to
the model. After the reveal window, `verify_tests` (any revealed contestant may ask for the audit)
and `grade_entry` (only you may spend your own grading budget) run the model under consensus.
Withdraw winnings with `withdraw_credit`.

## Contract API

| Call | Who | Purpose |
| --- | --- | --- |
| `deposit_credit` / `withdraw_credit` | anyone | Pull-payment ledger: fund bounties and bonds, take winnings. |
| `open_contest` | funder | Escrow the bounty and commit to the hidden suite. |
| `cancel_contest` | funder | Only before any entry exists. |
| `commit_entry` / `withdraw_entry` / `reveal_entry` | contestant | Sealed entry, take-back before the deadline, prompt reveal. |
| `reveal_tests` | funder | Open the committed suite after the entry window. |
| `verify_tests` | funder or revealed contestant | LLM audit of the suite against the brief. First decisive verdict is final. |
| `grade_entry` | the contestant | LLM execution of that contestant's prompt. First decisive score is final. |
| `finalize_contest` | anyone | Rank, pay and refund by crediting the ledger. Emits no transfer. |
| `get_contest`, `get_entry`, `get_bundle`, `get_ranking`, `list_contests`, `get_standing`, `get_accounting`, `preview_prompt`, `get_info` | anyone | Reads. |

## What this does and does not give you

* It records which sealed prompts scored best against a committed suite that an independent model
  reading found consistent with the public brief, and pays accordingly.
* It does not prove a prompt is general, safe or good outside the committed tests. Eight items at
  most measure a narrow behaviour.
* One address can take every slot of a contest (the cap is 8). Bonds are refunded on reveal, so
  this costs only fees. The per-address `get_standing` counters make funder and contestant
  behaviour visible; they are not an identity system.
* The leak check catches a prompt that quotes a whole hidden item. It cannot catch a prompt that
  encodes item-specific answers in other words; the funder cannot know the prompts when committing,
  but a funder who also controls a contestant could. Treat a contest whose winner is closely tied
  to the funder with suspicion.
* Scores come from LLM runs and are accepted within one item. Near the pass score a result can go
  either way; pick a pass percent your brief alone reaches comfortably (the audit uses the same
  threshold).

See [docs/DESIGN.md](docs/DESIGN.md) for the threat model and the reasoning behind each rule, and
[docs/DEPLOYMENT.md](docs/DEPLOYMENT.md) for deployment and the live run.

## Layout

```
contracts/touchstone.py        the intelligent contract (single file, GenVM v0.4)
scripts/touchstone_tools.py    commitments, suite check, ranking mirror (client side)
scripts/live_e2e.py            live end-to-end run on Studionet + report
scripts/run_live_e2e.sh        gate, deploy, run, commit the report
scripts/preflight.py           release gate (source rules, lint, ABI schema, tests)
scripts/abi_schema.py          ABI generation against the pinned v0.6.0-rc16 runner
tests/direct/                  Direct Mode suite, including a rehearsal of the live script
docs/                          DESIGN.md, DEPLOYMENT.md
```
