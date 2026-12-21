# Run the CPU review worker locally

Use Python 3.12 x64 from the repository root. Each machine gets its own environment. On Windows, PowerShell can call the interpreter directly without activating the environment.

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --only-binary=:all: -r deploy/local-cpu-requirements.txt
.\.venv\Scripts\python.exe -m pip check
$env:PVH_LOCAL_STATE_DIR = Join-Path $env:LOCALAPPDATA "CVAT-Harness"
$env:PVH_WORKER_ONCE = "true"
.\.venv\Scripts\python.exe -m sentinel.runtime.supervisor local
```

One-shot mode checks the queue once. Remove the variable with `Remove-Item Env:PVH_WORKER_ONCE` and repeat the last command for a continuously polling worker. On Linux, use `python3.12 -m venv .venv`, the interpreter `.venv/bin/python`, and a local writable `PVH_LOCAL_STATE_DIR`. The CPU profile uses SQLite and scoped disk artifacts. It makes no cloud or CVAT calls. Dependencies can be installed from an approved wheelhouse with `--no-index --find-links`.

## Review one frame pair

Both the typed tool and the queued stage accept optional `previous_visibility` and `current_visibility`. Values are `visible`, `partially_occluded`, `fully_occluded`, `uncertain`, `outside` and `unreviewed`. The caller supplies these observations from project review. Old callers default to unreviewed. A marked full occlusion, uncertainty or outside frame produces no geometry. The first transition back requires a fresh visible seed. A stage that abstains can finish successfully because the computation completed. Its output still requires review. The confidence field measures local flow consistency. It cannot establish identity or a physical exit.

## Reproduce the corrected review clip

Supply the licensed 80 original JPEGs from PandaSet sequence 001, right camera, and the matching corrected boxes JSON delivered with the evaluation. The output is a replay of frame-reviewed boxes. Install FFmpeg with libx264 on PATH for video export.

```powershell
.\.venv\Scripts\python.exe -m eval.pandaset_review D:\PandaSet\001\camera\right_camera .\PandaSet-001-corrected-boxes.json .\review.mp4
```

The original RGB-only optical-flow run matched 0/10 clear reappearance frames at box IoU 0.50 and emitted boxes at frames 43–45 after camera exit. The corrected draft uses the same reference identity, individual visible extents and withheld boxes at uncertain boundaries. It is for annotator review. A fused tracker and independent accuracy qualification remain outstanding. See the [CVAT video annotation guide](https://www.cvat.ai/resources/blog/video-annotation-guide).

## Check local concurrency

```powershell
.\.venv\Scripts\python.exe -m pip install pytest
.\.venv\Scripts\python.exe -m pytest -q tests/test_local_cpu_review.py tests/test_flow_tools.py tests/test_optical_flow.py tests/test_vision_stages.py tests/test_worker_supervisor.py tests/test_agent_catalog.py
```

The queue test drains 40 scoped jobs with four worker instances on a single host. It checks scope, attempt count, stored mask bytes and visibility holds using small synthetic inputs. For the 30–40 annotator pilot, measure arrival rate, queue wait, stage latency and memory on representative footage on the target server. Use the [multi-host worker deployment](worker-runtime-deployment.md) for shared PostgreSQL and scoped storage.
