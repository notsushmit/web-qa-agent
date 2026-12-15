# Phase 1 accuracy check

Live runs on 2026-12-15, LLM_MODE=record, temperature 0. Expected verdicts and the exposing
criterion come from eval/ground_truth.yaml and the frozen stories. CI does not check these
verdicts; it only checks that each recording replays identically.

## Before (initial action set)

| Story | Flags | Expected | Verdict | Exposing criterion | Steps | LLM calls (requests) | Tokens in/out | Models | Fallbacks | Correct? |
|---|---|---|---|---|---|---|---|---|---|---|
| S02 | none | pass | pass | - | 19 | 19 (22) | 31594/881 | 3.5-flash-lite ×12, 3.1-flash-lite ×7 | 7 (3 errors, 4 skips) | yes |
| S05 | none | pass | pass | - | 31 | 31 (31) | 62283/1534 | 3.5-flash-lite ×30, 3.1-flash-lite ×1 | 1 (0 errors, 1 skips) | yes |
| S07 | none | pass | fail | - | 25 | 25 (26) | 45476/1164 | 3.5-flash-lite ×24, 3.1-flash-lite ×1 | 1 (1 errors, 0 skips) | no (missing capability: no way to assert an input's value) |
| S04 | none | pass | fail | - | 8 | 8 (8) | 13192/348 | 3.5-flash-lite ×8 | 0 (0 errors, 0 skips) | no (agent caused failure, would be a false alarm) |
| S02 | B05 | fail | fail | 2, 3 | 9 | 9 (9) | 13625/395 | 3.5-flash-lite ×9 | 0 (0 errors, 0 skips) | yes |
| S02 | B07 | fail | fail | 3 | 10 | 10 (10) | 16138/449 | 3.5-flash-lite ×10 | 0 (0 errors, 0 skips) | yes |
| S05 | B01 | fail | fail | 1 | 15 | 15 (16) | 26569/585 | 3.5-flash-lite ×14, 3.1-flash-lite ×1 | 1 (1 errors, 0 skips) | yes |
| S05 | B08 | fail | fail | 3 | 18 | 18 (19) | 32916/741 | 3.5-flash-lite ×17, 3.1-flash-lite ×1 | 1 (1 errors, 0 skips) | yes |
| S07 | B02 | fail | fail | 2 (partly) | 29 | 29 (29) | 52852/1342 | 3.5-flash-lite ×26, 3.1-flash-lite ×3 | 3 (0 errors, 3 skips) | no (partly covered: only tried sam.example.com, so B02 was missed; failed on criterion 4 for the missing-capability reason) |
| S04 | B03 | fail | fail | 3 | 8 | 8 (9) | 13226/363 | 3.5-flash-lite ×7, 3.1-flash-lite ×1 | 1 (1 errors, 0 skips) | no (right verdict, wrong reason: agent added the mug twice and failed criterion 1 before reaching criterion 3) |
| S04 | C01+C05 | pass | fail | - | 9 | 9 (9) | 15054/428 | 3.5-flash-lite ×9 | 0 (0 errors, 0 skips) | no (agent caused failure, would be a false alarm; the renamed button itself was handled) |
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
