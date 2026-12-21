# CVAT-Harness — portable agent runtime and deployment PRD
19 December 2026 | cloud-first, on-prem second | public industrial inspection pilot

## Goal
One installable Windows HUD, one portable backend, interchangeable perception,
speech and reasoning adapters. The backend provides bounded, multi-step
annotation of authorized images and videos, with original-pixel masks, tight
boxes, polygon proposals and stable provisional identities. Cloud proves the
release; offline on-prem installation reuses the exact approved artifact.
No workstation GPU, local training, or model download at runtime. Guardrails
and release acceptance are never optional; local model training is optional.

## Baseline vs gap
The Sentinel branch has typed commands, geometry, tracker and safety ledger,
factory qualification, voice controller and a read-only cube experiment.
The 43 inspection tests and 0.960 box IoU on five cube reference frames do not
qualify real SAM3, general vision, speech, or enterprise throughput. The branch also contains a pinned SAM3 image/SAM3.1 video adapter; reuse it. A
prior offline image evaluation spike exists in a separate checkout, not a deployed service.
Keep the cube job as a regression, not as the general worker. Use the existing
workflow and factory rather than replacing their approval or identity rules.

## Architecture
```mermaid
flowchart TD
 H["Installed HUD / local STT"] --> G["Authenticated Harness API"]
 G --> O["Portable orchestrator"]
 O --> P["Planner: rules / LLM"]
 O --> J["Durable jobs + lease"]
 J --> W["GPU worker pools"]
 W --> V["SAM3 / vision adapters"]
 W --> T["Tracking and geometry"]
 W --> R["Independent review"]
 R --> A["Preview and approval"]
 A --> C["Existing CVAT mutation gate"]
 C --> Q["Readback + audit"]
```
No MCP server is needed. Internal Python interfaces are the authority; the
planner proposes typed requests, never imports Python or chooses network
destinations. Service-to-service RPC carries only validated contracts and opaque
resource handles. A GPU worker is not an LLM agent, and does not need an LLM.

## Capability definitions and ownership
| Agent | Input | Internal tools / outputs | Explicit exclusions |
|---|---|---|---|
| Voice | Final transcript + current selection | STT, language route, TTS, command event | No approval, background recording or credentials |
| Director | Authorized context and command | resolve intent, ask specific question, qualify recipe | Cannot invent tools, change job or issue shell commands |
| Context/perception | Job ID, frame manifest | read authorized frame/label, scan, optional VLM describe | No arbitrary desktop capture or unapproved external data |
| Segmentation | Approved label/seed, frame pixels | SAM3 image/video adapter, mask proposal | No CVAT token, no writes |
| Temporal tracking | Masks and ordered frames | link IDs, gap and ambiguity review | No unsupported visibility or re-ID claims |
| Geometry | Binary mask | exact RLE, half-open box, polygon fidelity test | No fill-in of unseen pixels |
| Reviewer | Proposal, provenance, gold where available | geometry checks, coverage, identity consistency, abstention | Cannot approve its own work |
| Commit service | Authenticated approval + base revision | existing mutation, readback, undo | No writes on unqualified concurrency or stale state |
| Factory | Proposed declarative recipe | existing qualify and bounded replica decision | No self-generated executable code or IAM changes |

Recipes carry version, model and code digests, schema, limits, source
classification, allowed labels, tool IDs and validator identity. A capability
is enabled only if its backend and qualification evidence are present.
Different modes: structured command + SAM3 (no VLM); text LLM + SAM3; optional
VLM for independent scene descriptions/class ambiguity. SAM3 is concept
prompted segmentation, not a conversational scene reasoner. In no-VLM mode
describe is limited to observable metadata and detections; unknowns abstain.

## Execution lifecycle
1. Resolve signed-in CVAT job, frame range, labels and current revision using
   supported adapter; deny mismatched or unknown context. Screenshot remains
   local by default. Use original CVAT pixels from authorized source.
2. Finalized text or voice -> deterministic grammar -> optional LLM intent
   compiler -> clarification or immutable TaskSpec. Confirm scope.
3. Build manifest (frame indices, raw dimensions, SHA256, license/permission,
   approved taxonomy), reserve work and GPU quota, store input digest.
4. First pass: decode/check every frame; record gaps and raw geometry.
5. Second pass: perform segmentation/tracking from seed or approved concept.
   Preserve identities and visible masks, never infer fully hidden geometry.
   Save evidence after each frame/chunk. For 2,000+ frames use bounded windows,
   overlap and explicit re-ID validation; do not reset IDs silently.
