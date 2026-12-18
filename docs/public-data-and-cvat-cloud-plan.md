# Public-data qualification and CVAT Cloud development decision

**Decision date:** 18 December 2026  
**Applies to:** Sentinel development on `feat/sentinel-harness` and subsequent work  
**Status:** Governing direction; public-data execution and live CVAT Cloud qualification are pending.

## 1. Product decision

There is no customer pilot dataset or enterprise dataset available at this stage. Do not block agent development waiting for either.

The first qualification programme must use publicly available datasets and a controlled development environment. The local Python virtual environment is the initial place for dataset preparation, model experiments, training/fine-tuning, evaluation, long-sequence stress tests and reproducibility checks. CVAT Online/Cloud is the initial annotation-platform integration target. The current hosted CVAT endpoint in the official SDK examples is `https://app.cvat.ai`.

The intended product remains an installable background desktop assistant with voice/text interaction, CVAT context awareness, supervised task orchestration, specialist annotation workers and evidence-backed completion. Using CVAT Cloud for development does **not** mean sending frames to a hosted inference service: model execution in this phase remains in the controlled development environment unless a later, explicit architecture decision changes that.

Do not claim production or enterprise readiness from public-data results. Public data is a development and benchmark bridge, not a substitute for the user's eventual enterprise data, annotation SOP or acceptance authority.

## 2. Human authority over annotation schemas

The user and their authorized human reviewers own the final attribute definitions, permitted values, interpretations, and company-specific annotation policy.

Until those are supplied:

- Preserve each public dataset's native class names, IDs, attributes, visibility fields and semantics in its own dataset adapter.
- Do not invent a universal company ontology or infer enterprise attribute definitions from a public dataset.
- Keep dataset-native labels distinct from internal agent state. For example, a tracker may internally represent `partially_occluded`, `fully_occluded`, `lost`, `reappeared` and `exit_confirmed`; it must not map those to CVAT attributes until the relevant schema is explicitly approved.
- Treat model-generated class/attribute suggestions as proposals. Human approval governs schema creation or changes.
- Record an explicit, versioned mapping from dataset-native labels/attributes to the public benchmark's CVAT project schema. Never silently rename or collapse semantics.

## 3. Public dataset programme

Use multiple datasets because RGB, thermal/infrared, adverse-weather imagery and LiDAR are different input distributions and, in LiDAR's case, different data structures. Do not treat one model trained on one dataset as evidence of general sensor competence.

| Benchmark | What it contributes | Initial use and restrictions to check |
|---|---|---|
| COCO 2017 | General RGB object detection and instance segmentation; useful for baseline boxes/masks and geometry conversion. | COCO annotations are CC BY 4.0, but the COCO Consortium does not own the underlying images; each image remains subject to its source/Flickr terms. Do not infer blanket commercial image rights. Use only after per-image rights are documented. |
| Teledyne FLIR ADAS | Paired visible and thermal imagery, including 14-bit thermal TIFF, 8-bit thermal and RGB; the official page describes 26,442 annotated frames, 15 classes and 7,498 video frames at 24 Hz. | Strong thermal benchmark and first sequential public-data candidate. The download is gated by a registration form; archive the actual download agreement/terms before use. Do not infer commercial rights from the word “free” or the landing page. |
| ACDC | Fog, night, rain and snow; 4,006 images with pixel-level panoptic labels and uncertainty masks. | Adverse-condition evaluation. The dataset is explicitly non-commercial; isolate it as research/evaluation data unless separate written permission is obtained. |
| LLVIP | 15,488 time/space-aligned visible/thermal pairs from very dark scenes, with pedestrian labels. | Paired low-light/thermal evaluation. Its terms restrict the dataset and derivatives from commercial use; do not use it to create a commercial model artefact without separate rights. |
| PandaSet | Synchronized camera and LiDAR scenes with cuboids and semantic labels; suitable for a separate 3D perception track. | **Review required.** Public descriptions have called it commercially usable, but other publicly circulated terms summaries report non-commercial restrictions. The exact current Scale/PandaSet download agreement must be captured and reconciled before training; do not assume commercial permission. This is a separate 3D point-cloud adapter, not a 2D box dataset. |
| Waymo Open Dataset | Multi-camera and LiDAR sequences with 3D perception labels and long temporal segments. | Explicitly non-commercial. Its March 2025 terms define derivative IP to include models, weights and parameters trained/refined/tuned on the data, and prohibit use/deployment in production systems or primarily commercial purposes. Research-only; never promote those weights to the commercial product. |\n| BDD100K / MOTChallenge | Longer RGB video and temporal tracking benchmarks, depending on the selected split and annotation type. | BDD100K's stated commercial rights are limited to BDD members and affiliates; confirm membership/license. MOTChallenge must be checked per source dataset and challenge terms. Do not assume every video frame is annotated or that image labels provide tracking ground truth. |

