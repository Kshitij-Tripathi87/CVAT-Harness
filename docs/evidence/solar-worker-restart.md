# Resumable solar inspection worker

This server-side CLI inspects original public InfraredSolarModules JPEGs. It first reads, decodes and hashes every selected image. A second pass uses the pinned twelve-class solar tagger to create one local review suggestion per readable image. The source is a ZIP of still images. No CVAT API calls occur.

From the repository root use a Python 3.12 environment with torch, numpy, safetensors and Pillow. Obtain the original InfraredSolarModules ZIP from Raptor Maps. Use the trainer and evaluation procedure in docs/evidence/solar-12class.md. To run with the resulting checkpoint:

```bash
export SOLAR_ARCHIVE=/srv/inspection/data/solar.zip
export MODEL_DIR=/srv/inspection/models/solar-12class
export JOURNAL=/srv/inspection/jobs/solar-review.sqlite3
mkdir -p "$(dirname "$JOURNAL")"
export MODEL_SHA=$(python -c 'import json,sys; print(json.load(open(sys.argv[1]))["checkpoint_sha256"])' "$MODEL_DIR/metrics.json")
python -m sentinel.agent.solar_worker run "$SOLAR_ARCHIVE" "$MODEL_DIR/solar.safetensors" "$JOURNAL" --sha256 "$MODEL_SHA" --limit 2400
```

Use a trusted model directory, keep the SQLite journal and WAL on persistent local disk, and rerun the same command to resume. On a Linux host with a running user systemd manager, prefix the run command with `systemd-run --user --unit=solar-inspection --collect --working-directory="$PWD"` and use your venv's absolute Python executable. Check progress from a second terminal with `python -m sentinel.agent.solar_worker status "$JOURNAL"`. Review suggestions via `sqlite3 -readonly "$JOURNAL" 'SELECT id,name,suggestion,error FROM frames ORDER BY id;'`.

**Restart qualification, 18 December 2026.** A CPU worker inspected 2,400 distinct real image entries in the public archive. At 250 committed proposals the worker was force-killed. A separate process completed the run using the same journal. All 2,400 image digests were present before the interruption, the original 250 proposals were preserved, and the final journal contained 2,400 distinct proposed rows. A separate regression test covers unreadable input, repeated execution and refusal to resume against a changed selection. This is a durability check, not a held-out accuracy estimate, continuous-video tracking test or fleet benchmark.
