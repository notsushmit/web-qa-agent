# Phase 3B, part 1: baseline comparison, recipes, re-recorded suite

Live runs on 2026-12-17 (Pacific quota day), temperature 0. Single runs: these are not accuracy
figures (that is Phase 4). Expected outcomes come from eval/ground_truth.yaml.

## Judge accuracy on the labelled set (12 fixtures)

| Model | Prompt | Judged | Correct | Requests used |
|---|---|---|---|---|
| gemini-3.5-flash-lite | 3A (no baseline) | 12 | 7 | (3A) |
| gemini-3.8-flash | 3A (no baseline) | 12 | **10** | 14 (2 reused from 3A; 2 outages waited out: one 180 s timeout, one 503) |
| gemini-3.5-flash-lite | **3B (baseline evidence and rules)** | 12 | **8** | 20 (12 answers; the rest were 503s, retried) |

Outages were retried with backoff and never recorded as a judgement. 3.8 Flash's run used the
3A prompt and its cassette was pruned afterwards (the prompt changed); it is in git history at
commit 082f3d6. It is information only: the judge chain is unchanged.

### Flash-Lite 3.5, before and after the baseline

Before (3A prompt, no baseline), rows expected, columns the label after the code rules:

| expected \ got | real_bug | supported_pass | unsupported_pass |
|---|---|---|---|
| real_bug (5) | 5 | . | . |
| agent_error (1) | 1 | . | . |
| story_ambiguous (2) | 2 | . | . |
| supported_pass (1) | . | 1 | . |
| unsupported_pass (3) | . | 2 | 1 |

After (baseline evidence; real_bug needs the steps to pass on the baseline):

| expected \ got | real_bug | pre_existing | supported_pass | unsupported_pass | unconfirmed |
|---|---|---|---|---|---|
| real_bug (5) | 5 | . | . | . | . |
| agent_error (1) | . | 1 | . | . | . |
| story_ambiguous (2) | . | 1 | . | . | 1 |
| supported_pass (1) | . | . | 1 | . | . |
| unsupported_pass (3) | . | . | 1 | 2 | . |

- **False bug reports: 3 before, 0 after.** The agent error and both story-ambiguous cases fail
  the same way on the baseline, so the rules no longer allow real_bug.
- The judge now calls them `pre_existing` instead of agent_error or story_ambiguous: it treats
  "the baseline fails too" as the answer, not as a constraint. One story-ambiguous case became
  `unconfirmed` because the judge quoted "#50.00" for "£50.00" (the quote check held).
- Unchanged: one unsupported pass (S07 with B02) still accepted as supported; passes have no
  baseline evidence.
- 3.8 Flash on the old prompt got all five real bugs, all three unsupported passes and the agent
  error right, and called both story-ambiguous cases agent_error.

### Baseline results of the failing fixtures (zero LLM)

Each failing fixture's reproduction script ran once more against the target with its flags (to
record locator fingerprints) and once on buggy-shop-baseline (no flags), with locators healing
(no LLM) and checks before the failing one recorded but not fatal.

| Fixture | Expected | Baseline | Note |
|---|---|---|---|
| S02-B05-case-sensitive | real_bug | passes_on_baseline | the agent's earlier check "Nothing found for LINEN" failed there: it had asserted the bug |
| S02-B07-apostrophe-500 | real_bug | passes_on_baseline | |
| S04-B03-quantity-reverts | real_bug | passes_on_baseline | "Basket (2)" healed to "Basket (4)" |
| S05-B01-discount-per-unit | real_bug | passes_on_baseline | |
| S05-B08-codes-stack | real_bug | passes_on_baseline | |
| S04-C01C05-double-add | story_ambiguous | fails_on_baseline | "Add to bag" healed to "Add to basket"; same £50.00 failure |
| S04-none-double-add | story_ambiguous | fails_on_baseline | |
| S07-none-input-value | agent_error | fails_on_baseline | |

## Re-recorded explore run (the CI suite replay)

Target buggy-shop with BUG_FLAGS=B01,B02,B05,B07,B08, baseline buggy-shop-baseline, stories
S02, S05, S07, three workers, planner v2 (recipes and the examples rule). Every judge label came
from Flash-Lite (3.8 Flash timed out at 180 s, then its daily cap was reached).

