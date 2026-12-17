# Phase 3B, part 2: failure recovery and resume

Everything here runs in replay mode against the recorded explore suite (buggy-shop with
B01,B02,B05,B07,B08, its baseline, S02/S05/S07, three workers). It uses no LLM calls and no
secrets. The commands are `make chaos` (faults) and `make resume-test` (real kills). The CI jobs
are `chaos-replay` and the `resume-demo` workflow.

## How the faults are made (honest names)

| Kind | What really happens | Expected recovery |
|---|---|---|
| worker_crash | the flow's asyncio task is cancelled at a step (not a process kill) | partial files to attempts/<n>/, cassette lookups undone, retry once in a fresh context; a second crash is `infra_error` |
| browser_crash | the OS sends SIGKILL to the Chromium browser process (found by a marker argument) | relaunch the browser, retry every flow that was in flight |
| action_timeout | a Playwright route holds the next page navigation past the action timeout | wait for the late page, else re-observe and retry once, then fail normally |
| stale_response | a Playwright route answers the next page load with the document from before the action | detect "unchanged after navigating", load the page again once (`stale_page.detected`) |
| detached_element | the action's target is removed from the DOM just before the action | detect "target detached", reload and retry once (`stale_page.detected`) |
| llm_timeout | a provider wrapper holds one call past its deadline and raises the provider's timeout | fall back or spill to the next chain entry |
| rate_limit_minute | the wrapper answers one call with a per-minute 429 and a retry-after | back off or spill |
| rate_limit_day | the wrapper answers one call with a per-day 429 for one entry | that entry is spent for the day; later calls use the next entry |

Every fault logs `fault.injected`, then `fault.recovered` or `fault.unrecovered`. A page fault
that the flow never noticed counts as unrecovered. Injected errors are marked, so the quota
ledger never counts them. Specs are seeded TOML files (`faults/chaos.toml`,
`faults/browser-crash.toml`, `faults/double-crash.toml`); the same spec fires at the same
places every time.

## make chaos

Run folder `runs/chaos-20261217T172743` (gitignored). Three fault specs and a clean replay for comparison:

| Spec | Fault | Kind | Where | Injected | Recovered | Unrecovered | How | Retries | Recovery time | Flows affected | LLM calls replayed again | Live LLM calls | Final result |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| chaos.toml | worker-crash | worker_crash | S02-F1 step 3 | 1 | 1 | 0 | retried in a fresh context | 1 | 2.9 s | S02-F1 | 2 | 0 | unchanged |
| chaos.toml | action-timeout | action_timeout | S02-F4 step 2 | 1 | 1 | 0 | the page load arrived late | 0 | 8.2 s | S02-F4 | 0 | 0 | unchanged |
| chaos.toml | action-timeout-retry | action_timeout | S02-F4 step 5 | 1 | 1 | 0 | retried the action once | 1 | 25.2 s | S02-F4 | 0 | 0 | unchanged |
| chaos.toml | stale-page | stale_response | S02-F4 step 6 | 1 | 1 | 0 | loaded the page again | 1 | 1.6 s | S02-F4 | 0 | 0 | unchanged |
| chaos.toml | detached-element | detached_element | S05-F4 step 1 | 1 | 1 | 0 | reloaded and retried once | 1 | 6.0 s | S05-F4 | 0 | 0 | unchanged |
| chaos.toml | llm-timeout | llm_timeout | worker LLM call 2 in S05-F3 | 1 | 1 | 0 | fell back to flash-lite-3.1 | 1 | 3.4 s | S05-F3 | 0 | 0 | unchanged |
| chaos.toml | rate-limit-minute | rate_limit_minute | worker LLM call 3 in S02-F2 | 1 | 1 | 0 | fell back to flash-lite-3.1 | 1 | 1.4 s | S02-F2 | 0 | 0 | unchanged |
| chaos.toml | rate-limit-day | rate_limit_day | judge LLM call 1 in S05-F1 | 1 | 1 | 0 | fell back to flash-lite-3.1; flash-lite-3.5 spent for the day (0 later calls on it) | 1 | 1.4 s | S05-F1 | 0 | 0 | unchanged |
| browser-crash.toml | browser-crash | browser_crash | S07-F3 step 3 | 1 | 1 | 0 | browser relaunched; every flow in flight retried | 3 | 4.4 s | S07-F1, S07-F2, S07-F3 | 15 | 0 | unchanged |
| double-crash.toml | double-crash | worker_crash | S02-F1 step 2 | 2 | 0 | 1 | crashed again: infra_error | 1 | 1.8 s | S02-F1 | 2 | 0 | changed as declared |

