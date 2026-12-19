# Printed cube HUD trial (MSI 0.2.0)

> **Release hold — MSI 0.2.0.** A Windows 11 user reported a security warning. The alert type and cause are under investigation. Pause installation and distribution. Preserve any Defender quarantine and keep endpoint protections enabled. The unsigned package passed installer lifecycle checks. Enterprise acceptance requires resolution of the alert, a reviewed and timestamp-signed companion and MSI, managed extension enrollment, and a successful standard-user test under the organization's enforced endpoint policies.


Install the per-user MSI. In the disposable browser profile, enroll the extension from `%LOCALAPPDATA%\Programs\CVATHarnessInspection\extension` with your approved browser policy or reload the existing unpacked extension after upgrade. Open the [cube job](https://app.cvat.ai/tasks/2845121/jobs/4840523). The current bridge expects the authenticated cube worker on loopback port 8913. See the [worker startup and tunnel instructions](README.md).

Draw on the first frame inside the top-right HUD. Enter the worker token, type “track the cube” or hold Ctrl+Alt+K to record and release to transcribe. Review the command and select Run / resume. Stop allows an already dispatched frame to finish. In the same panel Resume continues the remaining suffix. Reloading the tab requires re-entering the token and command; the stored selection allows the worker to replay journaled results. Ctrl+Alt+J toggles the HUD. The review slider browses predictions independently of the CVAT player. A transparent outline follows the CVAT background canvas when the displayed frame has a result and passes a thumbnail similarity check.

## Executed checks

- A Chromium browser fixture drew a box on frame zero, submitted text, stopped at seven confirmed frames, and resumed from seven after a synthesized English command passed through browser audio capture, WAV conversion and the worker speech endpoint. It received 16 results with only GET requests to the simulated CVAT origin. The browser-to-extension messaging bridge was substituted for this test.
- An independent HTTP test killed the worker after seven committed frames and reopened its SQLite journal. All 16 resumed frame results equaled a separate uninterrupted run.
- Five approximate post-seed reference boxes on frames 3, 6, 9, 12 and 15 yielded IoUs 0.983, 0.983, 0.957, 0.948 and 0.932. Mean 0.960; fixed seed baseline 0.777. This one-object trial measures box overlap only.
- Live extension enrollment, native canvas alignment and a physical microphone on the authenticated Cloud job require a connected operator session.

For reproducibility use the movie creation command in README.md. Run qualify.py as documented there. For browser_smoke.py pass the source directory, movie, Chromium executable and optionally --command-wav with a WAV saying “track the cube”. The voice test used FFmpeg flite voice slt at 48 kHz with 0.4 seconds trailing silence.
