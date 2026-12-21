# CVAT-Harness — Phase 0 enterprise engineering baseline

Date: 2026-12-20. Status: audited baseline; implementation/release gates remain open.
Audited source: `feat/sentinel-harness` at `79c6a839455d99dd590d7b86af5e3595c2cc91027154d7dfa82a7d4a3aff429b`. Open integration PR #6; main observed at `0d80a214abd151609b1137f492d0083278034e6da19d74c17799c7457aeb03e7`. This document is a proposed canonical baseline implementing the user's confirmed decisions; older plans are historical where they conflict. No product deployment, CVAT write, cloud resource creation, or safety-critical refactor is authorized by this audit.

## Product and invariants
Human-supervised, voice-driven Windows 11 CVAT annotation intelligence assistant. Accuracy, completeness and truthful uncertainty take priority over throughput. Agents may inspect, analyze and prepare drafts; no annotation change (including deletion/undo) without a reviewed exact scope, authenticated human verbal confirmation AND deliberate on-screen confirmation. Voice and planner outputs alone are not authority. Existing human work is protected. Never report verification without independent readback; unresolved effects fail closed. No mandatory CVAT host/credentials for desktop use; without an authorized GPU server, retain local basic screen inspection, local voice and manual assistance, disable advanced inference. Central on-prem GPU inference only in enterprise production. AWS development with explicitly authorized non-sensitive data only; no customer imagery, credentials or implicit external fallback. All five modalities must individually qualify before full pilot release.

