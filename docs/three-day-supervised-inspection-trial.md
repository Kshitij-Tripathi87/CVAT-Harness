# Three-day industrial inspection prototype acceptance plan

**Time budget:** three eight-hour working days. Day 1 is the only feature-development day. Day 2 is reserved for testing and scoring. Day 3 is reserved for the operator demonstration, final evaluation and deployment decision. Deploy to cloud staging on Day 1. On Day 3 promote the same tested release to the cloud pilot after the go decision.

## Release candidate

One installed Windows companion on a no-GPU workstation, one cloud-hosted Harness worker, one operator, and a registered public industrial inspection job on CVAT Cloud. An operator draws a box around a visible part, types or speaks a bounded command, confirms the frame range, receives a durable run ID, and reviews proposals after reopening the browser. The release is read-only with respect to CVAT annotations. All inference and durable processing run on the server. The Cloud prototype uses public data and provisional labels; Enterprise permissions and workflow require a witnessed check on the target installation before deployment.

Reuse the existing extension, command grammar, tracker, SQLite journal and readback tests. The previous cube benchmark achieved mean box IoU 0.960 on five post-seed frames. Restart parity was demonstrated on that short clip. The separate 2,400-image restart experiment used independent solar images. Neither establishes long-video performance. The cube worker is bound to one clip and uses browser-driven frame requests. Removing the job ID alone does not solve those dependencies.

Out of scope for these three days: model training, a new segmentation backend, wake word, additional speech providers, enterprise taxonomy learning, automatic annotation commits, fleet rollout and a 30–40-user capacity claim. If masks or a new modality are required for acceptance, record a separate unqualified requirement.

## Cloud deployment and desktop installation contract

Use three distinct surfaces. CVAT Cloud hosts jobs, frames and the annotation UI. The team's cloud account hosts the Harness HTTPS API, speech inference and background inspection worker, with a persistent journal. The Windows installer provides a per-user companion that starts at sign-in, exposes tray status and push-to-talk, and pairs with the CVAT browser integration. Installing the application enables the operator to invoke already deployed workers. A submitted run belongs to the cloud service and survives desktop disconnect, sign-out and client shutdown.

For the three-day single-worker pilot, prefer one persistent cloud VM, one containerized application release, and a durable disk for the existing SQLite journal. Preserve the disk across worker and VM restarts; test restoring from backup. Use a GPU VM only for a candidate that actually requires GPU inference. Keep the worker private behind the authenticated API. Use individual identities, server-side authorization and secrets from the cloud secret store. Configure a permitted CVAT origin and projects. The desktop package contains the service URL and public client configuration. No long-lived shared worker token or CVAT administrator password belongs in the installer.

**Day 1 cloud outputs:** commit and build in a cloud development runner; publish an immutable server image and a versioned Windows installer; deploy a staging endpoint with TLS, health reporting, and persistent storage. Install on a clean Windows VM or workstation and verify launch at sign-in. Distribute the browser integration through the approved managed-browser mechanism when required. Submit one typed job through the installed client over HTTPS without a developer shell, SSH tunnel, or unpacked-extension setup by the annotator. Record image digest, installer hash, browser package version, and staging release ID. A browser-only demo cannot satisfy the installer gate.

**Day 2 environment:** run all backend, integration, interruption, authorization and load checks against cloud staging. Run installer checks on a clean Windows VM, and test the physical microphone on a representative workstation connected to that same staging release. Kill and replace the cloud worker, disconnect the desktop, then verify that progress continues and reattachment returns the same authorized run. Test sign-out, startup after reboot, upgrade and uninstall. Capture logs without secrets or raw audio.

**Day 3 promotion:** demo from a clean installation against the cloud candidate. Following approval, promote the tested image digest and installer to the pilot release channel, smoke-test login, submission and review, and verify rollback to the previous version. If the cloud account, scoped deployment identity, signing/distribution path or domain is unavailable, record the specific blocker and leave the affected deployment gate open.

## Accountability and materials

Engineering owns the candidate, instrumentation and recovery. An evaluation owner freezes the scoring protocol and owns reference labels. A CVAT administrator supplies two restricted identities, permitted test jobs, a server credential with documented scope, and the workstation installation path. An annotator who did not build the client performs the Day 3 demo. One person may cover multiple roles except for independent final review. Record actual owners at kickoff.

Two clips serve different purposes: a short known clip for smoke tests and a distinct public industrial video of at least 2,000 consecutive source frames for acceptance. Record source URL, usage rights, frame range, ordering, hashes, resolution and any transformations. No repeated footage or still-image slideshow may substitute in the long-video gate. Acquire the long clip before spending the build day on tuning. If it cannot be obtained, continue the short trial and explicitly leave long-video acceptance open.

## Day 1 — development and candidate freeze

| Elapsed hours | Work | Required output |
|---|---|---|
| 0–1 | Record starting SHA. Freeze permitted job scope, modality, one tracking command, reference protocol and trial thresholds. On the real workstation verify extension policy, mic permission and server reachability. Read one original CVAT frame using a restricted server identity; verify a disallowed job is denied. | Dependency checklist with named blockers and a real allowed/denied read. Evaluation owner begins blind marking in parallel. |
| 1–3 | Submit the reviewed command, seed box and frame range once. Bind them to submitting identity, origin, task/job, input revision or immutable frame manifest, and model/tool version. Return a durable run ID. Reject duplicate key with different content. | Two identical submissions produce one run. A job switch invalidates the old selection. Server owns frame retrieval. |
| 3–5 | Connect the server-owned loop to the existing journal. First pass accounts for original frames; second pass prepares visible-part proposals. Commit progress and tracker state atomically. Expose owner-scoped status and cancel. | Browser can close while the run advances. Reopening shows progress on the same run. Missing input or ambiguous identity produces a review item. |
| 5–6.5 | Connect installed extension, typed command and English push-to-talk to the same submission route. Show transcript, seed and range before submission. Show processed/total frames, review count, stop and final state. | One real submission from the workstation; a physical microphone capture or an explicit voice blocker. |
| 6.5–8 | Run a short smoke, package the extension and server, pin dependencies/configuration, record hashes, and rehearse startup and rollback. | Candidate SHA, install commands, manifest, smoke receipt and known issues. Feature freeze at hour 8. |

