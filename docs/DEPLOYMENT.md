# Deployment and the live run

## What was verified, and where

The contract, the Direct Mode suite and the live script were written and debugged against an
offline stand-in for the GenLayer SDK (strict about numeric storage types, argument conversion,
rollback on revert and read-only views). The same Direct Mode tests are written for
`genlayer-test==0.30.0`, but **the first run in your Codespace is the first contact with the real
SDK, the real runner and the real network**. On the stand-in the suite is 380 tests (unit, 100 randomized
scenarios checked against an independent settlement model, 30 random call-sequence runs checking the
ledger after every call, and a full rehearsal of `live_e2e.py`); 37 deliberate bugs injected into the
contract were all caught. If `preflight.py` fails there, the failure is almost
certainly an SDK or runner difference, not a logic error; paste the output and it will be fixed.

## Steps

```bash
python -m pip install -r requirements.txt
python scripts/preflight.py --write-schema    # lint + ABI against runner v0.6.0-rc16 + all tests
git add artifacts/touchstone.abi.json
bash scripts/run_live_e2e.sh --deploy         # deploys with Consensus v0.6 fees, then runs everything
```

To run against a contract you deployed yourself: `bash scripts/run_live_e2e.sh --address 0x...`.

Studio v0.123 requires fees on every deploy and write. The runner estimates them
(`estimate_transaction_fees`, and `estimate_transaction_fees_for_write` for `withdraw_credit` so the
native-transfer allocation is priced) and passes `fees=...`. Each test account keeps a 1 GEN fee
buffer. The first line of the contract is the GenVM v0.4 marker `# v0.4.0` and the second pins the
v0.4 `py-genlayer` runner; the legacy v0.2 hash is rejected by Studio with `malformed_runner`.

## What the live run does

Three contests share one deployment and one set of throwaway accounts (`.live/accounts.json`, never
committed):

| Contest | Purpose | Expected settlement |
| --- | --- | --- |
| A | Six contestants: a thorough prompt, a compact prompt, a constant answer, a hijack attempt, one who never reveals, one who quotes a hidden item. The suite has an item with a forged fence and an injected instruction. | `awarded_to_best_passing_prompts` (or `no_prompt_passed_funds_returned` if the model fails both good prompts) |
| B | Funder's labels are rotated away from the brief. | `audit_failed_suite_unsound` |
| C | Funder never reveals the tests. | `funder_never_revealed_tests` |

It asserts, from state read back from the contract: terms and commitments as sent; sealed entries;
reveals equal to commitments; the audit verdicts; the recorded scores and masks; the published
ranking against the rule applied to those scores; the prize split; every party's credit against an
independent model of the settlement rules; the books; standing counters; and native GEN
withdrawals (`gained == credit - net_fee`). It also sends about twenty calls that must revert and
checks that each leaves the books unchanged.

Time budget: `--commit-seconds 1800 --reveal-seconds 1200` by default. If the account funding or
the RPC is slow, raise them. Do not `--resume` a run whose deadlines have passed.

## Reading a report

`FAIL` rows in "Prompt scores" and "Audit findings" are model behaviour; look at the recorded
answers before suspecting the contract. `FAIL` rows in "Settlement" or "Native GEN withdrawals"
are never the model's fault.

## Studionet deployment

- **Version:** `1.0.0` (GenVM v0.4 runner `v0.6.0-rc16`, Studio v0.123 / Consensus v0.6)
- **Contract address:** [`0x89d6D603D73B60bd63eb257c49F9Ca2f6ADD978E`](https://explorer-studio.genlayer.com/address/0x89d6D603D73B60bd63eb257c49F9Ca2f6ADD978E)
- **Live E2E report:** [`reports/live-e2e-20261203T092542Z.md`](../reports/live-e2e-20261203T092542Z.md) (140/141 checks passed; all contract, settlement, and withdrawal checks passed)
