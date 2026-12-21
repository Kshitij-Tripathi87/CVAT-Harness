# CVAT-Harness worker runtime: local, AWS and on-prem

## Design

A stage has one contract across every environment:

`StageJobRequest -> StageStore claim -> StageLease -> StageWorker handler -> ArtifactStore -> StageSnapshot`

- `StageStore` is authoritative for state, attempts, leases, fencing tokens and output digests.
- `ArtifactStore` holds images, masks, RLE, checkpoints and previews by content hash.
- Worker capabilities determine which stages can be claimed. A GPU worker also advertises CPU because it can perform geometry/coordination work, but the first production profile executes one stage per process.
- The SQS message is only a wake-up hint. PostgreSQL validates the exact job and the worker claims it with the current lease/fencing token.
- No inference stage can commit annotations. The separate human-approved CVAT commit path remains the only mutation path.

The same `StageWorker` and vision stage handlers are used by both launchers. Environment-specific launchers supply their queue and storage adapters.

## 1. Local single-host install (no cloud call required)

Install the Harness runtime and worker dependencies from the approved local release bundle. Start the local worker:

```powershell
$env:PVH_WORKER_ID = "local-cpu"
$env:PVH_LOCAL_STATE_DIR = "$env:LOCALAPPDATA\CVAT-Harness"
$env:PVH_WORKER_CAPABILITIES = "cpu,geometry,vision.optical-flow"
python -m sentinel.runtime.supervisor local
```

The local launcher creates:
- `stages.sqlite3`: SQLite WAL stage ledger, idempotency keys, leases, fencing tokens and events.
- `artifacts/`: content-addressed filesystem artifacts partitioned by organization/project/run.

It makes no AWS calls, no VLM call and no model-hub download. The default profile runs canonical mask geometry and CPU optical-flow propagation. A local app/API must enqueue stage requests into the same local ledger and provide authenticated run context.

### Optional local SAM3 image worker

Use a separate process/profile and an already provisioned, approved checkpoint bundle:

```powershell
$env:PVH_WORKER_ID = "local-sam-image"
$env:PVH_LOCAL_STATE_DIR = "$env:LOCALAPPDATA\CVAT-Harness"
$env:PVH_WORKER_CAPABILITIES = "cpu,gpu,cuda,vision.sam3.image"
$env:PVH_SAM3_IMAGE_CHECKPOINT = "D:\Models\sam3\sam3.pt"
$env:PVH_SAM3_IMAGE_SHA256 = "<verified-64-hex-sha256>"
$env:PVH_SAM3_SOURCE_REVISION = "<approved-40-hex-git-commit>"
$env:PVH_SAM3_LICENCE_RECEIPT_ID = "<accepted-licence-receipt>"
$env:PVH_SAM3_LICENCE_APPROVED = "true"
python -m sentinel.runtime.supervisor local
```

For SAM3.1 video, use a different worker process with `vision.sam3.video` and the video checkpoint variables `PVH_SAM3_VIDEO_CHECKPOINT` and `PVH_SAM3_VIDEO_SHA256`. Do not load image and video checkpoints in the same first-release process; separate workers make VRAM admission and resource measurements explicit. The runtime verifies the checkpoint digest and licence authorization before loading. It never downloads weights.

## 2. Local multi-worker / on-prem

For a single workstation, use SQLite + filesystem. For multiple worker machines, use:
- customer-operated PostgreSQL as `StageStore`;
- shared S3-compatible object storage (for example, customer-managed MinIO with server-side encryption), or a supported shared content-addressed store;
- one worker process per CPU or GPU capability profile;
- a local polling/notification service. The portable `StagePoller` can poll Postgres directly; SQS is not required on-prem.

The S3 AWS adapter in this branch requires AWS KMS. A customer MinIO adapter must explicitly implement the same ArtifactStore scope/hash contract and enforce its own encryption-at-rest policy before it is enabled. Do not point the AWS KMS adapter at an S3-compatible endpoint unless that endpoint actually implements the required SSE-KMS semantics.

The same agent release IDs, stage names, payload schemas and output artifacts are used. Local/on-prem model profiles are capability-probed; an absent model or runtime capability makes the corresponding agent unavailable, not cloud-routed.

## 3. AWS ECS worker configuration

The AWS launcher is:

```bash
python -m sentinel.runtime.supervisor aws
```

Required runtime environment (values should be delivered through ECS task secrets and task configuration, not baked into the image):

```dotenv
PVH_WORKER_ID=<unique-worker-process-id>
PVH_WORKER_CAPABILITIES=cpu,geometry,vision.optical-flow
PVH_DATABASE_URL=<secret-postgres-dsn>
AWS_REGION=<deployed-region>
PVH_S3_BUCKET=<private-artifact-bucket>
PVH_S3_KMS_KEY_ID=<customer-managed-kms-key-id>
PVH_SQS_CPU_QUEUE_URL=<cpu-queue-url>
PVH_SQS_GPU_QUEUE_URL=<gpu-queue-url>
PVH_STAGE_LEASE_SECONDS=60
PVH_SQS_VISIBILITY_SECONDS=180
PVH_WORKER_MAX_CONCURRENCY=1
PVH_SAM3_MAX_FRAMES_PER_WINDOW=64
```

The database lease must be shorter than SQS visibility. The consumer extends message visibility during work while the StageWorker renews the database lease. On completion or terminal failure it acknowledges the message; a retry-wait message remains available after its backoff. If an ECS task dies, the DB lease expires, a new worker receives the wake-up and claims the job with a higher fencing token. The old worker cannot publish its checkpoint/output.

