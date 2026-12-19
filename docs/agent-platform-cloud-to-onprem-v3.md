# CVAT-Harness v3 — Portable Agent Platform, Cloud-First and On-Prem Ready

**Status:** governing architecture baseline for implementation; proposed until each release gate has evidence.  
**Repository:** Kshitij-Tripathi87/CVAT-Harness  
**Implementation branch:** feat/sentinel-harness  
**Deployment order:** AWS cloud first, customer/on-prem installation second.  
**Primary rule:** one product, one agent/tool contract, multiple execution environments.

This document supersedes the deployment-order assumptions in docs/master-plan-v2.md and docs/local-agent-product-plan.md. It retains their safety, geometry, temporal and writeback invariants. It does not declare the current branch production-ready.

---

## 1. Product definition

CVAT-Harness is a **multimodal annotation-agent and execution platform** that improves the annotation workflow by coordinating specialised vision, segmentation, tracking, geometry, quality and voice agents around CVAT.

It is not a chatbot that calls a vision API. It is not a single SAM wrapper. It is not an MCP server. It is a durable Harness that can create a bounded plan, select the right specialist, run work on CPU/GPU, preserve identity across video windows, produce reviewable shapes, prove what happened, and commit only approved work to the correct CVAT task.

The product must work in two modes with the same core:

- **Cloud mode first:** the customer uses the hosted Harness control plane and cloud GPU workers. The first integration target is a disposable CVAT Online/Cloud project. AWS hosts the API, durable job system, model registry, artefact store and workers.
- **Installed mode next:** the customer installs a signed Harness runtime and approved model packages in their own environment. Inference, orchestration, artifacts and CVAT access execute there. The local runtime must not silently fall back to cloud inference.

The portable unit is an **Agent Release**: versioned agent definition + typed tool allow-list + model profile references + policy references + resource budget + schema version. An Agent Release must be executable by both the AWS worker runtime and the on-prem runtime without changing its business logic.

### Product promise

An annotator can select a task/object, use text or voice, request detection/segmentation/tracking, inspect candidate boxes/masks/polygons and track identities, review progress and evidence, approve a chunk, and receive a verified CVAT write receipt. Unsupported or uncertain work remains reviewable or blocked. The platform must say whether work is merely proposed, reviewed, written, and read back successfully; never collapse those states into “done”.

## 2. Governing architecture decisions

| Area | Decision |
|---|---|
| Product core | One Python package family under sentinel/; no cloud fork and no local fork. |
| Agent orchestration | Deterministic Harness supervisor + typed internal Python tool registry. **No MCP is required or used for internal backend tools.** |
| Model reasoning | Optional. A cloud LLM/VLM may help parse natural language or inspect visual context, but it is never an execution authority. |
| No-VLM operation | Supported as a first-class profile: direct UI selection, deterministic command grammar, project ontology, conventional detector, SAM visual prompts, mask tracker and rules. A general-purpose VLM is not required. |
| Vision | Separate provider interfaces for detector, image segmenter, video segmenter/tracker, optical-flow/pixel tracker, embedder and quality verifier. |
| SAM | SAM 3 image and SAM 3.1 video are optional, versioned providers behind the same backend interface. No automatic downloads. |
| Worker model | Durable stage workers with leases, fencing, checkpoints, idempotency, resource budgets and a dead-letter/reconciliation path. |
| Cloud | AWS first; begin with one GPU worker capacity unit and measured queue limits. Avoid EKS until the workload proves it is needed. |
| Local/on-prem | Signed container/model bundle, Docker Compose single-node profile first, then multi-worker server profile. Run models locally; no cloud inference dependency. |
| CVAT | Official CVAT SDK/API adapters only. Never query or mutate CVAT's database directly. |
| Writes | One separate commit service. The planner and vision agents cannot invoke it. Human approval, pre-write journal, partial mutation, readback and reconciliation remain mandatory. |
| State | PostgreSQL is authoritative for server runs/jobs; SQS is delivery transport, not a second source of truth. SQLite WAL remains a single-user local/dev ledger only. |
| Media | Stream bounded frames/windows. Store source hashes, prompts, masks, checkpoints and outputs as content-addressed artifacts. Never load a full long video into RAM/GPU. |
| Tenant model | Org/project/task scoping at API, database, worker, model endpoint, cache and artifact layers. No cross-tenant memory. |
| Training/evaluation | Done in the central engineering/release pipeline, not required on customer workstations. Installed runtime consumes signed, already-qualified releases. |
| Safety | Deterministic policy/guardrails stay installed in every runtime. “No local training/evaluation” is supported; “no local safety checks” is not. |

## 3. Product architecture

    User: Windows HUD / browser / API
         |
    WAF / TLS / authenticated API
         |
    Deterministic Harness Supervisor ------ Optional LLM/VLM planner
         |                                  (proposes typed intent only)
         |--------------------------|
         |                          |
    PostgreSQL run ledger      Internal typed ToolRegistry
         |                          |
    Durable stage queue        CVAT context / voice / vision / QA tools
         |
    Lease and resource scheduler
         |
       CPU workers ---------------- GPU workers
       decode/preprocess            detector
       optical flow                  SAM image/video segmenter
       geometry                      tracker/embeddings
       validation                    inference batching
         |____________________________|
                      |
           Proposal and evidence ledger
                      |
              Human review/approval
                      |
           Isolated CVAT commit service
                      |
          CVAT SDK/API + readback/reconcile

The same logical graph runs in both environments. Environment adapters supply the storage, database, queue, secret store, model device and CVAT endpoint. The model-facing tool descriptions remain backend-owned Python contracts.

