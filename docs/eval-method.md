# Evaluation method

This file defines every number the eval harness (`web-qa-agent eval`) reports. It was written
before any campaign number was computed. A definition is never changed after results are seen;
if one must change, the change is recorded at the end of this file with its date and reason, and
every number is recomputed from the stored results.

Only the harness reads the answer keys: `eval/ground_truth.yaml` (bugs B01–B10, cosmetic
changes C01–C10) and, at report time only, `eval/heldout_truth.yaml` (held-out bugs H01–H09).

## Units

- **Run**: one suite invocation (`web-qa-agent suite`) on buggy-shop with a set of flags, a set
  of stories, a mode (explore unless stated) and a repeat number. Its baseline is
  buggy-shop-baseline (no flags, same seed). A run's result is stored in
  `eval/results/<campaign>/runs/<run id>.json`.
- **Configuration**: a run without its repeat number. Every live configuration runs 3 times.
- **Flow**: one planned flow (a story's criteria subset) in a run. Its **verdict** is what the
  suite concluded: `pass`, `suspect`, `fail`, `agent_error`, `setup_failed`, `infra_error`,
  `not_checked` or `not run`. Its **label** is the judge's final label after the code rules
  (`real_bug`, `flaky`, `agent_error`, `story_ambiguous`, `pre_existing`, `supported_pass`,
  `unsupported_pass`, `unconfirmed`, `not_judged`), or none. For a suspect the label is the
  second, failure-label judgement. Its **behaviour_changed** is computed in code from its replay
  and baseline run (DECISIONS 75): true, false, or unknown (nothing to compare).
- **Matching**: a flow *matches* a flag when the flow's story is one of the flag's stories and,
  if the ground truth lists criteria for that story, the flow checks at least one of them. An
  empty criteria list means any criterion of that story.
- **Exercised**: a flow is exercised when an agent actually tested the app in it: its verdict is
  `pass`, `suspect`, `fail` or `agent_error`. `setup_failed`, `infra_error`, `not_checked` and
  `not run` are not exercised.

## Bug detection (per bug, per run in which the bug is on)

Let M be the bug's matching flows in that run. The run's outcome for the bug is the first that
applies:

1. **caught (confirmed)**: some flow in M has label `real_bug`.
2. **caught (behaviour changed)**: no flow in M has `real_bug`, and some flow in M has
   behaviour_changed true. Counted separately; never merged into "confirmed".
3. **flagged only**: neither of the above, and some flow in M has verdict `suspect` or label
   `unconfirmed`.
4. **missed**: none of the above, and some flow in M is exercised.
5. **not exercised**: no flow in M is exercised. The reason is reported: no matching flow was
   planned, or every matching flow ended `setup_failed` / `infra_error` (a set-up failure on a
   bug build can itself be a symptom; it is listed for a human, never counted as caught).

**Catch rate (confirmed)** for a bug = runs with outcome 1 / runs with the bug on.
**Catch rate (confirmed or behaviour changed)** = runs with outcome 1 or 2 / runs with the bug on.
Overall rates average over bugs (each bug weighs the same), and the per-bug k/n are always shown.

**Repeat stability**: for each bug, "caught k of n repeats", separately for confirmed and for
confirmed-or-behaviour-changed.

## False alarms and noise

- **False alarm**: a flow with label `real_bug` that matches no flag that is on in its run. Every
  `real_bug` in a no-flag run or a cosmetic-only run is a false alarm. Reported as a count, and
  as a rate over judged flows (flows with a label other than `not_judged`) per run type: no
  flags, cosmetic only, bug groups.
- **Noise**: a flow with behaviour_changed true in a no-flag run (target and baseline are the
  same build, so any difference is nondeterminism) or a cosmetic-only run (a harmless change
  that the comparison could not see past). Counted separately from false alarms, as a count and
  as a rate over flows whose behaviour_changed is known.
- **Unattributed behaviour change**: behaviour_changed true on a flow in a bug-group run that
  matches no flag that is on. Reported for review; not counted as caught or as noise.

## Self-healing (compiled tests, zero LLM)

The heal runs execute every committed compiled test against buggy-shop with each cosmetic flag
on its own, and with each bug flag on its own, with HEAL=on and HEAL_LLM=off (the heuristic tier
only). For a cosmetic flag C, the **expected breaks** are the steps listed under `compiled` for C
in the ground truth. For each expected break the outcome is the heal record of that step:

- **healed**: the heuristic replaced the locator and the test then passed;
- **healed then failed**: the locator was replaced and the test failed later;
- **refused**: the heuristic declined (below threshold or margin), so the step failed;
- **not healable**: a page-wide text check (no locator), which is never healed, failed;
- **not exercised**: the test failed before reaching the step;
- **unaffected**: the step needed no heal (the ground truth expected a break that did not
  happen; reported as a ground-truth problem).

**Heal rate** for C = healed / (expected breaks that were exercised). Reported per flag and
overall (summed over flags). A **false heal** is a heal on a step that is not an expected break
of the flag that is on; listed for review.

**Masked**: for a bug flag B and a compiled test of one of B's stories, the test recorded at
least one heal and then passed. Masking hides a bug behind a heal; the target is 0. A compiled
test of B's story that passes with no heal is a **compiled miss** (the test does not check that
behaviour); one that fails is a **compiled catch**. B is **not exercised** by compiled tests if
none of its stories has one.

