# CVAT Harness: server-only pilot delivery commitment

17 December 2026 | Proposed implementation baseline | Owner acceptance required for pilot release

## Product and evidence boundary

One on-premises CVAT/Harness installation serves 30-40 authenticated desktop users. A lightweight Windows client opens CVAT and provides a contextual voice/typed command panel, status, review and cancellation. Desktops require no GPU, CUDA, perception/LLM weights or external API account. The one exception to server model execution is a small CPU-only, opt-in wake-word/VAD front end. There is no cloud dependency. Server-side inference is necessary for learned automation; the absence of NVLink constrains inter-GPU communication, not independent inference jobs.

No unreviewed mutations. First pilot validation uses approved general-purpose inspection imagery and video with reference annotations.

> **Checkout verification (this repository, `feat/sentinel-harness`).**
> The Sentinel revision `0e45588` IS present here and its 124-test result was
> reproduced (now 135 tests on the current tip). The `feat/paired-quality-gate`
> branch and commits `a816255`, `04e85b9`, `886514b`, `9617d29` are NOT in this
> checkout; they were made in a separate workspace. This document is the
> consolidated record in this repository.

## Feature-by-feature work packages

| ID | Feature and implementation | Acceptance evidence |
| --- | --- | --- |
| F01 | Baseline integration: obtain Sentinel exact SHA, re-run its tests, inventory current Harness APIs and migrations, resolve adapter ownership. | Reproducible test log by SHA; documented compatibility and regression results. |
| F02 | Server bootstrap: pinned Linux, NVIDIA driver/runtime, Compose stack, LAN TLS, service accounts, health checks, private images. Separate ingress/CVAT/API, transactional DB and CPU/GPU workers. | Clean offline host install; health, reboot, negative egress probe, pinned component bill of materials. |
| F03 | Identity and job context: server-side roles and task scope, short-lived sessions, CVAT user mapping; snapshot task/job/frame/selection/revision and ontology. | Cross-user, cross-task, stale revision and expired token tests deny requests; no shared admin credential on desktop. |
| F04 | Desktop installer: signed Windows MSI/EXE, CPU-only tray app, approved server URL and CA, authenticated CVAT browser integration, docked status/control panel; no modified CVAT internals unless supported by target version. | Clean install/upgrade/uninstall on representative low-spec workstation; microphone permissions, no CUDA dependency, signed offline update/rollback. |
| F05 | Voice capture: opt-in local wake phrase (provisional "Hey Harness"), calibrated CPU keyword detector and VAD, local pre-roll, visible mic state, mute, PTT and typed fallback; no ambient upload. | Packet capture before/after activation; noise, neighbor speech, replay, false-trigger, miss, device removal and mute tests. |
| F06 | Speech service: persistent offline faster-whisper/CTranslate2 CPU INT8 workers, benchmark small/medium and larger alternatives, bounded audio, session-bound partial/final results, glossary; optional local TTS with interruption. | Real accents, English/Hindi/mixed speech, 10 simultaneous captures; measure transcript and command accuracy, p95 finalization, false interpretation, resource use. |
| F07 | Context and command interpretation: deterministic grammar first; bounded schema-only model fallback for ambiguity; versioned context and compact task-scoped facts. Never let a transcript act as authorization. | Gold command corpus, multilingual scope, stale selection, malformed schema and adversarial instructions; no execution with ambiguous scope. |
| F08 | Orchestration: planner creates typed, bounded job DAG; specialist workers for media prep, candidate proposals, geometry/review packaging, verification and status; timeouts, budgets, no arbitrary shell/network. | Deterministic replay, timeout and malformed tool output tests; agent cannot change scope or directly write CVAT. |
| F09 | Model integration: licensed checkpoints behind existing interfaces; compare real detector/segmenter/tracker with deterministic baseline on frozen inspection datasets; model registry and output provenance. | Real checkpoint digests, split manifest, modality-specific metrics and human review-time study; no stub counted as real inference. |
| F10 | Durable scheduler: PostgreSQL job ledger/outbox, priority + fairness, idempotency, leases with fencing, progress and checkpoint manifests. Cap ten active fresh suggestion requests, preserve bulk progress, bounded queues and cancellation. | Parallel jobs, duplicate dispatch, worker restart, expired lease, disconnect and overload tests; no job or review decision lost. |
| F11 | GPU isolation: one independent worker per GPU initially, prewarm validated profiles, batch compatible stateless work, sequence affinity for stateful tasks; VRAM admission + measured headroom. | 1/2-GPU benchmarks with real workload, report VRAM, latency, throughput and correct sequence state; zero accepted-load OOM. |
| F12 | Review: overlays/candidate diffs, per-proposal accept/reject/edit, explain scope and show verification status, retain raw media; no changes before explicit approval. | Annotator usability trial; stale decision invalidation, protected shape tests, cancel transitions and review provenance. |
| F13 | CVAT mutation: supported edition/version adapter; single-writer lease, intent, idempotency, readback and reconciliation, conflict-aware undo. | Real disposable task write/readback/undo, concurrent human edits, partial response and lost response; zero silent or duplicate changes. |
| F14 | Operations: role-scoped dashboards for queue age, resources, latency, quality, audit, health and alerts; encrypted backups and offline restore. | Failure drills, disk-pressure, unavailable model/ASR, network loss, clean-host recovery and measured RPO/RTO. |
| F15 | Release supply chain: signed versioned manifests for OS prerequisites, containers, wheelhouse, runtime, model weights, license inventory, signed desktop installer and migration/rollback. | Tamper rejection, clean install with outbound blocked, no runtime downloads, version compatibility and rollback rehearsal. |
| F16 | Acceptance: staged 1/10/20/40 seats, 10 concurrent fresh requesters, concurrent bulk jobs, eight-hour pilot, one-worker fault case. | Raw percentile distributions, capacity curves, resource and quality scorecards, operator go/no-go. |