### Dataset admission record

Before any dataset is used, create a dataset manifest outside the Git checkout containing:

- dataset name, official source URL, release/version and retrieval date;
- license/terms URL, local copy or hash of the terms, allowed use and restrictions;
- original archive hashes and file inventory;
- modality, bit depth, resolution, frame rate, sequence boundaries and calibration metadata where relevant;
- class/attribute schema, annotation type, coordinate convention and source label IDs;
- train/calibration/test split manifest grouped by complete sequence, source or scene;
- preprocessing version and all derived-artifact hashes.

Never commit raw public datasets, customer media, exported annotations, model weights, credentials or large run outputs to Git. Use ignored external data/model/run roots. Keep only manifests, code, small synthetic fixtures and non-sensitive aggregate reports in the repository.

### License gate

“Publicly downloadable” does not mean public domain, commercially reusable, or redistributable. ACDC and LLVIP are non-commercial. Waymo's current terms expressly include trained/refined/tuned model weights in derivative IP and prohibit use of the dataset or those models in production systems or primarily commercial purposes. COCO annotations are CC BY 4.0 but underlying images have third-party rights; Open Images lists image licenses in its metadata but warns that users must verify each image. FLIR's download form does not expose its complete use agreement on the landing page. PandaSet has conflicting public license descriptions, so its current download terms must be reviewed before any training intended for commercial use. BDD100K has limited commercial membership rights. A model trained on restricted data must not be promoted or deployed commercially unless the exact dataset terms permit it or written permission has been obtained. Keep research-only data and derived weights isolated and clearly labelled. Prefer verified commercial-use datasets and model checkpoints for artefacts intended for the product.

## 4. Training and evaluation approach

### Repository implementation

The first fail-closed dataset controls now live in `sentinel/datasets/`:

- `contracts.py`: versioned dataset, license and sequence records. One source group cannot appear in multiple splits.
- `admission.py`: checks recorded permitted activities, requires commercial permission for commercial runs, verifies frame/annotation inventory SHA-256 values, and rejects dataset roots inside the Git checkout.
- `splits.py`: deterministic train/calibration/test assignment at the source-group level, never at the individual-frame level.
- `cli.py`: validates a manifest and freezes deterministic split assignments without copying raw media.

Create the virtual environment and install the project requirements first. The manifest is JSON and must describe a terms review that a human has actually completed; do not mark terms approved just to make the command pass.

```powershell
python -m venv .venv
. .venv/Scripts/Activate.ps1
python -m pip install -r sentinel/requirements.txt
python -m sentinel.datasets --help
python -m sentinel.datasets split C:/datasets/FLIR/manifest.json C:/datasets/FLIR/manifest.split.json --repo-root . --seed flir-release-v1
python -m sentinel.datasets validate C:/datasets/FLIR/manifest.split.json --root C:/datasets/FLIR --repo-root . --activity evaluation
```

For commercial training or evaluation, add `--commercial`; the license record must explicitly include `commercial_use`. Keep the dataset, inventories, split manifest, checkpoints and detailed predictions outside the checkout. Commit only code, schemas, license/manifest templates with no private paths, and non-sensitive aggregate scorecards. The CLI validates file inventory digests, not the semantic correctness of the annotations or the dataset publisher's ownership of third-party imagery.

For a source whose images have separate licenses (for example, an Open Images subset), set `requires_per_asset_license: true` and provide an `asset_license_inventory` JSONL file with its SHA-256. The sequence's `frame_inventory` is then JSONL too. Each line identifies one raw file; multiple modalities can share a frame index but use distinct `asset_id` values.

Frame inventory example:

```json
{"frame_idx":0,"asset_id":"image-0001-rgb","relative_path":"images/0001.jpg","sha256":"<64-hex-file-digest>","modality":"rgb"}
{"frame_idx":1,"asset_id":"image-0002-rgb","relative_path":"images/0002.jpg","sha256":"<64-hex-file-digest>","modality":"rgb"}
```