6. Derive box and exact RLE from the same mask. Polygon is optional; if holes,
   disconnected components or rasterization error exceed limit, retain mask and
   flag polygon review. Confidence is not measured IoU.
7. Reviewer checks coverage, geometry, ID gaps, drift, duplicates and class
   ambiguity. Zero objects is unresolved without independent coverage.
8. Return preview and review queue. Only existing commit gate may mutate
   CVAT, with revision-bound, one-use explicit approval and readback.
9. Resume securely: job and artifact digests pinned, worker leases fenced,
   cancellation acknowledged; replay from last qualified checkpoint. If a
   temporal model cannot serialize state, recompute from seed and compare
   past results; on divergent output hold for review, do not overwrite.

## Full-stack deployment
Cloud pilot (AWS Mumbai subject to quotas/availability):
- Windows per-user client uses TLS and authenticated worker gateway; no GPU.
  Local STT preferred; cloud STT/TTS only opt-in on approved public material.
- Bedrock Nova Lite and AgentCore for optional director/clarification only;
  model output goes to local typed validator. CPU runtime is not GPU inference.
- Portable Linux x86_64 CUDA worker container, single short-lived EC2 GPU
  instance (e.g. available G-family) only if quota, checkpoint authorization
  and confirmed budget permit. AgentCore Instances GPU is an alternate later,
  not a requirement. No always-on EKS, RDS, NAT or GPU for the ₹1,000 pilot.
- Dedicated least-privilege roles: gateway invoke runtime, worker read
  approved inputs/write its result prefix, reviewer read only, commit service
  CVAT credentials only. Private object storage, signed access, encrypted
  journal. No public worker binding. Start with SSH tunnel/TLS and single
  operator; production gateway handles local auth and per-job authorization.
- Build/test image once, pin dependency versions + upstream SAM3 commit +
  official licensed checkpoint SHA, publish SBOM, scan and sign; no credentials
  or weights committed to GitHub. Container/weights on controlled registries.
- Cloud test public inspection only: exact scope and labels, smoke and held-out
  gold masks/IDs, two stop/restart tests, 2k frame endurance and concurrent load
  later. Record spend and delete resources. AWS alerts are not hard caps;
  reserve instance maximum runtime + storage + tax before starting; terminate
  automatically, then verify teardown. No AWS spend from this slice.

On-prem (target 2x EPYC 9454 / 768 GB RAM / 2–3 RTX PRO 6000 Blackwell GPUs):
- Import approved OCI archive, checkpoint and tokenizer bundle, SHA manifest,
  SBOM, release evidence and installer via controlled transfer. No Bedrock
  dependency; no network egress. Use same worker contract and image where
  CUDA driver and target architecture qualify.
- Kubernetes with internal registry, NVIDIA device plugin, resource limits,
  PVCs, PostgreSQL durable control plane; Redis optional for ephemeral events
  only. Local accounts, enterprise TLS, project ACLs. Client connects to
  internal server only; app installers never carry model weights or API keys.
- One model process per GPU, independent replicas, no NVLink dependency;
  optional vLLM text planner on dedicated GPU once capacity is measured.
  Start with one active video session per GPU; cap concurrency and sequence
  length by measured peaks. Do not promise 40 concurrent GPU jobs; multiplex
  30–40 connected annotators via priority/fair queue and cancellation.
- Local mode does inference only; pretrained models and cloud-qualified
  release bundle require no local training. Re-run smoke, security checks,
  model digest, CVAT compatibility and hardware capacity locally before
  accepting production workload. Guardrails stay on offline.

## Implementation gates
| Gate | Deliverable | Exit criteria |
|---|---|---|
| P1 | Typed internal tools and portable worker | Direct functions, scoped manifest and safe read-only output, fixture tests |
| P2 | Real SAM3 & seeded video propagation | Approved weights + CUDA, no stand-ins; gold masks + IDs, restart equivalence |
| P3 | Durable runner/API and HUD bridge | Owner auth, leases, stop/restart; progress + per-frame preview; no writes |
| P4 | Vision & voice routing | Rules-only works offline; optional Bedrock/vLLM/VLM; real English/Hindi/mixed tests |
| P5 | Evaluation and approvals | Held-out sequence splits; measured quality, human review, qualified CVAT write/readback/undo |
| P6 | Cloud deployment | IAM, budget, actual run receipt, spend and teardown; sealed image |
| P7 | On-prem installation | Offline import, GPU smoke, multi-user load, network/ACL checks and pilot signoff |

