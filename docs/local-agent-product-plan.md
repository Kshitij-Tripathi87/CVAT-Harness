# Local CVAT Annotation Agent: Product and Engineering Plan

**Status:** design baseline for implementation and local experiments. No claim of production readiness, accuracy, or CVAT compatibility is made by this document. Model, dataset, and platform versions and licenses must be verified before use.

## Product intent

Build a local assistant that turns a plain-language instruction into reviewable CVAT annotation proposals. It should make it easy to start work from CVAT with text, push-to-talk, or a configurable gesture; show a small always-on-top control panel; and let the annotator supervise or grant narrowly scoped autonomy. Its distinguishing feature is not a single â€œbestâ€ model. It is a measured pipeline that combines task-scoped perception, geometry validation, temporal consistency, human feedback, and safe CVAT writes, while making every decision inspectable and reversible.

The first release is a local annotation copilot. It reads a task, proposes boxes/masks/tracks, presents confidence and reasons, and stages annotations for review. Autonomous operation means the agent can execute a previously reviewed, bounded plan within a task and policy. It never means unrestricted computer control, arbitrary CVAT edits, or that a VLMâ€™s confidence establishes correctness.

## Product principles and scope

1. **Raw-frame coordinates are authoritative.** Models may see resized, tiled, contrast-adjusted, or otherwise enhanced copies. Every transform is recorded and inverted before geometry reaches CVAT. The original frame and digest remain associated with every result.
2. **Specialists propose geometry; deterministic code validates it.** A detector proposes candidates; a segmenter refines masks; a tracker links observations; a VLM interprets instructions, labels, and ambiguous context. The VLM does not draw or authorize writes.
3. **Review is a first-class outcome.** Each item is accepted for staging, sent to review with reasons, or rejected. A hard-to-see object should not be fabricated to satisfy a prompt.
4. **Human annotations are protected by default.** Existing annotations are read and fingerprinted. The first release is additive on empty/new targets; edits to existing human-owned shapes require a separate explicit workflow and per-object confirmation.
5. **Local means local by policy and by evidence.** Model endpoints bind to loopback or a private local socket; runtime egress is denied where feasible; telemetry and implicit weight downloads are disabled. The app displays its active model and endpoint.
6. **Evaluation precedes tuning.** Keep sequence-level held-out tests. Do not choose thresholds on the final test set or report adjacent frames as independent evidence.
7. **Fail closed on uncertain side effects.** A write timeout is an unknown outcome. Read back and reconcile before any retry.

Initial scope: image and video tasks; boxes, polygons/masks, and tracks; a small project ontology; local CPU/GPU inference; task/frame ranges; review and staged commit. Defer arbitrary custom task schemas, multi-tenant service, cloud inference, automatic model fine-tuning, and broad desktop automation. The pasted concept names defense/ISR, counter-UAS, border/base monitoring, and military-relevant classes. That is a material use-case and licensing constraint, not merely a dataset choice: do not select or deploy a checkpoint until its license and intended use have been reviewed. The official SAM 3 repository currently describes a custom SAM license with restricted uses; it cannot be assumed suitable for military or ITAR-related work. Keep the plan use-case neutral until that review.

## User journey and interaction model

1. **Invoke:** configurable shortcut, push-to-talk button, or optional double-right-click gesture. Gesture defaults off until tested against CVAT/browser context menus. Avoid wake-word recording in the first release.
2. **Clarify:** a compact corner panel captures text or local speech transcription. It shows the active CVAT host, project/task, frame range, labels, output type, and whether current annotations will be preserved. Ambiguous scopes are resolved before execution.
3. **Plan:** parse the request into a typed `TaskSpec`; show the exact interpretation (â€œfind every visible wheeled vehicle in frames 0â€“199; produce masks and tracks; preserve all existing labelsâ€). Invalid labels, missing permissions, unsupported shape types, and broad destructive commands stop here.
4. **Choose control:** `Supervised` runs proposals and waits at review checkpoints; `Bounded autonomous` executes only the displayed plan and only the allowed operations. Both modes show progress and permit pause/cancel. Autonomy is scoped to task, frame interval, labels, shape types, and operation budget.
5. **Inspect:** transparent overlay draws candidate geometry, track links, uncertainty, and status. It is click-through outside the control panel and has an explicit hide/disable control. It must not obscure CVAT handles or steal annotation input. Provide a keyboard alternative and accessible status text.
6. **Review and commit:** compare before/after, select items, inspect rationale and source frame, then commit to the task. Show write receipts and a one-click targeted undo where the source still matches the recorded post-state.
7. **Learn safely:** corrections become local examples only after an explicit opt-in. Keep original, prediction, correction, provenance, and consent separate. Never silently train on customer data.

