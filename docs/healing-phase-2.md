# Phase 2 healing and masking

Run on 2026-12-15 with `web-qa-agent heal-eval`: every compiled buggy-shop test against no flags,
each cosmetic flag on its own, and each bug flag that its story is meant to catch
(eval/ground_truth.yaml). HEAL=on, HEAL_LLM=off, zero-LLM guard active. Thresholds: the starting
values, threshold 0.6 and margin 0.1. **Nothing was tuned.**

## Matrix

| Test | none | C01 | C02 | C03 | C04 | C05 | B01 | B02 | B03 | B05 | B07 | B08 | B10 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| S02 | pass | pass | pass | pass | pass | pass | - | - | - | fail | fail | - | - |
| S04 | healed-pass | pass | healed-pass | healed-pass | healed-pass | healed-pass | - | - | healed-then-failed | - | - | - | masked |
| S05 | pass | healed-pass | pass | pass | pass | pass | fail | - | - | - | - | fail | - |
| S07 | pass | healed-pass | pass | pass | pass | pass | - | not exercised | - | - | - | - | - |


Classes: `pass` (no heals), `healed-pass`, `fail`, `healed-then-failed` (a heal, then a later
check failed: likely a real bug, never counted as a heal success). On bug flags a pass is split
into `masked` (at least one heal, then passed) and `not exercised` (passed with no heals).
S04 was compiled from the C01,C05 recording, so it uses "Add to bag" and has to heal back to
"Add to basket" whenever C01 is off; that is the "other direction" check.

## Numbers

| Measure | Value |
|---|---|
| Heal rate, cosmetic flags and no flags, heuristic tier, by test | 7 of 7 cells that needed healing passed |
| Heal rate, by step | 23 of 23 heal attempts healed |
| Heal scores (accepted) | top 0.899 to 0.915; lead over runner-up 0.543 to 0.763 |
| Heals with no flags (tests compiled from no-flag runs) | 0 |
| False heals | 0 (no cosmetic cell failed; no heal picked a different control) |
| `masked` cells (rule) | 1 (S04 with B10); healing-caused after investigation: 0 |
| `not exercised` cells | 1 (S07 with B02); effectively 2 counting S04 with B10 |
| Bug flags caught (fail or healed-then-failed) | 6 of 8 cells |
| LLM requests during the evaluation | 0 (ledger unchanged; guard raises on any call) |
| LLM heal tier | not run |

### Investigations
- **S04 with B10: "masked" by the rule, not masked by healing.** The four heals were the button
  label from the C01 recording ("Add to bag" to "Add to basket"), unrelated to B10. B10 drops a
  shopper's adds by a hash of seed, shopper and add number; with BUG_SEED=0 a guest's adds 1 to 5
  are kept and the 6th is dropped, and the S04 test makes four adds as a guest. Proof: with
  BUG_FLAGS=B10,C01 (no healing needed) and HEAL=off the test passed 3 of 3. The bug was not
  exercised; healing hid nothing.
- **S07 with B02: not exercised.** The compiled S07 test checks criterion 2 with
  "sam.example.com" only, which B02 still rejects. This is the partly covered story noted in
  Phase 1 (DECISIONS 26), not a healing effect.
- **S04 with B03: healed, then failed.** The label heals happened, then the quantity check for
  criterion 3 failed: the bug was caught.

## What the heuristics can and cannot handle
Only C01 (a button renamed "Add to bag") breaks a recorded locator. C02 (nav reorder), C03
(colours and spacing), C04 (form moved above the description) and C05 (extra wrapper div) leave
role and accessible name unchanged, so role-based locators match without healing. The 100% heal
rate therefore rests on one kind of change, a renamed control, seen in three tests and in both
directions. Untested and likely harder: a control whose new name shares little text with the old
one ("Add to basket" to "Buy"), a split or merged control, a label moved from the element to a
neighbour, and lists where several similar controls compete (the margin then refuses, by design).

## Runtime: compiled test vs the agent run it came from

| Test | Agent run (record) | Compiled, no heals | Compiled, with heals |
|---|---|---|---|
| S02 | 69.5 s | 1.0 to 1.4 s | - |
| S04 | 82.5 s | 1.3 s (C01) | 13.5 s (4 heals) |
| S05 | 81.1 s | 1.1 s | 7.2 s (C01, 2 heals) |
| S07 | 136.3 s | 1.0 s | 4.1 s (C01, 1 heal) |
| J01 | 39.3 s | 2.4 s (compile gate, includes browser start) | - |

Each heal costs about 3 s: the helper first waits up to `wait_ms` (3000) for the recorded
locator, then scores candidates. Compiled times are per test from pytest with a shared browser;
agent times are wall clock including LLM calls.
