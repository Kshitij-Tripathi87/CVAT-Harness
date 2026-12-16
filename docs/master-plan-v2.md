# CVAT Harness | Master Engineering Plan v2.0

Status: proposed implementation baseline, not implemented or qualified. Supersedes the two earlier planning drafts upon approval. Scope: air-gapped CVAT Enterprise, single GPU, mixed modalities, precision-first automation.

## 1. Decision record and scope

Combine the uploaded plan's track-level judging, Project Brief, stage-batched GPU scheduling, explicit refinement mode and baseline-first evaluation with the earlier plan's canonical data contract, independent gates, protected writes, modality routing, audit, and enterprise security.

| Decision | Baseline |
|---|---|
| CVAT | Existing self-hosted Enterprise; no fork or direct access to its database |
| Input | Independent images and ordered sequences; variable resolution and modality; RGB and one available non-RGB modality in prototype |
| Outputs | Boxes, polygons, masks, tracks, classes and applicable attributes/tags; exact type combinations tested on deployed CVAT |
| Occlusion | Visible-only geometry; preserve identity when fully hidden, no invented visible shape |
| GPU | 24 GB target design envelope, 48 GB optional; exact hardware and runtime unverified |
| Scale | 3,000 frames, 1-20 objects/frame (up to 60,000 observations); 10,000 frames extended; 100,000+ frames across tasks later; denser workloads stress-tested separately |
| Autonomy | Qualified candidates only; review uncertain or unqualified results; shadow default |
| Connectivity | No external network routes at runtime; cloud-capable interface is not a cloud-enabled deployment |
| Data | CVAT + filesystem + one reference SQL adapter; other sources through explicit mappings and capability tests |
| Schedule | 14-day technical prototype; separate 11-13 week indicative total pilot program for 1-2 engineers, subject to profiling and acceptance |

Modes: PRELABEL (discover new objects while respecting existing labels); REFINE (treat existing automated labels as proposals, repair geometry and class, separately scan for omissions); QA (read-only inspection and review manifest). Unknown ownership is protected. A run is pinned to source, profile, ontology, memory, model and policy revisions.

## 2. Non-negotiable engineering invariants

- VLMs never supply authoritative final geometry or mutate CVAT. Specialized models supply observations; typed software controls geometry and commits.
- Identity is distinct from frame observations and from mutable attributes. Track-level semantic voting is not a reason to suppress contradictory evidence or a state change.
- Predictions cannot become approved exemplars without authorized human verification. Run-local inferred state is allowed but tagged and restricted.
- Invalid schema, scope, geometry, authorization, unresolved write state or unqualified calibration blocks automatic commit. Statistical rarity is a review signal, not grounds to delete an object.
- No automatic acceptance from raw model confidence or model agreement alone. Shared failure modes are measured.
- All source mutations journaled, scoped, read back and reconciled. No blind retry of uncertain writes; no destructive whole-task replacement in normal operation.
- Every job is bounded in GPU memory, retries, input size, tool calls, time and storage. No unbounded autonomous loops.
- No internet-dependent runtime code, including implicit downloads, telemetry and cloud fallbacks. Model and dependency licensing gates precede import.

## 3. Architecture and interfaces

```mermaid
flowchart TD
    A[CVAT Enterprise and enterprise sources] --> B[Capability-aware read adapters]
    B --> C[Canonical contracts and project profile]
    C --> D[Durable orchestrator and window scheduler]
    D --> E[Detection and visible segmentation]
    E --> F[Temporal identity and stitching]
    F --> G[Context judge and exemplar retrieval]
    G --> H[Independent rules and calibrated decision]
    H -->|Repair budget| E
    H -->|Unqualified or ambiguous| I[Review queue]
    H -->|Qualified| J[Commit policy and mutation journal]
    J --> K[CVAT partial update and readback]
    K --> L[Evidence and checkpoints]
    I --> M[Approved corrections]
    M --> N[Versioned memory and regression gate]
    N --> G
```

Control plane: FastAPI, typed state machine, PostgreSQL queue with leased work items, heartbeats, fencing tokens and a transactional outbox where needed. Data plane: streaming frames, local content-addressed artifacts, PostgreSQL metadata and pgvector; CPU workers for geometry and validation, one admitted GPU stage at a time by default. Model plane: capability-specific provider interfaces (detect, segment, track, embed, judge); pinned artifacts and device budgets. Verification plane: policy, geometry, semantic, temporal and calibration gates. CVAT writes run only through a separately authorized commit service. CLI first, REST API next, supported CVAT integration after compatibility spike.