## Hardware and service placement

See `docs/server-capacity-plan.md`. Two EPYC 9454 CPUs, 768 GB RAM, 2 x 96 GB Blackwell Server Edition GPUs (third optional), 12 TB quoted storage and 960 GB NVMe. Confirm RAID, usable capacity, NIC and chassis. Start with one short-job lane and one bulk/overflow lane; profiles may be replicated. Do not design around combined VRAM or require NVLink. A third GPU is gated by measured queue pressure, not seat count. Reserve 16 GB per GPU provisionally. CPU speech, control, geometry and database get protected resource limits; benchmark NUMA placement. Use bounded media staging and separate original/media, derived, database and backup lifecycles; restore copies must leave the host. Single host is not HA. Do not claim a GPU service rate before the target host exists.

Scheduler: weighted fair priority lanes; preview capacity first, minimum bulk progress; admission based on frame count, resolution, model profile and estimated memory/I/O cost. Batch only compatible calls within isolation boundaries. Checkpoint video windows, preserve sequence affinity and version inputs for caches. Benchmark mixed workloads rather than assuming GPU utilization equals user throughput. If a job cannot be admitted, return explicit queue/backpressure status instead of silently lowering quality.

## Voice and agent behavior

Local states: `OFF -> ARMED -> LISTENING -> TRANSCRIBING -> INTERPRETING -> WORKING -> REVIEW -> VERIFIED / FAILED / CANCELLED`. This ladder is implemented and tested in `sentinel/ui/voice_command.py`. Capture can be stopped in any state; server cancellation is distinct from local mute and must be acknowledged. On server loss, typed/manual CVAT may remain available if CVAT itself is reachable; report degraded state. A wake word is not identity. No microphone audio leaves the workstation before activation; STT runs on the server. Raw audio is off by default for durable retention; opt-in diagnostics require policy. No cloud STT/TTS.

Speech deployment: transfer an offline verified model directory and pinned faster-whisper/CTranslate2 runtime to the server. Instantiate from an absolute local path with `device=cpu`, `compute_type=int8`. No model-hub network access at runtime. The desktop installer bundles only licensed keyword/VAD artifacts. openWakeWord's official pretrained weights are CC BY-NC-SA 4.0: do not redistribute in an enterprise release without suitable rights. Benchmark English/Hindi/mixed commands rather than promise perfect recognition. Never auto-confirm a write via wake phrase, nearby speech or TTS echo.