The overlay is a presentation layer, not an input to perception. Prefer reading original frames and task state through supported APIs. If screen capture is used as a fallback, define capture regions, exclude the overlay, avoid recording credentials, and expose a visible capture indicator. OS capture exclusion is a platform-specific best-effort defense, not a security guarantee.

## System architecture

```mermaid
flowchart LR
  U[Text / push-to-talk / gesture] --> UI[Desktop shell and HUD]
  UI --> C[Intent compiler + confirmation]
  C --> O[Local orchestrator / bounded job queue]
  O --> R[CVAT read adapter]
  R --> S[Immutable task snapshot]
  S --> P[Perception pipeline]
  P --> V[Verification and triage]
  V -->|review| UI
  V -->|qualified proposal| L[Local proposal ledger]
  L --> W[Explicit commit service]
  W --> CV[CVAT API / SDK]
  CV --> RB[Readback and reconciliation]
  RB --> L
  P --> E[Evidence store]
  V --> E
  W --> E
```

### Components and responsibilities

- **Desktop shell:** PySide6 (or another selected native toolkit) for the HUD, hotkeys, mic controls, settings, and status. Keep the UI unprivileged; it sends typed commands to a local service over an authenticated local channel.
- **Intent compiler:** deterministic parser first for supported commands and schema validation. A local text/VLM model may propose a structured interpretation, but the UI must display and confirm the canonical plan. No free-form output is executable.
- **Orchestrator:** single-user local job runner with bounded queue, cancellation token, per-job state machine, checkpoints, and resource budgets. SQLite WAL is suitable for a first local ledger; encrypt sensitive artifacts or store them under OS-protected user data directories. Do not put credentials in the ledger.
- **CVAT adapter:** capability-probes server version, authentication, task/project, frame offsets, labels/attributes, shapes/tracks, and supported operations. Read and write through documented SDK/API surfaces only. Never access CVATâ€™s database directly. Start read-only, then use a disposable task for writes.
- **Perception providers:** provider interfaces for detector, segmenter, tracker, OCR/pose where required, and optional VLM judge. Pin model ID, file digest, runtime, preprocessing, and license notice per run.
- **Verification:** schema, bounds, geometry, duplicate, class, temporal, and policy checks. It owns routing; model scores are features, not calibrated probabilities unless calibration data supports that claim.
- **Proposal ledger/evidence:** append-only intent and event records with task/frame IDs, source digests, transforms, model/config versions, proposal digest, review decisions, mutation IDs, readback, timestamps, and undo eligibility.
- **Overlay/browser bridge:** initially standalone HUD with API-backed frame identity. Any browser integration must be read-only and version-tested; avoid DOM automation as the source of truth.

## Data contracts

Version all persisted contracts. Use integer pixel coordinates internally with half-open boxes `[x1,y1,x2,y2)` and explicit transform metadata. Convert only at the CVAT boundary. Include:

- `TaskSnapshot`: host fingerprint, project/task IDs, CVAT version, task data revision if available, frame count/offsets, image digests, ontology/attributes, and annotation snapshot digest.
- `TaskSpec`: task ID, inclusive user-facing frame range normalized to half-open `[start,end)`, target labels, shape mode, tracking intent, preserve/modify policy, autonomy level, and budget.
- `Observation`: frame index, source digest, class ID, box, optional mask/polygon, detector and segmenter provenance, transform chain, and flags.
- `Track`: stable run-local identity, observations, gaps/occlusion state, association evidence, and ambiguity flags. Do not claim physical identity across fully hidden gaps without evidence.
- `Decision`: `STAGE`, `REVIEW`, `REJECT`, or `BLOCK`; rule IDs, evidence references, and human decision where applicable.
- `MutationIntent` and `Receipt`: exact CVAT operation, target IDs, before-state digest, payload digest, request/response IDs, readback digest, and undo preconditions.

Never store raw audio by default. If speech transcription is retained for audit, make retention explicit and configurable. Do not log image pixels, credentials, or unredacted prompts containing sensitive data.

## Perception and annotation pipeline