Use Python 3.12 where compatible with the selected runtime, Pydantic, SQLAlchemy/Alembic, PyTorch, OpenCV, NumPy/SciPy, Shapely, Typer, pytest/Hypothesis and Docker Compose. Pin the exact Python/CUDA/PyTorch combination after the hardware spike; do not force a dependency upgrade just to accommodate one candidate. Avoid Redis/Kubernetes until measured need. GPU model processes can be isolated to free allocator state reliably. PostgreSQL is authoritative; no durable state solely in RAM or GPU.

## 4. Model portfolio and selection

| Role | Reference stack A | Challenger stack B / fallback |
|---|---|---|
| Detection | Grounding DINO | SAM 3.1 concept detection; approved domain detector |
| Segmentation | SAM 2.1 box/point-prompted | SAM 3.1 masks; alternative qualified segmenter |
| Propagation | SAM 2.1 video predictor | SAM 3.1 shared-memory tracking; BoT-SORT/ByteTrack for box association |
| Appearance | DINOv2 standard checkpoint | Qualified small image embedder |
| Semantics | Qwen3-VL 4B Instruct | 8B Instruct only if measured gain justifies cost |
| Small objects | Overlapping tiles, selective re-detection | Domain detector and high-resolution crop |
| Evaluation | TrackEval, reference mask/box metrics | Same evaluation for all candidates |

SAM 3.1 is a serious challenger, not an automatic winner; its custom license, actual GPU compatibility and data performance must be checked. SAM 2 checkpoint/code terms are Apache 2.0 per upstream; confirm every other artifact independently. Measure stage latency, peak VRAM including allocations and video state, CPU RAM, accuracy, accepted coverage, and license constraints. Compare BF16/FP16 and supported quantized variants only on actual hardware. A lower-precision model configuration is a separate qualified profile, not a transparent fallback. No public benchmark speed is a guarantee of local performance.

## 5. Project context and universal adapters

Canonical types: OrganizationRef, ProjectRef, SourceCapabilities, TaskSnapshot, FrameRecord (source index, timestamp, modality, dimensions, content digest, transforms), OntologySnapshot, ObjectIdentity, Observation, Candidate, VerificationDecision, ReviewItem, MutationIntent and EvidenceReceipt. All records tenant-scoped; source IDs mapped, not treated as globally unique. Use schema versions and explicit migration rules. DataSourceAdapter: discover, read_task, iter_frames, read_annotations, read_ontology, health_check, capabilities. Separate AnnotationWriter with readback, update, reconcile and rollback capabilities; read-only sources cannot write. Reference SQL adapter reads an approved view with explicit schema mapping and least privilege; no arbitrary agent SQL.

Project Brief: approved canonical classes, aliases, include/exclude definitions, confusable classes, required/optional attributes and allowed values, stable versus mutable attributes, shape policy, visible-only extent, unknown-class rules, modality preprocessing, minimum labeling size and permitted exceptions. Statistical priors include sample support and units; use normalized geometry only where appropriate. Compile guidelines once, link each rule to source passage, review contradictions and obtain owner approval. Configuration is enough for already supported source contracts, not arbitrary new schemas.

Six scoped memory layers: execution (checkpoints), frame (geometry and transforms), object (identity, appearance and class evidence), scene (temporal context), project (Brief, reference exemplars), organization (explicitly promoted corrections). Approved exemplar bank contains positive and confusing negative examples with provenance. Correction log stores before/after, reviewer, failure taxonomy and evidence. Memory is versioned, scope-filtered and access-controlled; promotion stages pending -> verified -> approved -> regression-tested -> active; revoke/rollback on error. No automatic fine-tuning in prototype; future fine-tuning uses curated training splits, model registry and independent holdout.

## 6. Execution algorithm

