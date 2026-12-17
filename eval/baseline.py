"""One-to-one, confidence-ranked box evaluation on explicit paired frame records."""
import argparse
import json
from collections import defaultdict
from pathlib import Path
from statistics import median
from typing import Annotated

from pydantic import Field, FiniteFloat, model_validator

from harness.contracts import Contract, Name, digest
from harness.planning import code_version


class Box(Contract):
    label: Name
    xyxy: list[FiniteFloat] = Field(min_length=4, max_length=4)


class Detection(Box):
    score: Annotated[FiniteFloat, Field(ge=0, le=1)]


class Frame(Contract):
    frame: int = Field(ge=0)
    width: int = Field(gt=0)
    height: int = Field(gt=0)
    reference: list[Box] = Field(max_length=256)
    predictions: list[Detection] = Field(max_length=256)

    @model_validator(mode="after")
    def check_extent(self):
        for box in self.reference + self.predictions:
            x, y, right, bottom = box.xyxy
            if not (0 <= x < right <= self.width and 0 <= y < bottom <= self.height):
                raise ValueError("invalid visible extent")
        return self


def iou(a, b):
    x, y, r, d = a
    u, v, s, t = b
    intersection = max(0, min(r, s) - max(x, u)) * max(0, min(d, t) - max(y, v))
    union = (r - x) * (d - y) + (s - u) * (t - v) - intersection
    return intersection / union


def score(frames, threshold):
    matched, predictions, references = [], 0, 0
    for frame in frames:
        available = defaultdict(dict)
        for i, box in enumerate(frame.reference):
            available[box.label][i] = box.xyxy
        references += len(frame.reference)
        predictions += len(frame.predictions)
        for prediction in sorted(frame.predictions, key=lambda x: -x.score):
            choices = available[prediction.label]
            if not choices:
                continue
            best = max(choices, key=lambda i: iou(prediction.xyxy, choices[i]))
            overlap = iou(prediction.xyxy, choices[best])
            if overlap >= threshold:
                matched.append(overlap)
                del choices[best]
    count = len(matched)
    return {
        "tp": count, "fp": predictions - count, "fn": references - count,
        "precision": count / predictions if predictions else None,
        "recall": count / references if references else None,
        "median_matched_iou": median(matched) if matched else None,
    }


def evaluate(records):
    frames = [Frame.model_validate(row) for row in records]
    if not frames or len({row.frame for row in frames}) != len(frames):
        raise ValueError("expected non-empty, unique frame IDs in a single source")
    return {
        "schema": "box-baseline.v1",
        "frames": len(frames), "inputs_sha256": digest(records), **code_version(),
        "metrics": {str(t): score(frames, t) for t in (0.5, 0.75)},
        "qualified_for_acceptance": False,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pairs", type=Path)
    path = parser.parse_args().pairs
    if path.stat().st_size > 32 * 1024 * 1024:
        parser.error("use a smaller split (32 MiB max)")
    try:
        print(json.dumps(evaluate(json.loads(path.read_bytes())), indent=2))
    except (ValueError, TypeError):
        parser.error("invalid paired frame data")
