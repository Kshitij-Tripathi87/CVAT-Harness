# Phase 0 evidence and decisions

## Decisions

- Adopt the attached master plan as the design reference. Use the requested top-level layout with Compose at the repository root for one-command startup after bootstrap.
- Use PostgreSQL with pgvector for harness records. Redis serves the CVAT sandbox only. Durable GPU scheduling and the mutation journal remain future work.
- Use CVAT Community v2.42.0 for the disposable developer sandbox. It is independent of the unknown Enterprise deployment. The [upstream configuration](https://github.com/cvat-ai/cvat/blob/v2.42.0/docker-compose.yml) informed the reduced local stack. See [license](CVAT-LICENSE). The loopback proxy uses a static nginx configuration and does not mount the Docker socket.
- Start with a single server-configured scope. Only shadow and QA planning are available. A plan is an immutable request record. No write credentials, model inference, repair, promotion or automatic acceptance are implemented.
- Source and model checks run separately from the HTTP service. Pin artifacts before use. A correct hash alone cannot establish licensing or trust.

## Exit evidence

| Gate | Available evidence | Still required |
|---|---|---|
| Private Git and contracts | Phase branch, typed contracts, manifest hashes and synthetic tests | Review branch before merging |
| Local API | CPU tests and loopback Uvicorn exercise using an in-memory test store | Persisted replay and conflict handling on the Compose database |
| Compose | Ten-service configuration validated against the Compose schema | Cold start, smoke test, restart and network observation on Docker |
| CVAT | Read-only inventory script and mocked contract checks | Actual sandbox version, organization scope, task/job offsets, label and attribute mappings, masks, interpolation, Issues, exports, partial update semantics and rollback on a disposable target |
| GPU | Inventory and sampled headroom probe | Approved host, model pins and license decisions, measured first-stage memory and runtime |
| Baseline | Deterministic scorer with four synthetic examples | Independent real RGB and non-RGB samples, current predictions and adjudicated references, or an explicit missing-data decision |

All remaining gates stay open until their evidence is attached to the reviewed revision. No precision, latency, production security or readiness claims follow from the synthetic sample.