| Spec | Wall time | Clean replay | Extra | LLM calls (all replayed) | Live |
|---|---|---|---|---|---|
| chaos.toml | 117.3 s | 91.9 s | 25.4 s | 80 (clean: 78) | 0 |
| browser-crash.toml | 95.4 s | 91.9 s | 3.5 s | 93 (clean: 78) | 0 |
| double-crash.toml | 92.0 s | 91.9 s | 0.1 s | 75 (clean: 78) | 0 |

Notes:
- **Final result** compares each affected flow's verdict, step count, reproduction, baseline and
  judge label with the recording. The browser crash took down every flow that was in flight;
  all of them were retried and ended as recorded.
- **LLM calls replayed again** are cassette lookups that a crashed attempt had used and its
  retry used again. They are replays, not requests: live LLM calls were 0 for every fault.
  The LLM faults add provider fallbacks inside one logical call, also served from the cassette.
- **Retries** count flows re-run (crashes), reloads or action retries (page faults) and
  fallbacks (LLM faults). The first action timeout needed none: the held page arrived late
  and the step was accepted as is. The second holds the page past the navigation timeout too,
  so the click is retried once; the retry loads normally.
- **Recovery time** runs from injection to the recovery event. The extra wall time for the
  whole run is in the second table: runs overlap, so per-fault times do not add up.
- **Which flows are in flight** when the browser is killed depends on timing; the kill itself
  always happens at the same flow and step. The browser crash runs in its own spec because it
  takes down every flow in flight; in a combined run it cut short the 20 s action timeout, which
  is now reported as "cut short by a crash; the retry ran without it".
- **A flow can outlive its browser.** In one run S07-F2 kept going for 36 s after the SIGKILL:
  its page still answered the accessibility snapshot but returned an empty title, so the next
  prompt differed from the recording and the flow ended agent_error on a cassette miss. Fix: a
  flow's result is accepted only if the browser can still open a context; otherwise the flow is
  a browser crash and is retried. Playwright took 4 to 40 s to notice the dead browser.

## Resume after a real SIGKILL (make resume-test)

The suite process freezes itself at a known event (`WEB_QA_FREEZE_AT`, a test hook), the test
sends it the OS SIGKILL, and the same command then runs with `--resume <run dir>`. Each resumed
run must:
- conclude exactly what the recording concluded (`--check` against the expected file);
- repeat no finished flow, reproduction or judgement (events, plus the resumed process's cassette
  hit log);
- leave one copy of every artifact;
- move what an unfinished flow left behind to `attempts/`.

`audit-resume` checks all of it.

| Killed at | Finished before the kill | In flight at the kill | Redone after resume | LLM calls after resume (all replayed) | Result |
|---|---|---|---|---|---|
| after the 4th finished flow (`flow.end:4`) | 4 flows (S02) | S05-F1, S05-F2 mid-flow (7 dispatched but unfinished) | the 2 partial flows (files moved to attempts/1) and the queued ones | 58 (47 worker, 11 judge); none for the 4 finished flows | same as recorded, 0 audit problems |
| mid-reproduction (`reproduce.result:1`) | 11 flows, S02-F3's reproduction written | S05-F1, S05-F2 reproductions | S05-F1 and S05-F2 replays, restarted from clean run folders; S02-F3 read back from disk | 11 (judge only), 0 worker | same as recorded, 0 audit problems |
| mid-judge (`llm.call:judge:4`) | 11 flows, 3 reproductions, 3 judgements | the 4th judgement (its call had returned, its file was not yet written) | that judgement and the 7 not yet started | 8 (judge only), 0 worker | same as recorded, 0 audit problems |

The CI version (`resume-demo`) splits this across two jobs. Job A runs `make resume-kill`: the
suite is SIGKILLed after its 4th flow, the job fails, and it still uploads the run folder. Job B
downloads the folder and runs `make resume-continue` (resume, `--check`, `audit-resume`). A
local run of those two targets ended "same as recorded" with 0 audit problems. The workflow runs
on manual dispatch or the `resume-demo` PR label, with read-only contents and no secrets. It has
not run on GitHub yet.

## Cross-process ledger

The quota ledger takes a file lock, reloads, changes and writes atomically. A test runs three
processes that each record 150 requests on one ledger file and expects exactly 450.

## Not covered

- LLM timeouts and 429s are injected in replay through the provider wrapper. Real provider
  outages were seen live in Task 0 (503s, 180 s timeouts) and handled by the same fallback
  code, but they cannot be scheduled.
- Resume after a kill inside the planner was not tested: plans are cached, so a replay makes no
  planner calls.
