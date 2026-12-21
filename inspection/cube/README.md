# Read-only CVAT Cloud printed-cube trial

Open [disposable job 4840523](https://app.cvat.ai/tasks/2845121/jobs/4840523) with your CVAT account. The 16-frame movie is made from real consecutive source images 90 through 105 of the [ViSP cube sequence](https://github.com/lagadic/visp-images/tree/master/mbt/cube). The operator selects the printed cube on the first frame in the extension panel. The browser reads CVAT frames using the signed-in session; the worker stages suggestions in SQLite. The extension sends no annotation writes and never forwards CVAT credentials. Only this public tabletop job and clip are enabled.

## Start the worker

From the repository root on a Linux server with Python 3.12:

```bash
python3.12 -m venv .cube-venv
source .cube-venv/bin/activate
python -m pip install fastapi uvicorn numpy pillow opencv-python-headless pocketsphinx httpx
mkdir -p runs/visp-cube
for i in $(seq 90 105); do
  name=$(printf 'image%04d.png' "$i")
  curl -fLsS "https://raw.githubusercontent.com/lagadic/visp-images/master/mbt/cube/$name" -o "runs/visp-cube/$name" || exit 1
done
(cd runs/visp-cube && sha256sum -c ../../inspection/cube/frames.sha256)
read -rsp 'Private worker token (32+ random ASCII characters): ' HARNESS_CUBE_TOKEN
echo
export HARNESS_CUBE_TOKEN
cp inspection/cube/jobs.example.json runs/visp-cube-jobs.json
python -m inspection.cube.worker runs/visp-cube.sqlite3 --jobs runs/visp-cube-jobs.json
```

From the workstation, forward port 8913 with `ssh -N -L 127.0.0.1:8913:127.0.0.1:8913 USER@SERVER` and keep that connection open. The worker binds only to loopback. On Chrome or Edge load the **inspection/cube/extension** folder using the unpacked extension option, or have IT distribute it. Open the linked job. For SPA navigation click the extension toolbar action. Use a dedicated workstation browser profile for the pilot.

Draw a tight box around the printed cube on the first frame in the panel. Enter the worker token. Type **track the cube**, or choose **Record command**, speak that phrase in English and choose **Stop recording**. Check the transcript before selecting **Run / resume**. Speech is processed by the worker's local PocketSphinx decoder. The local fixed grammar is for this experiment. Use the review slider after completion to inspect each suggestion. Close the panel to stop further requests.

Restart the worker with the same journal, original source files and token. In the same tab select **Run / resume**. The browser rereads the sequence; the server checks and returns committed boxes and continues the unfinished suffix. A changed seed starts a distinct run. The saved seed is tab-session scoped; the token is not saved. This small experiment does not run unattended after the browser closes.

## Optional multilingual voice

The default recognition option sends the recording to the loopback worker's English PocketSphinx decoder. The Sarvam option sends the recording from that worker to Sarvam for recognition and English translation. Select it explicitly in the HUD, and review the translated command before selecting Run. Start the worker with these additional settings in a protected terminal session:

```bash
read -rsp 'Sarvam API key: ' SARVAM_API_KEY
echo
export SARVAM_API_KEY
export HARNESS_SARVAM_CALL_LIMIT=10
```

Install `httpx` in the worker environment. The call limit is a per-process request count, resets on restart, and is not a financial hard cap. No provider fallback or retry runs automatically. The HUD offers English, Hindi, and automatic language detection for mixed speech. The returned command is a translation, and only the cube job's limited command vocabulary is executable. Other tasks need an expanded validated planner.

Spoken replies are opt-in and use the browser's configured speech synthesis voice. English and Hindi fixed status messages are available when the chosen voice supports the language. Browser and OS voice behavior varies. These interfaces require real microphone, speech provider, and Windows voice tests before deployment.

## Measurement and limitations

A human-readable reference file contains assistant-estimated tight boxes on six frames, selected visually before running the tracker. Frame zero initializes the track. The five remaining frames are scored with half-open rectangle IoU. The references are approximate and are not independently adjudicated dataset annotations. A single object in 16 frames cannot establish identity-switch or occlusion performance. The tracker uses appearance matching and a fixed-size box for this short test; it does not run SAM 3 or evaluate masks.

The measured result is in result.json. To reproduce, stop the regular worker so port 8913 is available, then:

```bash
ffmpeg -framerate 10 -start_number 90 -i runs/visp-cube/image%04d.png -frames:v 16 -c:v libx264 -crf 12 -pix_fmt yuv420p -movflags +faststart runs/visp-cube.mp4
python inspection/cube/qualify.py runs/visp-cube runs/visp-cube.mp4
```

The qualification runs an authenticated loopback HTTP worker on pixels decoded from the uploaded movie and JPEG-encoded for transport. It kills the worker after seven committed frames, restarts, replays those frames, and compares all results to a separate uninterrupted execution. This is local server evidence. The disposable Cloud task and 16-frame job were verified live. Installation of the extension and microphone capture inside an authenticated Cloud job require workstation acceptance.
