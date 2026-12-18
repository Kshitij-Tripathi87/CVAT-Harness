# CVAT Harness

## Current product direction

The next development lane is the local Sentinel annotation assistant: conversational invocation, CVAT context, task-scoped specialist workers, long-video processing and evidence-backed annotation proposals. There is no customer pilot dataset yet. Public-data training and qualification run in a controlled Python virtual environment, with CVAT Online/Cloud as the first hosted CVAT integration target.

- [Public-data, licensing, CVAT Cloud and qualification plan](docs/public-data-and-cvat-cloud-plan.md)
- Dataset admission and reproducible source-group splitting: `python -m sentinel.datasets --help`

Enterprise-specific annotation attributes and workflow mappings are intentionally deferred until human reviewers approve them. The current synthetic model experiments are not production accuracy evidence. Live CVAT Cloud, real model weights, microphone capture, background desktop runtime and the signed desktop installer remain separate qualification gates.


**Phase 2 · learned detection, segmentation and temporal tracking**

[Model, results and reproduction](docs/learned-parts.md) cover the CPU model, live CVAT round trip, a tracking correction and the grayscale failure. The model is for synthetic review only.

## Phase 1 · synthetic CPU processing and verification

[Run the 300-frame sample](docs/phase-1.md) to generate images, CVAT XML, review records and a baseline comparison. The isolated live test requires a disposable CVAT server.

[Live CVAT results](docs/live-verification.md) include the 300-frame writeback and rollback, track probe, browser checks and native backup restore.

## Phase 0 planning service

The CLI and HTTP service produce scoped, versioned run plans. The API saves plans in PostgreSQL and returns the original record for identical retries. The planning service neither runs inference nor commits annotations. The separate experiment commands below the Phase 2 link run locally. The CVAT test UI itself remains editable for sandbox operators.

## Start a disposable development stack

Use a private checkout on a Linux Docker host with Compose v2 and Python 3.12. The initial build requires access to approved image and wheel sources. Use synthetic data only. Run from the repository root.

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r deploy/test-requirements.txt
python deploy/bootstrap.py
export VERSION="$(git rev-parse HEAD)"
docker compose config --quiet
docker compose up -d
python -m spikes.smoke
```

Bootstrap creates a private, random local `.env` once, including a per-checkout `local` Harness token. Retain it for the life of the volumes and do not share or commit it. The smoke test waits for the sandbox, verifies the CVAT version, submits one synthetic plan, replays it, reads it back and checks rejection of a conflicting request. Stop with `docker compose down` to preserve local volumes.

| Local destination | Purpose |
|---|---|
| [Harness health](http://127.0.0.1:8000/v1/health) | Checks planner database, pgvector and profile loading |
| [Test CVAT](http://127.0.0.1:8080) | Dedicated community sandbox with its own PostgreSQL, Redis, Kvrocks, OPA and worker |
| [Server inventory](http://127.0.0.1:8080/api/server/about) | Version check used by the read-only probe |

Create the first **test-only** UI account interactively after migrations with `docker compose exec cvat-server bash -ic 'python3 ~/manage.py createsuperuser'`. Keep the account separate from Enterprise.

## Run the CPU checks without Docker

Use the same virtual environment. The zero digest in the sample is a placeholder. The 3,000-frame input is a count for planning, with no image bytes.

```sh
ruff check .
python -m unittest discover -v
python -m harness tests/sequence.json --windows
python -m eval.baseline tests/synthetic.json
```

For the sample, expect 27 windows with 128 frames and 16 frames of context overlap. Each owned range starts at `owned_start` and stops before `end`. Independent images share batches only and have zero overlap. The four-frame regression deliberately includes errors and tests the evaluator.

See the [operator runbook](docs/runbook.md), [phase gates and technical decisions](docs/phase-0.md) and [v2 engineering plan](docs/master-plan-v2.md).