### Control plane

- Authentication, org/project membership, CVAT connections and capabilities.
- Agent/recipe registry and signed Agent Release manifests.
- Durable run state machine, job queue/outbox, leases and fencing tokens.
- Model registry, licence receipts, model digests, runtime compatibility and device admission.
- Audit log, evidence index, review decisions, approvals and mutation receipts.
- API/SSE events and operator/tenant quotas.

### Data plane

- Bounded media decode and preprocessing.
- Detector, SAM image/video segmentation, optical-flow/pixel tracking, appearance association.
- Mask cleanup, component separation, contours, polygon simplification, RLE/mask export.
- Independent geometry, temporal, schema and policy verification.
- CPU/GPU resource admission, batching, retries and checkpoint recovery.

### Model plane

A backend interface resolves a model role to a versioned provider. A job pins the model ID, model version, code revision, checkpoint digest, tokenizer/config digests, preprocessing revision, runtime image digest and licence receipt. It must not resolve to “latest” during a run.

### Review and commit plane

A proposal is not a CVAT annotation. A reviewed proposal is not yet a saved annotation. The separate commit service owns all write credentials and side effects. It records a mutation intent, writes only the approved payload, reads it back, verifies exact geometry/labels/attributes and reconciles uncertain writes. Undo is targeted and refuses to delete a shape changed by a human.

## 4. Agent definitions and capabilities

Agents are long-lived, versioned worker roles, not arbitrary generated Python scripts. A planner can choose among registered agents and call only their registered typed tools. Model output can propose; deterministic code validates, dispatches and records.

| Agent | Responsibility | Allowed capabilities/tools | Must not do |
|---|---|---|---|
| **Harness Supervisor** | Own run state, plan validation, agent routing, retries, cancellation and final status. | get_context, resolve_intent, plan_run, dispatch_stage, pause_run, resume_run, cancel_run, get_evidence. | Generate geometry or write directly to CVAT. |
| **Context & Ontology Agent** | Resolve CVAT host/edition, org, project, task, job, frame interval, selected shape, labels and attributes. | cvat.preflight, cvat.read_task, cvat.read_frame, cvat.read_ontology, cvat.read_annotations, context.refresh. | Widen user scope or invent labels. |
| **Voice & Intent Agent** | ASR, language identification, terminology hints, transcript confirmation, deterministic/optional model intent parsing, TTS. | voice.transcribe, voice.detect_language, intent.resolve, intent.clarify, voice.speak. | Send an unconfirmed transcript to an executable plan; approve or write annotations. |
| **Vision Scout / Detector** | Find candidate instances, estimate boxes/classes and discover entries/omissions. | vision.detect, vision.detect_tiles, vision.recheck. | Claim final mask/track correctness from raw detector confidence. |
| **Segmentation Agent** | Turn a selected object or detector box/points into pixel masks; refine boundaries and split neighbouring instances. | sam.segment_image, sam.add_box_prompt, sam.add_point_prompt, sam.refine_mask, sam.segment_window. | Write polygon/mask directly to CVAT or hallucinate hidden geometry. |
| **Temporal Tracking Agent** | Maintain object identity over video; combine SAM propagation, pixel/motion trackers and appearance associations; detect cuts, occlusion, re-entry and exit. | track.initialize, track.propagate_mask, track.optical_flow, track.associate, track.stitch_windows, track.reidentify. | Join ambiguous identities or emit geometry for fully hidden objects. |
| **Geometry & Shape Agent** | Clean masks, separate connected instances, calculate tight half-open boxes, contours, polygons, RLE, simplification error and transforms. | geometry.validate_mask, geometry.mask_to_polygon, geometry.mask_to_rle, geometry.validate_shape, geometry.transform_to_raw. | Change the source-frame coordinate authority. |
| **QA / Verification Agent** | Check schema, shape integrity, duplicate objects, coverage, class consistency, mask quality, drift, temporal continuity, confidence calibration and uncertainty. | qa.check_geometry, qa.check_coverage, qa.check_track, qa.compare_baseline, qa.route_candidate. | Treat model agreement or uncalibrated confidence as proof. |
| **Review Coordinator** | Create review chunks, present overlays/evidence, record accept/edit/reject/split/merge/occlusion decisions. | review.create_chunk, review.get_chunk, review.record_decision, review.reopen. | Change the original human annotation without explicit edit workflow. |
| **CVAT Commit Agent** | Execute an approved, journalled mutation through the isolated CVAT adapter, verify readback and reconcile. | commit.preview, commit.approved_chunk, commit.readback, commit.reconcile, commit.undo_if_unchanged. | Be exposed as a planner-callable tool; the commit service is human-approval-gated. |
| **Memory & Project Knowledge Agent** | Store project-scoped exemplar references, guidelines, corrections, class aliases and run-local identity memory with provenance. | memory.retrieve, memory.stage_correction, memory.propose_promotion, memory.revoke. | Train silently or reuse data across tenants/projects. |
| **Worker Supervisor** | Admit work using CPU/GPU/VRAM/memory budgets, leases, deadlines, queue age and measured throughput. | scheduler.admit, scheduler.heartbeat, scheduler.requeue_expired, scheduler.report_capacity. | Let an LLM set arbitrary replica counts or resource reservations. |

### Agent creation workflow

An engineer creates a recipe in code/config and registers its input/output schemas, capability set, permitted environments, risk class, resource profile, timeout/deadline, idempotency and recovery method. A release manifest binds the recipe to pinned providers, tools and policies. The project policy limits labels, frame ranges, shape types, max frames/objects, autonomy level, GPU budget and wall time. An optional model can propose a WorkerDefinition, but sentinel/core/factory.py qualifies it against the engineer-owned recipe registry and project permission envelope. The accepted definition is hashed and frozen into the run manifest.

