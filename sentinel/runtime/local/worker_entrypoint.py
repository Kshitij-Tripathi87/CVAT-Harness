"""Local/on-prem worker launcher with no AWS or cloud-inference dependency."""
from __future__ import annotations

from dataclasses import dataclass
import logging
import os
from pathlib import Path
import signal
import threading
from typing import Mapping

from sentinel.core.deployment_policy import DataEgressPolicy
from sentinel.runtime.contracts import WorkerProfile
from sentinel.runtime.local.artifacts import LocalArtifactStore
from sentinel.runtime.local.sqlite_stage_store import SQLiteStageStore
from sentinel.runtime.poller import StagePoller
from sentinel.runtime.vision_stages import (
    register_cpu_vision_stages,
    register_sam3_image_stage,
    register_sam3_video_stage,
)
from sentinel.runtime.worker import StageWorker
from sentinel.runtime.supervisor import hard_deadline, require_supervisor
from sentinel.vision.sam3_backend import Sam3Backend, Sam3BackendConfig, Sam3CheckpointPin


LOGGER = logging.getLogger("cvat_harness.local_worker")


@dataclass(frozen=True)
class LocalWorkerSettings:
    worker_id: str
    state_dir: Path
    capabilities: frozenset[str]
    poll_interval_seconds: float
    sam3_image_checkpoint: str | None
    sam3_image_sha256: str | None
    sam3_video_checkpoint: str | None
    sam3_video_sha256: str | None
    sam3_source_revision: str | None
    sam3_licence_receipt_id: str | None
    sam3_licence_approved: bool
    max_frames_per_window: int

    @classmethod
    def from_env(cls, environ: Mapping[str, str] | None = None) -> "LocalWorkerSettings":
        env = os.environ if environ is None else environ
        capabilities = frozenset(
            item.strip()
            for item in env.get(
                "PVH_WORKER_CAPABILITIES",
                "cpu,geometry,vision.optical-flow",
            ).split(",")
            if item.strip()
        )
        if "cpu" not in capabilities:
            raise ValueError("local worker profile must include cpu")
        if not capabilities:
            raise ValueError("local worker capability profile is empty")
        sam_caps = {"vision.sam3.image", "vision.sam3.video"}.intersection(capabilities)
        if sam_caps and not {"gpu", "cuda"}.issubset(capabilities):
            raise ValueError("local SAM3 profiles must explicitly advertise gpu and cuda")
        if len(sam_caps) > 1:
            raise ValueError("run SAM image and SAM video as separate local worker profiles to bound VRAM")
        window = int(env.get("PVH_SAM3_MAX_FRAMES_PER_WINDOW", "64"))
        if not 1 <= window <= 512:
            raise ValueError("SAM3 frame window must be between 1 and 512")
        if int(env.get("PVH_WORKER_MAX_CONCURRENCY", "1")) != 1:
            raise ValueError("worker processes are single-stage; scale by process count")
        return cls(
            worker_id=env.get("PVH_WORKER_ID", "local-worker").strip(),
            state_dir=Path(env.get("PVH_LOCAL_STATE_DIR", "~/.local/share/cvat-harness")).expanduser(),
            capabilities=capabilities,
            poll_interval_seconds=float(env.get("PVH_WORKER_POLL_INTERVAL", "0.5")),
            sam3_image_checkpoint=env.get("PVH_SAM3_IMAGE_CHECKPOINT"),
            sam3_image_sha256=env.get("PVH_SAM3_IMAGE_SHA256"),
            sam3_video_checkpoint=env.get("PVH_SAM3_VIDEO_CHECKPOINT"),
            sam3_video_sha256=env.get("PVH_SAM3_VIDEO_SHA256"),
            sam3_source_revision=env.get("PVH_SAM3_SOURCE_REVISION"),
            sam3_licence_receipt_id=env.get("PVH_SAM3_LICENCE_RECEIPT_ID"),
            sam3_licence_approved=env.get("PVH_SAM3_LICENCE_APPROVED", "").lower() == "true",
            max_frames_per_window=window,
        )


