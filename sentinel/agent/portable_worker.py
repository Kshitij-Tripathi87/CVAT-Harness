"""Read-only portable inspection worker. No cloud SDK, no VLM or CVAT write access.

Operator/admin supplies a manifest; a planner may only select the registered
concept-track operation. Single-process Linux pilot; orchestration is external.
"""
from __future__ import annotations

import argparse
import fcntl
import signal
from contextlib import closing, contextmanager
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import re
import sqlite3
import tempfile

import cv2
import numpy as np
from PIL import Image

from sentinel.vision.portable_sam3 import PortableSam3, Sam3CheckpointPin

MAX_FRAMES = 300
MAX_PIXELS = 1920 * 1080
MAX_OBJECTS = 16
MAX_JPEG_BYTES = 12_000_000
MAX_RUNS = 200_000
MAX_SEQUENCE_PIXELS = 125_000_000
MAX_RESULT_BYTES = 8_000_000
TOOL = "inspect_concept_track.v1"
CAPABILITIES = {
    TOOL: {"agent": "annotation", "backend": "sam3-video", "writes": False,
           "requires_vlm": False, "max_frames": MAX_FRAMES,
           "outputs": ["mask-rle", "bbox", "polygon", "provisional-track-id"]},
}
SHA = re.compile(r"^[0-9a-f]{64}$")


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def digest(value):
    return sha256(canonical(value).encode()).hexdigest()


def require(condition, message):
    if not condition:
        raise ValueError(message)


def validate_tool(request, manifest):
    require(isinstance(request, dict) and set(request) == {"tool", "label"},
            "Invalid tool request")
    require(request["tool"] == TOOL and request["label"] == manifest["label"],
            "Unregistered tool or unapproved label")


@contextmanager
def stage(manifest_path):
    """Copy verified JPEGs to a private ordered sequence, then decode before inference."""
    manifest_path = Path(manifest_path)
    require(manifest_path.stat().st_size <= 1_000_000, "Manifest too large")
    manifest = json.loads(manifest_path.read_text())
    require(isinstance(manifest, dict) and set(manifest) ==
            {"version", "job", "label", "frames", "source_policy"}, "Invalid manifest")
    require(manifest["version"] == 1 and manifest["source_policy"] == "approved_public_inspection",
            "Only explicitly approved public inspection clips are supported")
    require(isinstance(manifest["job"], str) and re.fullmatch(r"[A-Za-z0-9_-]{1,64}", manifest["job"]),
            "Invalid job ID")
    label = manifest["label"]
    require(isinstance(label, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9 _-]{0,63}", label),
            "Invalid approved concept")
    frames = manifest["frames"]
    require(isinstance(frames, list) and 1 <= len(frames) <= MAX_FRAMES,
            "Invalid frame count")
    with tempfile.TemporaryDirectory(prefix="harness-sam3-") as tmp:
        size = None
        root = manifest_path.parent.resolve()
        for i, entry in enumerate(frames):
            require(isinstance(entry, dict) and set(entry) == {"file", "sha256"}, "Invalid frame entry")
            name, expected = entry["file"], entry["sha256"]
            require(isinstance(name, str) and re.fullmatch(r"[A-Za-z0-9_-]+\.jpe?g", name, re.I),
                    "Expected plain JPEG basename")
            require(isinstance(expected, str) and SHA.fullmatch(expected), "Invalid frame digest")
            path = root / name
            require(not path.is_symlink() and path.is_file(), "Invalid source path")
            with path.open("rb") as source:
                data = source.read(MAX_JPEG_BYTES + 1)
            require(len(data) <= MAX_JPEG_BYTES and sha256(data).hexdigest() == expected,
                    "Source frame digest or size mismatch")
            with Image.open(BytesIO(data), formats=["JPEG"]) as image:
                w, h = image.size
                require(0 < w * h <= MAX_PIXELS and w * h * len(frames) <= MAX_SEQUENCE_PIXELS,
                        "Pixel budget exceeded")
                require(image.getexif().get(274, 1) == 1, "EXIF orientation must be normalized")
                image.load()
                require(size is None or size == (w, h), "Mixed dimensions")
                size = (w, h)
            (Path(tmp) / f"{i:06d}.jpg").write_bytes(data)
        yield manifest, Path(tmp), size


def mask_geometry(mask):
    """Exact row-major RLE (starts with background) and optional faithful polygon."""
    h, w = mask.shape
    ys, xs = np.where(mask)
    require(xs.size > 0, "Empty mask")
    flat = mask.reshape(-1)
    transitions = np.flatnonzero(flat[1:] != flat[:-1]) + 1
    require(len(transitions) < MAX_RUNS, "Mask too complex for preview budget")
    counts = np.diff(np.r_[0, transitions, flat.size]).tolist()
    if flat[0]:
        counts.insert(0, 0)
    box = [int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1]
    contours, hierarchy = cv2.findContours(mask.astype(np.uint8), cv2.RETR_CCOMP,
                                           cv2.CHAIN_APPROX_SIMPLE)
    polygon, quality = None, None
    # Holes or disconnected parts require a mask; never silently discard them.
    if len(contours) == 1 and hierarchy is not None:
        c = cv2.approxPolyDP(contours[0], 0.5, True)
        if 3 <= len(c) <= 4096:
            raster = np.zeros((h, w), np.uint8)
            cv2.fillPoly(raster, [c], 1)
            quality = float(np.count_nonzero(mask & (raster != 0)) /
                            np.count_nonzero(mask | (raster != 0)))
            if quality >= 0.98:
                polygon = c.reshape(-1, 2).tolist()
    return {"bbox_xyxy": box, "mask": {"size": [h, w], "counts": counts,
            "encoding": "row-major-background-first-v1"}, "polygon": polygon,
            "polygon_raster_iou": quality}