Per-asset license inventory example:

```json
{"asset_id":"image-0001-rgb","source_url":"https://source.example/item/0001","license_name":"CC BY 2.0","license_url":"https://creativecommons.org/licenses/by/2.0/","attribution":"Creator name / source title","status":"approved","permitted_activities":["training","evaluation"],"reviewed_by":"reviewer-id","reviewed_on":"2026-12-18"}
{"asset_id":"image-0002-rgb","source_url":"https://source.example/item/0002","license_name":"CC BY 2.0","license_url":"https://creativecommons.org/licenses/by/2.0/","attribution":"Creator name / source title","status":"approved","permitted_activities":["training","evaluation"],"reviewed_by":"reviewer-id","reviewed_on":"2026-12-18"}
```

The CLI requires exact coverage: every asset in the raw frame inventory must have one approved license record, with no orphan license records. It verifies raw file hashes and checks the requested activity against every individual record. Do not put placeholder reviewers, fabricated attribution, or guessed license permissions into these records.


1. **Establish executable baselines first.** Run the current Sentinel pipeline only as a deterministic contract/fixture baseline. `BlobDetector` and `VirtualSam` are stand-ins, not learned detection or SAM segmentation.
2. **Add real providers behind stable interfaces.** Evaluate exact checkpoints, code versions, weight digests, preprocessing, runtime and licenses. Do not select models by name or benchmark headline alone.
3. **Train by task and modality.** Keep RGB detection/segmentation, thermal detection/segmentation, video tracking and LiDAR 3D detection/segmentation as distinct experiments. Fuse sensors only where the dataset has true synchronization/calibration and the evaluation supports it.
4. **Separate train, calibration and test by complete sequence/source.** No random adjacent-frame split. Freeze the test set and do not tune thresholds on it.
5. **Report model and system results separately.** Model metrics include detection precision/recall and AP at IoU thresholds, box IoU, mask IoU/boundary quality, class-wise performance, and tracking IDF1/HOTA/identity switches/fragmentation where ground truth supports them. System metrics include end-to-end time, first-preview latency, peak CPU/GPU RAM, disk/cache use, throughput, retry count, checkpoint recovery and CVAT write/readback correctness.
6. **Test hard negatives and difficult conditions.** Include empty scenes, tiny objects, overlapping objects, partial and complete occlusion, blur, low contrast, image saturation, thermal crossover, fog/night degradation, scene cuts, frame drops, late entries and true exits.
7. **Do not turn confidence into truth.** Calibrate confidence on held-out data. Unqualified or ambiguous cases go to review. Report denominators, per-class/per-condition metrics and uncertainty; do not hide unsupported classes behind a single aggregate score.

A dedicated long-sequence reliability suite must stream at least 2,000 frames and then longer stress sequences without loading the full video into memory. It must test overlapping windows, global track-ID continuity, durable checkpoints, pause/resume, worker crash/restart, disk pressure and exact coverage accounting. Long-sequence stress tests validate orchestration and memory safety; they do not establish perception accuracy unless the entire sequence has suitable reference annotations.

Tracking must distinguish visible, partial occlusion, full occlusion, temporarily lost, reappeared and confirmed exit states. A detector miss or occlusion is not an exit. Emit a CVAT outside/termination event only when the applicable task policy and evidence support confirmed departure from the frame. Preserve track uncertainty instead of fabricating geometry while an object is fully hidden.

## 5. CVAT Online/Cloud integration

Use CVAT Online/Cloud as the first live CVAT integration target. Implement the adapter against the documented REST API/Python SDK rather than browser DOM automation or direct database access.

Initial hosted endpoint: `https://app.cvat.ai`.

The first live connection must:

1. accept the host and a PAT through local secret storage/environment injection; never hardcode or print the token;
2. authenticate and record the authenticated user and server/API version;
3. check SDK/server compatibility before using high-level SDK operations;
4. enumerate only the authorized test projects/tasks and read labels, attributes, jobs, frame count and existing annotations;
5. create or use a dedicated disposable benchmark project/task, never a customer's live task;
6. import a small, license-approved public subset and verify frame order, offsets, image dimensions and label/attribute schema;
7. run read-only inspection first; then use a separate read/write PAT and explicit human approval for additive writes on the disposable task;
8. compare the CVAT readback with the exact approved payload and record a receipt; uncertain writes require reconciliation, never blind retry;
9. verify that targeted undo removes only agent-owned shapes whose current content still matches the recorded post-state.