def _pin(settings: LocalWorkerSettings, *, video: bool) -> Sam3CheckpointPin:
    checkpoint = settings.sam3_video_checkpoint if video else settings.sam3_image_checkpoint
    digest = settings.sam3_video_sha256 if video else settings.sam3_image_sha256
    if not checkpoint or not digest:
        raise ValueError("explicit local SAM3 checkpoint path and SHA-256 are required")
    if not settings.sam3_source_revision or not settings.sam3_licence_receipt_id:
        raise ValueError("SAM3 source revision and licence receipt are required")
    return Sam3CheckpointPin(
        model_id="sam3.1-video" if video else "sam3-image",
        version="sam3.1" if video else "sam3",
        path=Path(checkpoint).expanduser(),
        sha256=digest.lower(),
        source_revision=settings.sam3_source_revision.lower(),
        licence_receipt_id=settings.sam3_licence_receipt_id,
        use_authorized=settings.sam3_licence_approved,
    )


def build_local_worker(settings: LocalWorkerSettings) -> tuple[StageWorker, StagePoller]:
    """Use SQLite WAL and local artifacts. No network, AWS or model hub is contacted."""
    needs_image = "vision.sam3.image" in settings.capabilities
    needs_video = "vision.sam3.video" in settings.capabilities
    if needs_image and needs_video:
        raise ValueError("run SAM image and SAM video as separate local worker profiles to bound VRAM")
    store = SQLiteStageStore(settings.state_dir / "stages.sqlite3")
    artifacts = LocalArtifactStore(settings.state_dir / "artifacts", namespace="cvat-harness")
    profile = WorkerProfile(
        worker_id=settings.worker_id,
        capabilities=settings.capabilities,
        max_concurrency=1,
        lease_seconds=60.0,
    )
    worker = StageWorker(store, profile, artifacts=artifacts)
    worker._resource_closers = []
    register_cpu_vision_stages(worker)

    if needs_image or needs_video:
        try:
            import torch
        except ImportError:
            raise RuntimeError("the SAM3 local profile requires its approved PyTorch runtime") from None
        if not torch.cuda.is_available():
            raise RuntimeError("the SAM3 profile requires a qualified local CUDA device")
        image_pin = _pin(settings, video=False) if needs_image else None
        video_pin = _pin(settings, video=True) if needs_video else None
        backend = Sam3Backend(
            Sam3BackendConfig(
                image_checkpoint=image_pin,
                video_checkpoint=video_pin,
                device="cuda",
                max_frames_per_window=settings.max_frames_per_window,
            )
        )
        if needs_image:
            backend.load_image()
            register_sam3_image_stage(worker, backend)
        if needs_video:
            backend.load_video()
            register_sam3_video_stage(worker, backend)
        backend_close = getattr(backend, "close", None)
        if callable(backend_close):
            worker._resource_closers.append(backend_close)

    poller = StagePoller(
        worker,
        poll_interval_seconds=settings.poll_interval_seconds,
    )
    return worker, poller


def main() -> None:
    logging.basicConfig(
        level=os.environ.get("PVH_LOG_LEVEL", "INFO").upper(),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    require_supervisor()
    with hard_deadline(120):
        settings = LocalWorkerSettings.from_env()
        if DataEgressPolicy.from_env().profile == "disconnected_desktop" and "gpu" in settings.capabilities:
            raise RuntimeError("advanced inference disabled in disconnected desktop mode")
        worker, poller = build_local_worker(settings)
    stop = threading.Event()

    def request_stop(_signum, _frame):
        LOGGER.info("local worker shutdown requested")
        stop.set()

    signal.signal(signal.SIGTERM, request_stop)
    signal.signal(signal.SIGINT, request_stop)
    LOGGER.info(
        "local worker started id=%s state_dir=%s capabilities=%s",
        settings.worker_id,
        settings.state_dir,
        ",".join(sorted(settings.capabilities)),
    )
    try:
        if os.environ.get("PVH_WORKER_ONCE", "").lower() == "true":
            poller.run_once()
        else:
            poller.run_forever(stop)
    finally:
        for close in reversed(getattr(worker, "_resource_closers", [])):
            try:
                close()
            except Exception as exc:
                LOGGER.error("local worker resource shutdown failed (%s)", type(exc).__name__)
        close_store = getattr(worker.store, "close", None)
        if callable(close_store):
            close_store()
    LOGGER.info("local worker stopped")


if __name__ == "__main__":
    main()
