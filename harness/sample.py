"""Deterministic PNG project. Reference masks stay separate from the pixel provider."""
import argparse
import hashlib
import io
import json
from pathlib import Path
import sqlite3
from statistics import median
from contextlib import closing
from xml.etree import ElementTree as ET
from zipfile import ZipFile, ZIP_DEFLATED

import numpy as np
from PIL import Image

from eval.baseline import evaluate
from gateway.stages import ChromaSegmenter, ColourBaseline, Segmenter
from harness.contracts import digest, Request
from harness.geometry import decode, encode, tight_box
from harness.planning import code_version, load_profile, plan

W, H = 192, 112
LABELS = ("washer", "insert")


def scene(index):
    """Generate a moving, clipped annulus with a foreground insert and occasional glare."""
    y, x = np.ogrid[:H, :W]
    distance = (x - ((index * 3) % (W+56) - 28))**2 + (y - 54)**2
    washer = (distance <= 23**2) & (distance >= 10**2)
    start = (index * 7) % (W + 40) - 40
    insert = (start <= x) & (x < start + 32) & (y >= 26) & (y < 74)
    washer &= ~insert
    rgb = np.full((H, W, 3), 36, dtype=np.uint8)
    rgb[washer] = (140, 102, 74) if index % 17 == 0 else (221, 79, 30)
    rgb[insert] = (35, 177, 223)
    return rgb, {"washer": washer, "insert": insert}


def stage(raw, provider: Segmenter):
    with Image.open(io.BytesIO(raw), formats=["PNG"]) as image:
        if image.size != (W, H) or image.mode != "RGB":
            raise ValueError("sample requires original RGB images")
        masks = provider.segment(np.asarray(image))
    if set(masks) != set(LABELS):
        raise ValueError("unexpected ontology")
    shapes = []
    for label, mask in masks.items():
        if mask.dtype != np.bool_ or mask.shape != (H, W):
            raise ValueError("invalid provider output")
        if mask.any():
            points = encode(mask)
            if not np.array_equal(mask, decode(points, W, H)):
                raise ValueError("mask round-trip failed")
            shapes.append({"label": label, "points": points})
    return shapes


def checkpoint(db, index, image_hash, raw, provider):
    row = db.execute("SELECT source,result,checksum FROM frames WHERE frame=?", (index,)).fetchone()
    if row:
        if row[0] != image_hash or digest([index, row[0], row[1]]) != row[2]:
            raise ValueError("invalid checkpoint")
        return json.loads(row[1]), True
    shapes = stage(raw, provider)
    record = json.dumps(shapes, sort_keys=True)
    with db:
        db.execute("INSERT INTO frames VALUES (?,?,?,?)",
                   (index, image_hash, record, digest([index, image_hash, record])))
    return shapes, False


def add_image(root, index, filename, shapes):
    node = ET.SubElement(root, "image", id=str(index), name=filename, width=str(W), height=str(H))
    for shape in shapes:
        *runs, left, top, right, bottom = shape["points"]
        ET.SubElement(node, "mask", label=shape["label"], source="auto", occluded="0",
                      rle=", ".join(map(str, runs)), left=str(left), top=str(top),
                      width=str(right-left+1), height=str(bottom-top+1), z_order="0")