No runtime model may generate a new executable Python module, shell command, MCP tool, HTTP destination, SQL query or CVAT write operation. A “new agent” is a new registered recipe/release, reviewed and shipped through the software release process.

## 5. Versioned Agent Release contract

Each portable agent release must expose a manifest equivalent to the following. The values are illustrative, not a real model pin:

    schema_version: agent-release.v1
    agent_id: segmentation.sam3
    agent_version: 1.0.0
    role: segmentation
    recipe: sam3_prompted_video
    capabilities:
      input: [rgb_frame, frame_window, text_prompt, box_prompt, point_prompt]
      output: [binary_mask, box_xyxy, object_id, score, provenance]
      shapes: [mask, polygon, rectangle]
      modalities: [rgb]
    environments: [aws_gpu, onprem_gpu, local_cpu, local_cuda]
    tools:
      - sam.segment_image
      - sam.segment_window
      - geometry.mask_to_polygon
    models:
      - model_id: sam3.1-video
        version: pinned-release
        checkpoint_sha256: operator-supplied-digest
        code_revision: 40-character-source-commit
        licence_receipt_id: approved-receipt
    resources:
      max_frames_per_window: 128
      max_objects: 16
      max_gpu_concurrency: 1
      minimum_vram_mb: measured-on-release-hardware
    policies:
      - preserve_existing_annotations
      - review_before_write
      - fail_closed_on_uncertain_geometry

The signed release manifest also contains OCI image digest, Python/CUDA/PyTorch compatibility, pre/post-process revision, benchmark receipt, SBOM, license receipt and release signer.

## 6. Internal backend tools — no MCP dependency

sentinel/agent/tools.py is the intended internal registry. Tools are Python callables registered by the backend with strict Pydantic input/output schemas, a risk label, idempotency, scope requirements and resource metadata. The agent loop calls ToolRegistry.dispatch(name, args, ContextSnapshot) directly.

Tool invocation path:

1. API authenticates the user and resolves tenant/project/CVAT scope.
2. Harness loads the frozen run policy and current context snapshot.
3. Planner emits a registered tool name plus JSON arguments, or deterministic grammar creates a plan without a language model.
4. The registry validates the tool exists, validates its input schema, checks the risk class and selection requirements.
5. The domain service applies project/frame/object scope and resource budgets, then calls a provider adapter.
6. The service validates the output and records provenance/evidence before returning a typed result.
7. The Harness re-checks context freshness and decides whether to call the next specialist or stop for review.

Risk classes:

- read: retrieve context/frames/ontology.
- inference: detector, SAM, optical flow, tracking, embedder and voice ASR.
- prepare: construct proposals/preview/review package.
- human_only: review decisions, policy changes, approvals.
- write: CVAT commit, delete and undo operations.

LLM/VLM planner exposure is limited to explicitly registered read, inference and constrained prepare tools. human_only and write tools are not in the planner tool schema and are still rejected if a model attempts to name them. External MCP can be an optional integration protocol for third-party clients in a later phase; it is not a backend execution dependency.

### Tool catalogue (initial)

    cvat.preflight / cvat.read_task / cvat.read_frame / cvat.read_ontology / cvat.read_annotations
    voice.transcribe / voice.detect_language / intent.resolve / intent.clarify / voice.speak
    vision.detect / vision.detect_tiles
    sam.segment_image / sam.add_box_prompt / sam.add_point_prompt / sam.segment_window
    track.optical_flow / track.propagate_mask / track.associate / track.stitch_windows
    geometry.validate_mask / geometry.mask_to_polygon / geometry.mask_to_rle / geometry.validate_shape
    qa.check_geometry / qa.check_track / qa.check_coverage / qa.route_candidate
    review.get_chunk / review.record_decision
    commit.preview / commit.approved_chunk / commit.readback / commit.reconcile / commit.undo_if_unchanged
    memory.retrieve / memory.stage_correction / memory.propose_promotion
    scheduler.admit / scheduler.heartbeat / scheduler.report_capacity

All tools above are planned interfaces; only tools with an existing registered implementation and passing tests are to be advertised by a running release.

## 7. Vision and annotation execution

A vision job is a staged pipeline. It may use conventional detector plus SAM, SAM text-concept detection, or a direct user visual prompt. The route is determined by project policy, model availability and measured scenario profile, not by an LLM improvising an algorithm.

### Detection and instance discovery

- Detector proposes class + raw-frame box + score + transform/provenance. Open-vocabulary candidates are suggestions against the authorized ontology.
- Text-concept SAM output can be used as a discovery signal, but class and geometry are still validated against the project label schema.
- Run tile inference for small objects only when its recall gain justifies cost. Store tile-to-raw transforms and deduplicate candidates across tiles.
- Preserve explicit unknown/abstain outcomes rather than mapping an unknown label to the first known label.

### Segmentation and masks

- SAM is a provider behind ImageSegmenter / VideoSegmenter. It can be prompted with text, boxes, positive/negative points, or previous masks.
- Run mask geometry checks: correct frame dimensions, non-empty mask, pixel budget, boundary validity, connected components, holes, overlap with neighbouring instances and raw-source alignment.
- Keep RLE/binary mask as canonical geometry while processing. Convert to polygons only when contour simplification preserves topology and rasterization error below the project profile. Keep all disjoint components; do not silently keep only the largest contour when they represent one instance.
- The mask is always mapped to the raw image coordinate system before staging.