Server plan schema includes actor/session, task/job, frame interval, ontology/revision digest, permitted action, model/profile digest, guardrails, max resource/time budget and review requirement. Resolve scope server-side, not from untrusted client or transcripts. Context uses a bounded snapshot, selected region only if permitted, recent job references and validated facts, not an ever-growing transcript. Deterministic routing first; an appropriately sized optional VLM only when needed, with schema-constrained output. Untrusted media/content is data, not instructions. No unrestricted shell or dynamic tool creation.

## Proposed release gates (not measured)

| Gate | Initial target |
| --- | --- |
| Interactive UI | p95 < 2 s for defined common actions at 40 active seats; measure login, frame navigation, review separately. |
| Voice | p95 wake feedback < 500 ms locally; p95 final transcript < 2 s after end of a <=10 s command at ten concurrent captures (target, not guaranteed); >=95% correct structured scopes/actions on a frozen corpus; ambiguous cases clarify rather than guess. |
| Short preview | p95 < 10 s from admission for a defined short request (initial candidate: one <=1080p image and bounded candidate count); queue wait reported separately. Bulk completion estimated, not promised. |
| Quality | Locked split by site/sequence; report P/R/F1, mask IoU, ID consistency and human review seconds individually by condition. Agree minimum thresholds with the annotation owner before test; no misleading aggregate pass. |
| Writes | Zero unapproved, cross-task, duplicate or silently unreconciled writes in acceptance and fault suite. |
| Security | Zero successful unauthorized scope changes or cloud egress in isolated release test; no plaintext secrets or ambient audio upload. |
| Capacity and recovery | 40 user sessions + 10 fresh requesters + bulk for 8 h; queue stable at approved arrival rate, no OOM, usable CVAT, documented degraded behavior on worker failure and measured restore. |
| Release | Successful clean offline install, upgrade and rollback, signed digests, license approval, no unresolved critical/high release-blocking defect. |

Record p50/p95/p99 and worst-case results, workload descriptors, quality per condition, server and client digests, failure evidence and human review speed. If a target is missed, revise the design or explicitly narrow the admitted workload with owner approval. Never silently relabel a failed gate as pass.

## Sequence and commitment

Estimated five engineering weeks from access to complete source, representative data, licensed artifacts, CVAT and target server; workload/approval delays may extend. Not a promise of delivery date.

- **Week 1** F01-F03: integration baseline, offline host and supported CVAT contract, disposable end-to-end write proof before any production task.
- **Week 2** F04-F07: installer vertical slice, local wake, server speech, contextual typed and voice command; no write without human approval.
- **Week 3** F08-F13: durable job runtime, real model integration, independent GPU lanes, review and guarded writes. Functional proof per feature.
- **Week 4** F09-F11/F14: quality qualification, tuning, full load and recovery tests. Decide on GPU 3 from data.
- **Week 5** F15-F16: signed release, install/upgrade/rollback, security/quality/capacity acceptance and restricted pilot rollout 5 -> 15 -> 40 seats only after gates.

Each package gets a tracked issue/checklist, test fixture, failure path, artifact/evidence and a small reviewed commit. Report merged/implemented/verified/blocked separately. Do not waive a gate for a milestone. Roll back using previous pinned package versions and a tested DB migration/restore plan. Runtime training, model downloads and production schema changes cannot compete unbounded with live users. Schedule model qualification outside the shift; never change a model version under an in-flight job.

## Required next inputs

- Exact Sentinel revision/archive (resolved here: `0e45588` on `feat/sentinel-harness`).
- Windows versions and desktop specs.
- CVAT edition/version and test credentials or an approved disposable environment.
- Server access and vendor storage/network details.
- Licensed sample datasets/reference annotations and audio/privacy policy.
- Annotation owners for quality and operational gates.

Wake phrase and numerical targets above are provisional. Do not represent the documented plan as implemented software.

## Primary references

- https://github.com/SYSTRAN/faster-whisper
- https://huggingface.co/davidscripka/openwakeword/blob/main/README.md
- https://docs.nvidia.com/deeplearning/triton-inference-server/user-guide/docs/user_guide/batcher.html
- https://www.nvidia.com/en-in/data-center/rtx-pro-6000-blackwell-server-edition/