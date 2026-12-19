# P0 environment receipt (uncommitted handoff)

Recorded 2026-12-17 in `C:\Users\21330\CVAT-Harness`. This is a planning artifact;
it is not committed. **The P0 acceptance gate is OPEN**: no live CVAT or factory
runner exists in this checkout.

## Environment

| Item | Value |
| --- | --- |
| Repository SHA | `7e6c8b380dfdd3bc8dfe1c88f43dec8da709da8829d524cabfbf6695761131ce` (branch `feat/sentinel-harness`) |
| Planned baseline | `feat/paired-quality-gate` @ `23f36e0`: **NOT PRESENT** here (`git cat-file`: not a valid object) |
| OS | Windows (win32), PowerShell |
| Python | 3.12.10 |
| pydantic / fastapi / pytest / numpy | 2.14.3 / 0.162.4 / 8.4.2 / 2.5.4 |
| OpenCV | 5.1.0 |
| torch | 2.11.0+cu128 |
| cvat-sdk | **not installed** in this checkout |
| Docker | **not available** on this host |
| CVAT endpoint | **unreachable** (`http://127.0.0.1:8080` refused) |
| GPU / speech / vision endpoints | none qualified; no licensed VLM, segmenter or ASR checkpoint installed |

## Baseline reproduction

| Command | Result |
| --- | --- |
| `python -m pytest sentinel/tests -q` | **170 passed** |
| `python -m pytest tests -q --ignore=tests/test_geometry.py --ignore=tests/test_sample.py` | **34 passed, 5 failed, 5 skipped** |
| `python -m pytest tests -q` (unfiltered) | collection error: `tests/test_geometry.py`, `tests/test_sample.py` import `fcntl` (POSIX-only) |
| `python -m sentinel` (four-scenario self-check) | ran all four scenarios; proposals staged, nothing written to CVAT |

The five Harness failures are pre-existing on `main` and are POSIX-permission /
symlink assertions that cannot pass on Windows:

- `tests/test_deploy.py::Deployment::test_credentials_created_once` (`0o600` mode)
- `tests/test_evidence.py::Probes::test_model_hash_and_symlink`
- `tests/test_source.py::SourceInventory::{test_frame_symlink, test_order_and_content_bound, test_wrong_project_or_invalid_paths}`

Counts differ from the reported baseline (191 Sentinel / 70 Harness at `23f36e0`)
because this checkout is at `7e6c8b3` on a different branch and lacks
`sentinel/agent/`, `sentinel/speech/`, `sentinel/ui/workspace.py` and
`screen_probe.py`.

## Acceptance status

| Gate | Status |
| --- | --- |
| Fresh project receipt with four synthetic frames, read-only worker results, SDK write readback, verified rollback | **OPEN**: needs a loopback CVAT Community 2.42.0 sandbox and `cvat-sdk` |
| Live factory suite / disposable runner | **BLOCKED**: `spikes/live_factory.py` and `sentinel/agent/factory.py` are not in this checkout |
| Target edition qualified | **BLOCKED**: no target CVAT address/edition supplied |
| GPU / speech / vision endpoints recorded | **DONE (negative)**: none available |

## Handoff input required

1. Import `23f36e0` (`feat/paired-quality-gate`) so file paths in P1-P7 resolve.
2. A loopback CVAT Community 2.42.0 sandbox address plus a disposable test account/task.
3. Approval to install `cvat-sdk` (and Docker, if a local sandbox is desired on this host).
4. An approved licensed checkpoint with representative reference annotations for P3.