### Temporal tracking

SAM 3.1 video Object Multiplex is the primary first provider to benchmark for promptable multi-object masks and video propagation. It does not replace a separate Harness identity ledger. Store Harness track IDs and map SAM's session-local object IDs to them; never expose SAM object IDs as durable CVAT track IDs without that mapping.

Combine:
- SAM mask propagation and reconditioning;
- optical flow / KLT pixel motion for efficient short-term movement;
- box-level tracker (ByteTrack/BoT-SORT or the measured in-house tracker) for detections;
- optional appearance embeddings for re-identification;
- periodic detector refresh, scene-cut detection, object entry/exit reasoning and overlap-window stitching.

When providers disagree or two identities are plausible, flag ambiguity. Full occlusion carries identity state with no visible polygon; do not fabricate a mask. A detected absence alone is not proof of exit.

### Geometry and CVAT output

Canonical data stores full-resolution raw-frame mask plus half-open bbox_xyxy. Export stage converts to CVAT shape types supported by the connected server: mask/RLE, polygon or rectangle, with proper label IDs, attributes, occlusion/outside/keyframe semantics and per-task coordinate conventions. CVAT capability preflight decides whether a shape can be written; unsupported output stays in review or blocks.

## 8. SAM backend implementation decision

The first SAM provider will be a **lazy-loaded backend adapter**, not a direct dependency of the agent planner:

- SAM image backend: official build_sam3_image_model(..., load_from_HF=False, checkpoint_path=...) plus Sam3Processor.
- SAM 3.1 video backend: official build_sam3_predictor(checkpoint_path=..., version="sam3.1", compile=False, warm_up=False, use_fa3=False).
- Backend converts SAM masks, scores, object IDs and boxes into CVAT-Harness canonical output objects.
- The backend accepts explicit local checkpoint paths and SHA-256 pins. No hf_hub_download, implicit weight download, unpinned latest model selection or runtime installation is allowed.
- Image and video checkpoints are distinct artifacts and must be separately pinned.
- Predictor session is bounded to one Harness frame window. Do not send a 3,000-frame video into a single in-memory SAM session; use bounded temporary window directories, per-window prompts/checkpoints, and global Harness track IDs.
- SAM predictor state is transient GPU execution state. Durable recovery stores source digest, window range, prompt set, object-ID mapping, completed output digest and enough canonical state to replay the next window; it does not try to pickle arbitrary CUDA predictor objects.
- Start with one admitted SAM worker per GPU process. Add batching/replicas only after VRAM and throughput profiling.

### Model licence gate

SAM 3/3.1 is distributed under Meta's custom SAM License, not Apache/MIT. It has specific restrictions, including prohibited military/warfare/weapon-related and ITAR-related end uses, and redistribution must follow the license terms. A model cannot be enabled or bundled until legal/use-case review records the exact licence receipt and permitted activity for the deployment. **Do not assume SAM 3.1 is eligible for every customer, use case, or on-prem redistribution.** If it fails the use-case/license gate, use a separately approved segmenter behind the same interface.

## 9. Durable worker backend

The production worker is not a background thread in FastAPI and not the browser session. It is a separately deployable process with a durable job contract.

### Run lifecycle

    CREATED -> PREFLIGHT -> QUEUED -> CLAIMED -> RUNNING
      -> PROPOSALS_READY -> REVIEW_PENDING -> APPROVED
      -> COMMITTING -> READBACK -> VERIFIED -> COMPLETED

    Alternative states:
    CLARIFICATION_REQUIRED, PARTIAL, CANCEL_REQUESTED, CANCELLED,
    FAILED_RETRYABLE, FAILED_FINAL, RECONCILIATION_REQUIRED, QUARANTINED

A job has a tenant/project/task identity, canonical request hash, idempotency key, Agent Release digest, frozen model/policy/ontology revision, source annotation digest, frame interval, shape policy, execution mode, resource budget, status and timestamps.

### Stage model

Each window/stage uses:
- run_id, stage_id, window_id, monotonic attempt number;
- lease owner, lease expiry, monotonically increasing fencing token;
- deterministic stage input hash and immutable output artifact digest;
- checkpoint reference and progress unit counts;
- retry classification, deadline, cancellation flag and resource receipt.

Workers claim with a DB-backed lease; a stale worker with an old fencing token cannot publish. Each output is written to object storage first, then a single DB transaction records its digest and advances the stage. Stage handlers are idempotent; duplicate queue delivery is expected. An outbox transaction ensures a committed DB state always has a corresponding queue message to publish. Expired leases are requeued only when their last durable checkpoint has been inspected. Non-idempotent CVAT writes are never automatically retried; they route to reconciliation.

### Queue and scheduling

- SQS standard queues initially, split into CPU, GPU, commit/reconcile and dead-letter lanes. Standard delivery is at-least-once, so DB idempotency and fenced publication are mandatory.
- SQS visibility timeout is renewed by worker heartbeats and may not exceed AWS's 12-hour absolute visibility bound. Long jobs are split into stages/windows; they do not hold a single visibility lease for a day.
- PostgreSQL is authoritative; SQS only wakes workers. A queued job missing an SQS delivery can be republished from the outbox.
- GPU admission uses measured VRAM peak plus safety reserve, GPU device availability, model residency, batch size, window length and concurrency. The initial profile is one SAM session per GPU process.
- CPU stages decode, preprocess, calculate flow, convert geometry, validate and package output. GPU stages detect, segment and embed.
- Stage retry budgets are explicit. Validation, authorization, schema and license errors are permanent. CUDA OOM can trigger smaller windows only if that retry profile is qualified and included in the run manifest.
- Every run has max frames, max objects, max attempts, wall time, output bytes, audio seconds, VLM calls and spend budget.

