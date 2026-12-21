# Operator runbook

## Protect project inputs

Work in the private repository. Mount a single approved project per deployment. Keep client material, frames, reference labels, exports, private profiles, guidelines, prompts, reports and model files outside the checkout. Only the synthetic example belongs in profiles. Never rely on ignore rules as the only privacy control. Inspect the staged file list and diff before every push. Never print expanded Compose configs or include credentials in issues or CI logs.

The Compose defaults use ignored data and weights directories. For approved local testing set DATA_ROOT and MODEL_ROOT in the private environment to absolute directories and PROFILE_PATH to /data/profile.json. Both mounts are read-only. UID 10001 must be able to read them. Use an immutable snapshot while fingerprinting. Load models from approved internal storage onto the host before running the verifier. The verifier performs no download.

1. Copy the synthetic profile to the private data mount as profile.json. Set the organization, project, version fields and data_directory. Use one directory component for data_directory. The models object maps simple artifact names such as detector_v1 to lowercase SHA-256 values taken from an independently approved artifact manifest. Stage each file under that name in the weights mount.
2. Place source.json in the specified data subdirectory. It contains organization and project matching the profile and a files array of unique immediate filenames in the intended order. Keep the actual frames alongside it. Use a separate manifest for each modality and each sequence. Ordering is explicit, never inferred from filenames.
3. Use the following commands after recreating the harness container with the new environment.

```sh
docker compose exec -T harness python -m spikes.models
docker compose exec -T harness python -m spikes.source --media sequence --modality rgb
```

Source inventory streams files in 1 MiB chunks. Limits are 100,000 frames, 256 MiB per frame, 512 GiB total and an 8 MiB manifest. It computes SHA-256 over the domain prefix ordered-frame-digests-v1 followed by a zero byte and the ordered binary SHA-256 frame digests. The resulting JSON is a shadow plan request. The API treats this client-supplied fingerprint as unverified. It cannot establish pixel validity, provenance, frame rate or permission to process a task.

## HTTP contract

Use the local endpoint on port 8000. The first run of `python deploy/bootstrap.py` creates a private `.env` (mode 0600) with a random `local:<token>` entry in `HARNESS_TOKENS`; each checkout gets a different token. For additional people, add one unique `user:token` pair per person, comma-separated, with tokens of at least 32 characters. Send each person's token as an Authorization bearer token to POST /v1/runs and GET /v1/runs/{id}. Do not share the local token or commit `.env`. The profile's user_id binds a deployment to one user and organization; any other authenticated user is refused with 403. POST accepts JSON in the form of tests/sequence.json and requires an Idempotency-Key with 1–80 ASCII letters, digits, underscores or hyphens. The server owns the project scope. Use a new key when the request, profile, code or version changes. Revoke a token by removing its entry.

| Outcome | Action |
|---|---|
| 200 with status planned | Preserve the returned ID and input hash. No inference has occurred. |
| 401 or 403 or 404 | Check the token, that it belongs to the profile's user, and the project scope. |
| 409 | Inspect input changes. Do not retry a different request under the same key. |
| 422 | Check the schema, mode and modality. Unknown fields are rejected. |
| 503 or transport failure | Check database health and credentials, then replay the exact request and key. |

The planner can only select and insert records. The initialization SQL runs on first database creation. Changing passwords in .env does not rotate credentials in existing PostgreSQL volumes. Preserve volumes and inspect the database when investigating failures. Recreate the local nginx service if a replaced backend acquires a new address.

## CVAT and baseline probes

Run `python -m spikes.cvat` on the host. For an isolated test task, inject a CVAT 2.42.0 test-only DRF token as CVAT_READ_TOKEN through a local secret manager and run `python -m spikes.cvat --task 1` with the actual sandbox task ID. This process only connects to 127.0.0.1 port 8080. It rejects redirects, responses over 16 MiB and inconsistent sizes. It reports counts and hashes without annotation contents. A successful read does not establish that concurrent edits, keyframes, source attribution or writes are safe.

Evaluate an approved external paired JSON file with `python -m eval.baseline /approved/path/pairs.json`. Use one sequence per file and the structure of tests/synthetic.json. Include each frame exactly once, including negative frames and frames with no predictions. Use native pixel coordinates with exclusive right and bottom bounds. Keep paired inputs under 32 MiB and at most 256 boxes per list per frame. Hold out entire sources and record the origin, split and reviewer separately. The scorer processes predictions by descending score, preserves input order for ties and matches the best unused same-class reference on that frame. Null means an undefined denominator. The output does not assess masks, identity or calibration.

## GPU qualification

On the approved GPU host run `python -m spikes.gpu` first. During each separately approved workload run `python -m spikes.gpu --samples 240 --reserve-mib 2048` and retain the JSON privately. Exit 2 indicates an unavailable probe. Exit 1 indicates an observed reserve violation. Samples are spaced by 250 ms plus query time. This samples device-wide memory, can miss short peaks and cannot replace framework peak counters. Compare identical inputs across stacks and window settings. Capture runtime, model hashes, precision, license review, throughput, latency, VRAM peaks, CPU RAM and failure modes. No workload or GPU runner is provisioned here.

## Release discipline

Create a separate branch for each phase. Require tests and the phase exit evidence before merging. Keep private GPU jobs off untrusted pull requests. Once a GPU host and licensed adapters are approved, configure nightly model regression on the internal runner against a frozen mounted sample. A release candidate must pass the reviewed hardware and integration gates before tagging. Build the versioned image once, record the image digest, scan and sign the offline bundle and deploy that digest without rebuilding. The development Compose file builds locally and includes a sandbox. It is unsuitable for production deployment. Verify actual egress isolation, identity, TLS, storage limits and restoration independently.

## Development proxy

Only the Nginx proxy joins the non-internal bridge used to publish ports 8000 and 8080 on 127.0.0.1. The proxy can have outbound connectivity. Application, worker and data containers remain on internal networks. Use the disposable stack for synthetic data only. Confirm the loopback bindings with `docker compose ps` on the target Docker host.
