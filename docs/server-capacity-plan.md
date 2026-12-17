# CVAT Harness server capacity plan

**Design target:** one offline server serves 30-40 annotators over a private LAN. Their desktops run the CVAT interface in a browser. Detection, segmentation, tracking, model training, and storage stay on the server.

I interpreted "without inference" as **without NVLink between GPUs**. The server still runs inference. Each job uses one GPU at a time, so the design does not depend on combining GPU memory across cards.

Your starting hardware is **2x AMD EPYC 9454, 768 GB RAM, 2x RTX PRO 6000 Blackwell Server Edition GPUs, a 960 GB NVMe drive, and 12 TB of storage**. The chassis should be qualified for a possible third GPU. Each specified GPU has 96 GB of its own memory. Two cards therefore provide two independent 96 GB execution slots, rather than one 192 GB slot. AMD lists 48 cores per EPYC 9454, giving this two-socket system 96 physical cores.

> **Verification record (added in this checkout, 2026-12-17).**
> `feat/sentinel-harness` exists in the local CVAT-Harness checkout at `0e45588`
> (5 commits: `adb5974`, `42005f0`, `69584e8`, `ba0cf8d`, `0e45588`), and the
> 124-test suite was re-run and passed on this machine. The branch had not been
> pushed to `origin`, which is why GitHub branch search could not find it.
> The CVAT write path (single writer, journaled intent, readback, reconcile,
> undo by session, human-shape protection) is implemented and tested against a
> fake adapter; live-server behavior remains unproven.

## What the 40-user target means

Forty people may be logged in and annotating at once. Your selected workload allows **up to 10 simultaneous requests for new model suggestions**. Those 10 requests can wait or run in parallel according to available GPU capacity. They do not imply that 10 large models must execute at the same instant.

| Work | Expected user experience | Server treatment |
|---|---|---|
| Open a task, browse frames, edit annotations | Responsive during model processing | Reserve CPU, database, storage, and network capacity for CVAT |
| Request suggestions for a short range | Show the first reviewed preview promptly | Priority queue and bounded GPU windows |
| Submit a long video | Continue annotating while processing runs | Durable bulk queue with saved progress |
| Review model proposals | Human accepts or corrects suggestions | Preserve human edits and record decisions |
| Train or update a model | Run in a controlled maintenance window | Separate resource budget and quality gate |

The provisional pilot goals are **p95 interface actions under 2 seconds** and **p95 first preview under 10 seconds for a defined short job**, while 10 users request suggestions. These are acceptance targets, not measured performance. A full-video deadline needs representative video sizes and a server benchmark.

## Server layout

```mermaid
flowchart TB
    A["30-40 browser desktops"] --> B["LAN ingress and TLS"]
    B --> C["CVAT UI and API"]
    B --> D["Harness API and scheduler"]
    D --> E["PostgreSQL queue and ledger"]
    D --> F["CPU decode and validation"]
    F --> G["GPU 0 worker"]
    F --> H["GPU 1 worker"]
    G --> I["Proposed annotations"]
    H --> I
    I --> J["Human review"]
    J --> K["Guarded CVAT write and readback"]
```

CVAT remains available while model jobs run. The Harness scheduler accepts a request, records its inputs and budgets, and assigns bounded work to a worker. A worker writes **candidate artifacts**. A separate commit path handles approved CVAT changes and verifies what CVAT stored.

That commit path carries forward the Sentinel behavior in this repository: a single writer for a task, a journaled write intent, readback, reconciliation after an uncertain response, undo by session, and protection of existing human annotations. Real-server behavior must still be demonstrated because the Sprint tests used a fake CVAT adapter.

## How two GPUs handle large jobs without NVLink

A video is divided into bounded frame windows. Detection and segmentation for a window run on one card. Tracking state remains with that worker across adjacent windows where possible. At a checkpoint, the worker saves the compact state needed to resume. A second GPU can process a different task or an independent part of a workload whose identity boundaries are well defined.

The first configuration to benchmark is:

| GPU | Starting assignment | Why |
|---|---|---|
| **GPU 0** | Short detection and segmentation requests | Keeps interactive previews moving |
| **GPU 1** | Video windows and queued bulk jobs | Keeps long jobs progressing |