1. Preflight: verify server/schema, source permissions, media identity, annotation snapshot, target exclusivity, model availability, license approvals, disk and GPU budgets, and profile. Preserve human annotations. If no approved gold set, allow shadow/review only. Snapshot before mutation, not as permission to overwrite.
2. Ingest and preprocess: stream frames; preserve native bit depth and source identity; explicit RGB/grayscale/thermal transforms; tiled images with coordinate inversion. Independent images skip temporal identity unless ordered relationship is established.
3. Propose: full-frame detection and targeted tiles; seed from authorized existing annotations in refine mode; separately discover omissions. Route by modality and ontology. Unknowns remain explicit candidates or review flags, never coerced into known labels.
4. Refine: prompt segmentation with box, context margins and validated positive/negative prompts; check masks for completeness, contamination, disconnected regions and neighboring instances. Use half-open pixel boxes internally [xmin,ymin,xmax+1,ymax+1), convert exactly at CVAT boundary. No empty masks, invalid bounds or degenerate polygons. Preserve meaningful disconnected visible regions; do not merge unrelated objects. Compare simplified polygon rasterization against source mask and choose mask if topology cannot be faithfully exported.
5. Track: initial 128 frames, 16 overlap, compare 200/25 and other sizes from profiling. Maintain global IDs and tentative/confirmed/partial/lost/reidentified/exited/terminated states. Periodically re-detect (initial 8-16 frames) and adapt on cuts, drift or unexplained counts. Match using hard feasibility gates plus normalized mask/box overlap, appearance similarity, motion and semantic compatibility; Hungarian assignment with unmatched options and ambiguity margin. Re-anchor on overlap; freeze output only after stitch resolution. Save prompts and track observations for replay where model state is not portable. Ambiguous stitching -> review rather than silent merge. Fully hidden track has no visible geometry; test CVAT outside/keyframe interpolation semantics before emitting it.
6. Judge: select diverse representative track crops (sharp, visible, different viewpoints, boundary cases), context crop and nearest positive/confusable exemplars. Classify stable identity at track level; per-frame or segment attributes where mutable. Batch calls by stage; reuse cached results only when image digest, context and versions match. Use constrained JSON with allowed labels, evidence IDs, attribute values and abstention. Contradiction triggers recheck, not forced majority. Model-generated confidence is a feature, not a probability.
7. Verify: hard rules for invalid coordinates, schema, forbidden attributes, policy, impossible identity and unsupported profile. Soft/review flags for rare size/aspect/count, weak mask boundaries, drift and model disagreement. Secondary independent detector, exemplar or temporal consistency checks on risky samples. Cross-model agreement is not proof; evaluate correlated failure and omissions.
8. Route: calibrate per class/modality/size band where supported; use held-out calibration features from mask quality, detector, judge disagreement, appearance and stitch stability. Composite logistic model or isotonic calibration where sufficient support. Require hard-rule pass, qualified profile and risk threshold. Up to 2 repair attempts as initial setting; then review/quarantine. Separate accepted, pending review, rejected, unresolved missing-object flags and committed states.
9. Commit: stage candidate revision, acquire exclusive target write scope, re-read source and compare snapshot; persist mutation intent; partial create/update/delete only for authorized objects; verify returned IDs and re-read geometry/class/attributes/track state. For timeouts, reconcile current state; if identity uncertain stop and quarantine. Record before/after revisions. No blind retries or generic restore. Targeted rollback only if current object equals recorded post-state and ownership/permissions are valid; otherwise escalate. A full backup is disaster-recovery evidence, restored separately under explicit approval.
10. Review and learn: queue reason-coded tasks, prioritize track clusters and high-impact cases. Use CVAT Issues if tested and supported, else sidecar manifest with task/job/frame/object references. Measure active annotation/review time. Pull explicit human decisions and edits, verify attribution, propose memory promotions, retrain calibration on eligible non-test data only.

## 7. Reliability and scale

Run states: queued -> preflight -> processing -> verified/staged -> committing -> reconciling -> completed; alternatives awaiting_review, interrupted, failed, cancelling, cancelled, quarantined. A run can finish candidate generation while review remains pending; completion flags must distinguish inference, review and verified writes. Durable per-stage/window checkpoint commits artifact digests and output revisions atomically. Replay only unverified work. Lease fencing prevents stale workers from publishing results; commit service owns external side effects. Cancellation reconciles in-flight mutations first. Retry transient reads with backoff; uncertain writes never retried without reconciliation. Fault tests cover worker death, DB interruption, GPU OOM, disk full, duplicate delivery and stale lease.

GPU scheduler: one resident inference stage by default; enforce measured VRAM ceiling with headroom, bounded buffers and queue backpressure. Profile 24 GB first, 48 GB separately. Prioritize short interactive work between safe window boundaries; avoid GPU context thrashing by batching. CPU decode/validation overlap when measured safe. Bounded content-addressed cache, compressed cropped/RLE masks and TTL/reference-aware retention. For 3,000 4K RGB frames decoded at 8 bits per channel, raw volume is ~74.65 GB; 60,000 full-frame byte masks would be ~497.66 GB. Never materialize all in RAM. Benchmark 3,000 real frames, 10,000 extended run, 100,000+ simulated control-plane records first, real multi-task inference later. Report actual latency, memory, storage, throughput and queue wait, not projected FPS as measured results.

## 8. CVAT integration and API surface

