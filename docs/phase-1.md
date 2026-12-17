# Phase 1 · synthetic image milestone

This is a CPU regression and sandbox exercise. The planning API remains read-only with respect to CVAT. The sample command is a separate executable in the same application image. It uses the synthetic profile and refuses any other project. No model files are required.

## Reproduce the sample

Use Python 3.12 at the repository root. Install dependencies from an approved source. The full SDK is only needed for the separate codec and live checks.

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r deploy/test-requirements.txt
python -m unittest discover -v
python -m harness.sample --baseline --output runs/threshold
python -m harness.sample --output runs/chroma
python -m harness.sample --output runs/chroma
python -m pip install -r deploy/cvat-requirements.txt
python -m spikes.verify_masks runs/chroma/annotations.xml
```

Alternatively, with the development stack running, execute the CPU sample in the application image. Use a new empty output directory on every code or profile change. The local state is scoped to the code, profile, provider revision and frame count.

```sh
docker compose exec -T harness python -m harness.sample --output /tmp/sample
docker compose cp harness:/tmp/sample ./runs/container-sample
```

Generated files belong outside Git. The sample stores per-frame SHA-256 checksums and results in local SQLite for restart testing. The harness control database remains PostgreSQL. This sample has no cross-host scheduler or lease fencing. The single-host GPU lock requires a common trusted lock directory and a measured stage budget. It is an admission check, with no runtime memory enforcement.

## Fixture and results

The source generator draws one annulus and one rectangular insert moving across 300 RGB frames of 192 × 112 pixels. Their visible regions are computed from geometry, including clipping, holes and partial occlusion. Frames with no visible pixels for an object have no corresponding shape. A separate CPU provider receives decoded pixels only. Each visible label has at most one instance per frame. Predictions are masks with exclusive bounding boxes internally. CVAT mask endpoints are inclusive. Unsupported inputs stop processing.

| CPU rule | Matched boxes | Missed | Extra | Pixel-exact masks |
|---|---:|---:|---:|---:|
| Fixed intensity threshold | 549 | 16 | 0 | 549 |
| Channel difference | 565 | 0 | 0 | 565 |

Both IoU cutoffs, 0.50 and 0.75, produce the counts shown. The second rule was chosen after observing the baseline misses. This is a regression fixture, unsuitable for estimating performance on independent data. Scores are constant ranking placeholders. All 565 final predictions remain unqualified and queued for review. No learned inference or temporal identity is claimed.

## Inspect in a disposable CVAT task

Create an empty test project with labels named **washer** and **insert**, both permitting masks. Create a new image task from images.zip using lexicographic sorting and no offset or sampling. Import annotations.xml on that empty task with CVAT 1.1. There must be exactly 300 images and 565 shapes. Never import onto a populated task. The sample supplies separate files for task import, as project-level dataset import may handle masks differently.

## Full live integration gate

Use only a fresh local Compose sandbox from the [runbook](runbook.md). Install deploy/cvat-requirements.txt and inject CVAT_TEST_USER and CVAT_TEST_PASSWORD for a dedicated local account with permission to create a project and task. Do not give the test access to production. The endpoint is fixed at loopback port 8080. Ensure exclusive sandbox access during the test.

```sh
python -m spikes.smoke
python -m spikes.live_sample --new-disposable-project --frames 12
```

This command creates a new synthetic project and task, reads every original image and checks it against the generator. It sends a partial create only for known synthetic masks in its new empty task. It checks returned IDs, class, frame, source, attributes and mask content against independent readback. The test then rechecks the snapshot and requests targeted removal of exactly those shapes. The empty task and project remain for inspection. Repeat with 300 frames only after the short gate passes.

The single-use journal records mutation intent before each external action. A failed request, missing response, mismatched ID, changed readback or unconfirmed delete requires manual reconciliation. Preserve the journal and task. Never replay an uncertain write. Server-side atomic compare-and-swap is unproven, so concurrent human access is prohibited for the sandbox test. Offset tasks, tags, tracks, rotations and mixed ownership remain outside this adapter's accepted scope.

## Evidence boundary

Local verification used Python 3.12, NumPy 2.3.5 and Pillow 13.0.0 in a virtual environment inheriting installed packages. The pinned container build still requires separate testing. The [CVAT v2.42.0 mask module](https://github.com/cvat-ai/cvat/blob/v2.42.0/cvat-sdk/cvat_sdk/masks.py) matched 1,000 seeded round trips. The [load_anno function](https://github.com/cvat-ai/cvat/blob/v2.42.0/cvat/apps/dataset_manager/formats/cvat.py) was exercised in isolation with in-memory frame bindings, and all 565 decoded masks matched their reference pixels. Subsequent [live Community server results](live-verification.md) cover authentication, persistence, writeback and targeted rollback. Enterprise, GPU and model qualification remain open.