Both GPUs may hold the same pinned model if request volume makes that worthwhile. The scheduler can then send a short request to whichever card becomes available. Model placement is an operational choice made from measured load and memory use.

For each 96 GB card, the plan begins with an **80 GB admission ceiling for a measured job peak**, retaining at least 16 GB uncommitted. That is a cautious starting limit, not an assertion that every model uses 80 GB. We will adjust it using the actual model's allocated and reserved memory, decoder buffers, and worst-case frames.

NVIDIA documents MIG configurations of up to four 24 GB instances, two 48 GB instances, or one full 96 GB instance for this GPU family. We should first measure full-card workers, then test MIG with models that fit a slice. Four slices divide compute resources as well as memory, so their benefit has to appear in measured latency and completed jobs per hour.

## Resource optimization

The largest saving comes from controlling **how much of a video is processed at once** and **which frames receive expensive segmentation**.

1. **Stream and checkpoint video.** Decode a limited window, process it, save its predictions and tracking state, then release its buffers. A restart resumes from the first incomplete window.
2. **Detect before segmenting.** Run a detector on a suitably scaled frame or tiles. Apply the segmentation model to candidate crops. Measure missed objects before reducing resolution or detector frequency.
3. **Measure detection cadence.** Tracking can propagate between detector refreshes, but a longer interval may miss entering, small, or occluded objects. Choose the interval using recall and ID-switch measurements on real videos.
4. **Batch compatible requests.** Combine suitable image crops from different requests within a bounded batch. Keep task identity and output attribution intact.
5. **Cache by content and model version.** Reuse eligible decoded keyframes or embeddings with a fixed cache size and expiry. A model update produces a different cache key.
6. **Apply backpressure.** Admit work only when its predicted GPU memory, CPU buffer, temporary disk, and queue limits fit. Tell the user that a large job is queued and show its progress.

The 768 GB of RAM helps with decoding, staging, CVAT, and database activity. It does not expand a GPU's local 96 GB memory. CPU tracking, geometry checks, annotation packaging, and quality scoring should stay on CPU where benchmarks show that this reduces GPU contention.

## Storage, network, and physical qualification

Keep the **960 GB NVMe** for the operating system, container images, database, and queue state. Original media and bounded working artifacts belong on the **12 TB tier**. Before assigning quotas, establish whether 12 TB is raw or usable after RAID, whether the NVMe is mirrored, and where offline backups reside. The backup must survive a failure of this server.

The network benchmark must include 40 people browsing image tiles while files are ingested and model jobs run. The plan proposes redundant **10 GbE as a minimum target**, with **25 GbE preferred for substantial bulk ingest**. That is a proposed requirement pending the actual NIC, switch, and workload measurements.

NVIDIA specifies PCIe Gen 5 x16 and **400-600 W** for the Server Edition. The chassis must support passive GPU cooling, the required slots and power, both CPUs, and the proposed third-card configuration. The third card should only be added after power, airflow, PCIe placement, and the two-card bottleneck are verified.

## Model development path

The Sentinel sprint provides useful contracts and controls, but its `BlobDetector` and `VirtualSam` are stand-ins. Advance the model in this order:

1. **Get the exact Sentinel revision and rerun its tests.** Record the branch, commit, dependency versions, and golden-set scorecard. (Satisfied in this checkout: `0e45588`, 124 tests passing.)
2. **Connect one real detector and one real segmentation model** behind those interfaces. Pin code and weight digests. Run actual RGB, fog, and thermal samples through the complete path.
3. **Evaluate video tracking with real labels.** Report object recall, strict box and mask quality, ID switches, and human correction time by scenario.
4. **Create reviewed training data.** Split by complete video and camera or collection site so nearby frames do not appear across training and test sets.
5. **Fine-tune only where the measured errors justify it.** The reported recall of 0.55-0.64, especially on merged or occluded objects, makes detector recall the first candidate. A change ships only after the same locked test set shows its quality and resource cost.

The earlier four-condition prototype demonstrated image-level tags and a CVAT Cloud import. Its real fog, thermal, and seasonal results do **not** establish a capable detector and tracker for this deployment. The Sentinel synthetic scorecard is also a regression baseline until it is repeated on representative real data.

