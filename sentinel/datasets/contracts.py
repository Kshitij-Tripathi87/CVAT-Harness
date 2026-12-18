"""Strict contracts for public dataset inventory and sequence-level splits.

Raw media and manifests live outside the Git checkout. The repository stores
only schemas, loaders, tests and non-sensitive aggregate reports.
"""

from __future__ import annotations

from datetime import date
from typing import Literal

from pydantic import Field, model_validator

from sentinel.core.schemas import Contract, Digest, Name

Modality = Literal["rgb", "grayscale", "infrared", "thermal", "depth", "lidar_point_cloud"]
AnnotationType = Literal["bbox", "polygon", "mask", "panoptic", "track", "cuboid", "semantic"]
Split = Literal["train", "calibration", "test"]
Activity = Literal["training", "evaluation", "fine_tuning", "redistribution", "commercial_use"]


class DatasetLicense(Contract):
    """Human-reviewed evidence about the exact terms for this dataset release."""

    status: Literal["unreviewed", "approved", "restricted", "denied"] = "unreviewed"
    license_name: str = Field(min_length=1, max_length=160)
    terms_url: str = Field(min_length=8, max_length=2048)
    terms_sha256: Digest | None = None
    permitted_activities: list[Activity] = Field(default_factory=list)
    reviewed_by: str | None = Field(default=None, max_length=128)
    reviewed_on: date | None = None
    notes: str = Field(default="", max_length=2000)

    @model_validator(mode="after")
    def reviewed_evidence(self):
        if self.status == "approved":
            if self.terms_sha256 is None or self.reviewed_by is None or self.reviewed_on is None:
                raise ValueError("approved license requires terms hash, reviewer and review date")
        return self


class FrameAssetRecord(Contract):
    """One frame file in the immutable raw-data inventory."""

    frame_idx: int = Field(ge=0)
    asset_id: Name
    relative_path: str = Field(min_length=1, max_length=512)
    sha256: Digest
    modality: Modality


class AssetLicenseRecord(Contract):
    """Per-image/source license evidence for datasets with third-party assets."""

    asset_id: Name
    source_url: str = Field(min_length=8, max_length=2048)
    license_name: str = Field(min_length=1, max_length=160)
    license_url: str = Field(min_length=8, max_length=2048)
    attribution: str = Field(min_length=1, max_length=512)
    status: Literal["unreviewed", "approved", "denied"] = "unreviewed"
    permitted_activities: list[Activity] = Field(default_factory=list)
    reviewed_by: str | None = Field(default=None, max_length=128)
    reviewed_on: date | None = None

    @model_validator(mode="after")
    def asset_review_evidence(self):
        if self.status == "approved":
            if self.reviewed_by is None or self.reviewed_on is None or not self.permitted_activities:
                raise ValueError("approved asset license requires reviewer, date and permitted activities")
        return self


class SequenceRecord(Contract):
    """A source-grouped sequence; frames from one group must not cross splits."""

    sequence_id: Name
    split_group: Name
    split: Split
    modalities: list[Modality] = Field(min_length=1)
    annotation_types: list[AnnotationType] = Field(min_length=1)
    frame_count: int = Field(gt=0)
    frame_inventory: str = Field(min_length=1, max_length=512)
    frame_inventory_sha256: Digest
    annotations_file: str | None = Field(default=None, max_length=512)
    annotations_sha256: Digest | None = None

    @model_validator(mode="after")
    def annotation_pair(self):
        if (self.annotations_file is None) != (self.annotations_sha256 is None):
            raise ValueError("annotation file and SHA-256 must be supplied together")
        return self


class DatasetManifest(Contract):
    """One immutable release and its sequence-level train/calibration/test map."""

    schema_version: Literal["sentinel-dataset.v1"] = "sentinel-dataset.v1"
    dataset_id: Name
    release: str = Field(min_length=1, max_length=128)
    official_url: str = Field(min_length=8, max_length=2048)
    retrieved_on: date
    license: DatasetLicense
    sequences: list[SequenceRecord] = Field(min_length=1)
    requires_per_asset_license: bool = False
    asset_license_inventory: str | None = Field(default=None, max_length=512)
    asset_license_inventory_sha256: Digest | None = None

    @model_validator(mode="after")
    def unique_sequences_and_group_splits(self):
        ids = [sequence.sequence_id for sequence in self.sequences]
        if len(ids) != len(set(ids)):
            raise ValueError("sequence_id values must be unique")
        group_splits: dict[str, set[str]] = {}
        for sequence in self.sequences:
            group_splits.setdefault(sequence.split_group, set()).add(sequence.split)
        leaked = sorted(group for group, splits in group_splits.items() if len(splits) > 1)
        if leaked:
            raise ValueError(f"split_group leakage across train/calibration/test: {leaked}")
        if (self.asset_license_inventory is None) != (self.asset_license_inventory_sha256 is None):
            raise ValueError("asset license inventory path and SHA-256 must be supplied together")
        if self.requires_per_asset_license and self.asset_license_inventory is None:
            raise ValueError("dataset requires a per-asset license inventory")
        return self