### Database and artifacts

PostgreSQL tables (first schema family):
- organizations, projects, memberships, cvat_connections, model_artifacts, agent_releases, project_policies;
- runs, run_events, stage_jobs, stage_attempts, worker_leases, outbox, checkpoints;
- proposals, tracks, track_observations, review_chunks, review_decisions;
- mutation_intents, mutation_receipts, reconciliation_cases, memory_records, audit_events.

S3 (cloud) or a customer-configured local object store/filesystem (on-prem) holds source snapshots when customer policy permits, decoded windows, masks/RLE, polygon artifacts, debug crops, logs, previews and checkpoint outputs. Use content-addressed keys with tenant/project/run prefixes and per-tenant encryption/access policies. Do not copy all source media into Harness if CVAT streaming access is allowed and the data residency policy forbids duplication.

## 10. AWS cloud deployment

### Deployment sequence: qualification cell first, production control plane second

**AWS Q0 — one ephemeral GPU qualification cell (first cloud execution).** Do not begin by standing up an always-on SaaS estate. Start with one private, short-lived Linux GPU instance launched only for the authorized public-data SAM3 qualification job. Pre-stage the signed worker image and approved checkpoint, expose no inbound public listener, use SSM/controlled operator access, and terminate the instance after recording its evidence and cost receipt. Use encrypted S3 only for approved input/output artifacts and minimal run manifest; use instance role, KMS and CloudWatch. This first cell can run the existing portable_worker.py read-only sequence with its local SQLite journal on the instance volume. It is a model/geometry/replay proof, not the production multi-tenant API. Avoid RDS, NAT Gateway, EKS, ALB and always-on GPU capacity at Q0. A no-egress policy and local weights must be verified before the model loads.

**AWS Q1 — thin hosted API and durable control plane.** Once the single-worker contract is proven, add authenticated API/control plane on ECS Fargate, RDS PostgreSQL, SQS standard queues + DLQ, S3 artifacts, ECR, Secrets Manager, KMS, CloudWatch, ALB/WAF and least-privilege task roles. This is where the portable StageStore protocol gains its PostgreSQL implementation, the transactional outbox sends wake-up messages to SQS, and workers claim DB leases with fencing tokens. SQS is transport, not the authoritative job ledger; at-least-once delivery means duplicate delivery must remain safe. Start one private GPU worker service with one SAM process/session per GPU. Keep CPU decode/geometry/QA workers separate from GPU inference.

**AWS Q2 — measured pilot capacity.** Add a private EC2 GPU Auto Scaling Group / ECS capacity provider only after one GPU has passed end-to-end replay, VRAM and throughput checks. Do not start with EKS. Add queue-based scale-out, reserved capacity, multi-tenant quotas, backups, alarms, RDS availability and multiple GPU workers only when concurrency measurements require them.

AWS G6e instances with NVIDIA L40S 48 GB are a candidate for the first SAM3 benchmark; G6/L4 24 GB may work for lighter profiles but must be tested against the exact checkpoint, resolution, object count and window size. An instance family being listed in ap-south-1 does not guarantee account quota, regional capacity, Availability Zone placement or pricing. Confirm all of those, driver/CUDA compatibility, storage/network costs, and a hard application job budget before creating anything. AWS Budgets alerts are not hard spend caps. This planning/code work has created no AWS resources and incurred no infrastructure charges.

### Network and isolation

- Public ingress terminates at ALB/WAF only. API tasks, RDS, SQS endpoints and GPU workers are private.
- GPU workers have no inbound public IP. They call AWS services through VPC endpoints where supported; model weights and container images are pre-staged in ECR/S3.
- CVAT Online access is outbound HTTPS to the configured CVAT host; never use browser cookies. Keep one least-privilege CVAT PAT per connection in Secrets Manager, not in task payload or logs.
- Use IAM task/instance roles with resource-scoped S3, SQS, ECR, KMS and logging permissions.
- RDS uses TLS, encryption at rest, private subnet placement, backups and tested restore. Multi-AZ is a production availability choice after pilot; dev can be single-AZ.
- S3 buckets are private, versioned where needed, lifecycle-managed, SSE-KMS encrypted, and partitioned by tenant/project/run. Use short-lived presigned URLs for HUD downloads.
- Secret rotation, audit trail and redaction are built in. No credentials appear in images, model manifests, desktop configs or telemetry.
- Use AWS Budgets for actual/forecast alerts plus application-level hard job/spend quotas. Budgets alerts are not a hard spend cap. Start on one test tenant and one GPU.

### AWS region strategy

Use ap-south-1 (Mumbai) as the first region to investigate because the user and likely first pilot are in India. This is a selection for the qualification pilot, not a guarantee that every service, GPU size, inference profile or CVAT provider endpoint will remain in-region. Confirm service support, GPU capacity, data residency requirements, model-provider routing and customer agreement before committing data. For VLM/LLM endpoints, record the actual model serving region and do not assume Bedrock inference profile traffic stays in one region.

## 11. Cloud-to-on-prem portability

The cloud worker and on-prem worker are the same OCI image and Python entrypoint, configured with different adapters.

