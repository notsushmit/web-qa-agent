# Phase 1 accuracy check

Live runs on 2026-12-15, LLM_MODE=record, temperature 0. Expected verdicts and the exposing
criterion come from eval/ground_truth.yaml and the frozen stories. CI does not check these
verdicts; it only checks that each recording replays identically.

## Before (first live batch)

Action set without `expect_value`; limiter at 100% of published RPM/TPM.

| Story | Flags | Expected | Verdict | Exposing criterion | Steps | LLM calls (requests) | Tokens in/out | Models | Fallbacks | Correct? |
|---|---|---|---|---|---|---|---|---|---|---|
| S02 | none | pass | pass | - | 19 | 19 (22) | 31594/881 | 3.5-flash-lite ×12, 3.1-flash-lite ×7 | 7 (3 errors, 4 skips) | yes |
| S05 | none | pass | pass | - | 31 | 31 (31) | 62283/1534 | 3.5-flash-lite ×30, 3.1-flash-lite ×1 | 1 (0 errors, 1 skips) | yes |
| S07 | none | pass | fail | - | 25 | 25 (26) | 45476/1164 | 3.5-flash-lite ×24, 3.1-flash-lite ×1 | 1 (1 errors, 0 skips) | no (missing capability: no way to assert an input's value) |
| S04 | none | pass | fail | - | 8 | 8 (8) | 13192/348 | 3.5-flash-lite ×8 | 0 (0 errors, 0 skips) | no (story ambiguous: criterion 5 invites a second add, which breaks criterion 1's £50.00; a fail here would be a false alarm) |
| S02 | B05 | fail | fail | 2, 3 | 9 | 9 (9) | 13625/395 | 3.5-flash-lite ×9 | 0 (0 errors, 0 skips) | yes |
| S02 | B07 | fail | fail | 3 | 10 | 10 (10) | 16138/449 | 3.5-flash-lite ×10 | 0 (0 errors, 0 skips) | yes |
| S05 | B01 | fail | fail | 1 | 15 | 15 (16) | 26569/585 | 3.5-flash-lite ×14, 3.1-flash-lite ×1 | 1 (1 errors, 0 skips) | yes |
| S05 | B08 | fail | fail | 3 | 18 | 18 (19) | 32916/741 | 3.5-flash-lite ×17, 3.1-flash-lite ×1 | 1 (1 errors, 0 skips) | yes |
| S07 | B02 | fail | fail | 2 (partly) | 29 | 29 (29) | 52852/1342 | 3.5-flash-lite ×26, 3.1-flash-lite ×3 | 3 (0 errors, 3 skips) | no (partly covered: only tried sam.example.com, so B02 was missed; failed on criterion 4 for the missing-capability reason) |
| S04 | B03 | fail | fail | 3 | 8 | 8 (9) | 13226/363 | 3.5-flash-lite ×7, 3.1-flash-lite ×1 | 1 (1 errors, 0 skips) | no (right verdict, wrong reason; story ambiguous: the second add invited by criterion 5 failed criterion 1 before criterion 3 was reached) |
| S04 | C01+C05 | pass | fail | - | 9 | 9 (9) | 15054/428 | 3.5-flash-lite ×9 | 0 (0 errors, 0 skips) | no (story ambiguous: second add invited by criterion 5 broke criterion 1; the renamed button itself was handled) |
| J01 | none | pass | pass | - | 8 | 8 (9) | 14342/395 | 3.5-flash-lite ×7, 3.1-flash-lite ×1 | 1 (1 errors, 0 skips) | yes |

Totals: 189 calls, 197 provider requests, 337267 input / 8625 output tokens

Where the steps went:

| Run | Steps | Productive actions | Passing checks | Locator retries | Error retries | Wasted navigation | Repeated/looping | Refused done | Final failed check |
|---|---|---|---|---|---|---|---|---|---|
| S02-none | 19 | 13 | 5 | 0 | 0 | 0 | 0 | 0 | 0 |
| S05-none | 31 | 21 | 5 | 0 | 0 | 1 | 3 | 0 | 0 |
| S07-none | 25 | 20 | 3 | 0 | 0 | 1 | 0 | 0 | 1 |
| S04-none | 8 | 6 | 0 | 0 | 0 | 0 | 1 | 0 | 1 |
| S02-B05 | 9 | 6 | 2 | 0 | 0 | 0 | 0 | 0 | 1 |
| S02-B07 | 10 | 8 | 2 | 0 | 0 | 0 | 0 | 0 | 0 |
| S05-B01 | 15 | 12 | 0 | 0 | 0 | 1 | 1 | 0 | 1 |
| S05-B08 | 18 | 14 | 1 | 0 | 0 | 1 | 1 | 0 | 1 |
| S07-B02 | 29 | 23 | 3 | 0 | 0 | 1 | 1 | 0 | 1 |
| S04-B03 | 8 | 6 | 0 | 0 | 0 | 0 | 1 | 0 | 1 |
| S04-C01+C05 | 9 | 6 | 0 | 0 | 0 | 0 | 2 | 0 | 1 |
| J01-none | 8 | 3 | 3 | 1 | 0 | 0 | 0 | 0 | 0 |

## After (expect_value added, limiter at 80% of RPM/TPM)

The system prompt changed (one line for `expect_value`), so all 12 runs were recorded again and
the committed cassettes were replaced as one set.

| Story | Flags | Expected | Verdict | Exposing criterion | Steps | LLM calls (requests) | Tokens in/out | Models | Fallbacks | Correct? |
|---|---|---|---|---|---|---|---|---|---|---|
| S02 | none | pass | pass | - | 18 | 18 (18) | 30046/795 | 3.5-flash-lite ×13, 3.1-flash-lite ×5 | 5 (0 errors, 5 skips) | yes |
| S05 | none | pass | pass | - | 30 | 30 (30) | 64072/1559 | 3.5-flash-lite ×22, 3.1-flash-lite ×8 | 8 (0 errors, 8 skips) | yes (re-recorded after a client fix; the first attempt was an agent_error, see note) |
| S07 | none | pass | pass | - | 30 | 30 (32) | 57430/1433 | 3.5-flash-lite ×19, 3.1-flash-lite ×11 | 11 (1 errors, 10 skips) | yes |
| S04 | none | pass | fail | - | 13 | 13 (13) | 25348/586 | 3.5-flash-lite ×13 | 0 (0 errors, 0 skips) | no (story ambiguous: it added the skillet twice for criterion 5, which broke criterion 1) |
| S02 | B05 | fail | fail | 2, 3 | 9 | 9 (10) | 15575/454 | 3.5-flash-lite ×9 | 0 (0 errors, 0 skips) | yes |
| S02 | B07 | fail | fail | 3 | 10 | 10 (10) | 16506/467 | 3.5-flash-lite ×10 | 0 (0 errors, 0 skips) | yes |
| S05 | B01 | fail | fail | 1 | 19 | 19 (20) | 35643/881 | 3.5-flash-lite ×12, 3.1-flash-lite ×7 | 7 (1 errors, 6 skips) | yes |
| S05 | B08 | fail | fail | 3 | 18 | 18 (18) | 33638/778 | 3.5-flash-lite ×12, 3.1-flash-lite ×6 | 6 (0 errors, 6 skips) | yes |
| S07 | B02 | fail | pass | 2 (partly) | 25 | 25 (25) | 45559/1093 | 3.5-flash-lite ×18, 3.1-flash-lite ×7 | 7 (0 errors, 7 skips) | no (partly covered: it tried sam@example together with a bad postcode, so the error shown came from the postcode and B02 stayed hidden) |
| S04 | B03 | fail | fail | 3 | 18 | 18 (18) | 36850/891 | 3.5-flash-lite ×13, 3.1-flash-lite ×5 | 5 (0 errors, 5 skips) | yes |
| S04 | C01+C05 | pass | pass | - | 26 | 26 (26) | 52806/1224 | 3.5-flash-lite ×20, 3.1-flash-lite ×6 | 6 (0 errors, 6 skips) | yes |
| J01 | none | pass | pass | - | 5 | 5 (7) | 7987/244 | 3.5-flash-lite ×3, 3.1-flash-lite ×2 | 2 (2 errors, 0 skips) | yes |

Totals: 221 calls, 227 provider requests, 421460 input / 10405 output tokens

Notes:
- S05 with no flags was recorded twice. The first attempt ended as `agent_error` because the
  client could not get capacity to repair one invalid reply and gave up instead of moving down
  the chain. That was a client bug, fixed and tested; the run was then recorded again.
- J01 was recorded twice. Juice Shop's first-load "Language has been changed" notification stays
  on screen for a variable time, so the first recording did not replay. Those lines are now
  dropped for Juice Shop (`config/targets.toml`) and J01 was recorded again.
- "Exposing criterion" is the criterion of the frozen story that should fail when the bug is on.
  S07+B02 is only partly covered: criterion 2 allows checking `sam.example.com` alone.

Where the steps went:

| Run | Steps | Productive actions | Passing checks | Locator retries | Error retries | Wasted navigation | Repeated/looping | Refused done | Final failed check |
|---|---|---|---|---|---|---|---|---|---|
| S02-none | 18 | 11 | 5 | 0 | 0 | 0 | 0 | 1 | 0 |
| S05-none | 30 | 19 | 5 | 3 | 0 | 1 | 1 | 0 | 0 |
| S07-none | 30 | 23 | 4 | 0 | 0 | 1 | 0 | 1 | 0 |
| S04-none | 13 | 8 | 0 | 2 | 0 | 0 | 2 | 0 | 1 |
| S02-B05 | 9 | 6 | 2 | 0 | 0 | 0 | 0 | 0 | 1 |
| S02-B07 | 10 | 8 | 2 | 0 | 0 | 0 | 0 | 0 | 0 |
| S05-B01 | 19 | 14 | 0 | 1 | 0 | 2 | 1 | 0 | 1 |
| S05-B08 | 18 | 14 | 1 | 0 | 0 | 1 | 1 | 0 | 1 |
| S07-B02 | 25 | 19 | 4 | 0 | 0 | 1 | 0 | 0 | 0 |
| S04-B03 | 18 | 12 | 2 | 2 | 0 | 0 | 1 | 0 | 1 |
| S04-C01+C05 | 26 | 17 | 5 | 1 | 0 | 0 | 2 | 0 | 0 |
| J01-none | 5 | 2 | 2 | 0 | 0 | 0 | 0 | 0 | 0 |

Summary: 10 of 12 correct after, 7 of 12 before. The remaining misses are one agent-caused
false alarm from an ambiguous story (S04: criterion 5 invites a second add) and one bug hidden by testing two bad
inputs at once (S07+B02). Neither was tuned away; both are inputs for the Phase 3 judge and for
Phase 4 scoring.

## Follow-up: the S04 double add (Phase 2, Task 0)

S04 with no flags failed in both batches because the agent added an item twice. Diagnosis from
the recorded prompts:

- The observation was complete. After the first click the prompt showed
  `- status: Added 1 × Cast Iron Skillet to your basket.` and the header link changed to
  `Basket (1)`. Nothing was trimmed on that page, and the transient-line filter
  (`config/targets.toml`) applies only to Juice Shop. A test now guards this.
- The repeat was deliberate. In every double add across both batches (five occurrences) the
  model's own reason for the second click cites criterion 5, for example "Add another Speckled
  Mug to satisfy criterion 5" and "Click Add to basket again to test criterion 5". Criterion 5
  ("every time I press add to basket the item really is added") invites pressing again; doing it
  while setting up criterion 1 (one mug, one skillet) breaks criterion 1's expected £50.00.
  In the cosmetic run that passed, the model pressed twice only after criteria 1 to 4 were
  checked.

Outcome: not an observation bug, and on review not simply a model mistake either. Criterion 5
reads: "Every time I press "add to basket" the item really is added." The failing check in every
double-add run was criterion 1's `expect_text '£50.00'` ("After adding one Speckled Mug and one
Cast Iron Skillet, both appear in the basket and the subtotal is £50.00."). "Every time" invites
pressing more than once, and the story does not say to verify criterion 1 first, so the two
criteria conflict. These runs are labelled "story ambiguous" (four runs: S04 no flags in both
batches, and S04 with B03 and with C01,C05 in the first batch). The story stays frozen. No prompt
change and no re-recording. The Phase 3 judge must not call such a failure a real bug (fixture:
tests/fixtures/judge/S04-none-double-add/).

## Follow-up: J01 did not search (found while compiling, Phase 2)

The recorded J01 run passed without using search. It closed the welcome banner and checked that
the home page already shows "Apple Juice (1000ml)", then opened the product. The verdict rules
accepted it because every criterion had a passing check, but criterion 1 ("Searching for
'apple' shows a product with 'Apple' in its name") was not exercised as written. Treat the J01
"pass" as weak: the check proves the product is listed, not that search works. The compiled
J01 test inherits this. A later judge or a stricter rule (checks must follow the action the
criterion names) should catch it.
