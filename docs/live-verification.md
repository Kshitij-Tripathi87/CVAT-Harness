# CVAT live verification · 17 December 2026

**Passed for a disposable, single-operator CVAT Community 2.42.0 sandbox.** This run exercised a real database, server, web UI, SDK, background worker, access policy service, annotation API and task backup. No Enterprise service or client data was used.

## Execution record

| Task | Operation | Independent check |
|---|---|---|
| 1 | 12-image smoke test created and deleted 16 masks | Final task had no annotations |
| 1 | Supplied Phase 0 spike 01 submitted a rectangle track with source auto | The server returned frames 0, 10 and 11 with outside false, false, true. Points matched. A separate guard deleted only the returned track after an unchanged read. The final read was empty. |
| 2 | Uploaded all 300 PNGs and read the originals back. Wrote 565 synthetic masks with partial create. | Two pre-write reads were empty. Two reads after creation matched all returned IDs, label IDs, frames and RLE geometry. Targeted delete left zero shapes, tracks and tags. |
| 3 | Imported the original image ZIP and CVAT 1.1 XML into an independent empty task | 565 masks matched the reference pixels. Source was file. The browser displayed both labels on frame 17. |
| 4 | Restored the native backup exported by CVAT from task 3 | All 300 downloaded originals matched the source bytes and all 565 masks matched the reference pixels. |

The browser also displayed zero items on frame 17 of task 2 after rollback. All four tasks retained identical annotation and metadata digests across a CVAT API restart. Local IDs are only meaningful within this sandbox.

For task 2, setup including fixture generation took 7.115 s, frame checks took 14.067 s, and the complete exercise took 22.837 s. The create and delete calls returned HTTP 200 in 0.544 s and 0.358 s respectively. These call times include SDK serialization. This is one run on small 192 × 112 frames.

## Phase 0 log

| Gate | Result |
|---|---|
| Baseline | The supplied COCO scorer matched 549 of 565 boxes with 16 misses and no extras for the fixed rule. The revised rule matched 565 with no extras. Results were identical at IoU 0.50 and 0.75. These comparisons used synthetic reference data. A human gold set and a prior client automation export remain unavailable. |
| 01 | The submitted track probe's positional create call succeeded with SDK 2.42.0. The probe itself lacks automated rollback. The sandbox controller recorded and deleted the verified ID independently. Interpolated frame behavior and Enterprise permissions remain unqualified. |
| 02 | The submitted Sam3Tracker constructor raised NotImplementedError. There was no NVIDIA device. No fake performance numbers were used. |
| 03 | No approved VLM or independent gold crops were available. |
| Acceptance | No autonomous acceptance enabled. Real data, Enterprise compatibility, concurrency, GPU and model qualification remain open. |

## Environment and reproducibility

Docker CLI and daemon binaries 29.10.2, Compose 5.8.1 and Buildx were installed locally. Compose configuration passed. The host lacked access to a daemon, subordinate-ID helpers and the required network facilities. Docker Compose startup is unverified. The real application ran as loopback-only processes using the tagged CVAT source, the server image's Python 3.10 dependencies and the matching UI image's assets. The SDK ran in an isolated Python 3.12 environment. Services included PostgreSQL 17.12, Redis 8.0.2 on two ports, OPA 0.63.0 with telemetry disabled, nginx, Uvicorn and an RQ worker. Redis replaced the development stack's separate Kvrocks cache for this run. A local TCP transport supported the migration manager. The harness used its own database with pgvector 0.8.0. Authentication, plan replay and conflict handling passed against that database.

Use the [sample runbook](phase-1.md) to reproduce the readback and targeted rollback on a disposable sandbox. Run the 12-frame gate before 300 frames. Each run retains five read snapshots, a mutation journal and a live receipt under the ignored runs directory. A connection failure or changed state requires manual reconciliation. Never aim these tests at a shared or production project.
