"""Versioned inputs for read-only planning. No paths or endpoints from HTTP."""
from hashlib import sha256
import json
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

Name = Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{1,64}$")]
Digest = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)


class Profile(Contract):
    schema_version: Literal["profile.v1"]
    user_id: Name = "anonymous"
    organization: Name
    project: Name
    ontology_revision: Name
    memory_revision: Name
    policy_revision: Name
    modalities: list[Literal["rgb", "grayscale", "thermal"]] = Field(min_length=1, max_length=3)
    window: int = Field(ge=2, le=512)
    overlap: int = Field(ge=0, le=128)
    data_directory: Name
    models: dict[Name, Digest] = Field(default_factory=dict, max_length=16)

    @model_validator(mode="after")
    def validate_window(self):
        if self.overlap * 2 >= self.window:
            raise ValueError("overlap must be less than half a window")
        if len(set(self.modalities)) != len(self.modalities):
            raise ValueError("duplicate modality")
        return self


class Request(Contract):
    schema_version: Literal["plan.v1"]
    mode: Literal["shadow", "qa"]
    source_sha256: Digest
    media: Literal["images", "sequence"]
    modality: Literal["rgb", "grayscale", "thermal"]
    frame_count: int = Field(ge=1, le=100_000)


def digest(value: object) -> str:
    raw = json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return sha256(raw.encode()).hexdigest()
