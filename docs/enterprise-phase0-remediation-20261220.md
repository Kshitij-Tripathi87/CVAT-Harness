# CVAT-Harness Phase 0 remediation and verification
Date: 2026-12-20. Basis: audited commit 3ecc718ef593c219a59bfbd2951957aa5fa5fb1b9b3907de1b4dc0f1af8a578b.
Decision: **NOT RELEASED / Phase 1 entry not approved.** This correction is a gated engineering candidate, not a production qualification.

## Changes
- The service now issues an immutable persisted review, bearing a random short verbal challenge, a digest of the exact operation, proposal batch, target, revision, authenticated actor/device/session and expiry. It requires matching verbal then deliberate screen confirmations. Cancelled, expired, wrong-principal, changed, partial and replayed reviews fail closed. The internal confirmation methods assume a trusted authenticated UI/speech ingress; they are not planner tools or live HTTP endpoints. Physical microphone/HUD event provenance and per-job permissions still need live integration.
- A SQLite BEGIN IMMEDIATE transaction validates the entire staged batch, consumes approval, marks every item unreconciled and records intent before dispatch. Scope-level fences hold after crash or receipt failure and block other sessions. The adapter must implement a *qualified* atomic revision-conditioned mutation; a read-then-unconditional write is insufficient. Default Community, Online and Enterprise adapters advertise no write capability. The only conditional adapter in this revision is a test fixture. The historical isolated CVAT spike scripts are test tools, not the production commit service.
- Only exact rectangle/polygon additions are admitted by this service. Unsupported modalities/geometry representations remain draft-only. Before dispatch, read original-frame dimensions, validate geometry, current labels and fresh annotation revision. Readback validates stable unique new IDs, requested semantics and no unrelated changes. The actual server's field normalization and server-side concurrency must be qualified.
- An independently authorized inverse review is required for undo; the whole recorded server shape is compared with its current state, including human changes to flags, source, grouping, rotation and other metadata. Conditional delete and independent readback are mandatory; absent or changed shapes are preserved. Uncertain writes/undos remain fenced. A read-only reconciliation report is available; a generic unverified conflict-clear call is disabled.
- Removed legacy auto-authorization permission and single-step CommitGate authority. The old ledger API remains for historical fixtures, not mutation authorization.
- External process watchdog covers initialization and stage handler deadlines; production launch uses `python -m sentinel.runtime.supervisor local|aws`. Expiration terminates the worker; lease expiry and fencing prevent stale completion. Actual CUDA hang and orchestrator restart/recovery still need validation.
- VLM configuration parses exact URL/origin, disables redirects and ambient proxies, permits default loopback or administrator-allowlisted internal HTTPS endpoint with pinned model identity, and probes its model list. Model server must expose approved SHA-256 metadata for remote configuration. Network allowlisting and identity are deployment prerequisites; no live model endpoint was tested.
- Deployment profiles default to on-prem; optional external speech/text routes are blocked unless development_cloud and exact bytes are on an administrator-approved non-sensitive digest inventory. AWS worker launch requires that development profile. Disconnected desktop profile denies its GPU worker launch. Actual host egress, AWS artifact provenance/admission and connected clients remain to be verified. The browser smoke policy fixture is isolated to the test harness; no cloud API call is made by that fixture.
- Windows tray no longer persists unused worker credentials; it removes the legacy registry value. Fixed malformed extension manifest and restricted message routing to the exact configured CVAT job URL pattern. This retains the read-only active-tab prototype, not a qualified arbitrary-window native HUD. Windows install, microphone, capture exclusion and upgrade/migration have not been executed here.
- Added CPU/GPU worker Dockerfile sources for digest-pinned bases, offline hash-locked dependency wheelhouse, externally approved SAM3 wheel hash, non-root runtime and supervisor. Signed release locks/models/OCI images, actual builds and rollback are not supplied by the templates. Corrected stale README training claims; no real HIT-UAV metrics or weights invented.
- CI expanded to all available Python test directories, extension syntax/manifest checks, audit/feature branches; fixed existing single-stage concurrency validation, Python package discovery collision, ambient proxy failure, prior lint imports. Windows build branch triggers expanded. No change to sandbox write tests or removal of real PostgreSQL service.

## Local verification (isolated clean Python 3.12 venv)
All 250 git blobs in exact audit tree were downloaded via authenticated connector and verified by Git SHA-256 object hash and byte size. Direct Git clone failed certificate validation; no TLS bypass was used. Test requirements installed from the CI requirements files; `pip check` clean. Extra pgserver package was used only for a disposable local DB attempt, not added to project dependencies.

| Check | Observed result |
|---|---|
| Ruff 0.11.12 | passed |
| JavaScript syntax + manifest JSON parse | passed |
| Full pytest: sentinel/tests tests inspection/cube/tests spikes/test_thermal_display_copy.py | 499 passed; 3 PostgreSQL integration tests skipped; 47 subtests passed; 1 existing pytest collection warning |
| Dedicated writeback test module | 56 passed |
| unittest discover | 60 passed (overlap with pytest; not additive) |
| Synthetic box baseline CLI | executed; explicitly unqualified for acceptance |
| Synthetic planning CLI | executed; shadow, source unverified, writeback false |
| 300-frame synthetic CPU sample and SDK/XML mask verification | 565 pixel-exact masks; 1,000 SDK mask round trips; 300 XML frames, not real-model accuracy |
| Disposable PostgreSQL | attempted actual pgserver; socket creation prohibited by environment; 3 tests remain unexecuted locally |
| Docker/CVAT, GPU, Windows physical, signed package/migration | not executed; required hardware/daemon/live target unavailable |
| Remote CI | rerun requested by pushing candidate onto verification branch; must inspect actual workflow status for this commit |

