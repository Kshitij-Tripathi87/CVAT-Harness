"""AWS/on-prem PostgreSQL + SQS worker process entrypoint.

The process runs the same StageWorker and built-in stage handlers locally or on
ECS. All credentials come from the runtime secret/role environment; none are
embedded in the worker image or job payload.
"""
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
from sentinel.runtime.aws.postgres_stage_store import PostgresStageStore
from sentinel.runtime.aws.s3_artifacts import S3ArtifactStore
from sentinel.runtime.aws.sqs_worker import SqsStageConsumer
from sentinel.runtime.vision_stages import (
    register_cpu_vision_stages,
    register_sam3_image_stage,
    register_sam3_video_stage,
)
from sentinel.runtime.worker import StageWorker
from sentinel.runtime.supervisor import hard_deadline, require_supervisor
from sentinel.vision.sam3_backend import (
    Sam3Backend,
    Sam3BackendConfig,
    Sam3CheckpointPin,
)


LOGGER = logging.getLogger("cvat_harness.worker")


@dataclass(frozen=True)
class AwsWorkerSettings:
    worker_id: str
    capabilities: frozenset[str]
    database_url: str
    region: str
    bucket: str
    kms_key_id: str
    cpu_queue_url: str
    gpu_queue_url: str
    lease_seconds: float
    visibility_timeout: int
    max_concurrency: int
    sam3_image_checkpoint: str | None
    sam3_image_sha256: str | None
    sam3_video_checkpoint: str | None
    sam3_video_sha256: str | None
    sam3_source_revision: str | None
    sam3_licence_receipt_id: str | None
    sam3_licence_approved: bool
    max_frames_per_window: int

    @classmethod
    def from_env(cls, environ: Mapping[str, str] | None = None) -> "AwsWorkerSettings":
        env = os.environ if environ is None else environ
        def required(name: str) -> str:
            value = env.get(name, "").strip()
            if not value:
                raise ValueError(f"{name} is required")
            return value

        caps = frozenset(
            value.strip()
            for value in required("PVH_WORKER_CAPABILITIES").split(",")
            if value.strip()
        )
        if "cpu" not in caps and "gpu" not in caps:
            raise ValueError("worker capabilities must include cpu or gpu")
        if "gpu" in caps and "cpu" not in caps:
            raise ValueError("GPU workers must also advertise cpu for geometry and orchestration stages")
        sam_caps = {"vision.sam3.image", "vision.sam3.video"}.intersection(caps)
        if sam_caps and not {"gpu", "cuda"}.issubset(caps):
            raise ValueError("SAM3 worker profiles must explicitly advertise gpu and cuda")
        if len(sam_caps) > 1:
            raise ValueError("run SAM image and SAM video as separate worker processes to bound VRAM")
        lease_seconds = float(env.get("PVH_STAGE_LEASE_SECONDS", "60"))
        visibility = int(env.get("PVH_SQS_VISIBILITY_SECONDS", "180"))
        if lease_seconds <= 0 or visibility <= lease_seconds or visibility > 43200:
            raise ValueError("SQS visibility must be greater than the DB lease and no more than 12 hours")
        window = int(env.get("PVH_SAM3_MAX_FRAMES_PER_WINDOW", "64"))
        if not 1 <= window <= 512:
            raise ValueError("SAM3 frame window must be between 1 and 512")
        if int(env.get("PVH_WORKER_MAX_CONCURRENCY", "1")) != 1:
            raise ValueError("worker processes are single-stage; scale by process count")
        return cls(
            worker_id=required("PVH_WORKER_ID"),
            capabilities=caps,
            database_url=required("PVH_DATABASE_URL"),
            region=required("AWS_REGION"),
            bucket=required("PVH_S3_BUCKET"),
            kms_key_id=required("PVH_S3_KMS_KEY_ID"),
            cpu_queue_url=env.get("PVH_SQS_CPU_QUEUE_URL", "").strip(),
            gpu_queue_url=env.get("PVH_SQS_GPU_QUEUE_URL", "").strip(),
            lease_seconds=lease_seconds,
            visibility_timeout=visibility,
            max_concurrency=int(env.get("PVH_WORKER_MAX_CONCURRENCY", "1")),
            sam3_image_checkpoint=env.get("PVH_SAM3_IMAGE_CHECKPOINT"),
            sam3_image_sha256=env.get("PVH_SAM3_IMAGE_SHA256"),
            sam3_video_checkpoint=env.get("PVH_SAM3_VIDEO_CHECKPOINT"),
            sam3_video_sha256=env.get("PVH_SAM3_VIDEO_SHA256"),
            sam3_source_revision=env.get("PVH_SAM3_SOURCE_REVISION"),
            sam3_licence_receipt_id=env.get("PVH_SAM3_LICENCE_RECEIPT_ID"),
            sam3_licence_approved=env.get("PVH_SAM3_LICENCE_APPROVED", "").lower() == "true",
            max_frames_per_window=window,
        )


