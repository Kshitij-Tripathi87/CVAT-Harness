"""One-instance-per-class sequence metrics. Visibility runs are proxy identities."""

import argparse
from collections import Counter
import json
from pathlib import Path

import numpy as np
from scipy.optimize import linear_sum_assignment

from eval.baseline import evaluate, iou
from harness.geometry import decode, tight_box
from harness.contracts import digest


def read(directory):
    manifest, predictions, reference = [
        json.loads((directory / name).read_text())
        for name in ("manifest.json", "predictions.json", "reference.json")
    ]
    if (
        digest(predictions) != manifest["predictions_sha256"]
        or digest(reference) != manifest["annotations_sha256"]
        or [p["frame"] for p in predictions] != list(range(manifest["frames"]))
    ):
        raise ValueError("invalid evidence")
    return manifest, predictions, reference


def score(manifest, predictions, reference):
    masks = {}
    for s in reference["shapes"]:
        key = (s["frame"], manifest["labels"][str(s["label_id"])])
        if (
            key in masks
            or s["type"] != "mask"
            or not 0 <= s["frame"] < len(predictions)
        ):
            raise ValueError("expected at most one mask per label per frame")
        masks[key] = decode(s["points"], 192, 112)
    rows = []
    runs = {}
    switches = []
    links = Counter()
    previous = {}
    identities = set()
    count = 0
    overlaps = []
    intersections = unions = 0
    for item in predictions:
        frame = item["frame"]
        row = dict(frame=frame, width=192, height=112, reference=[], predictions=[])
        det = {d["label"]: d for d in item["detections"]}
        if len(det) != len(item["detections"]) or set(det) - set(
            manifest["labels"].values()
        ):
            raise ValueError("unexpected detection")
        if len({d["track"] for d in det.values()}) != len(det):
            raise ValueError("repeated identity")
        for label in manifest["labels"].values():
            truth = masks.get((frame, label))
            d = det.get(label)
            pred = None
            if d:
                count += 1
                identities.add(d["track"])
                row["predictions"].append({k: d[k] for k in ("label", "xyxy", "score")})
                if d["points"] is not None:
                    pred = decode(d["points"], 192, 112)
            if truth is None:
                if pred is not None:
                    unions += int(pred.sum())
                continue
            if (frame - 1, label) not in masks:
                runs[label, frame] = len(set(runs.values()))
            else:
                runs[label, frame] = runs[label, frame - 1]
            box = tight_box(truth)
            row["reference"].append(dict(label=label, xyxy=box))
            intersect = 0 if pred is None else int((pred & truth).sum())
            union = int(truth.sum()) if pred is None else int((pred | truth).sum())
            intersections += intersect
            unions += union
            overlaps.append(intersect / union)
            if d and iou(box, d["xyxy"]) >= 0.5:
                rid = runs[label, frame]
                pid = d["track"]
                links[rid, pid] += 1
                if previous.get(rid, pid) != pid:
                    switches.append(
                        dict(frame=frame, label=label, old=previous[rid], new=pid)
                    )
                previous[rid] = pid
        rows.append(row)
    ids = sorted(identities)
    n = len(set(runs.values()))
    matrix = np.zeros((n, len(ids)), int)
    for (r, p), freq in links.items():
        matrix[r, ids.index(p)] = freq
    idtp = int(matrix[linear_sum_assignment(matrix, maximize=True)].sum())
    if not masks:
        raise ValueError("missing reference")
    return dict(
        boxes=evaluate(rows)["metrics"],
        reference_masks=len(masks),
        exact_masks=overlaps.count(1.0),
        mean_mask_iou=float(np.mean(overlaps)),
        pixel_iou=intersections / unions,
        mask_min=min(overlaps),
        predictions=count,
        reference_visibility_runs=n,
        tracks=len(ids),
        id_switches=switches,
        proxy_idtp=idtp,
        proxy_idfp=count - idtp,
        proxy_idfn=len(masks) - idtp,
        proxy_idf1=2 * idtp / (len(masks) + count),
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    print(json.dumps(score(*read(parser.parse_args().directory)), indent=2))