Phase 0 verify installed version API, auth, frame offsets, job boundaries, labels/attributes, shapes/masks, track keyframes/outside/interpolation, source field, response IDs, annotation versions, Issues, quality reports, backup/export and rate limits. CVAT public docs expose PATCH partial annotation operations and PUT replacement; use partial operations. Do not assume server-side idempotency, compare-and-swap or exclusive locks. Sandbox or administratively exclusive jobs only until concurrency behavior is proven. Native detector/interactor/tracker functions must obey their SDK protocols; long-running orchestration uses external CLI/API, not an undocumented enqueue return value. UI integration is a compatibility spike, not a dependency.

Harness API: POST /v1/runs; GET /v1/runs/{id}; GET /v1/runs/{id}/events; POST /v1/runs/{id}/cancel|resume|commit; GET /v1/runs/{id}/candidates|evidence; GET /v1/reviews; POST /v1/reviews/{id}/decision; POST /v1/memory/promotions; GET /v1/models; GET /v1/health. Typed API auth, tenant scope, request idempotency and stable error contracts. CLI: doctor --offline, connect, tasks list, ontology import, run --mode shadow|refine|qa, status, evaluate, review list, commit --dry-run, commit --target, rollback --dry-run. These interfaces are proposed, not implemented.

## 9. Evaluation and release criteria

Before optimizing, capture current CVAT output and run identical comparisons with locked source data and annotation rules. Hold out entire sequences/sources to avoid leakage; separate adaptation, calibration and test. Use independently reviewed reference labels, adjudicate disagreements. Baseline + ablations: detector alone, mask refinement, tracking, memory, VLM, verification, alternative perception stack. Record same run profile and resource budget. Measure AP50-95, precision/recall at IoU 0.5 and 0.75, median matched box IoU, mask IoU/boundary score, per-class F1, HOTA/IDF1, identity switches/fragmentation, accepted precision, coverage, review effort, missed objects, latency and peak memory. Report denominator and confidence bounds. Use independent sequence/track clusters for uncertainty, not adjacent frames as independent observations.

Provisional pilot quality targets (not claims): median matched box IoU >=0.85; mask IoU >=0.80; detection precision >=95% and recall >=90% at IoU 0.5; class macro F1 >=0.90; IDF1 >=0.90; accepted precision >=98% on held-out data with sufficient support; >=65% accepted coverage is a stretch target, >=50% prototype aim; review rate <=35% stretch only if missed/rejected candidates are separately accounted for; >=40% active human labor reduction; outperform baseline on localization, identity switches and manual work. For autonomous authorization require agreed confidence lower bound, minimum per-class support and no critical security/writeback failures. For example 149 independent error-free accepts are needed for a one-sided 95% exact lower bound above 98%; clustered observations require cluster-aware methods and may need more. If insufficient evidence, retain shadow/review; never loosen threshold solely to reach coverage. Candidate-level acceptance correctness includes required label, geometry, attributes and identity; absence of missed objects is evaluated separately. No accuracy guarantee from receipts.

Hard operational gates: zero unauthorized edits, zero observed external egress, zero cross-scope access in tests, zero duplicate mutations in fault cases, full provenance for committed outputs; pass real readback/rollback and controlled restart. Claims limited to tested conditions. Regression pack: touching boundary, small/overlapping objects, topology, full and partial occlusion, late entry, cuts, confusing classes, dynamic attributes, unknown classes, no gold set, malformed tool output, stale memory, cross-tenant request, lost response, concurrent human edit, OOM, disk full, stale lease, interrupted commit, offline reinstall.

## 10. Air-gapped security and evidence

Enforce default-deny external routes at network and host/container layers, allow only approved internal destinations; cloud provider disabled by deployment policy regardless of project setting. Offline OCI images, wheels, weights, tokenizer/config and docs imported with hashes, signed manifests, SBOM, dependency/license review and malware scanning; verify actual no-egress operation. Non-root containers, no arbitrary shell/tools, no direct agent DB or CVAT write credentials, restricted image decoders, secrets via approved store, internal TLS, role-scoped service accounts. Validate prompt-injection attempts in images/guidelines as untrusted input. Tenant-scoped authorization, DB row policies where appropriate, scoped vectors, cache keys and artifact access. Keep audit evidence separate from logs with data minimization and retention, backed up and restore-tested. Evidence receipt: source digest, model/prompt/ontology/memory/profile versions, candidate digest, gate outcomes, review decision, mutation ID, CVAT readback digest and time; hash chain or signed checkpoints for tamper evidence, not correctness proof.

## 11. Implementation sequencing and gates

Two-week target is a technical slice, not production sign-off. Parallel work only where dependencies allow; a solo engineer may defer SAM 3.1, VLM and non-RGB qualification to protect the writeback/geometry core.

