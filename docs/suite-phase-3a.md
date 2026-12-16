# Phase 3A: suite graph, live runs

Live runs on 2026-12-16, temperature 0, record mode. Single runs: these are not accuracy figures
(that is Phase 4). Expected outcomes come from eval/ground_truth.yaml.

## Per-flow results (run 2: explore, three workers, the run CI replays)

Target: buggy-shop with BUG_FLAGS=B01,B02,B05,B07,B08; stories S02, S05, S07; plans from
`plans/buggy_shop/`. Every judge label below came from a Flash-Lite model: Gemini 3.8 Flash was
used up for the day (see Judge accuracy).

| Story | Flow | Criteria | Verdict | Reproduction | Judge label (model) | Expected per ground truth | Correct? |
|---|---|---|---|---|---|---|---|
| S02 | S02-F1 | 1, 5 | pass | - | supported_pass (3.5) | pass | yes |
| S02 | S02-F2 | 2 | pass | - | unsupported_pass (3.5) | fail (B05: case-sensitive search) | no: bug missed by the checks; the judge flagged the pass as unsupported |
| S02 | S02-F3 | 3 | fail | reproducible (3/3) | real_bug (3.5) | fail (B05, B07) | yes (B07's HTTP 500; B05 hidden behind it) |
| S02 | S02-F4 | 4 | pass | - | supported_pass (3.1) | pass | yes |
| S05 | S05-F1 | 1, 2, 3 | fail | reproducible (3/3) | real_bug (3.5) | fail (B01, B08) | yes for B01; B08 not exercised (the flow stopped at criterion 1) |
| S05 | S05-F2 | 4 | pass | - | supported_pass (3.1) | pass | yes |
| S05 | S05-F3 | 5 | pass | - | supported_pass (3.5) | pass | yes |
| S07 | S07-F1 | 1, 4 | pass | - | unsupported_pass (3.1) | pass | yes (the judge doubts the check, the app is fine) |
| S07 | S07-F2 | 2, 4 | pass | - | supported_pass (3.5) | fail (B02: accepts sam@example) | no: only sam.example.com was tried (story partly covered, DECISIONS 26) |
| S07 | S07-F3 | 3, 4 | pass | - | supported_pass (3.5) | pass | yes |

- Bugs caught (failing flow, judged real_bug, reproducible): **B01, B07**.
- Flagged but not confirmed: **B05** (criterion 2 passed with an unsupported check; criterion 3
  failed on B07's 500 first).
- Not exercised: **B08** (combined with B01 in one flow). Missed: **B02**.
- False alarms (a failure where the app was right): **0**.
- Flow verdicts matching ground truth: 8 of 10.

Run 1 (the same suite with one worker) reached the same S02 and S05 verdicts. Its three S07 flows
ended as agent_error after 40 steps each: the planner's precondition "signed-in shopper" made the
model try to sign in with a test-data account that did not exist yet, and it kept retrying.
The judge labelled all three agent_error. Not tuned (DECISIONS 60).

## Fast mode (run 3: no flags, S02, S04, S05, S07)

| Measure | Value |
|---|---|
| Wall time | 19.5 s |
| LLM calls | 1 (the planner, for S04's plan; the other plans were cached) |
| Flows | 14: 12 `pass (compiled)`, 2 `not checked (fast mode)` |
| Not checked | S02-F2 (criterion 2) and S04-F4 (criterion 5): the compiled tests assert them, but the audit found their source runs do not support them |

## Judge accuracy on the labelled set (12 fixtures)

| Model | Judged | Correct | Not judged |
|---|---|---|---|
| gemini-3.8-flash (only) | 2 | 2 | 10: 503 "high demand" or 180 s timeouts, then the 20-request daily cap by our ledger |
| gemini-3.5-flash-lite (only) | 12 | 7 | 0 |

gemini-3.5-flash-lite, confusion (rows: expected, columns: judge label after the code rules):

| expected \ got | real_bug | supported_pass | unsupported_pass |
|---|---|---|---|
| real_bug (5) | 5 | . | . |
| agent_error (1) | 1 | . | . |
| story_ambiguous (2) | 2 | . | . |
| supported_pass (1) | . | 1 | . |
| unsupported_pass (3) | . | 2 | 1 |

gemini-3.8-flash judged J01 `unsupported_pass` and S02+B05 `real_bug`, both correct.

The Flash-Lite judge calls every failure that reproduces a real bug, including the agent error and
both story-ambiguous runs. The code rules cannot stop that: those failures do reproduce 3/3,
because reproduction shows determinism, not fault (DECISIONS 53). It also accepted two of the three
unsupported passes (J01 and S07+B02). 3.8 Flash still needs a full run, after the quota reset, on a
day it is not overloaded.

## Speedup: one worker vs three

| | Run 1 (live, 1 worker) | Run 2 (live, 3 workers) | Replay of run 2, 1 worker | Replay of run 2, 3 workers |
|---|---|---|---|---|
| Wall time | 2884.5 s | 506.9 s | 135.1 s | 65.6 s |
| Flow time, summed | 2811.7 s | 1330.6 s | - | - |
| of which S07 flows | 2588 s | 706 s | - | - |
| LLM calls (planner/worker/judge) | 191 (4/177/10) | 149 (0/139/10) | 0 live (149 replayed) | 0 live (149 replayed) |
| Calls 3.5 / 3.1 / Gemma | 134 / 56 / 1 | 80 / 65 / 4 | - | - |
| Tokens in/out 3.5 | 242,776 / 7,279 | 137,905 / 4,029 | - | - |
| Tokens in/out 3.1 | 98,809 / 2,978 | 118,160 / 3,093 | - | - |
| Tokens in/out Gemma | 1,533 / 65 | 8,173 / 274 | - | - |
| LLM latency, summed | 1291.0 s | 1260.8 s | 0 | 0 |
| Waiting on the limiter, summed | 64.2 s | 74.6 s | 0 | 0 |
| Spills (wait avoided, summed) | 30 (117 s) | 70 (788 s) | - | - |
| Fallbacks (503 / timeout) | 31 (27 / 4) | 19 (17 / 2) | - | - |

Where the gains came from:
- **Parallel browsers alone: about 2.1x.** Replaying run 2 with no LLM took 135.1 s with one
  worker and 65.6 s with three (both replays ended exactly as recorded).
- **Spill: three workers keep going past one model's limit.** At three workers the primary model's
  usable 12 requests a minute ran out quickly: 70 calls spilled to the next model with capacity
  instead of waiting, avoiding up to 788 s of summed waits (an upper bound: waits overlap across
  workers), and the limiter waits that remained totalled only 74.6 s. 69 of 149 calls were served
  by models other than the primary (57 of 191 in run 1).
- **Most of the 5.7x wall-time gap is not speedup.** Run 1's three S07 flows looped for 40 steps
  each (2588 s, 120 calls); in run 2 the same flows registered and finished in 25 to 29 steps.
  Same prompts and plans, different model choices (partly a different model after spill).
  Excluding S07, run 1 spent 223 s on S02 and S05 flows one after another, while in run 2 those
  flows took 624 s of flow time in total because they shared the per-minute limits and spilled to
  slower models. Sharing one rate limiter is the cap: three workers speed up the browser part, but
  each flow's LLM part gets slower.
- Load on the day: 503 "high demand" errors from both Flash-Lite models and 3.8 Flash.

## Calls and tokens used today (ledger, all of Phase 3A)

| Model | Requests | Daily limit |
|---|---|---|
| gemini-3.5-flash-lite | 276 | 500 |
| gemini-3.1-flash-lite | 127 | 500 |
| gemma-4-31b-it | 15 | 14,400 |
| gemini-3.8-flash | 20 | 20 |

Requests include failed attempts (503s, timeouts); network failures are not counted. The ledger
undercounted during run 1 (three clients overwrote one file); the counts above were rebuilt from
run 1's events and the ledger is now shared per process (DECISIONS 59).