def _sam3_pin(
    *,
    model_id: str,
    version: str,
    checkpoint: str | None,
    digest: str | None,
    settings: AwsWorkerSettings,
) -> Sam3CheckpointPin:
    if not checkpoint or not digest:
        raise ValueError(f"{model_id} checkpoint path and SHA-256 are required for this worker profile")
    if not settings.sam3_source_revision or not settings.sam3_licence_receipt_id:
        raise ValueError("SAM3 source revision and licence receipt are required")
    return Sam3CheckpointPin(
        model_id=model_id,
        version=version,
        path=Path(checkpoint),
        sha256=digest.lower(),
        source_revision=settings.sam3_source_revision.lower(),
        licence_receipt_id=settings.sam3_licence_receipt_id,
        use_authorized=settings.sam3_licence_approved,
    )


def build_worker(settings: AwsWorkerSettings):
    """Build one capability-constrained worker process."""
    try:
        import boto3
        import psycopg
    except ImportError as exc:
        raise RuntimeError(
            "AWS worker dependencies are missing; install the worker runtime requirements"
        ) from exc

    region = settings.region
    s3_client = boto3.client("s3", region_name=region)
    sqs_client = boto3.client("sqs", region_name=region)

    def connection_factory():
        return psycopg.connect(settings.database_url)

    stage_store = PostgresStageStore(connection_factory)
    artifact_store = S3ArtifactStore(
        settings.bucket,
        kms_key_id=settings.kms_key_id,
        s3_client=s3_client,
    )
    profile = WorkerProfile(
        worker_id=settings.worker_id,
        capabilities=settings.capabilities,
        max_concurrency=settings.max_concurrency,
        lease_seconds=settings.lease_seconds,
    )
    worker = StageWorker(stage_store, profile, artifacts=artifact_store)
    register_cpu_vision_stages(worker)

    needs_image = "vision.sam3.image" in settings.capabilities
    needs_video = "vision.sam3.video" in settings.capabilities
    if needs_image or needs_video:
        try:
            import torch
        except ImportError:
            raise RuntimeError("SAM3 worker profile requires the approved PyTorch runtime") from None
        if not torch.cuda.is_available():
            raise RuntimeError("SAM3 worker profile requested but CUDA is unavailable")
        image_pin = (
            _sam3_pin(
                model_id="sam3-image",
                version="sam3",
                checkpoint=settings.sam3_image_checkpoint,
                digest=settings.sam3_image_sha256,
                settings=settings,
            )
            if needs_image else None
        )
        video_pin = (
            _sam3_pin(
                model_id="sam3.1-video",
                version="sam3.1",
                checkpoint=settings.sam3_video_checkpoint,
                digest=settings.sam3_video_sha256,
                settings=settings,
            )
            if needs_video else None
        )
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

    queue_url = settings.gpu_queue_url if "gpu" in settings.capabilities else settings.cpu_queue_url
    if not queue_url:
        raise ValueError("the matching SQS queue URL is required for this worker capability profile")
    consumer = SqsStageConsumer(
        worker,
        sqs_client,
        queue_url,
        visibility_timeout=settings.visibility_timeout,
        wait_time_seconds=20,
    )
    return worker, consumer


def main() -> None:
    logging.basicConfig(
        level=os.environ.get("PVH_LOG_LEVEL", "INFO").upper(),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    require_supervisor()
    if DataEgressPolicy.from_env().profile != "development_cloud":
        raise RuntimeError("AWS worker is allowed only in authorized cloud development")
    with hard_deadline(120):
        settings = AwsWorkerSettings.from_env()
        worker, consumer = build_worker(settings)
    stop = threading.Event()

    def request_stop(_signum, _frame):
        LOGGER.info("worker shutdown requested")
        stop.set()

    signal.signal(signal.SIGTERM, request_stop)
    signal.signal(signal.SIGINT, request_stop)
    LOGGER.info(
        "worker starting id=%s capabilities=%s queue=%s",
        settings.worker_id,
        ",".join(sorted(settings.capabilities)),
        "gpu" if "gpu" in settings.capabilities else "cpu",
    )
    once = os.environ.get("PVH_WORKER_ONCE", "").lower() == "true"
    try:
        while not stop.is_set():
            try:
                handled = consumer.run_once()
                if once:
                    break
                if handled == 0:
                    stop.wait(0.25)
            except Exception as exc:
                # Never log message body, DB DSN, AWS credentials or model provider tokens.
                LOGGER.error("worker poll cycle failed (%s)", type(exc).__name__)
                if once:
                    raise
                stop.wait(2.0)
    finally:
        close = getattr(getattr(worker, "_handlers", None), "close", None)
        if callable(close):
            close()
    LOGGER.info("worker stopped")


if __name__ == "__main__":
    main()