| Day | Work | Exit evidence |
|---|---|---|
| 1-2 | Phase 0 fast spike: access, CVAT contract, GPU/model/licensing, gold baseline, repo and schemas | Recorded server capability matrix, device profile, baseline or explicit missing data blocker |
| 3-4 | Adapter + local detection + mask refinement | Real source frames, overlay artifacts, mask/box/polygon tests, 300-frame shadow slice if inputs ready |
| 5 | Safe commit/rollback on isolated sandbox | Readback matches, human annotations unchanged, uncertain-write failure test |
| 6-7 | Windowing, identities, re-detection, overlap and checkpoints | Short continuous sequence, occlusion and restart tests |
| 8-9 | Approved Project Brief, scoped exemplar retrieval, track-level VLM judge | Positive/negative retrieval, schema/abstention, no cross-scope retrieval |
| 10 | Gate engine, calibrated routing if gold supports it | Reason-coded decisions, no unqualified auto-accept |
| 11-12 | Review/refine/QA, fault recovery, offline bundle | Crash, timeout, protection and no-egress evidence; review manifest |
| 13 | Real 3,000-frame benchmark where resources ready | Per-stage metrics, errors, baseline comparison and memory boundedness; otherwise report partial scope |
| 14 | Reproducible demo and release packet | Offline install, versioned manifests, test results, known gaps and go/no-go |

Pilot program uses the uploaded plan's realistic phased progression, overlapping only after gate evidence: Phase 0 baseline and compatibility (1-2 weeks); Phase 1 walking skeleton (2 weeks); Phase 2 windowed tracking (2 weeks); Phase 3 context/judge (2-3 weeks); Phase 4 calibration/review (2 weeks); Phase 5 hardening and second ontology (2 weeks). Total indicative 11-13 weeks, including prototype work, not an additional 11-13 weeks. Production gate adds independent security review, restore exercise, real 10k+ runs and distributed qualification when required. A second ontology proves configuration portability for tested contracts, not universal database compatibility.

## 12. Repository and first backlog

`apps/{api,cli,worker}`, `harness/{contracts,orchestration,perception,geometry,temporal,context,memory,verification,repair,review,writeback,policy,audit}`, `adapters/{cvat,filesystem,sql}`, `providers/{contracts,local}`, `evaluation/`, `tests/{unit,contract,integration,e2e,security,performance}`, `deployment/offline/`, `docs/`. Initial PR sequence: P0 contracts and CI; P1 read-only CVAT adapter; P2 model provider + visible geometry; P3 protected sandbox mutation journal; P4 tracking and replay; P5 Project Brief/retrieval/judge; P6 verification and review; P7 acceptance and package. Each PR has tests, reproducible commands, evidence artifacts and explicit limitations. Use fake providers only for deterministic contract tests; real inference and actual server tests must be separately identified.

## 13. Missing inputs and go/no-go authority

Not yet supplied: exact CVAT Enterprise version and sandbox endpoint/access; GPU model, driver/CUDA, host RAM and disk; representative RGB/non-RGB data, annotation SOP and reference labels; current automation baseline; service account owner and independent reviewer/security owner; license approvals. No invented credentials, hardware, test data or approvals. Begin offline scaffolding and synthetic fixtures immediately; actual integration and autonomous writeback remain blocked until relevant gates are proven. No code has been implemented or tests executed in producing this specification.

## 14. Source and decision references

- User-uploaded `CVAT Harness Prototype Implementation Plan.md`, sections 1-14, and earlier confirmed questionnaire and implementation specification in this conversation. Key selected contributions: sections 3, 5.1, 5.3, 6, 8, 9 and 11.
- CVAT native AI models: https://docs.cvat.ai/docs/annotation/auto-annotation/ai-models/
- CVAT auto-annotation API protocols: https://docs.cvat.ai/docs/api_sdk/sdk/auto-annotation/
- CVAT task API: https://docs.cvat.ai/docs/api_sdk/sdk/reference/apis/tasks-api/
- CVAT annotation recipes: https://docs.cvat.ai/docs/api_sdk/sdk/examples/annotations/
- SAM 2 repository/license: https://github.com/facebookresearch/sam2
- SAM 3.1 release: https://github.com/facebookresearch/sam3/blob/main/RELEASE_SAM3p1.md
- SAM 3 license: https://github.com/facebookresearch/sam3/blob/main/LICENSE
- Grounding DINO: https://github.com/IDEA-Research/GroundingDINO
- Qwen3-VL: https://github.com/QwenLM/Qwen3-VL
- TrackEval: https://github.com/JonathonLuiten/TrackEval

End of specification.