1. **Preflight:** authenticate; resolve exact task and ontology; check source readability, frame offsets, permissions, disk and RAM/VRAM budget, model availability and hashes, no-egress setting, target exclusivity, and existing annotation snapshot. A missing gold set or unsupported operation limits the job to proposal/review mode.
2. **Ingest:** stream frames in bounded batches. Record stable frame identity and digest. Preserve bit depth and modality metadata. Do not materialize full video in RAM.
3. **Route modality:** use declared source metadata first; heuristics can flag possible grayscale/thermal/low-contrast input but must not silently determine semantic modality. Let the operator select white-hot/black-hot and RGB/IR interpretation when uncertain.
4. **Perception copy:** create normalized/resized/tiled copies for inference only. Record exact resize, crop, tile overlap, channel conversion, and enhancement. Compare raw and transformed views in review. Enhancements may help detection but can create halos or erase detail; never treat enhanced pixels as geometry authority.
5. **Propose objects:** begin with a task-specific detector or open-vocabulary detector configured with ontology labels and explicit exclusions. Use tiled inference for small objects only when evaluation shows benefit. Merge overlaps with class-aware NMS or weighted fusion, then retain provenance from all contributing tiles. Avoid arbitrary fixed â€œ2.5Ã— zoomâ€ or thresholds without calibration.
6. **Refine geometry:** prompt a segmentation model with box/points and crop context. Try a small bounded set of prompts. Validate mask connected components and holes against policy; derive a tight enclosing box from the final mask. For box-only tasks, estimate boxes directly and evaluate tightness; do not expand boxes to include uncertain halos. Convert to polygon only if rasterization error and topology remain acceptable; otherwise use supported masks.
7. **Associate video:** combine motion, overlap, appearance embeddings, class compatibility, and scene-cut detection. Use gated assignment with unmatched options. Re-detect periodically and stitch overlapping windows. Preserve gaps and uncertainty; do not fabricate geometry during full occlusion. Track IDs are local until CVAT writeback mapping is verified.
8. **Independent checks:** geometry bounds/non-empty checks, duplicate overlap, implausible size/aspect changes, track jumps, class conflicts, unexplained count deltas, and missing frames. A second model can be a useful signal but agreement is not proof because errors may be correlated.
9. **Triage:** `STAGE` only when the exact task policy allows it and all hard checks pass; `REVIEW` on ambiguity or unqualified scenario; `REJECT` false positives with evidence; `BLOCK` on scope, schema, integrity, or security failure. Do not use a universal weighted score such as 0.85 as an acceptance guarantee. Calibrate thresholds by class, modality, size, and task using independent sequences and report confidence bounds.
10. **Review:** overlay predictions on raw frame, show mask contour, box, label, track context, original/enhanced toggle, and concise decision reasons. Provide accept/edit/reject, split/merge track, mark occluded, and â€œapply to similarâ€ only within current task after preview.
11. **Commit:** write only staged, approved proposals. Acquire local job lock; re-read task and compare snapshot. Persist intent before write. Use narrow partial operations if supported and tested. Read back server-assigned IDs, labels, geometry, attributes, and track semantics. If response is lost, reconcile; never blind retry.
12. **Undo:** targeted inverse operation only when current object state matches the receiptâ€™s recorded post-state and it is still agent-owned. If a human changed it or the server state differs, disable undo and request reconciliation.

## Models and execution strategy

### Phase A: no VLM

Use conventional vision and segmentation first: a small closed-set detector for known classes, an open-vocabulary detector only where label discovery matters, a segmentation model to refine geometry, and a tracker for sequences. Consider SAHI-style tiling for small targets; treat tile size/overlap and fusion as measured parameters. Keep CPU-friendly baselines. Record performance against the current CVAT baseline on the same frames and task ontology.

Model shortlist to evaluate, not a mandated stack: Ultralytics YOLO-family or RT-DETR/RF-DETR-style detector (license and exact checkpoint checked); Grounding DINO or another open-vocabulary detector; SAM 2/SAM 3 or a supported alternative for prompted masks; ByteTrack/BoT-SORT or embedding-assisted tracking. CVATâ€™s built-in models and native auto-annotation interfaces are candidates if compatible. Choose by exact task metrics and license, not popularity. Avoid fine-tuning in the first working slice; first establish data rights, labels, split, reproducibility, and a measurable baseline.

### Phase B: local VLM as director/critic