| Flow | Criteria | Preconditions (recipes) | Verdict | Repro | Baseline | Judge (model) | Expected | Correct? | Calls |
|---|---|---|---|---|---|---|---|---|---|
| S02-F1 | 1 | - | pass | - | - | supported_pass (3.5) | pass | yes | 4 |
| S02-F2 | 2 | - | pass | - | - | unsupported_pass (3.5) | fail (B05) | no: missed by the checks; the judge flagged the pass | 6 |
| S02-F3 | 3 | - | fail | reproducible 3/3 | passes | real_bug (3.5) | fail (B05, B07) | yes (B07's 500) | 2 |
| S02-F4 | 4, 5 | - | pass | - | - | supported_pass (3.5) | pass | yes | 8 |
| S05-F1 | 1 | 2 mugs, skillet | fail | reproducible 3/3 | passes | real_bug (3.5) | fail (B01) | yes | 4 |
| S05-F2 | 2, 3 | 2 mugs, skillet | fail | reproducible 3/3 | passes | real_bug (3.5) | fail (B08) | yes: WELCOME10 then SAVE5 stacked | 6 |
| S05-F3 | 4 | 2 mugs, skillet | pass | - | - | supported_pass (3.5) | pass | yes | 6 |
| S05-F4 | 5 | 1 mug | pass | - | - | supported_pass (3.5) | pass | yes | 5 |
| S07-F1 | 1, 4 | at_checkout | pass | - | - | supported_pass (3.5) | pass | yes | 11 |
| S07-F2 | 2 | at_checkout | pass | - | - | unsupported_pass (3.1) | fail (B02) | no: sam@example was tried and accepted; the agent only noted it | 9 |
| S07-F3 | 3 | at_checkout | pass | - | - | supported_pass (3.1) | pass | yes | 6 |

### Against 3A

| | 3A run 2 | 3B |
|---|---|---|
| Flows | 10 | 11 |
| Bugs caught (failing flow, reproducible, judged real_bug) | B01, B07 | **B01, B07, B08** |
| Flagged by the judge, not caught | B05 (unsupported pass) | B05, B02 (unsupported passes) |
| Not exercised | B08 | none |
| Missed outright | B02 (one example never tried) | none (B02 tried, but no failing check) |
| False alarms | 0 | 0 |
| Flow verdicts matching ground truth | 8 of 10 | 9 of 11 |
| LLM calls (planner / worker / judge) | 149 (0 / 139 / 10) | 81 (3 / 67 / 11) |
| Worker calls per flow | 13.9 | 6.1 |
| Steps (= worker calls): S05 flows / S07 flows | 40 / 81 (registering by hand) | 21 / 26 (recipes) |
| Wall time | 506.9 s | 411.9 s |
| Calls 3.5 / 3.1 / Gemma | 80 / 65 / 4 | 49 / 29 / 3 |
| Spills / fallbacks | 70 / 19 | 36 / 9 (6 x 503, 3 timeouts) |
| Replay, three workers, no LLM | 65.6 s | 40.8 s, same as recorded |

What changed the result:
- **Recipes** removed the sign-in and basket set-up from the agent's job: S07 flows went from
  25 to 29 steps to 6 to 11, and S05 flows start with the basket the criteria describe.
- **The examples rule** made S07-F2 try both "sam.example.com" and "sam@example". The shop
  accepted the second (B02) and the agent said so in a note, but it wrote no failing check, so
  the verdict rules saw a pass. The judge called the pass unsupported for exactly that reason.
  The verdict rules only look at checks; they do not read the agent's note (DECISIONS 39).
- **S05's split** put criteria 2 and 3 together, and the stacked codes (B08) failed criterion
  2's check: B08 was exercised for the first time.
- The judge labelled every reproducible regression real_bug and nothing else: 0 false alarms.

### Suspect passes (added after the recording, no re-record)

A pass whose tester noted a bug, or whose pass the judge labels unsupported_pass, now ends as
`suspect`, not `pass`, and gets the same replay and baseline run as a failure (DECISIONS 65).
The judge's call is unchanged (its recorded pass audit), so every cassette still hits. In the
recorded run the two flows that missed B05 and B02 are now suspects, and the baseline shows a
real difference for both:

| Flow | Was | Now | Replay | Baseline | What differs on the baseline |
|---|---|---|---|---|---|
| S02-F2 | pass | suspect (judge: unsupported_pass) | reproducible 3/3 | fails_on_baseline | step 5: "4 found" is not shown (B05: the target's search is case-sensitive) |
| S07-F2 | pass | suspect (tester's note + unsupported_pass) | reproducible 3/3 | fails_on_baseline | stops at step 8: the baseline rejects sam@example (B02) |

So the run no longer reports a clean pass for any flagged flow: 6 pass, 2 suspect, 3 fail.
The suite replay now takes about 90 s (the two suspects' replays and baseline runs added
about 50 s).

A first recording attempt was discarded: my own `signed_in_shopper` recipe signed out and in
again, and the shop drops a signed-out session's basket, so the three S05 flows that added items
before `at_checkout` ended `setup_failed` (the report listed them for a human, as designed). The
recipe now relies on registration signing the new account in; a test covers the order.

## Fast mode (no flags, S02, S04, S05, S07)

| Measure | Value |
|---|---|
| Wall time | 18.7 s (replay 15.1 s) |
| LLM calls | 1 (S04's plan; the others came from the plan cache) |
| Flows | 13: 11 `pass (compiled)`, 2 `not checked (fast mode)` (S02-F2, S04-F2, as in 3A) |

## Live requests on 2026-12-17 (ledger)

| Use | 3.8 Flash | Flash-Lite 3.5 | Flash-Lite 3.1 | Gemma |
|---|---|---|---|---|
| Task 0: 3.8 Flash judge eval | 14 | | | |
| Task 1: Flash-Lite judge eval with baseline | | 20 | | |
| Task 3: discarded explore attempt (recipe bug) | 4 | 45 | 26 | 11 |
| Task 3: explore recording | 2 | 50 | 29 | 10 |
| Task 3: fast recording | | 1 | | |
| Total (daily limit) | 20 (20) | 116 (500) | 55 (500) | 21 (14,400) |

Requests include failed attempts (503s, timeouts). No daily quota other than 3.8 Flash's was
close to its limit.