| Interface | AWS implementation | On-prem implementation |
|---|---|---|
| Run store | RDS PostgreSQL | Customer PostgreSQL; SQLite only single-user dev |
| Queue | SQS | PostgreSQL outbox/worker poller first; optional Redis/RabbitMQ only when measured need |
| Object store | S3 | Local filesystem or customer MinIO/S3-compatible object store |
| Secrets | AWS Secrets Manager + task role | OS secret store / Vault / customer secret provider |
| Model registry | Signed release catalogue in DB/S3 | Imported signed release bundle and local registry |
| GPU scheduling | EC2/ECS GPU capacity | Local GPU worker supervisor, device probe and admission lock |
| CVAT | CVAT Online API initially | Customer's CVAT Community/Enterprise API |
| Voice | Hosted ASR/TTS provider, or local adapter | Local ASR/TTS by policy, or customer-approved internal endpoint |
| LLM/VLM | Optional approved Bedrock/hosted endpoint | Optional customer endpoint; default can be disabled |
| Logs/metrics | CloudWatch | OpenTelemetry + local Prometheus/Grafana or customer standard |

The core Python agent, typed tools, geometry, tracker, policy, ledger and API contracts do not import AWS SDKs. AWS-specific code lives under sentinel/runtime/aws/; local implementations under sentinel/runtime/local/; provider packages under sentinel/vision/providers/ and sentinel/voice/providers/.

### Installed package profiles

1. **Desktop companion:** signed Windows installer for the HUD, PTT and browser/CVAT context bridge. It talks to a local Harness daemon on loopback with mutual local authentication. No model weights or cloud credentials are embedded in the installer.
2. **Single-host on-prem:** signed Compose bundle with Harness API, PostgreSQL, worker supervisor, artifact store and local GPU worker. The customer imports signed model packs separately.
3. **Multi-worker on-prem:** one control-plane server + N CPU/GPU workers registered with local control plane. Same leases/fencing and release manifests as AWS.
4. **Air-gapped installation:** offline OCI images, Python wheels, model packages, licences, SBOM, signatures and installation manifests. No phone-home or runtime model downloads.

The user's RTX 4050 6 GB laptop is suitable as a desktop control/HUD machine and for lighter CPU/small-model experiments. Do not promise SAM3 full video inference on it. The full SAM3 worker should run on the cloud GPU first and then on the qualified customer/on-prem server GPU. A no-VLM laptop profile can still perform context resolution and operate the locally installed worker service on the LAN.

## 12. No-VLM, no-local-training profile

A customer's installed runtime does not need to host a general-purpose VLM or train/evaluate models locally.

- Text input can use a deterministic grammar and the selected CVAT object/frame context.
- Voice input can use a local or approved speech-to-text provider, returning a transcript for explicit correction.
- The planner may be a deterministic policy/intent resolver. The supported grammar is narrower than an LLM; unsupported or ambiguous language causes a clarification request.
- A conventional detector, SAM visual prompts from a selected box/points, SAM video tracker, optical flow and deterministic geometry/QA work without a separate general-purpose VLM.
- Project labels and approved guidelines are read from CVAT/project configuration; unknown labels are rejected or sent to review.
- Optional cloud or local VLM can improve open-ended descriptions, visual disambiguation and semantic QA, but the rest of the system must not depend on it.

SAM 3's image model contains its own text encoder for text-concept prompts. That is a capability within the vision model, not the same as running a general-purpose chat VLM. For a stricter no-language-model profile, use visual box/point/mask prompts and a detector with known labels. Do not describe SAM 3 as “no language component”.

**No local train/eval** means the customer installs an already signed and centrally qualified model/agent release. The package contains model digests, approved benchmark receipt, runtime compatibility, license receipt and rollback version. The end-user need not clone the training/evaluation stack, install dataset tooling or run model tests. The runtime still performs mandatory local preflight, hash verification, schema checks, geometry validation, resource admission, policy checks, context-freshness checks and writeback reconciliation. Those deterministic guardrails may never be disabled.

## 13. API and CLI contract

Initial API (versioned; exact JSON schema to be committed with implementation):
- POST /v1/runs: create a run with CVAT scope, intent, requested labels/shape output, frame interval, mode and idempotency key.
- GET /v1/runs/{id}: durable state, current stage, queue position and summary.
- GET /v1/runs/{id}/events: sequenced events/SSE.
- POST /v1/runs/{id}/pause|resume|cancel: safe worker control.
- GET /v1/runs/{id}/proposals|evidence: chunk candidates, masks, polygons, decisions and provenance.
- POST /v1/reviews/{chunk_id}/decision: human accept/edit/reject/split/merge/occlusion decision.
- POST /v1/runs/{id}/commit: commit only approved chunk(s); role and policy checked.
- POST /v1/runs/{id}/reconcile: explicit or scheduled reconciliation after uncertain write.
- GET /v1/agents, GET /v1/models, GET /v1/capabilities, GET /v1/health.

CLI:
- harness doctor: offline checks, device and adapter capabilities.
- harness agents list|inspect: installed agent release catalog.
- harness models list|verify: local model packages and digests.
- harness cvat connect|preflight|tasks|labels: connection and capability check.
- harness run create|status|pause|resume|cancel: durable runs.
- harness review list|show|accept|reject: review queue.
- harness commit --dry-run|--approved: protected write path.
- harness install-bundle: verify signatures and import agent/model releases.

The installed mode exposes the same API on loopback or the customer's private LAN. A cloud control-plane URL is optional only in cloud mode; on-prem local mode does not require a cloud subscription to run inference.

## 14. Workspace layout and ownership

