# Three-day release plan for a supervised industrial inspection trial

## Outcome and scope

A first-time annotator on a Windows workstation with no GPU opens an authorized CVAT job, selects a visible industrial part, gives a typed or push-to-talk instruction, and reviews a server-prepared track. A reviewer can see exactly where coverage ends or identity becomes uncertain. Use public tabletop or equipment footage and provisional labels. Keep real Enterprise data, final attribute definitions and production rollout outside this three-day build.

Current evidence includes a live 16-frame CVAT Cloud job, local voice decoding on synthesized English speech, a simulated browser-to-worker run, and restart parity on the short cube video. A separate solar classifier resumed on 2,400 independent images. The cube worker currently pins one job, one clip, one command and the original images. Its browser drives the frame loop. Sharing the cube demo with additional task IDs alone does not deliver a general inspection worker.

## First two hours — start the dependencies that can invalidate the schedule

| Owner role | Action | Receipt or decision |
|---|---|---|
| Release lead | Record starting SHA, select one supported Windows browser and one server runtime; establish a candidate branch and one defect list. | Reproducible starting build and named test workstation. |
| CVAT administrator | Provision two disposable public-data jobs and two distinct test identities. Establish an approved server-side read path scoped to the submitting identity or an explicitly restricted trial principal. Confirm browser extension installation and microphone policy. | Verify original-frame read on the allowed job and denial on the other identity's restricted job. Never transfer browser cookies. |
| Evaluation owner | Acquire one short calibration clip and one different public continuous industrial inspection clip of at least 2,000 frames. Check rights, timestamps, source identity, frame order, feature visibility and CVAT original-frame access. | Freeze source hashes and frame ranges. If long footage is unavailable, label that gate blocked; use available footage for integration and independent images only for recovery/load tests. |
| Engineering owner | Prove the real desktop-to-server connection and make a physical microphone recording on the selected workstation. | Capture the first failing step, or a transcript and request ID. If the mic is blocked, preserve text-mode trials and mark voice unqualified. |

These are roles, not assumptions about headcount. With one engineer, prioritize server ownership, then desktop integration, then evaluation. Start independent human reference annotation immediately.

## Day 1 — one real request through the installed application

1. Register two permitted **inspection** tasks using deployment configuration. Record origin, organization if applicable, job ID, frame range, source identity and allowed operations. Read the job ontology. The operator should never edit source or paste credentials into a page supplied by CVAT.
2. Deliver a versioned workstation client and documented server start/stop procedure. Record the browser and extension versions. A managed unpacked extension is acceptable only if the customer's IT policy explicitly permits it for this trial.
3. Run the shortest complete path with typed input. User opens job, draws on the original first frame, sees the selected part and span, then submits. Both text and a reviewed final voice transcript must compile to the same bounded operation. Ask a clarification only when selection, range or attribute meaning is missing.
4. Submit once. The server returns a durable run ID immediately and owns frame retrieval and computation thereafter. Persist job identity, starting-frame digest, seed geometry, tool/model version, and authorized user. Closing the tab releases the microphone and leaves the server job running.
5. Test switching jobs during recording, duplicate submit, expired credentials and cross-user status access. Each must fail closed or return the original authorized run. Record failures as defects.

**Gate 1:** a nondeveloper completes the typed path on a no-GPU workstation; a physical voice trial produces the reviewed command; a second authorized job opens via configuration; a forbidden job is denied. If direct server frame reads remain blocked, qualify the browser-assisted preview as a separate attended mode. Do not advertise unattended execution.

## Day 2 — reliability and object identity

Pass 1 checks every frame is readable and that the requested range matches the immutable run scope. Pass 2 generates proposals and records each frame as proposed, absent with evidence, uncertain, unreadable or cancelled. An unmatched detection alone is insufficient evidence that a part left the scene. Persist the tracker state needed for an exact resume; saving only the latest box may lose identity after interruptions.

Run the frozen long clip uninterrupted once. Repeat with forced server termination mid-track and during an uncertain interval. Close the browser, reopen the job, and retrieve the same run ID. Request cancellation once and verify it is acknowledged by the worker. Compare frame manifests, identities, geometry and unresolved intervals across runs. Record cold-start, queue delay, first proposal, frames/second, wall time, peak memory and hardware. Separate scan latency from interactive acknowledgement.

Evaluation owner independently marks at least 100 uniformly spaced visible/absent reference frames where practical, plus short densely labeled windows covering skips, crossings, occlusion and exit when present. Freeze marks before viewing predictions. Report which events the clip actually contains. Report visible-frame recall at box IoU 0.5, mean box IoU with missed visible frames scored zero, wrong-object assignments, false continuation after exit, track fragmentation and fraction sent to review. Score densely labeled windows separately; sparse samples do not establish whole-video identity-switch counts. Compare to a stationary starting-box baseline. If masks are proposed, score masks using independently labeled masks and report boundary tolerance in original pixels.

**Gate 2:** every requested frame has an accountable state; zero duplicate or missing committed rows after restart; no silent switch on a planted ambiguity; no success receipt while work is unresolved. Provisional pilot targets for a simple visible part: recall at IoU 0.5 at least 90%, zero unflagged wrong-object assignments in audited windows, and run acknowledgement p95 at most two seconds on the pilot LAN over 30 submissions. These are proposed trial targets, not existing measurements or Enterprise requirements. Freeze targets before scoring and publish failures.

## Day 3 — release and handoff

Morning: freeze features. A second operator uses only the release instructions to install, submit, interrupt, resume, review and stop. Start with one active job; if time permits measure two and four simultaneous jobs with separate identities. Publish the highest concurrency actually verified. Check logs for tokens, raw microphone recordings and cross-user payloads. Run rollback and confirm the previous candidate can still read its own journal or uses an isolated one.

Default release is read-only. The optional approved-write path is independent: exercise on a disposable task with an existing human edit. Confirm an exact content/revision-bound approval, correct stored frame and geometry, rejected replay, safe handling of lost response, and undo preserving subsequent human edits. Qualify concurrency on the target edition before enabling shared-task writes. Ship the read-only candidate when write qualification is incomplete.

Afternoon: tag the tested SHA only after gates and review. Deliver client package, server launch/stop instructions, scoped configuration example, verified hashes, test video/source attribution, dataset split, scorecard, failure examples, restart receipts, limitations, rollback instructions and a 10-minute acceptance script. Assign a person to receive defects and record the run ID on each report.

| Result at cutoff | Release decision |
|---|---|
| Desktop and long-video gates pass | Supervised read-only industrial inspection trial, restricted to tested modalities and measured concurrency. |
| Text passes; voice fails | Text-only trial if the trial owner accepts that scope. Publish voice failure separately. |
| Long video, identity isolation or unattended recovery fails | Short attended engineering demonstration only. Any cross-user access failure blocks shared deployment. |
| Enterprise write or undo gate fails | Keep mutation disabled. |
| No actual Windows workstation or Enterprise environment | Report Cloud/sandbox evidence with exact versions. Leave the corresponding Enterprise gate open. |

## Ten-minute operator acceptance script

Open the registered job; select one part; say or type “follow this part through the remaining frames”; verify the displayed part and range; submit; record the run ID; close the browser; reopen; check live progress; inspect one clear and one uncertain frame; review the covered and unresolved counts; confirm that CVAT still contains its original annotations. Retain the run ID and candidate SHA with the operator's observations.

## Explicit deferrals

Defer wake-word naming, autonomous agent creation, further provider routing, extra model training and broad modality expansion. The 30–40-seat target requires a later representative load and endurance test. Do not use the three-day single-user pilot as evidence of that capacity.