If the scoped server read is blocked, preserve the attended browser preview and record server-owned processing as blocked. If the worker still cannot process a second permitted job at freeze, the candidate is a fixed-job demonstration. Day 2 tests the candidate as it exists.

## Day 2 — testing and evaluation only

| Elapsed hours | Test block | Evidence |
|---|---|---|
| 0–1 | Install the frozen candidate on the clean workstation. Verify approved and denied identities, wrong-job selection, expired credentials and absence of secrets from logs. Verify original annotations by digest before running. | Workstation/version record, permission matrix, baseline digest. |
| 1–3 | Run the entire frozen long clip uninterrupted. Record first acknowledgement, first proposal, scan time, processing rate, peak memory and final coverage. Measure acknowledgement over at least 30 submissions. | Timestamped run, frame manifest, status counts and timings. |
| 3–5 | Repeat with browser close/reopen and hard worker termination while processing. Interrupt during a difficult segment. Test duplicate submission, cancellation acknowledgement, unreadable frame and source revision change on isolated copies. | Compare resumed and uninterrupted geometry, frame states and identities. Any difference must be explained; no silent gaps, duplicate rows or stale proposals. |
| 5–7 | Independently score at least 100 preselected, evenly spaced frames plus dense windows for the difficult events present. Compare the tracker to a stationary seed box. Run typed and physical-voice commands; include background noise, unsupported speech and a task switch during capture. | Scorecard with numerators, denominators, failure examples and first-pass speech errors. Report absent events as untested. |
| 7–8 | Recheck annotation digest, classify defects, assemble the red/amber/green gate sheet. Retain run IDs, logs and exact candidate SHA. | Signed or attributed test report. A new code fix creates a new candidate and invalidates affected evidence; defer it if rerun time is unavailable. |

**Scoring contract.** Score visible portion only. Visible-frame recall is the fraction of audited visible frames with the correct part and box IoU ≥0.5. Wrong identity or missing proposal counts as zero in mean IoU over visible frames. Separately report false boxes after a confirmed exit, identity switches in densely labeled windows, fraction sent to review and unresolved intervals. Occlusion and confirmed exit are distinct. Normalization, frame tolerance and scoring rules are fixed before predictions are revealed. Reference disagreements go to the reviewer and are recorded.

**Proposed pilot gates, subject to approval at kickoff.** On the selected industrial clip: visible-frame recall ≥90%; zero unflagged wrong-object assignments in audited dense windows; zero false continuations in audited confirmed-exit frames if present. Zero wrong-scope data access, duplicate proposals, unexplained resume differences or annotation changes. All requested frames have an explicit state; an unresolved interval prevents a fully verified claim. Acknowledgement p95 ≤2 seconds on the pilot LAN. For the initial voice check use ten supported utterances across two speakers, target at least nine correct first-pass intents, plus five unsupported or silence trials with zero execution. Require explicit confirmation for every execution. Small samples qualify only this trial.

## Day 3 — demo, final evaluation and release decision

| Elapsed hours | Activity | Evidence |
|---|---|---|
| 0–1 | Verify candidate hashes, permissions, environment and prior gate sheet. Prepare separate test identities and fresh job state. | Confirmation the demo uses the tested build. |
| 1–2 | Independent operator launches client, opens the permitted job, draws a seed, speaks a command, confirms it, closes the tab and returns to the same run. Show uncertainty and a denied operation. | Operator checklist, run ID and observed friction. A short live segment may accompany the long run; distinguish live and recorded evidence. |
| 2–4 | Operator repeats the workflow using text on a fresh permitted job. Inspect the worst scored segment. Witness restart/resume, cancellation and rejected wrong-scope access. | Reproduced results on the same candidate. Capture discrepancies without tuning. |
| 4–6 | Review reference disagreements, expected versus observed behaviour, reproducibility and permission failures. If Enterprise is available, repeat the access, client, frame-read and workflow checks there. | Final scorecard with Cloud and Enterprise evidence labeled separately. |
| 6–8 | Rehearse stop and rollback, confirm journals remain readable, and package installer/client, server config, scorecard and known limits. Evaluation owner, operator and release owner record disposition. | Go/no-go decision, candidate SHA, authorized cohort, support contact and rollback trigger. |

## Decision at the deadline

- **Go for a supervised read-only trial** only when workstation, access isolation, clip quality and recovery gates pass. Cohort size is limited to measured concurrency. The first planned run is single operator.
- **Conditional text-only go** when all mandatory gates pass except voice and the trial owner explicitly accepts typed input. Preserve the failed voice evidence.
- **Engineering demo only** when the long clip, second-job operation or unattended recovery is unqualified.
- **No shared deployment** after cross-user disclosure, unauthorized mutation, silent corruption or unreconciled identity failure. Disable the service and retain the evidence.
- **Enterprise access unavailable:** a Cloud pass permits a Cloud trial. Keep Enterprise deployment pending until its owner witnesses the target-environment checks. No automatic production deployment follows the demo.