Keep the current sentinel/ contracts and domain logic. Grow the workspace in these bounded modules:

    sentinel/
      agent/definitions/       # versioned agent recipes/manifests
      agent/tools.py           # internal typed ToolRegistry (no MCP)
      core/schemas.py          # versioned job/proposal/receipt contracts
      core/factory.py          # qualify definitions against registry/policy
      core/policy.py           # deterministic guardrails
      core/ledger.py           # local development ledger / proposal state
      core/writeback.py        # isolated commit service
      vision/contracts.py      # detector/segmenter/tracker/provider protocols
      vision/providers/sam3.py # official SAM3/SAM3.1 lazy adapter
      vision/providers/detector.py
      vision/providers/optical_flow.py
      vision/providers/embeddings.py
      vision/geometry.py       # mask/RLE/polygon/box conversions
      vision/pipeline.py       # proposal stages (replace VirtualSam/BlobDetector)
      vision/tracker.py        # global Harness track identity
      voice/contracts.py
      voice/router.py
      voice/providers/         # cloud/local ASR and TTS adapters
      runtime/contracts.py     # Store/Queue/Artifacts/Secrets/ModelRuntime protocols
      runtime/worker.py        # leased, fenced, checkpointed stage worker
      runtime/local/           # SQLite/FS/dev queue and local process supervisor
      runtime/aws/             # RDS/SQS/S3/Secrets Manager adapters
      cvat/adapters.py         # community/online/enterprise capability adapters
      cvat/commit.py           # sole external mutation service
      memory/retrieval.py
      memory/promotion.py
    deploy/
      aws/                     # ECS, RDS, SQS, S3, ECR, IAM, VPC, alarms
      local/                   # Compose profile and air-gap bundle
      models/                  # model release manifests only; never commit weights
      images/                  # Dockerfiles and pinned dependency profiles
    docs/
      agent-platform-cloud-to-onprem-v3.md
      agent-catalog-v1.md
      sam3-backend.md
    tests/
      agents/
      vision/
      runtime/
      deployment/

Do not reorganize the entire repository in one refactor. New packages should wrap and gradually replace the current placeholders. sentinel/vision/pipeline.py must not silently keep treating BlobDetector and VirtualSam as production providers.

## 15. Delivery phases and exit criteria

### C0 — Architecture and contract baseline

Deliver: this plan, versioned agent catalog, runtime capability profiles, SAM backend/tool contract, internal ToolRegistry policy, portable worker qualification package and repository workspace map.

Exit: every planned agent has a responsibility, allowed tools, input/output contract, resource budget and non-permitted actions; cloud and local use the same run/agent schema.

### C1 — Real SAM3 read-only qualification

Deliver: signed/approved checkpoint and licence receipt, upstream revision pin, one private ephemeral GPU qualification cell, direct SAM3.1 video adapter, exact frame/mask/RLE/box/polygon evidence, bounded windows, local pause/replay journal and model/runtime evidence. Use public data only, no CVAT mutation. The existing portable_worker.py is the first narrow qualification entry point; the general agent-facing SAM tools remain separately typed.

Exit: a real GPU run completes an approved short clip, all source frame hashes match, every frame has a result or explicit empty/uncertain state, mask geometry is independently inspected, replay is deterministic or quarantined, model/driver/VRAM/latency/cost are recorded, and no write path is available. Fake-provider CI is not a real SAM score.

### C2 — Full hosted worker backend

Deliver: PostgreSQL schema/migrations, transactional outbox, SQS queues/DLQ, lease/fencing, heartbeat, artifact store, portable StageWorker entrypoint, worker supervisor, API/SSE, quota/resource scheduler, GPU lifecycle and reconciliation service.

Exit: duplicate SQS delivery and worker death do not duplicate outputs; expired workers cannot publish; database/outbox/queue restart recovers; 1/5/10 concurrent jobs benchmarked; one GPU worker stays inside measured VRAM and wall-time budgets.

### C3 — CVAT integration and supervised annotation release

Deliver: Cloud/Online adapter preflight, authoritative labels/attribute schema, mask/polygon/rectangle support matrix, review chunk UX, write/readback/undo on disposable CVAT project.

Exit: end-to-end human-reviewed 300-frame public sequence with traceable source digests, proposal evidence, accepted chunks, exact CVAT readback and safe undo test.

### C4 — Installed local/on-prem runtime

Deliver: signed desktop companion, local daemon, Compose single-host control plane, filesystem/MinIO artifact store, local Postgres, local GPU worker, offline install bundle, model import and no-egress test.

Exit: same Agent Release digest runs against a local CVAT server without calling AWS, Bedrock or hosted inference; all model weights are loaded from verified local paths; air-gap install and rollback are rehearsed.

### C5 — Multi-worker and enterprise qualification

Deliver: multi-GPU/multi-worker scheduling, capacity tests, Enterprise adapter capability tests, role/project isolation, customer-managed secrets, backup/restore, audit retention, offline upgrades and support tooling.

Exit: customer hardware and SOP-specific acceptance with 1, 5, 10, 30-40 annotator load tests. Publish measured throughput, p50/p95 latency, queue wait, GPU/CPU/storage/network usage, failure recovery, mask metrics and ID metrics. Never claim 40-seat capacity before it is measured.

## 16. Verification scorecard

Measure separately:
- Detection: per-class recall/precision/AP and small-object recall.
- Segmentation: mask IoU/Dice, boundary F-score, area error, polygon rasterization IoU, topology/holes/components preservation.
- Tracking: HOTA/IDF1/AssA/DetA, ID switches, fragmentation, re-identification after occlusion and frame-drop resilience.
- Annotation productivity: active human correction time, accepted proposals per minute, rejected proposal rate, review time per track.
- Worker: frames/sec by resolution and object density, first-preview latency, window latency, peak VRAM, peak CPU RAM, queue wait, checkpoint/restart duration and retry count.
- Writeback: approval binding, annotation readback exactness, duplicate writes, reconciliation correctness and undo human-edit preservation.
- Voice/intent: WER/CER by language, class/label/frame-range exactness, clarification precision/recall and false execution rate.