## Capacity test and deployment gates

We need a replayable sample containing small and large images, long video, crowded frames, partial occlusion, actual thermal frames, and real low-visibility scenes. For each job, record frame count, resolution, objects per frame, duration, annotation size, and model version.

| Test stage | What we run | Decision it supports |
|---|---|---|
| **One GPU** | Real models on representative image and video jobs | Per-model latency, quality, VRAM peak, decoder and CPU cost |
| **Two GPUs** | Short requests mixed with a long-video backlog | Scheduling policy, queue age, throughput, model placement |
| **40-seat load** | 1, 10, 20, then 40 active browser users, with 0, 5, and 10 suggestion requesters | Whether CVAT stays responsive throughout an eight-hour shift |
| **Fault and recovery** | Worker termination, full queue, low disk space, interrupted CVAT write, server restore | Whether completed work and review decisions survive failures |
| **Third-GPU decision** | Repeat the measured bottleneck with a third worker profile | Whether a third card improves the limiting metric |

During the eight-hour run, measure p50 and p95 interface latency, preview time, queue wait, completed **human-reviewed** units per hour, GPU memory and utilization, CPU use by socket, disk I/O, and network throughput. A third GPU helps only if GPU service capacity is the constraint. If storage, decode, database, or the interface is limiting throughput, fix that constraint first.

## Implementation order

| Step | Concrete deliverable | Completion condition |
|---|---|---|
| **1. Reconcile source and hardware** | Obtain `feat/sentinel-harness` at `0e45588`, identify the installed CVAT edition, confirm GPU quantity, storage layout, network, and chassis | Reproduce the reported tests and capture a hardware inventory |
| **2. Prove real models on one GPU** | Pinned detector, segmenter, tracker, and representative evaluation | Record real quality, latency, and memory peaks |
| **3. Build durable scheduling** | Admission limits, short and bulk queues, window checkpoints, per-task ordering, cancellation, quotas, and telemetry | Restart and conflict tests preserve predictions and human work |
| **4. Qualify two GPUs** | One worker per device and measured model placement; optional MIG experiment | Demonstrate improved throughput while meeting preview and quality targets |
| **5. Run the 40-seat pilot** | Full-shift LAN workload and a repeat with one worker unavailable | Publish observed latency, queue age, throughput, and recovery results |
| **6. Package offline deployment** | Pinned images and models, LAN TLS, access controls, monitoring, backup, and restore procedure | Operators complete a restore rehearsal and approve the measured capacity |

**The main unresolved inputs are the real model and representative labeled jobs, and the usable storage and network layout.** The Sentinel source is resolved as of this checkout (see the verification record above).

## Desktop client and voice control

Annotators may install a thin **CVAT Harness desktop client** while every agent and model runs on the central server. Forty installed clients do not mean forty model copies: they share the server's model workers and need no desktop GPU. The first client release can wrap the supported CVAT interface and add a Harness task panel.

**Voice path (design, not yet deployed):**

1. A small wake-word detector runs locally on each desktop's CPU while voice is enabled. Idle desktops consume no GPU capacity.
2. On a match the client visibly enters **listening** mode and streams the command audio over the LAN to server speech recognition on reserved CPU workers.
3. The server resolves live task context (task, selected frame range, labels, selected object, annotation revision) and compiles a constrained command (grammar first, VLM only for ambiguous input, always schema-validated).
4. The client shows an **action card** with the resolved scope before anything runs. A CVAT write still passes human approval and the guarded commit path.
5. States are explicit: **ready -> listening -> understanding -> working -> review/result**. The wake word interrupts speech and starts a new request; a stop control ends recording immediately. Push-to-talk and typing remain for noisy rooms.

Capacity tests must include 1, 5 and 10 simultaneous voice commands during video jobs, plus missed/accidental activations, shared-room speech, microphone permissions and sleep/resume. Measured stages: speech to transcript, transcript to action card, action to first preview.

> **Verification note.** The plan revisions for voice (`886514b`, `9617d29`) were made in a different workspace checkout and are not in this repository. This section is the consolidated record in this checkout. The voice command state machine lives in `sentinel/ui/voice_command.py` with tests.