## Evidence provenance and CI
- [Latest Harness verification run](https://github.com/Kshitij-Tripathi87/CVAT-Harness/actions/runs/50583387698), dated 2026-12-20, PR merge commit d473451a99242be2e7aad2bf0cca34ed597cc29a528196bec88d9fd93737ec2b. CPU dependency installation and pip check succeeded; Ruff failed F401 (unused time imports in sentinel/runtime/aws/worker_entrypoint.py:15 and sentinel/runtime/poller.py:5); pytest, unittest, synthetic baseline, harness and sandbox skipped. No test pass count is established for this head. Earlier 200 Sentinel fixture tests in docs/workflow-evidence.md and 294 pytest historical CI claim in PR #6 are not current results. Two unused imports are removed in this baseline branch only; no runtime logic change intended.
- [Windows build workflow](https://github.com/Kshitij-Tripathi87/CVAT-Harness/actions/runs/50583383069) succeeded for audited head; not physical Windows/microphone, autonomous screen capture or install acceptance.
- docs/live-verification.md documents real disposable single-operator Community 2.42.0 smoke/track/readback/rollback tests, not shared enterprise concurrency or current-head qualification.
- docs/evidence/solar-12class.md reports historical real-data image classification: 69.0% clean accuracy, macro F1 0.469; degradation 64.9% and 0.386; correlated crops may span splits. Review-only; NOT detection/segmentation/tracking or pilot-quality evidence.
- reports/public-data/hit-uav/README.md records no completed metrics. The pinned tree has no experiments/hit_uav directory despite README references; resolve stale documentation/reproducibility.
- No local checkout supplied; source inspection via authenticated GitHub connector and CI logs, not a local test execution. No GPU, model weights, physical device, live CVAT or enterprise data was exercised in this audit.

## Traceability (user-confirmed decisions 1–32)
| ID | Requirement | Existing leverage | Qualification/gap |
|---|---|---|---|
| 01 | All annotation capabilities, accuracy first | vision pipeline, SAM tools, geometry | real per-task geometry/coverage benchmarks |
| 02 | Unseen and fine-grained classes | context/compiler/catalog | explicit unknown state, review and ontology promotion |
| 03 | Intelligent general/specialist routing | catalog capability probing | modality/model registry and measured routing |
| 04 | Project-specific occlusion rules | tracker and schemas | approve rule profile and test visible/hidden semantics |
| 05 | Disagreement -> alternatives/review | critic, triage | calibrated alternatives and independent review |
| 06 | Versioned org knowledge, admin promotion | catalog/context | durable scoped promotion/rollback, regression gate |
| 07 | Central orchestrator + specialist agents | catalog/loop, StageWorker | integrated authenticated scheduler, bounded tools |
| 08 | Prepare drafts only before confirmation | workflow, commit isolation | enforce across every adapter/undo |
| 09 | Screen, CVAT state, guidelines when authorized | extension, context | true desktop capture, identity and revision |
| 10 | Background work, progress and cancel | ledger, inspection runner | durable cancel and hard-stop/reconciliation |
| 11 | RGB, thermal, SAR, LiDAR, acoustic | RGB/thermal fixtures and records | remaining modality-specific contracts and real qualification |
| 12 | Modality preprocessing/multi-scale quality | preprocess, geometry, thermal copy | loss-aware transforms and independent coverage tests |
| 13 | Validate/convert/quarantine malformed data | dataset admission | typed format validators, resource limits |
| 14 | Enforce license segregation | dataset manifests, require_activity | end-to-end gate per dataset/asset and action |
| 15 | Exact reviewed batch, revision, expiry | approval ledger | mandatory current revision, batch/session/actor binding |
| 16 | Verbal plus deliberate on-screen confirmation | voice state, preview confirmation | authenticated dual evidence; no planner or voice-only authority |
| 17 | Preserve concurrent human edits | stale revision checks | live concurrency/CAS or exclusive scope, no shared writes until proven |
| 18 | Conflict-aware targeted undo | MutationService.undo | fresh dual authorization + field-complete compare, race protection |
| 19 | Production central on-prem GPU only | local worker/AWS adapters | deployment policy, internal model gateway, deny egress |
| 20 | No CVAT credentials desktop, supervised UI | browser extension, companion | safe standalone behavior; UI writes gated by capability |
| 21 | Windows 11 first | successful build workflow | signed installer, real-machine validation |
| 22 | Local/approved speech with offline | inspection speech routes | offline availability and provider/data policy |
| 23 | Signed versioned offline update/rollback | deployment docs, build scripts | signed actual artifacts, SBOM, reproducible rollback |
| 24 | Per-class/modality/size + tracking/uncertainty | eval, assignment, manifest | independent held-out stratified scorecards |
| 25 | Blind manual/model/CVAT comparison | baseline and synthetic eval | reviewed real reference data, labor measurement, leakage protection |
| 26 | 30–40 concurrent users | portable stages, DB/outbox/leases | load profile, queue fairness, GPU/latency measurement |
| 27 | Fail closed writes, readonly recovery | ledger, writeback | eliminate bypass, crash and uncertain-undo gates |
| 28 | Full qualification before release | workflow, historical evidence | end-to-end, failure injection, security, acceptance |
| 29 | Cloud authorized non-sensitive development only | demo fixture cloud planner | policy enforced for every payload including audio |
| 30 | BOTH verbal and deliberate HUD authorization | preview-only panel | bind same batch, revision, actor, nonce and expiry |
| 31 | Disconnected desktop basic inspection/voice, no advanced inference | tray and local speech components | disconnected functional acceptance, no cloud fallback |
| 32 | staged modality qualification, all five pass before pilot | dataset admission/eval | five separate go/no-go reports |

## Highest-priority findings (not fixed by this documentation)
| ID | Severity | Observed code/evidence | Required acceptance |
|---|---|---|---|
| P0-01 | Blocker | Current CI stops on two F401 imports | Remove imports only; pinned-head full lint, fixture tests, root tests and sandbox rerun. |
| P0-02 | Critical write gate | sentinel/core/writeback.py:88–114 accepts current_revision=None and skips comparison; tests/test_writeback.py invokes it without revision. Workflow caller supplies revision but service itself does not require it. | All mutation entry points reject missing/stale live revision; revision obtained from trusted adapter, not model/client assertion. Test omitted, stale, changed-after-approval and shared concurrency. |
| P0-03 | Critical write gate | MutationService.approve and Ledger.approve store proposal digest/revision/nonce/expiry; code does not establish both human confirmation events, exact batch/actor/device authorization. | Introduce authenticated batch approval contract; two deliberate confirmation events same immutable reviewed batch, expiry and one-use nonce; reject replay, mismatch, speech-only, click-only, changed scope and wrong user. Retain current digest/expiry protections. |
| P0-04 | Critical write gate | MutationService.undo directly calls delete_shapes after read; _matches compares label/type/frame/points/attrs, not all flags/metadata (e.g. occluded/outside); read-then-delete race and independent undo approval not evidenced. | fresh authorization for exact inverse, full normalized semantic comparison incl flags/metadata, ownership and protected concurrent edits, uncertainty journal and readback. If atomic/quiescent scope cannot be demonstrated, proposal-only. |
| P0-05 | High | Approval consumption uses per-row transactions; commit consumes before intent, then dispatches. Crash/replay and batch atomic admission need proof. | Atomically claim exact batch and persist intent before side effect; crash at every boundary, no duplicate/partial unauthorized write, unknown outcomes block project/task scope. |
| P0-06 | High | sentinel/runtime/worker.py:57–58,167–168 checks timeout after handler returns. | supervisor-controlled hard stop, heartbeat/fencing, bounded restart; no stale publish. |
| P0-07 | High | sentinel/vlm/provider.py VlmConfig uses string prefix loopback test and urllib request; internal centrally hosted model access not implemented there. | Parse/validate origin, allowlist internal TLS/model identities, enforce redirects/egress policy; probe exact capability/model digest; reject unapproved or unavailable routes. No implicit cloud fallback. |
| P0-08 | High | inspection/cube/windows/Companion.cs stores token in registry and only supports loopback; hotkey callbacks update tray status; extension preview requires CVAT tab. No general screen-capture/offline behavior proven. | Credential vault/DPAPI or approved equivalent; real Windows 11 screen capture excluding HUD, local voice/offline, approved TLS server pairing; lock/mute and no unauthorized capture/upload. |
| P0-09 | High | inspection/cube/worker.py has configured optional cloud speech and fixed public-cube planner guard; UI provider selection is not an organization deployment policy. | Deny external cloud routes in enterprise profile; enforce explicit per-data authorization in development, including audio/text/images. Negative egress tests. |
| P0-10 | High | Worker deployment doc references deploy/worker-cpu.Dockerfile and worker-gpu.Dockerfile not present in pinned tree; current AWS adapters not deployed. | reconcile release packaging with repository, signed complete offline install, migration/no-egress/rollback. |
| P0-11 | High | Classification experiment not pilot quality; SAM fake predictors, no current real GPU qualification; no completed HIT-UAV record. | independently labeled held-out dataset per modality, real model runs, baselines, uncertainty and failure taxonomy; no unsupported quality claim. |
| P0-12 | High | Current bridge/support historical real Community sandbox only. | target Enterprise version capability matrix: job access, geometry types, frame/coordinate mapping, revision, safe partial write, rollback, shared concurrency; user-authorized disposable test only. |

## Architecture contracts and phased handoff
Use existing sentinel agent catalog, typed ToolRegistry, StageStore/ArtifactStore and separate mutation service rather than parallel rewrites. Preserve client/cloud/on-prem stable typed contracts. Define deployment profile (development_cloud vs production_onprem vs disconnected_desktop), mandatory capability/identity probing, scoped job/task/ontology/model/preprocess versions and artifact digests. Use server-side approved model adapters (LLM, VLM, specialist vision) with no credentials or unrestricted tool execution in model prompts. Production worker resource limits, lane scheduling and per-user fairness are measured, not assumed. Store project data and metadata independently of cloud provider; portable signed container/model packages, internal endpoint registration and backup/restore. Stage 2D/3D/acoustic mappings independently. No model self-training or globally promoted knowledge without human review and regression.

Phase 0 completion = requirements and findings reviewed, full pinned-head CI green, target capability/qualification inputs available or explicitly blocked; not synonymous with release. Phase 1 priority: CI restoration, dual-approval batch contract and fail-closed mutation entrypoint tests; model gateway and hard worker supervision in read-only/draft paths. Phase 2 real RGB perception and geometry evaluated vs held-out baseline. Phase 3 temporal quality. Phase 4 thermal/SAR/LiDAR/acoustic staged qualification. Phase 5 genuine Windows HUD + voice. Phase 6 protected live write and undo qualification (read-only otherwise). Phase 7 30–40 annotator load, signed offline migration and rollback. Phase 8 full five-modality supervised acceptance and independent security assessment. Each phase: tests, artifact/provenance, reproducible commands and limitations. No production CVAT write until all write-specific gates pass.

## Inputs still required
Exact deployed CVAT Enterprise version, authorized disposable test target and permission owner; actual server GPU/driver/CUDA, host memory/storage and network topology; licensed model weights and approved modality datasets with reviewed annotation guidelines/reference labels; enterprise identity/security owner; workload distribution and latency/quality objectives. Do not request secrets in chat or use production customer datasets for cloud tests. Earlier hardware and benchmark targets remain proposed, not measured.

## Source references (pinned tree)
- [Source commit](https://github.com/Kshitij-Tripathi87/CVAT-Harness/tree/79c6a839455d99dd590d7b86af5e3595c2cc91027154d7dfa82a7d4a3aff429b)
- [PR #6](https://github.com/Kshitij-Tripathi87/CVAT-Harness/pull/6)
- `sentinel/core/{writeback,ledger}.py`, `sentinel/tests/test_writeback.py`, `sentinel/ui/voice_command.py`, `sentinel/agent/{workflow,catalog}.py`, `sentinel/runtime/{contracts,worker}.py`, `sentinel/vlm/provider.py`, `sentinel/datasets/admission.py`, `inspection/cube/{worker.py,extension/panel.js,windows/Companion.cs}`, `docs/{workflow-evidence,live-verification,worker-runtime-deployment}.md`, `docs/evidence/solar-12class.md`, `.github/workflows/phase0.yml`.