Keep training, calibration and test splits grouped by complete video/source. Public-data test results are not customer or enterprise qualification. No automatic acceptance may be enabled by a single threshold chosen on a development set.

## 17. Open decisions that must be measured or supplied

- Exact SAM3.1 and detector package/checkpoint pins, license receipts, and whether customer use cases are permitted by the model license.
- AWS account, region quota, G6e availability, pricing, spend ceiling, data residency and VLM provider routing.
- CVAT Online account/token scope and server/API version; later Enterprise version and permission model.
- Customer annotation ontology and shape/attribute semantics.
- Whether media can be staged in Harness object storage or must stream directly from CVAT.
- Real sequence benchmarks: resolution, object density, frame count, occlusion, mask complexity.
- Model size/resident concurrency/VRAM budget based on actual SAM output.
- On-prem server hardware, OS, driver/CUDA and storage topology; Windows laptop is HUD/control client unless its local GPU is qualified.

## 18. What exists today versus what this plan adds

Existing feat/sentinel-harness code provides the typed tool registry, bounded agent loop, engineer-owned recipe/factory qualification, context freshness, proposal ledger, approval-bound writeback, CVAT SDK adapters, geometry/tracker, dataset admission and evaluation utilities. The current legacy deterministic BlobDetector and VirtualSam remain stand-ins, not production models.

Added during this implementation pass:
- docs/agent-catalog-v1.md and sentinel/agent/catalog.py: versioned agent release profiles, per-agent tool allow-lists, and availability checks against actual registered tools, runtime capabilities and approved model roles.
- sentinel/vision/sam3_backend.py + sam3_tools.py: lazy local-checkpoint SAM3 image/SAM3.1 video adapter, direct typed backend tools and mask artifact outputs.
- tests/test_sam3_backend.py and tests/test_sam3_tools.py: fake SDK contract tests; they do not require weights or GPU and do not prove segmentation quality.
- sentinel/runtime/contracts.py, worker.py, sqlite_stage_store.py and local/artifacts.py: portable StageStore/ArtifactStore contracts, local WAL lease/fencing/retry worker and content-addressed development artifact storage.
- tests/test_stage_worker.py and tests/test_agent_catalog.py: worker idempotency, takeover, stale fencing, retry, artifact namespace, agent registration and tool permission tests.
- The parallel P1 portable_sam3.py / portable_worker.py adds a bounded, read-only, manifest-driven public inspection sequence worker with a single-host journal and replay check. It is a qualification harness, not an HTTP service or distributed production worker.

Additional cloud runtime adapters now exist in code:
- sentinel/runtime/aws/schema.sql + postgres_stage_store.py: PostgreSQL stage ledger with idempotent enqueue, FOR UPDATE SKIP LOCKED claims, leases, heartbeats, retries and fencing tokens.
- sentinel/runtime/aws/sqs_outbox.py + sqs_worker.py: transactional-outbox publisher and exact-job SQS consumer. SQS is wake-up delivery only; the consumer checks tenant/project/run/stage identity against the authoritative DB row and claims that exact job.
- sentinel/runtime/aws/s3_artifacts.py: tenant/project/run-scoped, content-addressed S3 artifacts requiring SSE-KMS and scope/digest verification on reads.
- tests/test_aws_runtime.py and tests/test_postgres_stage_store.py: S3/SQS contracts and PostgreSQL lease/outbox integration tests. CI runs these against an ephemeral PostgreSQL 16 service.

**Current qualification boundary:** SQLite WAL and local filesystem are tested development adapters; fake S3/SQS contract tests exist; the PostgreSQL integration suite has exposed a Postgres parameter-inference error in the targeted job filter, now fixed with an explicit text cast and a fresh CI run is in progress. The cloud adapters have not been deployed into an AWS account or exercised with live SQS/S3/KMS/IAM. No AWS GPU infrastructure has been created, no real SAM checkpoint has run in this environment, and no customer CVAT write has been executed by this increment.


## 19. Worker process profiles

The portable runtime now has both launch modes:

- `python -m sentinel.runtime.local.worker_entrypoint`: single-host SQLite WAL + scoped filesystem artifacts. Default capabilities are CPU geometry and optical flow; no cloud services are required.
- `python -m sentinel.runtime.aws.worker_entrypoint`: PostgreSQL authoritative stage ledger + SQS exact-job wake-up consumer + KMS-encrypted, scoped S3 artifacts. AWS credentials are provided by the task role; the database DSN is supplied as a secret.

The runtime registers the same CPU geometry/flow handlers in both environments and registers SAM image or SAM video handlers only when the worker capability profile, CUDA runtime, explicit checkpoint path/hash, source revision and licence receipt are all present. SAM image and video are separate initial GPU process profiles to bound VRAM. The worker stage handlers output mask/RLE artifact references; they never write to CVAT.

The local worker can run fully without a VLM or hosted inference. The local profile does not imply local training/evaluation: it consumes a signed, centrally qualified model/checkpoint bundle and runs the same deterministic integrity, frame/label, geometry, confidence and approval guardrails. On-prem multi-worker deployments can use PostgreSQL with a customer-operated polling service; AWS SQS is not mandatory outside AWS.

Container definitions were added for CPU and GPU workers. Release builds must supply a digest-pinned base image and hash-locked dependency file; GPU release builds additionally supply a hash-verified SAM3 wheel built from an immutable approved source revision. The common requirements file is a resolver input, not a final lockfile. No OCI release has yet been built or pushed.
