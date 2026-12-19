from __future__ import annotations

import pytest

from sentinel.runtime.aws.worker_entrypoint import AwsWorkerSettings


def base_env():
    return {
        "PVH_WORKER_ID": "cpu-worker-01",
        "PVH_WORKER_CAPABILITIES": "cpu,geometry,vision.optical-flow",
        "PVH_DATABASE_URL": "postgresql://runtime-user:secret@db.local:5432/harness",
        "AWS_REGION": "ap-south-1",
        "PVH_S3_BUCKET": "cvat-harness-artifacts",
        "PVH_S3_KMS_KEY_ID": "alias/cvat-harness",
        "PVH_SQS_CPU_QUEUE_URL": "https://sqs.ap-south-1.amazonaws.com/123/cpu",
    }


def test_cpu_worker_profile_does_not_require_sam_or_gpu_configuration():
    settings = AwsWorkerSettings.from_env(base_env())
    assert settings.worker_id == "cpu-worker-01"
    assert settings.capabilities == frozenset({"cpu", "geometry", "vision.optical-flow"})
    assert settings.region == "ap-south-1"
    assert settings.sam3_image_checkpoint is None
    assert settings.sam3_video_checkpoint is None
    assert settings.visibility_timeout > settings.lease_seconds


def test_gpu_worker_requires_cpu_capability_and_explicit_queue():
    env = base_env()
    env["PVH_WORKER_CAPABILITIES"] = "gpu,cuda,vision.sam3.video"
    with pytest.raises(ValueError, match="also advertise cpu"):
        AwsWorkerSettings.from_env(env)


def test_visibility_timeout_must_exceed_database_lease():
    env = base_env()
    env["PVH_STAGE_LEASE_SECONDS"] = "120"
    env["PVH_SQS_VISIBILITY_SECONDS"] = "60"
    with pytest.raises(ValueError, match="greater than the DB lease"):
        AwsWorkerSettings.from_env(env)


def test_worker_process_is_single_stage_and_scales_by_process_count():
    env = base_env()
    env["PVH_WORKER_MAX_CONCURRENCY"] = "4"
    with pytest.raises(ValueError, match="single-stage"):
        AwsWorkerSettings.from_env(env)


def test_region_and_kms_key_are_mandatory():
    env = base_env()
    env.pop("AWS_REGION")
    with pytest.raises(ValueError, match="AWS_REGION"):
        AwsWorkerSettings.from_env(env)

    env = base_env()
    env.pop("PVH_S3_KMS_KEY_ID")
    with pytest.raises(ValueError, match="PVH_S3_KMS_KEY_ID"):
        AwsWorkerSettings.from_env(env)