### Evaluation and safety
Use civilian inspection videos (tabletop components, solar panels, industrial
parts), source terms confirmed. Cover clear/degraded/low-light/seasonal cases
where labels exist, keep held-out clips disjoint. Report matched mask IoU,
boundary F1, recall, precision, ID switches, continuity, unmatched gaps,
polygon raster IoU, p50/p95 queue and frame latency, peak RAM/VRAM, cost/hour.
Report unscored metrics as unknown. Do not mark prototype enterprise-ready
from fixture results. Never test on restricted imagery in cloud.

## First implementation slice
A portable SAM3 video adapter and read-only worker, using explicit manifest,
pinned checkpoint, direct tools, source hash validation, original pixel
geometry, conservative polygon output, model-native provisional track IDs,
and per-frame JSON evidence. No new CVAT mutation route; no automatic model
download. A bounded single concept and short clip are qualified structurally
first. Seeded tracking, production queue/API, runtime deployment and actual
model qualification are separate gates. Test doubles only prove contracts.

## Worker entry point and evidence
`sentinel/agent/portable_worker.py` accepts a local administrator-prepared
manifest and a direct tool request containing only a registered tool name and
the approved concept. No HTTP listener or CVAT mutation capability is added
in P1. `sentinel/vision/portable_sam3.py` reuses the existing branch
`Sam3Backend` (SAM3 image / SAM3.1 video), rather than overwriting it. It loads
only an authorized local video checkpoint and requires exactly one exposed CUDA GPU.
Pin verifies SHA, source revision and licence receipt; these assertions must be
checked against the release manifest and approved upstream source before loading.

Manifest v1 (example; replace the SHA with the actual digest):
```json
{
  "version": 1,
  "job": "cube-public",
  "label": "printed cube",
  "source_policy": "approved_public_inspection",
  "frames": [{"file": "000000.jpg", "sha256": "<64 lowercase hex characters>"}]
}
```
Place the manifest alongside approved JPEG frames. Preserve originals separately
and record any conversion; the initial worker accepts only normalized JPEG
orientation and uniform dimensions. Source policy is an administrator assertion,
not a license verifier; do not accept manifests from untrusted clients.
Frame cap 300, per-frame cap 1080p, total pixel budget 125M, max 16 objects/frame.
Install the licensed, reviewed SAM3 release and compatible PyTorch/CUDA
in a GPU-only environment first, with weights mounted read-only. Set offline
network policy (the adapter supplies a local checkpoint; OS isolation is
responsible for preventing dependency downloads).

```bash
CUDA_VISIBLE_DEVICES=0 python -m sentinel.agent.portable_worker \
  --manifest /approved/cube/manifest.json \
  --journal /runs/cube.sqlite3 \
  --checkpoint /models/sam3.pt --sha256 ACTUAL_APPROVED_DIGEST \
  --source-revision ACTUAL_UPSTREAM_COMMIT --licence-receipt APPROVED_RECEIPT \
  --authorized --label 'printed cube'
```
Send SIGINT/SIGTERM to request stop at a frame boundary; rerun same command
to replay the prefix. A local file lock excludes concurrent writers on one
Linux host. SQLite journals are single-host only; do not share them between pods.
Inspect the portable_frames table for per-frame JSON. Its row-major RLE is
an internal format, not CVAT's wire format. The commit service is deliberately
not wired. A preview_ready receipt means the model returned every frame, not
that coverage or identity accuracy is verified. A model with divergent replay
is held for reconciliation. Long CUDA calls require an external watchdog.

Local test run: 55 passed (43 previous cube tests + 12 portable worker tests).
Fixture tests cover existing backend adapter request/response and close, source digest, invalid
tools and labels, exact RLE, polygon holes, empty output, frame ordering,
exclusive lock, pause/replay, divergent replay and checkpoint digest.
Actual public cube source preflight: all 16 JPEG derivatives verified, 640x480.
This was not inference. SAM3 package/approved weights/CUDA GPU were unavailable;
no live SAM3 score, no cloud GPU deployment, no actual AWS call or charge.
No HUD integration yet. Next: GPU qualification with pinned SDK version and
checkpoint, seeded mode, full-frame evaluation and the durable API bridge.
