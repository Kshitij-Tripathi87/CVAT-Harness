# Public-data training and CVAT Cloud execution plan

## First experiment: HIT-UAV v1.2.1

The first runnable experiment is implemented under \`experiments/hit_uav/\`.

- Official Zenodo record: https://zenodo.org/records/7633134
- Official upstream repository: https://github.com/suojiashun/HIT-UAV-Infrared-Thermal-Dataset
- Paper: https://www.nature.com/articles/s41597-023-02066-6
- Maintainer clarification of the normal XML coordinate format: https://github.com/suojiashun/HIT-UAV-Infrared-Thermal-Dataset/issues/6

The downloader resolves the ZIP through the Zenodo record API, checks the reviewed MD5, then records a SHA-256. It extracts only the paired image files and \`normal_xml\` Pascal VOC annotations. It refuses unknown classes, malformed XML, invalid boxes, image/XML dimension mismatches, ambiguous image pairing and missing split labels.

Published split counts are expected to be 2,029 train, 290 validation and 579 test images. The script fails rather than inventing a random image-level split when it cannot verify the archive's published split directories or split files.

Four dataset-native classes are trained: Person, Car, Bicycle and OtherVehicle. DontCare instances are counted but excluded from supervised classes. These are benchmark categories only; they do not define the eventual company ontology or attributes.

## Model and evaluation

The first run trains a Torchvision Faster R-CNN MobileNetV3 320 FPN detector from random initialization. No external pretrained detector or backbone weights are loaded. This gives us an auditable baseline that tests the complete data/box/training/evaluation path before transfer learning is introduced.

Each epoch records mean train loss and validation metrics. The checkpoint is selected only on validation mAP@[0.50:0.95]. After selecting the checkpoint, the published test split is evaluated once. Per-class AP50, AP75, AP50:95, precision and recall are retained.

The internal AP implementation is documented in every run report. It is VOC-style interpolated AP with greedy one-to-one matching, not pycocotools COCOeval. Do not compare its headline values directly with papers unless the evaluation protocol is made identical.

## License and provenance

The Zenodo record and upstream repository have displayed different license signals (Zenodo CC0 metadata versus an upstream CC BY 4.0 badge). The experiment captures the Zenodo API license and archive hashes, retains upstream attribution and labels commercial product clearance as unresolved. The model checkpoint is a research artifact until the dataset rights are reconciled. It is not automatically promoted into a commercial build.

The workflow stores the ZIP and extracted frames under the GitHub runner temporary directory, never in the checkout. It uploads the checkpoint and detailed report as a 14-day workflow artifact and commits only the aggregate metrics/provenance report to \`reports/public-data/hit-uav/\`.

## Run

The push-triggered workflow is \`.github/workflows/hit-uav-training.yml\`. It creates a fresh Python 3.12 virtual environment, installs pinned CPU PyTorch/Torchvision wheels, runs parser tests, downloads and validates the public archive, trains, evaluates, and commits the aggregate report.

Local Linux example:

\`\`\`bash
python -m venv .venv
. .venv/bin/activate
python -m pip install --index-url https://download.pytorch.org/whl/cpu torch==2.13.0 torchvision==0.28.0
python -m pip install -r experiments/hit_uav/requirements.txt
python -m pytest experiments/hit_uav/tests -q
python experiments/hit_uav/prepare.py --data-root /data/cvat-harness/hit-uav
python experiments/hit_uav/train.py --index /data/cvat-harness/hit-uav/prepared/index.json --output /data/cvat-harness/runs/hit-uav --epochs 12 --archive-md5 bb6c5a33659b7507eae83458729c6109 --archive-sha256 <sha256-from-preparation-report>
\`\`\`

PowerShell:

\`\`\`powershell
py -3.12 -m venv .venv
.\\.venv\\Scripts\\Activate.ps1
python -m pip install --index-url https://download.pytorch.org/whl/cpu torch==2.13.0 torchvision==0.28.0
python -m pip install -r experiments/hit_uav/requirements.txt
python -m pytest experiments/hit_uav/tests -q
python experiments/hit_uav/prepare.py --data-root D:\\cvat-harness-data\\hit-uav
\`\`\`

## Follow-on dataset sequence

1. FLIR ADAS: acquire from Teledyne's official registration route; archive the exact download agreement and checksum before using a mirror or promoting derived weights.
2. Anti-UAV410: obtain the official release and verify terms and the dataset split. Do not make a third-party Google Drive mirror the provenance authority.
3. CST-Anti-UAV: keep in a clearly isolated non-commercial research/evaluation lane; do not use its outputs as commercial product weights.
4. DARPA Invisible Headlights: browse the public S3 bucket selectively; verify the actual dataset terms and distribution statement from the registry/README before download.
5. LLVIP: research-only under the project's non-commercial terms. Use raw video package when temporal evaluation is intended.
6. M2P2, Seeing Through Fog, BU-TIV, CAMEL and YGDIR: add one by one after validating storage, sensor format, label coverage and license. M2P2 is multi-terabyte; download only a deliberately selected run/chunk.

Do not create one universal CVAT project schema from these datasets. Use separate benchmark projects or tasks with the original dataset-native labels. Human-approved company attributes are introduced later.

## Multi-sensor data handling

Keep raw 14/16-bit thermal, hyperspectral frames, LiDAR point clouds, calibration files and synchronization metadata outside CVAT and outside Git. For visual annotation, create a display derivative (for example 8-bit tone-mapped image), and store its source hash, transform parameters and output hash in the external manifest. Never replace the raw data with a tone-mapped copy.

For LiDAR, preserve the original point cloud and calibration. If a 2D projection is created for a particular task, store it as a derivative and never represent a 2D box as a native 3D cuboid.

## CVAT Online

The existing Online adapter supports the shared task operations and PAT-based SDK connection construction. Live account qualification still requires a CVAT Online PAT stored in the local secret store/GitHub Actions secret, a disposable organization/project/task, server/API version preflight, read-only inspection, then a separately approved additive write/readback/undo rehearsal. Optional account-plan capabilities remain disabled until the real account is probed.

Never put a CVAT PAT in source code, a public issue, logs, this document or the dataset artifact.