def run(directory: Path, count=300, provider=None):
    if type(count) is not int or not 1 <= count <= 300:
        raise ValueError("sample must have 1 to 300 frames")
    profile = load_profile()
    if (profile.organization, profile.project) != ("local", "synthetic") or profile.models:
        raise ValueError("synthetic scope required")
    provider = provider or ChromaSegmenter()
    identity = digest([profile.model_dump(), code_version(), provider.revision, count])
    directory.mkdir(parents=True, exist_ok=True)
    # Only resume a directory created by this sample command. Never replace user files.
    if directory.is_symlink() or any(child.is_symlink() for child in directory.iterdir()):
        raise ValueError("sample output may not contain symlinks")
    marker = directory / ".sample"
    if marker.exists():
        if marker.read_text() != identity:
            raise ValueError("scope, code or inputs changed, use a fresh sample directory")
    elif any(directory.iterdir()):
        raise ValueError("sample output directory must be empty")
    else:
        with marker.open("x") as handle:
            handle.write(identity)
    images = directory / "images"
    images.mkdir(exist_ok=True)
    root = ET.Element("annotations")
    ET.SubElement(root, "version").text = "1.1"
    task = ET.SubElement(ET.SubElement(root, "meta"), "task")
    for key, value in (("id", "1"), ("name", "Synthetic parts"), ("size", str(count)),
                       ("mode", "annotation"), ("start_frame", "0"), ("stop_frame", str(count-1))):
        ET.SubElement(task, key).text = value
    labels = ET.SubElement(task, "labels")
    for name, colour in zip(LABELS, ("#dd4f1e", "#23b1df")):
        label = ET.SubElement(labels, "label")
        ET.SubElement(label, "name").text = name
        ET.SubElement(label, "color").text = colour
        ET.SubElement(label, "type").text = "any"
        ET.SubElement(label, "attributes")
    pairs, review, overlaps = [], [], []
    reused = 0
    source = hashlib.sha256(b"ordered-frame-digests-v1\0")
    with closing(sqlite3.connect(directory / "sample.sqlite3")) as db:
        db.execute("CREATE TABLE IF NOT EXISTS scope (id INTEGER PRIMARY KEY, fingerprint TEXT)")
        db.execute("CREATE TABLE IF NOT EXISTS frames (frame INTEGER PRIMARY KEY, source TEXT, "
                   "result TEXT, checksum TEXT)")
        with db:
            db.execute("INSERT OR IGNORE INTO scope VALUES (1,?)", (identity,))
        if db.execute("SELECT fingerprint FROM scope WHERE id=1").fetchone()[0] != identity:
            raise ValueError("scope, code or inputs changed, use a fresh sample directory")
        for i in range(count):
            rgb, truth = scene(i)
            name = f"{i:06d}.png"
            path = images / name
            buffer = io.BytesIO()
            Image.fromarray(rgb).save(buffer, format="PNG")
            raw = buffer.getvalue()
            if path.exists():
                if path.is_symlink() or path.read_bytes() != raw:
                    raise ValueError("stored sample image changed")
            else:
                with path.open("xb") as file:
                    file.write(raw)
            sha = hashlib.sha256(raw)
            source.update(sha.digest())
            shapes, cached = checkpoint(db, i, sha.hexdigest(), raw, provider)
            reused += int(cached)
            add_image(root, i, name, shapes)
            predictions = []
            for shape in shapes:
                mask = decode(shape["points"], W, H)
                expected = truth[shape["label"]]
                overlaps.append(float((mask & expected).sum() / (mask | expected).sum()))
                predictions.append({"label": shape["label"], "xyxy": tight_box(mask), "score": 1.0})
                review.append({"frame": i, "label": shape["label"],
                               "reason": "uncalibrated", "mask_sha256": digest(shape["points"])})
            reference = [{"label": label, "xyxy": tight_box(mask)}
                         for label, mask in truth.items() if mask.any()]
            pairs.append({"frame": i, "width": W, "height": H,
                          "predictions": predictions, "reference": reference})
    request = Request(schema_version="plan.v1", mode="shadow", source_sha256=source.hexdigest(),
                      media="sequence", modality="rgb", frame_count=count)
    xml = ET.tostring(root, encoding="utf-8", xml_declaration=True)
    with ZipFile(directory / "images.zip", "w", compression=ZIP_DEFLATED) as archive:
        for i in range(count):
            name = f"{i:06d}.png"
            archive.write(images / name, name)
    (directory / "annotations.xml").write_bytes(xml)
    report = {"source_plan": plan(profile, request), "provider": provider.revision,
              "evidence": "synthetic_cpu", "frames": count, "checkpoint_hits": reused,
              "median_predicted_mask_iou": median(overlaps) if overlaps else None,
              "pixel_exact_predictions": sum(x == 1.0 for x in overlaps),
              "review": len(review), "auto_accepted": 0, "cvat_writes": 0,
              "xml_sha256": hashlib.sha256(xml).hexdigest(), "baseline": evaluate(pairs)}
    for filename, obj in (("review.json", review), ("pairs.json", pairs), ("report.json", report)):
        (directory / filename).write_text(json.dumps(obj, indent=2))
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path("runs/sample"))
    parser.add_argument("--frames", type=int, default=300)
    parser.add_argument("--baseline", action="store_true")
    args = parser.parse_args()
    selected = ColourBaseline() if args.baseline else ChromaSegmenter()
    print(json.dumps(run(args.output, args.frames, selected), indent=2))