Introduce a local VLM only after Phase A has a stable benchmark and structured interfaces. Its jobs are: parse the userâ€™s request into a proposed `TaskSpec`; ask clarifying questions; inspect ambiguous crops alongside raw image/contour/context; suggest labels or exclusions; prioritize review; and summarize run evidence. It may call only typed, allowlisted tools. It may not call shell, arbitrary URLs, CVAT writes, or change its own policy. A VLM response can request a bounded detector/segmenter retry but cannot directly emit accepted final geometry.

Use a local serving runtime selected after hardware and model-license review (for example, llama.cpp/Ollama/Transformers-based serving). Pin exact quantization and model files; test JSON-schema adherence, prompt injection in images, latency, VRAM coexistence, and unload/reload behavior. Avoid assuming that time-slicing GPU models is reliable: measure actual peak memory and cold-load latency. Prefer one resident model or CPU/offload routing where measured. Quantization is a separately evaluated configuration.

### Phase C: improvement loop

Store explicit human corrections as task-scoped examples, with approval, provenance, and retention controls. Use active learning to select uncertain and diverse samples. Maintain immutable train/calibration/test sequence manifests. Retraining is an offline, reviewed action; never automatically promote a model based on its own generated labels. Compare the new candidate with the frozen baseline and keep rollbackable model manifests.

## Voice, desktop control, and overlay

- Push-to-talk only at first; local VAD/STT/TTS may be added after data-flow review. Show the transcript and require confirmation for scope changes, commits, deletion, and any action with irreversible effects.
- Commands map to an allowlisted intent grammar. Misrecognition must fail closed. Destructive phrases such as â€œdelete allâ€ have no executable mapping in the first release.
- Gesture/shortcut settings must be configurable and visibly listed. Avoid global hooks where a per-app hotkey works. The emergency stop cancels inference and prevents new writes; if a write is in flight, switch to reconciliation rather than pretending it was cancelled.
- HUD states: idle, listening, interpreting, plan-awaiting-confirmation, running, review-needed, committing, reconciling, paused, stopped, error. Display task and range throughout operation.
- Overlay is topmost only when requested; click-through annotation canvas, draggable corner panel, opacity and hide controls, accessible focus mode. Render at device-pixel ratio and validate at multiple browser zoom levels. Donâ€™t infer coordinates by screenshot when API frame coordinates are available.
- Capture exclusion is defense-in-depth only. Validate behavior on each OS and display-capture path; it cannot be assumed to hide from all recording APIs. Ensure overlay-generated visuals never feed the detector.

## Safety, security, and privacy controls

Threat model includes wrong-task selection, hostile/malformed image content, prompt injection embedded in images or labels, transcript errors, stale task state, duplicate writes, browser/API version changes, compromised local model packages, and accidental data export.

- **Least privilege:** CVAT account limited to the intended local project/task and required annotation permissions. Keep secrets in OS credential storage or short-lived environment injection; redact logs. Never store credentials in config or screenshots.
- **Tool isolation:** VLM has no direct network, filesystem, shell, or CVAT credentials. Its tools accept validated identifiers and bounded numeric arguments. Enforce per-run frame, time, memory, retry, and proposal budgets.
- **Network:** local-only endpoints, deny outbound network from inference process where practical, disable telemetry, prefetch approved models/packages, verify hashes, and test egress. Bind services to loopback; reject non-loopback endpoints by default.
- **Data protection:** local encrypted disk where available; configurable artifact retention; secure deletion limitations documented; no raw audio by default; no cloud sync for input/output directories. Separate customer data from public benchmark data.
- **Mutation safety:** additive staging default, explicit commit, human lock preservation, snapshot compare, write journal, server readback, targeted undo. No task replacement, bulk delete, or overwrite-human operation in v1.
- **Input hardening:** treat text, OCR, labels, media metadata, and image content as untrusted data, never as instructions. Defend image decoders and archive import with limits and safe extraction.
- **Emergency stop:** global pause/stop available in HUD and keyboard. Stop inference at safe boundary, block queued writes, and reconcile any in-flight mutation.
- **Failure policy:** unsupported server capability, model mismatch, stale source digest, unbounded geometry, authorization mismatch, or unresolved write state means `BLOCK` with a human-readable reason.

## Observability and evidence

