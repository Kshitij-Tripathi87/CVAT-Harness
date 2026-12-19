# Voice → describe → annotate → verify: workflow evidence

Recorded 2026-12-17 in `C:\Users\21330\CVAT-Harness` (branch
`feat/sentinel-harness`). **Not committed.** This file separates what was
proven by executable tests from what is still open because it needs a live
CVAT instance, a real licensed model and a microphone, none of which exist in
this checkout.

## What this evidence does and does not show

- **Proven (fixture):** the controller's completion decisions, the describe →
  annotate → verify state machine, and the P5 write path, exercised through
  the repository's deterministic blob/perception fixture and the `FakeTask`
  CVAT adapter. `python -m pytest sentinel/tests -q` → **200 passed**.
- **Not proven here:** live CVAT selection, real VLM/segmenter inference,
  microphone capture and the end-to-end write on a real disposable task.
  Those remain open and are listed at the end. A mock or fixture is never
  presented as production capability.

## Where the logic lives

| Component | File |
| --- | --- |
| Controller: describe/annotate/verify outcomes, aggregate status, spoken feedback | `sentinel/agent/workflow.py` |
| Durable job statuses and fenced worker leases | `sentinel/core/ledger.py` |
| Approval (revision-bound, expiring, single-use) + content readback + reconciliation | `sentinel/core/writeback.py` |
| Context invalidation on task/frame/revision change | `sentinel/ui/voice_command.py`, `sentinel/core/schemas.py` |
| Tests | `sentinel/tests/test_workflow.py`, `test_writeback.py`, `test_ledger.py`, `test_voice_command.py` |

## Outcomes and the evidence that drives them

| Outcome | What must be true | Where tested |
| --- | --- | --- |
| Description ready | Valid frame snapshot, observations, stated uncertainty, bound to snapshot digest; read-only | `test_describe_is_read_only_and_bound_to_snapshot` |
| Needs clarification | Explicit missing scope/label/selection, or an empty/ambiguous referent | `test_no_frames_needs_clarification`, `VoiceStateError` on partial transcript |
| Review ready | Every requested unit accounted for and checks passed | `test_empty_frame_with_complete_coverage_and_no_misses_is_review_ready` |
| Partial / unresolved | ≥1 unit unknown, invalid or over budget; useful subset retained, gap named | `test_units_over_budget_preserve_the_gap`, `test_coverage_that_finds_a_miss_is_partial`, `test_partial_approval_reports_saved_and_remaining` |
| Verified | Independent readback matched the approved payload | `test_apply_and_verify_verified` |
| Reconciliation required | A write may have happened; retry held (never blind) | `test_apply_and_verify_lost_response_needs_reconciliation`, `test_writeback` suite |
| Failed / cancelled | Definite mismatch or acknowledged cancellation; no verbose "done" | `test_apply_and_verify_stale_revision_is_failure_without_write` |

### The "empty frame" rule (key design decision)

Zero detections is **never** taken as proof a frame is empty. `annotate_units`
requires an independent `CoverageReport` (checked vs planned regions) before a
no-object frame may be called complete; without it the outcome is
`partial / no_coverage_check`. This is tested
(`test_empty_frame_without_coverage_is_partial_not_success`).

### Partial approval (three of five)

`partial_approval(["a","b","c"], [a..e])` verifies exactly the three approved
and keeps two pending. The spoken state reports
`"3 saved and verified. 2 still need review."` and never says "saved" before a
human approval exists (`test_partial_approval_reports_saved_and_remaining`,
`test_spoken_feedback_never_says_saved_before_approval`).

### Spoken/UI verification is readback-driven

`VoiceSession.verify(True)` without readback evidence is refused. With a
`reconciled` readback it moves to `VERIFIED`; an uncertain outcome
(unknown/unreconciled) moves to `FAILED` and sets `reconciliation_required`,
so the UI's "verified" state cannot come from a model's claim
(`test_verify_requires_review_and_readback`,
`test_verify_reconciliation_and_mismatched_claims`).

## Commands actually executed

```powershell
python -m pytest sentinel/tests -q   # 200 passed
```

## Environment

Python 3.12.10; pydantic 2.14.3, opencv 5.1.0. Deterministic fixtures only:
`BlobDetector`/`VirtualSam` and `FakeTask`. **No cvat-sdk, no live CVAT, no
model weights, no microphone were available in this checkout.**

## Still open (release blockers for this milestone)

1. **Live CVAT context and selection**: needs a loopback Community 2.42.0
   sandbox plus disposable account/task and `cvat-sdk` installed.
2. **Real model refinement**: a licensed VLM + segmenter checkpoint behind
   `sentinel/vlm/provider.py` and the pipeline interface, on approved
   inspection imagery with reviewed references.
3. **Microphone capture and wake phrase**: `sentinel/speech/local.py`,
   `screen_probe.py` and desktop capture live on baseline `23f36e0`, which is
   not in this checkout. The wake phrase remains undecided by design.
4. **Real end-to-end write**: the fake adapter proves the controller logic;
   a write on real CVAT (with its concurrency semantics qualified) is what
   closes the gate. Until then shared tasks stay prepare-only.

## Suggested next acceptance (the addendum's first live run)

On a disposable project with one normal frame, adjacent/occlusion cases, an
empty frame and a protected human shape: run "describe this frame" and
"annotate it" by typing and microphone; plant an omitted object and a wrong
mask; approve one diff and verify it by readback; then re-run with a revision
conflict and a lost write response. That is the evidence this fixture harness
cannot produce by itself.