CPU and GPU workers use separate queues. GPU task profiles include `gpu,cuda` plus the model-specific capability, e.g. `vision.sam3.video`. One process handles one stage at a time; scale by increasing worker processes/tasks after VRAM and throughput qualification.

## 4. Model and worker image release

Release images are built from:
- immutable OCI base-image digest (CPU or tested PyTorch/CUDA/NVIDIA GPU base);
- hash-locked Python dependency file generated from `deploy/worker-common-requirements.txt`;
- for GPU images, a SAM3 wheel and hash-locked dependency file built from an approved upstream SAM3 commit;
- SBOM, source revision and licence/use-case receipt.

Build examples (placeholders must be replaced by approved release artifacts):

```bash
docker build -f deploy/worker-cpu.Dockerfile \
  --build-arg PYTHON_BASE_IMAGE=python:3.12-slim@sha256:<base-digest> \
  --build-arg WORKER_REQUIREMENTS_LOCK=release/worker-cpu.lock \
  -t <registry>/cvat-harness-worker-cpu:<release> .

docker build -f deploy/worker-gpu.Dockerfile \
  --build-arg CUDA_WORKER_BASE_IMAGE=<tested-pytorch-cuda-image>@sha256:<base-digest> \
  --build-arg WORKER_REQUIREMENTS_LOCK=release/worker-gpu.lock \
  --build-arg SAM3_WHEEL_PATH=release/sam3-approved.whl \
  --build-arg SAM3_WHEEL_SHA256=<wheel-sha256> \
  --build-arg SAM3_DEPENDENCIES_LOCK=release/sam3-dependencies.lock \
  -t <registry>/cvat-harness-worker-sam3:<release> .
```

The worker Dockerfiles fail the build for mutable base tags, missing lock files, missing SAM3 wheel hashes or missing SAM3 dependency locks. Prepare the approved wheelhouse and pre-load the pinned base images before a network-disabled build; this repository does not include licensed model weights, signed locks or the production release artifacts. No model weights are stored in the OCI image. A trusted provisioning step places the checkpoint at the configured path and verifies its SHA-256 before worker start.

## 5. Capability and resource admission

The initial worker profiles are:

| Profile | Capabilities | Work |
|---|---|---|
| Local/AWS CPU | `cpu,geometry,vision.optical-flow` | mask RLE, conservative polygon export, dense optical flow |
| SAM3 image | `cpu,gpu,cuda,vision.sam3.image` | selected-frame text/box prompt segmentation |
| SAM3.1 video | `cpu,gpu,cuda,vision.sam3.video` | bounded video mask propagation window |
| Future detector | `cpu,gpu,cuda,vision.detector` | object detection and tiled proposals |
| Future verifier | `cpu,vision.quality` plus optional verifier model role | deterministic geometry/temporal checks; optional VLM critic |

The worker profile only claims jobs whose required capabilities are a subset of its advertised capabilities. It does not infer capacity from machine name. VRAM, peak memory, batch/object count, input resolution, frame window, p50/p95 latency and error rate must be measured for each exact model/runtime release before the scheduler admits larger jobs.

## 6. Stage contract and failure behavior

- Idempotency keys are unique per organization/job/stage/input digest. Reusing the key with different input is an error.
- Every claim increments a fencing token. Only the current owner/token with a live lease may heartbeat, complete, retry or fail the stage.
- Retries are explicit and bounded. Provider/model timeouts and transient GPU capacity can be retryable; malformed input, unsupported operation and authorization errors are terminal.
- Stage outputs are canonical JSON with SHA-256; large arrays/images/masks are artifacts, not database blobs.
- A video stage is bounded by `max_frames_per_window`. Its SAM object IDs are local to that predictor session and are not durable Harness track IDs.
- The launcher arms an out-of-process watchdog during startup and stage execution; an expired deadline terminates the worker process. The durable lease then expires. Production orchestration must independently enforce restart/backoff and resource limits, and actual GPU hang/recovery must be qualified.
- SQS standard queues deliver at least once. The DB stage row—not an SQS message or receive count—is the execution authority.

## 7. Security boundary

- Stage artifacts are scoped under organization/project/run and checked on read.
- AWS S3 writes require SSE-KMS with the configured KMS key; task roles should have only the required bucket prefix and queue actions.
- PostgreSQL credentials and AWS access are supplied via task roles/secrets. Never put them in agent instructions or model payloads.
- The model release does not expose shell, SQL, arbitrary URLs or provider credentials to the planner.
- Inference/geometry stages cannot write to CVAT. A separate human-approved commit service validates fresh CVAT revision, explicit approval, payload digest and nonce, then performs write/readback/reconciliation.

## 8. Qualification status

Implemented in the branch: local StageStore/ArtifactStore, AWS Postgres/SQS/S3 adapters, worker launchers, CPU geometry/optical-flow handlers, SAM image/video stage handlers, fake contract tests and PostgreSQL 16 CI service.

Not yet production qualified: live AWS ECS/SQS/S3/KMS IAM deployment, signed ECR release, local physical CUDA installation, approved SAM weights loaded on a real GPU, measured throughput/VRAM, MinIO adapter, real CVAT Online end-to-end write/readback, multi-worker crash/replay/scale tests and production alerting. No AWS infrastructure is deployed by this change.
