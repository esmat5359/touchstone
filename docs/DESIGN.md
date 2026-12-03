# Touchstone design notes

## Why a prompt contest

A prompt is a program that only a language model can run, so a contest between prompts needs a
chain whose validators run the model. GenLayer's equivalence principle is exactly the missing
piece: validators re-run the model and the contract accepts the leader's result only if they land
close enough. Touchstone keeps the model on a short leash. It produces a bounded vector of labels;
code scores the vector.

## State machine

```
open_contest ──► [entry window] ──► [reveal window] ──► [grading window, 3 days] ──► finalize
                  commit_entry        reveal_tests         verify_tests (audit)        any caller
                  withdraw_entry      reveal_entry         grade_entry (per entry)
                  cancel_contest (only while no entry exists)
```

* `finalize_contest` is allowed once the reveal window closed and one of these holds:
  * tests never revealed: `funder_never_revealed_tests`;
  * audit failed: `audit_failed_suite_unsound`, immediately;
  * audit sound and every revealed entry graded (or out of attempts), or the grading deadline passed:
    ranking (`awarded_to_best_passing_prompts` or `no_prompt_passed_funds_returned`);
  * audit never produced a reading and all 8 attempts are spent: `suite_could_not_be_audited`
    (compensation, like unsound);
  * audit never ran and the grading deadline passed: `audit_never_completed_funds_returned`.
* Every settlement credits the internal ledger. Nothing is transferred at finalization, so a
  recipient that cannot receive native value cannot block anyone else's payout.

## The two model runs

**Audit.** The prompt carries the public brief and the revealed items, and asks for one label per
item "exactly as the task brief requires". The funder's expected labels are not in the prompt. The
resulting score must reach the contest's pass score. The funder cannot pass a rigged suite with a
clever brief, because the brief is public and committed at `open_contest`: entrants read it before
sealing anything.

**Execution.** The prompt carries the contestant's text and the items and nothing else: not the
brief, not the expected labels. A contestant who wants a high score must put the task definition in
their prompt. The harness rules sit around the quoted blocks and state that nothing inside them can
change the labels, the item count or the output shape.

Both runs share one normalizer. Surrounding whitespace, quotes and trailing punctuation are
stripped and case is folded; a label outside the allowed set counts as a wrong answer, not as a
failure. Only a malformed shape (not JSON, no `answers`, wrong length) is a failure and costs one
attempt.

## Consensus: bounded distance

Leader and validators each run the model. They agree if

1. both returned the same kind (a score vector, or a failure), and
2. the two scores differ by at most 1 item, and
3. both are on the same side of the pass score.

Rule 3 matters: a one-item difference is fine below or above the line, but not across it, because
crossing it changes who may win or whether the funder is penalised. The validator recomputes the
score from the leader's answers; it never trusts a number the leader sent. A leader that fabricates
a perfect vector is accepted only if an honest validator scores within one item, which an honest
model reading will not.

A failure matches only a failure (diagnostic text may differ). It authorizes nothing: it spends one
attempt and the cooldown (60 s, doubling, capped at one hour; 8 attempts).

## Prompt hardening

* Delimiters carry a per-run tag, `sha256(domain | task commitment | subject)[:16]`, where the
  subject is the SHA-256 of the contestant prompt (or `audit`). A text cannot contain its own
  SHA-256, so neither the prompt nor an item can print a delimiter with the real tag.
* Anything that looks like a fence (`begin_untrusted_`, `end_untrusted_`, any case) is rewritten
  in quoted text.
* Invisible and bidirectional-control characters are removed from quoted text, including the
  Unicode "tag" block that can hide instructions from a human reader. Zero-width (non-)joiners stay
  because Persian and other scripts need them. The stored prompt (and its length) is exactly what
  was sealed; only the copy sent to the model is cleaned.
* `preview_prompt` returns the exact text, so a contestant can reproduce the run with any model.

## Commit-reveal

* `task commitment = sha256(len-prefixed: "touchstone-task-v1", contest key, tests text, salt)`.
* `entry commitment = sha256(len-prefixed: "touchstone-entry-v1", contest key, entrant, prompt, salt)`.

Length prefixes prevent shifting a boundary between fields. Binding the contest key stops a funder
from reusing a commitment across contests, and binding the entrant stops one contestant from
replaying another's reveal. Salts are 16 to 64 characters of `[A-Za-z0-9_.~-]`.

## Economics and incentives

| Rule | Reason |
| --- | --- |
| Forfeited bonds join the prize pool, never the funder | A funder gains nothing from other people's missed reveals, so it has no reason to fill slots with throwaway entrants. |
| Every revealed contestant is refunded | Grading uncertainty is not punished; only non-participation is. |
| 20% of the bounty goes to revealed contestants if the funder defaults or the suite is unsound | Contestants spent effort on a contest that could not be decided. |
| Suite must not let a constant answer pass | Removes the trivial strategy and a funder's cheapest way to make a contest meaningless. |
| Audit exhaustion counts as unsound | Otherwise a funder could write items that break the model's output and recover the bounty. |
| Only the contestant spends their own grading budget | Otherwise a funder could burn another entry's attempts during a model outage. |
| Shortest prompt breaks score ties | Pays for efficiency, and a prompt that merely pads cannot win a tie. |

## Known limits

* Eight items measure little. Treat a result as "best of these prompts on this suite".
* One address can occupy every slot of a contest. Standing counters expose behaviour, not identity.
* The leak check is verbatim only (24+ characters after whitespace and case folding).
* The decisive verdict is final even if a later run would disagree; that is deliberate (no re-rolling
  for a better score) but means one unlucky near-threshold run stands.
* Model-dependent outcomes can differ between runs of the live script; the script asserts ranges
  and relations the contract itself must keep, never exact model output.