## Cost

Per flow, per story and per run, by mode (explore, fast): logical LLM calls (one per completed
model answer, from `llm.call` events), provider requests (calls that reached a model, so not
replays), input and output tokens, and wall time in seconds. Per run also by role (planner,
worker, judge) and by model. Means are over runs of the same configuration.

## Judge accuracy (auto-derived truth)

The judge's labels are compared with a truth derived from the ground truth, the flags that are
on and the baseline, without looking at the judge's answer. A judged flow is:

- **bug**: it matches a flag that is on AND (its verdict is `fail` and its baseline result is
  `passes_on_baseline`, or its verdict is `suspect` or `pass` and behaviour_changed is true).
  The right label is `real_bug` for a failure or suspect, and `unsupported_pass` for a pass.
- **not bug**: it matches no flag that is on (every flow of a no-flag or cosmetic-only run).
  For a failure or suspect, any label except `real_bug` is right. For a pass, either pass label
  is accepted (whether a pass's checks are strong enough cannot be derived automatically).
- **cannot be auto-labelled**: anything else (it matches a bug but the baseline does not
  confirm a difference, or there is no baseline result). These go to
  `eval/results/<campaign>/to_label.csv` for a human; they are excluded from the accuracy until
  labelled, and the count is always reported.

**Judge accuracy** = right / auto-labelled, with a confusion table of bug / not bug against
`real_bug` / not `real_bug` (and the pass labels for passes). `unconfirmed` counts as "not
`real_bug`". Auto-labelled cases are also written to `eval/results/<campaign>/judge_cases.jsonl`,
from which `web-qa-agent eval export-cases` can copy chosen cases into the labelled set
(`tests/fixtures/judge`).

## Held-out bugs

Flags H01–H09 can be written by someone else, on a branch with only the flag code, with their
answer key sent separately as `eval/heldout_truth.yaml` (same format as the ground truth). The
harness checks only that this file exists when planning (held-out runs are skipped without
it), never reads it while running, and reads it only in `eval report`. Held-out runs turn on all
the held-out flags at once on all 12 stories (their stories are not known in advance), and are
reported separately with the same definitions; a flow that matches two held-out bugs counts for
both.

### How someone else adds held-out bugs

1. They branch from main and add their bugs to buggy-shop only: ids `H01` to `H09` in
   `targets/buggy_shop/shop/flags.py` (add them to `KNOWN`) and the behaviour behind
   `visitor.flags.on("H0n")` or `app.state.flags.on("H0n")`. Nothing in the pages may reveal a
   flag (`tests/test_flags.py::test_nothing_reveals_the_flags` must still pass), and with the
   flag off the shop must behave exactly as before.
2. They write `eval/heldout_truth.yaml` in the ground truth's format (`id`, `type: bug`,
   `stories`, `criteria`, `symptom`) and send it separately, not on the branch.
3. The owner merges the branch without reading the flag code closely, puts the truth file in
   `eval/` (it is read by `eval report` only), runs `web-qa-agent eval plan` (the held-out
   configuration appears because the file exists) and `make campaign` as usual.

## Campaign rules

- Bug flags are grouped so that no two bugs in a group share a story (checked in code against
  the ground truth). B10, the intermittent bug, runs alone. Each group explores only the stories
  its bugs touch.
- Also: no flags on all 12 stories; all cosmetic flags at once on the stories they touch; heal
  runs with compiled tests (zero LLM).
- Repeat r uses BUG_SEED=r and suite seed r, and its own cassettes, so repeats are independent.
  Plans are cached per story and planner prompt version, so repeats share their plans: the
  repeats measure the worker, the judge and the app, not the planner.
- Prompts are frozen before the campaign; each run records the prompt-version hashes it ran
  with, and the report refuses to mix runs with different hashes.
- Daily budget: each model's slice is 80% of its requests per day (20% left for other use). A
  run starts only if its estimate fits today's remaining slice; finished runs are never redone.

## Limitations (also printed in every report)

- The bugs and the stories were written by the same author, so the stories may fit the bugs
  better than real stories fit real bugs. Held-out bugs are the countermeasure.
- One target (buggy-shop) has a ground truth; Juice Shop runs are not measured.
- One judge model family (Gemini Flash-Lite) labels everything; its errors are correlated.
- Three repeats per configuration give coarse rates (k of 3).

## Changes to these definitions

None yet.
