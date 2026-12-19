# Day 1 implementation and acceptance — 19 December 2026

## Outcome and boundary

An operator opens the public CVAT Cloud printed-cube job, summons the compact HUD, selects the cube and confirms a typed or finalized English voice command. The server owns the approved 16-frame inspection. The HUD can disconnect while processing proceeds. All boxes remain review proposals. This candidate uses the existing CPU tracker and speech recognizer. Training, new modalities, annotation writes, Enterprise rollout and 30–40-seat qualification have separate acceptance criteria.

## Implementation sequence

| Order | Owner and change | Evidence required |
| --- | --- | --- |
| 1 | Worker authenticates each operator from a private deployment-supplied token mapping. The browser supplies a credential, and the server resolves its owner. | Missing credentials return 403. Guessing another operator's run ID yields 404 on reads and controls. |
| 2 | HUD reads frame zero from the signed-in job. Worker validates the approved job, pixel dimensions, similarity to the approved source, command and seed before accepting the submission. | Malformed inputs are rejected before queueing. The clip is the public tabletop job 2845121/4840523. |
| 3 | Persist owner, selected box, job, command, frame range, source identity and tracker version in SQLite before returning a run ID. Retry the same owner/spec to recover the same ID. | Two different owners and boxes produce distinct runs. Retry creates no second submission. |
| 4 | Background worker reads committed progress and processes the next approved source frame. A generation check protects each result against a concurrent pause or competing calculation. | Sixteen ordered outcomes. Killing the process preserves committed frames. Restart starts the processing loop again. |
| 5 | HUD polls status, renders proposals and progress, and fetches CVAT frames for review. Stop records a pause. Resume continues from the saved count. The current job's opaque run pointer survives a tab reload. Tokens are entered again after reload. | Browser draws a box, stops at frame count seven, restarts the worker, reloads and resumes with one submission for the whole test. |
| 6 | Trial operator and environment administrator qualify the **same candidate** in an approved browser profile with worker connectivity and physical microphone access. | Witnessed transcript, one run ID, paused/resumed counts, final score and screenshots at three native CVAT frame positions. Open until witnessed. |

## Runtime wiring

From the repo root, provision the approved original cube frames and use a job allowlist containing the single public job with its actual data directory. Use a private journal directory. Launch with the Python module entry point:

```sh
python -m inspection.cube.worker /private/staging/cube.sqlite3 --jobs /private/staging/jobs.json
```

For the two-operator trial, inject HARNESS_OPERATOR_TOKENS as a JSON object mapping each operator identifier to a distinct random ASCII secret of at least 32 characters. Inject secrets through the deployment mechanism. Each operator enters only their own credential into the HUD. The existing single-user HARNESS_CUBE_TOKEN mode maps all requests to one local identity; use the multi-operator configuration for isolation testing. The worker still listens on loopback port 8913. AWS staging, operator provisioning and managed enrollment remain separate deployment work.

The HUD sends POST /run once with job, seed, command and seed-frame image. The browser polls GET /runs/{id} and sends POST /runs/{id}/pause or /resume. The run specification is stored separately from the mutable state. A paused run stays paused across restart. A generation change discards a stale in-flight result. The frame cache may contain a computation completed during a pause; the operator-visible run journal advances only after a successful generation check. A finished run returns its stored result on reattachment. A failed run remains visible as failed.

Deploy the updated extension and server together. The run submission now requires a seed-frame image. Legacy /frame is reserved for single-user replay. Earlier experimental ledger job IDs are not migrated into the owner-bound table; use a fresh disposable submission for this candidate. A token change for the same administrator-assigned owner preserves ownership. The opaque ID alone grants no access.

## Verification before live acceptance

From the repository root in the test environment, run:

```sh
python -m inspection.cube.qualify_owners /path/to/source-frames
python -m inspection.cube.qualify /path/to/source-frames /path/to/cube.mp4
python -m inspection.cube.browser_smoke /path/to/source-frames /path/to/cube.mp4 /path/to/chromium --command-wav /path/to/track-the-cube.wav
```

The ownership test submits concurrently through the in-process HTTP test client. The restart comparison uses a real loopback worker. The browser test uses a disposable Chromium profile, fixture CVAT origin, substituted extension-message bridge, actual loopback worker, and synthesized speech through a virtual microphone. A test-only barrier at the eighth calculation makes Stop reproducible on a fast 16-frame clip. Production processing has no such delay. The measured overlap uses five approximate post-seed references. Each metric and environment must be named alongside its result.

## Live gate and Day 2 decision

Use the extension toolbar action in the open cube job. Verify that the job and frame in the HUD match CVAT, the selected box stays aligned before and after zoom/pan, and closing the tab during a running job allows worker progress to continue. Reopen the same job, re-enter the credential and recover the original run. Record the original and recovered run IDs, counts, actual spoken transcript, final five-reference score, and CVAT annotation counts before/after. Repeat the isolation check with two separately provisioned identities. Treat missing enrollment, unreachable worker, physical microphone failure or an incomplete readback as a specific open gate. Keep the unsigned MSI distribution hold in place. Day 2 is reserved for testing, fixes to acceptance failures and a witnessed demo of the same candidate.

### Results recorded on 19 December

Two operator tokens obtained distinct submissions, stable retry IDs, and sixteen ordered results for each seed. Cross-owner status, pause, resume and cancel requests returned 404. The headless HUD reached seven committed frames, paused, survived worker replacement and browser reload, transcribed synthesized English speech, and finished the same submission. A second selection ran to seven frames before closing the tab and killing the worker. Restart alone brought it to sixteen while the browser remained disconnected. The first selection scored mean box IoU 0.960 on five reference frames. The live Cloud, physical microphone, HTTPS staging and enterprise release gates remain open.