Use an expiring, least-privilege PAT. Start with read-only permissions; enable read/write only when the disposable write gate is ready. The token must be stored outside Git and omitted from logs, test output and screenshots. The user must create the test project and provide access through a secure local configuration path; credentials must not be pasted into chat.

CVAT documents compatibility between the server API and SDK/CLI major and minor versions. Therefore do not assume the existing local Community CVAT 2.42.0 pin is the Cloud version. Probe the actual Cloud server and select/pin the compatible SDK version. Keep all edition/workflow-specific behavior behind adapter capability checks so a later Enterprise adapter can map company job stages, review policies, organizations, roles and access controls without changing the perception core.

CVAT Online test success proves only the capabilities exercised on that Online account and version. It does not prove Enterprise SSO, permissions, company workflow stages, concurrency behavior or deployment security. Re-run the adapter conformance suite against Enterprise once the user's environment and policies are supplied.

## 6. Development and release gates

| Gate | Required evidence | Not sufficient |
|---|---|---|
| D0 — Dataset admission | Recorded terms, hashes, schema and sequence-level splits | A download link or dataset name |
| D1 — Reproducible environment | Clean venv install, pinned dependencies, deterministic CPU baseline, hardware probe | Passing synthetic tests alone |
| D2 — CVAT Cloud read | Version handshake, PAT scope, task/job/label/frame inventory and repeatable snapshot | Browser page is open |
| D3 — Real perception | Real checkpoint and weights, real public data, frozen test results and per-condition metrics | BlobDetector/VirtualSam or fixture outputs |
| D4 — Long video | 2,000+ frame streaming, exact coverage, checkpoints and recovery evidence | A short synthetic demo |
| D5 — Safe Cloud write | Disposable-task create/readback/undo, approval binding and failure reconciliation | HTTP 200 or returned shape IDs alone |
| D6 — Public-data qualification | Independent sequence-level scorecards, limitations and license sign-off | One aggregate accuracy number |
| D7 — Enterprise adaptation | Enterprise capability/workflow conformance, human-approved ontology, roles and real customer SOP | Assuming Cloud and Enterprise are identical |

No automatic attribute-definition approval or autonomous modification of human-owned annotations is enabled by this decision. Supervised proposals and human-approved additive writes remain the initial safety envelope. Broader autonomy is a separate release gate after quality, permissions and real-server concurrency are qualified.

## 7. References

- CVAT SDK overview: https://docs.cvat.ai/docs/api_sdk/sdk/
- CVAT hosted PAT authentication example: https://docs.cvat.ai/docs/api_sdk/sdk/examples/authentication/
- CVAT access token permissions and expiry: https://docs.cvat.ai/docs/api_sdk/access_tokens/
- CVAT SDK/server version compatibility: https://docs.cvat.ai/docs/api_sdk/
- COCO terms of use: https://cocodataset.org/dataset/termsofuse.htm\n- Open Images per-image license metadata and disclaimer: https://github.com/openimages/dataset/blob/main/READMEV2.md\n- Waymo Open Dataset March 2025 non-commercial license: https://waymo.com/open/terms/\n- Scale Nucleus Open Source Licenses (COCO/Open Images third-party notices): https://scale.com/legal/nucleus-os\n- BDD100K license: https://github.com/bdd100k/bdd100k/blob/master/doc/source/license.rst
- FLIR ADAS dataset: https://oem.flir.com/en-in/solutions/automotive/adas-dataset-form/
- ACDC dataset and license: https://acdc.vision.ee.ethz.ch/
- LLVIP dataset and license: https://bupt-ai-cz.github.io/LLVIP/
- PandaSet: https://pandaset.org/ref-thinkautonomous.html
- BDD100K license: https://github.com/bdd100k/bdd100k/blob/master/doc/source/license.rst
- MOTChallenge evaluation: https://github.com/JonathonLuiten/TrackEval

**Evidence status:** This document records project direction and a qualification plan. It does not claim that datasets have been downloaded, models trained, a CVAT Cloud account connected, or any live Cloud write tested.