Reproduce from repository root (with approved dependencies):
```sh
python -m pip check
ruff check .
node --check inspection/cube/extension/background.js
node --check inspection/cube/extension/panel.js
python -m json.tool inspection/cube/extension/manifest.json >/dev/null
python -m pytest sentinel/tests tests inspection/cube/tests spikes/test_thermal_display_copy.py -q -rs
python -m unittest discover -v
python -m eval.baseline tests/synthetic.json
python -m harness tests/sequence.json
python -m harness.sample --output runs/phase0-final --frames 300
python -m spikes.verify_masks runs/phase0-final/annotations.xml
```

## Release-blocker disposition
| ID | Software remediation | Remaining qualification |
|---|---|---|
| P0-01 | Lint, single-stage configuration, test discovery and proxy fixed; local CPU suites green. | Exact remote CI CPU/PostgreSQL and sandbox green. |
| P0-02 | Mandatory independently read revision and conditional mutation; stock adapters proposal-only. | Real target revision/CAS or authoritative exclusive scope qualification. |
| P0-03 | Durable dual-confirmation batch protocol, identity/scope binding and cancellation tests. | Authenticated physical HUD/microphone, job-level authorization and integration. |
| P0-04 | Fresh undo review, full stored-shape comparison, conditional deletion and readback tests. | Real CVAT concurrent edit/undo/history behavior; administrator reconciliation. |
| P0-05 | Transactional all-or-nothing intent/claim, cross-session fence, disk-error/crash/replay/race fixtures. | Cross-process/service and live CVAT recovery, evidence-based reconciliation under actual deployment. |
| P0-06 | External watchdog and child hang/startup timeout tests. | Real GPU/CUDA hang, GPU memory reclamation and bounded orchestrator restart. |
| P0-07 | Parsed/pinned internal HTTPS endpoints, model metadata probe, no redirect/proxy; unit tested. | Actual GPU inference services, trusted model metadata and endpoint access policy. |
| P0-08 | Removed unused plaintext registry token, corrected extension; static checks. | Physical Windows HUD, screen capture exclusion, local voice, lock/mute and secure server pairing. |
| P0-09 | App-level exact approved cloud payload gate, dev-only AWS-worker launcher, provider tests. | Full cloud data admission, host/network no-egress proof and identity/provider operations. |
| P0-10 | Offline worker image templates, documentation and build inputs. | Approved locks/weights, real builds, signing/SBOM, install, restore and rollback. |
| P0-11 | Corrected misleading/stale model claims; synthetic evidence separate. | Licensed weights, reviewed per-modality datasets and blind real-model evaluation. |
| P0-12 | Default CVAT write capability denied pending evidence. | Exact enterprise target, authorized disposable tasks, real capability matrix; shared writes remain off. |

Do not proceed to Phase 1 or enable production annotation writes until all applicable release gates are evidenced and approved. No cloud resources, model downloads, customer data, CVAT mutation or deployment occurred during this remediation.

## First remote CI attempt
Commit `9ef42a0b484fdbc165bd19b04184063a25d5af3795c1e112b00e2968c8d8a014`: run 50601453828 CPU/PostgreSQL passed (502 tests, 47 subtests, one warning, no skips); Windows packaging/install/tray/uninstall run 50601453871 passed. The CVAT sandbox started and smoke passed, but first disposable project creation returned HTTP 500 before annotation dispatch. Logs show the CVAT server became available only seconds before that request. Added a bounded, explicit OPA bundle-activation readiness check on the sandbox network, masked the ephemeral harness token and added filtered authorization-service diagnostics. The startup race is a hypothesis until the rerun passes; the live create/rollback tests are unchanged and remain required.

## Windows review and isolated CVAT qualification

The installed Companion.exe accepts a private review document over stdin when launched with
`--review`. The operator inspects the persisted operation, task, revision and every shape.
Pressing Speak opens the local English speech recognizer. Say “confirm” followed by the six
digits individually. A separate Confirm button completes the interaction. Cancellation,
expiry, missing recognizer, closed dialog or a mismatched result prevents dispatch.
The invoking desktop process must already own an authenticated MutationService session.
The desktop account, installed companion and its approved build digest are trusted components.
The native dialog is separate from the browser's inspection overlay. In the browser, focus
the job HUD to use Ctrl+Alt+K. The tray no longer reserves that shortcut system-wide.

On a Windows workstation with the companion installed, set CVAT_HARNESS_COMPANION_SHA256
from the administrator's approved build manifest. For a disposable single-writer **loopback
development CVAT** with the existing sample prerequisites and fixture credentials, run
`python -m spikes.live_sample --new-disposable-project --frames 12 --desktop-review`.
This existing integration tool also performs its scripted synthetic mask round trip before
the native rectangle review. Reserve it exclusively for a throwaway sandbox.

Cloud CI uses `--dual-review-ci`, which drives the same mutation service using scripted
input in a newly created private task. It checks incomplete approval, independent create and
undo readback, and preservation of a subsequent edit. The single-writer adapter lives only
in the integration fixture. A shared enterprise server needs its own verified atomic revision
contract. Physical microphone and production workstation qualification require available hardware.