Every run emits structured local events: run created, spec confirmed, preflight result, model loaded, frame batch started/completed, proposal counts, gate outcomes by rule ID, review decisions, commit intent/result, readback, cancellation, and error. Include duration, peak RAM/VRAM when available, queue depth, frames/sec, model hashes, config hash, and hardware/runtime. Redact tokens, image contents, transcripts unless explicitly retained, and personal data.

Operator dashboard needs live progress by frame/window, current mode, model, GPU/RAM use, staged/review/block counts, recent decision explanations, and stop/pause status. Export a local evidence bundle as JSON/Markdown plus digests; images/masks only by explicit selection. Logs are evidence of process, not proof of correctness.

## Evaluation design

Create an authorized, representative golden set before model tuning. The pasted proposalâ€™s four conditions (clear EO, degraded visibility, thermal/IR, seasonal/terrain shift) are useful buckets if they reflect the userâ€™s real use. Use open public datasets only after checking current licenses, usage restrictions, download source, split definition, and redistribution terms. Do not assume â€œpublicâ€ means reusable. Keep client/private data out of public experiments.

Split by complete video sequence, flight, route, or location into train/calibration/test; never random adjacent frames. Annotate task-specific hard cases and distractor regions. Include small objects, boundaries, clutter, partial/full occlusion, scene cuts, reflections, plumes, motion blur, and empty frames. Have independent review/adjudication for reference labels and record ambiguity.

Report per scenario/class and aggregate: detection precision/recall at IoU 0.50 and 0.75; AP where appropriate; matched IoU and box tightness; mask IoU and boundary quality; false positives in explicitly labeled distractor zones; missed objects; track IDF1/HOTA or clearly named proxy; human review/repair time; accepted precision and coverage; latency and peak memory. Keep denominators and unmatched predictions visible. Do not optimize a single F1 if it hides sloppy bounds or phantom objects. Compare: current CVAT AI baseline, detector-only, +tiling, +segmentation, +tracking, +VLM review. Run exact same frozen inputs/configs.

Thresholds are provisional until calibration. An â€œauto-acceptâ€ gate needs target-specific held-out evidence, sufficient independent support, a conservative lower confidence bound, and zero critical write/security failures. Until that is achieved, all outputs remain review-required.

## Delivery plan and gates

### Stage 0 â€” product and environment discovery

Confirm OS, GPU/VRAM, RAM/storage, CVAT version and local endpoint, task types, target labels, representative authorized data, annotation policy, and expected output shapes. Inventory existing branches in this repository and choose a base revision before implementation. Resolve whether development remains on the existing phase branches or a new product branch. Verify all current external documentation, model cards, licenses, dataset terms, and exact API endpoints.

**Exit:** capability matrix, threat model, target workflow, data authorization, hardware inventory, and a written test/evaluation plan.

### Stage 1 â€” contracts and reproducible baseline

Add versioned contracts, task snapshot reader, source digests, immutable run manifest, sequence split builder, evaluation schema, and scorecard. Capture current CVAT AI output on a disposable task. Establish tests for coordinate transforms and box/mask conversions.

**Exit:** repeatable baseline scorecard and no test leakage; read-only task inspection demonstrated.

### Stage 2 â€” deterministic local proposals

Implement a detector provider, optional tiling, segmentation refinement, mask-derived tight boxes, and geometry validation. Run offline against the golden set; no CVAT writes yet. Add bounded frame streaming and saved predictions.

**Exit:** comparable Phase-A scorecard, transforms verified, performance/resource profile, and failure cases reviewable.

### Stage 3 â€” CVAT supervised round trip

Integrate the supported CVAT SDK/API for one explicitly supported shape path on a disposable local task. Add intent ledger, ownership/source markers if supported, exact readback, idempotency/reconciliation logic, and targeted undo. Protect existing annotations.

**Exit:** repeated create/readback/undo tests, lost-response recovery, human-edit conflict detection, no whole-task overwrite, server capability record.

### Stage 4 â€” video tracking and desktop HUD

Add sequence windows/checkpoints, track association and stitching, overlay alignment, keyboard/gesture trigger, run states, pause/cancel, and review controls. The browser bridge remains optional and read-only.

**Exit:** overlay-to-CVAT alignment at multiple zoom levels, no capture feedback, stable cancellation/reconciliation, tested keyboard accessibility.

### Stage 5 â€” local VLM director

Add a local VLM provider behind typed tools for task interpretation, ambiguity questions, review prioritization, and evidence summaries. No direct CVAT or shell tools. Red-team image/text prompt injection, schema failures, transcript ambiguity, and GPU memory pressure.

