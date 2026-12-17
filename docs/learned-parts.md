# Phase 2 · learned parts experiment

This is a CPU experiment for the synthetic washer and insert sequence. Keep every prediction in review. The planning API remains read-only with respect to CVAT.

## What ran

A 2,566-parameter PyTorch model learned from 3,120 randomized 64 × 56 crops over 260 AdamW steps. A separate seed supplied 64 validation crops. The training generator samples the same object families and similar color ranges as the demo. It reads no task frames, annotations or saved image files. The model has no pretrained base. Two local training runs with seed 731 produced identical safetensors bytes. The SHA-256 pin is in `deploy/parts.sha256`. Weights stay outside Git.

The convolutional encoder feeds a supervised row and column occupancy detector and a separate three-class pixel classifier. Occupancy extents yield half-open boxes. The pixel classifier yields visible masks encoded as CVAT RLE. Only one instance of each class can be detected per image. Scores are uncalibrated. Neither the earlier color rules nor ground-truth masks participate in inference.

The online tracker predicts centers with smoothed velocity. A neural network trained on simulated matched and mismatched motion residuals scores same-class pairs. Assignment uses the Hungarian algorithm with a distance gate, a 0.5 link threshold and up to two missed frames. Track positions are observations only. CVAT outside keyframes delimit gaps. This is a learned motion association model without a visual re-identification encoder.

## Local verification on 17 December 2026

Community CVAT 2.42.0 ran from source on loopback with a separate database copy. The model ran in Python 3.12 with PyTorch 2.9.1+cpu and two CPU threads. The local environment cannot start a Docker daemon. No GPU or Enterprise deployment was used.

The runner read all 300 originals from project 2, task 3 and wrote predictions to disk before fetching reference masks for scoring. The synthetic reference is the existing sample XML imported in Phase 1. It has one visible mask per class where present and no author-supplied track IDs.

| Measurement | Result |
|---|---|
| Detection at box IoU ≥ 0.50 | 565 TP, 0 FP, 0 FN |
| Detection at box IoU ≥ 0.75 | 564 TP, 1 FP, 1 FN |
| Visible masks | 549 of 565 exact, mean IoU 0.999769, minimum 0.909091 |
| Global foreground IoU across classes | 0.999932 |
| Tracks | 13 trajectories, 565 visible and 12 outside keyframes |
| Proxy IDF1 | 1.0, zero switches after correcting the tracker |
| Inference plus tracking | 1.725 s total, 11.89 ms p95 per frame |
| With CVAT input and local image and prediction output | 14.176 s, excluding model load, scoring and writeback |

For the proxy, assign a new identity to each contiguous run of visible reference masks of the same class. Count same-class box matches at IoU ≥ 0.50 and maximize total matched frames over one-to-one trajectory assignments. Switches count a changed predicted identity within the same reference run. This proxy cannot measure real physical identity through full occlusion. A separate unit test feeds two same-class box streams through a crossing, shuffled detection order and dropped frames. It tests the associator alone.

The initial run split the washer at zero-based frame 172 as its box grew from a single pixel. Using the larger of the previous and observed box scales in the residual fixed that split. This sequence informed the change and is now a regression sample. The one remaining strict box miss is the partially visible washer at frame 85, with box IoU 0.5965. Unchanged weights and a fresh tracker reproduced all saved predictions exactly. Applying Gaussian blur with radius 1 reduced mean mask IoU to 0.9763. Grayscale reduced it to 0.4754. Validate on independent labeled deployment scenes before considering any acceptance decision.

The write probe created project 3 and separate tasks for masks (37) and box tracks (38). Both create and targeted delete calls returned HTTP 200. The probe compared server IDs and geometry, backed up each task and verified both were empty after rollback. Reference annotation hashes remained equal. Restoring the backups created tasks 39 and 40. Each restored task matched all 300 original frame hashes and all expected geometry. Chromium rendered both jobs at frame 17. The UI also requested an unavailable user-agreements route (404).

## Reproduction

Use a disposable local CVAT 2.42.0. Restore the synthetic reference backup or import the synthetic sample into a project with washer and insert labels, preserving masks. Standalone tasks need a project for the scoped reader. Set CVAT_USER and CVAT_PASSWORD privately. The SDK targets 127.0.0.1 port 8080 only. Substitute your scoped IDs. Use fresh run directories.

```sh
python -m pip install -r deploy/model-requirements.txt -r deploy/test-requirements.txt
python -m gateway.train_parts weights/v1
python -m unittest discover -v
export APP_VERSION="$(git rev-parse HEAD)"
python -m spikes.learned_sample runs/parts --project 2 --task 3 --weights weights/v1/parts.safetensors
python -m eval.parts runs/parts
python -m eval.parts_stress runs/parts --weights weights/v1/parts.safetensors
```

For an exact replay, obtain the pinned checkpoint from trusted private storage. Training on another CPU or library build can change the digest. The runner refuses mismatches. For an independently reviewed build use an explicit, separately approved SHA-256 file with `--pin`. The stress replay always expects the repository pin.

For a separate CPU image, build with `docker build -f deploy/model.Dockerfile -t parts-cpu:dev .`. The entrypoint runs Python modules. Mount weights read-only and outputs writable by UID 10001. Loopback in a container is local to its network namespace. The commands above use a virtual environment sharing the server's loopback.

The following optional commands create new tasks. They verify hashes against the fixed synthetic sample. Only use locally generated evidence with exclusive access. A conflict or interrupted write requires inspecting the saved intent and server state before another attempt. CVAT offers no atomic compare-and-delete here. Never point these probes at client data.

```sh
python -m spikes.review_parts runs/parts runs/review --new-disposable-project
python -m spikes.restore_parts runs/parts runs/review --restore-new-tasks
```

For review, import the two task backups individually. One contains masks and one contains tracked rectangles. Do not count them together as two sets of detected objects.

## CI boundary

The sandbox job trains a new ephemeral checkpoint, generates geometric ground truth directly from the scene generator and creates a fresh reference task. It checks its own trained digest, runs the model on all 300 CVAT frames, scores the result, verifies writeback and rollback on two disposable tasks and restores both backups. The job does not promote its checkpoint or publish images. The earlier Phase 1 probes run separately on their own disposable projects.