def review_frame(index, ids, masks, size, source_sha, label):
    w, h = size
    require(ids.ndim == 1 and ids.dtype.kind in "iu" and len(ids) <= MAX_OBJECTS,
            "Invalid or excessive model IDs")
    require(masks.dtype == np.bool_ and masks.shape == (len(ids), h, w),
            "Model masks must be boolean original-pixel arrays")
    identity = [int(v) for v in ids]
    require(len(set(identity)) == len(identity) and all(0 <= v < 2**53 for v in identity),
            "Duplicate or invalid track IDs")
    proposals = []
    for j in np.argsort(ids):
        if not masks[j].any():
            continue
        geom = mask_geometry(masks[j])
        proposals.append({"track_id": f"sam3-{int(ids[j])}", "label": label,
                          "geometry": geom, "review_required": True})
    # Native model identity is only a proposal; no fabricated visibility or quality score.
    return {"frame": index, "source_sha256": source_sha, "proposals": proposals,
            "state": "review_required", "coverage_verified": False,
            "reason": "unverified_model_output" if proposals else "no_independent_coverage"}


def run(manifest_path, journal, request, backend_factory, model_digest, *, stop=lambda: False, model_revision="fixture"):
    """Single-host exclusive journal ownership; distributed lease is a later gate."""
    journal = Path(journal).resolve()
    with journal.with_suffix(journal.suffix + ".lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise ValueError("Journal already owned by another worker") from exc
        return _run(manifest_path, journal, request, backend_factory, model_digest, stop=stop, model_revision=model_revision)


def _run(manifest_path, journal, request, backend_factory, model_digest, *, stop, model_revision):
    """Verify source, run a fixed tool, persist each frame. Replay compares durable prefix."""
    require(isinstance(model_digest, str) and SHA.fullmatch(model_digest), "Model digest required")
    with stage(manifest_path) as (manifest, directory, size):
        validate_tool(request, manifest)
        scope = digest({"manifest": manifest, "request": request, "model": model_digest,
                        "worker_version": 1, "model_revision": model_revision})
        with closing(sqlite3.connect(journal, timeout=5)) as db:
            db.execute("PRAGMA journal_mode=WAL")
            with db:
                db.execute("CREATE TABLE IF NOT EXISTS portable_scope (id INTEGER PRIMARY KEY, digest TEXT, state TEXT)")
                db.execute("CREATE TABLE IF NOT EXISTS portable_frames (idx INTEGER PRIMARY KEY, result TEXT)")
                db.execute("INSERT OR IGNORE INTO portable_scope VALUES (1,?, 'pending')", (scope,))
            prior, state = db.execute("SELECT digest,state FROM portable_scope WHERE id=1").fetchone()
            require(prior == scope, "Journal belongs to a different source, request or model")
            require(state != "reconciliation", "Divergent replay requires review")
            if state == "preview_ready":
                return {"state": state, "frames": len(manifest["frames"]), "saved_to_cvat": False}
            backend = backend_factory()
            require(backend.checkpoint_digest == model_digest, "Backend digest mismatch")
            total = len(manifest["frames"])
            expected = 0
            stream = backend.stream(directory, manifest["label"])
            try:
                for idx, ids, masks in stream:
                    if stop():
                        return {"state": "paused", "frames": db.execute("SELECT count(*) FROM portable_frames").fetchone()[0], "saved_to_cvat": False}
                    require(type(idx) is int and idx == expected and idx < total, "Incomplete or reordered model stream")
                    result = canonical(review_frame(idx, ids, masks, size,
                                                     manifest["frames"][idx]["sha256"], manifest["label"]))
                    require(len(result) <= MAX_RESULT_BYTES, "Frame result budget exceeded")
                    with db:
                        db.execute("BEGIN IMMEDIATE")
                        old = db.execute("SELECT result FROM portable_frames WHERE idx=?", (idx,)).fetchone()
                        if old is None:
                            db.execute("INSERT INTO portable_frames VALUES (?,?)", (idx, result))
                        elif old[0] != result:
                            db.execute("UPDATE portable_scope SET state='reconciliation' WHERE id=1")
                    if old is not None and old[0] != result:
                        raise ValueError("Replay diverged; existing evidence retained")
                    expected += 1
            finally:
                stream.close()
            require(expected == total, "Model did not account for every frame")
            with db:
                db.execute("UPDATE portable_scope SET state='preview_ready' WHERE id=1")
            return {"state": "preview_ready", "frames": expected, "saved_to_cvat": False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("manifest", "journal", "checkpoint"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--sha256", required=True)
    parser.add_argument("--label", required=True)
    parser.add_argument("--source-revision", required=True)
    parser.add_argument("--licence-receipt", required=True)
    parser.add_argument("--authorized", action="store_true")
    args = parser.parse_args()
    pin = Sam3CheckpointPin("sam3.1", "sam3.1", args.checkpoint, args.sha256,
                            args.source_revision, args.licence_receipt, args.authorized)
    pin.verify()
    stopping = False

    def request_stop(_signal, _frame):
        nonlocal stopping
        stopping = True

    signal.signal(signal.SIGTERM, request_stop)
    signal.signal(signal.SIGINT, request_stop)
    print(canonical(run(args.manifest, args.journal, {"tool": TOOL, "label": args.label},
                        lambda: PortableSam3.load(pin), args.sha256,
                        stop=lambda: stopping, model_revision=pin.source_revision)))


if __name__ == "__main__":
    main()