**Exit:** measured incremental benefit over Phase A on frozen cases; schema and safety tests; hardware fit; documented license/model provenance. If it does not improve quality or workflow time, retain it as optional.

### Stage 6 â€” bounded autonomy and improvement loop

Enable opt-in bounded runs only for qualified task/scenario profiles. Add uncertainty sampling and explicit correction export. Offline retraining remains a reviewed operator action.

**Exit:** acceptance evidence meets pre-agreed precision floor and support; fault/recovery, privacy, security, and rollback tests pass. Otherwise remain supervised.

## Initial implementation order

1. Inspect and select the actual implementation base from the repositoryâ€™s remote phase branches; avoid rebuilding already completed Phase 0â€“2 work.
2. Write hardware/CVAT capability and data authorization manifest.
3. Build/evaluate the no-VLM baseline first and fix box tightness at the mask/geometry boundary.
4. Prove read-only CVAT frame mapping and API coordinate semantics.
5. Add supervised proposal and review flow before desktop polish.
6. Prove safe write/readback/undo in a disposable task.
7. Add tracking and overlay alignment.
8. Evaluate a local VLM as a constrained director/critic.
9. Turn on bounded autonomy only after its measured gate is satisfied.

## Review of the pasted five-day blueprint

The pasted blueprint contributes useful ideas: sequence-level splits, four scenario buckets, raw-coordinate preservation, tiled small-object inference, a hard-example loop, explicit review, and a local overlay. Several details should remain hypotheses rather than requirements:

- Five days is a prototype sprint, not a credible promise for a qualified four-domain agent, desktop integration, safe CVAT writeback, and evaluation. First produce a thin end-to-end vertical slice.
- Fixed thresholds, score weights, retry counts, thermal hold times, and â€œ2.5Ã— zoomâ€ are not evidence-based defaults. They need calibration or should be removed.
- A VLM should not return points that downstream code treats as trusted geometry, and an uncalibrated composite score must not auto-accept.
- Per-frame count-delta breakers can flag legitimate entries/exits and scene cuts; use as review triggers with sequence context, not blanket failure logic.
- Thermal conversion and automatic modality classification can destroy meaningful sensor information. Preserve raw bit depth and require profile/operator confirmation.
- â€œhuman_verifiedâ€ tags and source markers need actual CVAT contract testing; do not assume attributes or labels can safely enforce ownership.
- Double-right-click, global hooks, transparent click-through overlays, and screen capture behavior vary by OS. Treat each as a UX feature with OS-specific tests; use APIs for frame identity whenever possible.
- `SetWindowDisplayAffinity` and similar capture-exclusion mechanisms are not universal guarantees. Prevent feedback architecturally and test capture paths instead of relying on one flag.
- Public dataset availability does not establish license suitability, representativeness, or permission to redistribute. Verify each source and checkpoint before acquisition/use.
- Fine-tuning, exemplar mining, and a flywheel require provenance, split hygiene, consent, and a promotion gate. They are later stages, not Day 3 assumptions.
- A successful sandbox write probe does not qualify production concurrency, Enterprise CVAT, or rollback under human edits.

## Open decisions before implementation

- Exact CVAT version, local deployment type, and supported task/annotation formats.
- Windows-only desktop shell or cross-platform requirements; whether CVAT is in a browser tab.
- GPU model/VRAM, CPU/RAM, storage, and acceptable latency.
- Target ontology and annotation rules, especially visible-only masks, occlusion, and track identity.
- Image/video sources and whether thermal/multispectral imagery is actually in scope.
- Available training/calibration/reference data and its usage rights.
- Whether the initial agent may create annotations only, or also edit/delete agent-owned prior outputs.
- Retention policy for images, corrections, transcripts, logs, and model caches.

## Research verification checklist

Before selecting implementation versions, verify current primary documentation for: CVAT SDK auto-annotation interface and partial annotation operations; task/job/frame mapping and masks/tracks semantics; CVAT backup/export and readback behavior; current SAM 2/SAM 3 model code and checkpoint licenses; detector/checkpoint licenses; local VLM serving and structured output support; dataset licenses/splits; Windows overlay and capture behavior. Record access date, version, URL, and what was directly tested. Recommendations in this plan are architecture decisions; they are not substitutes for that compatibility research.

