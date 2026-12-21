"""Read-only front-camera and LiDAR inspection for native PandaSet sequences."""
import argparse
import gzip
import hashlib
import io
import json
from pathlib import Path
import pickletools
import shutil
import subprocess
import tempfile

import cv2
import numpy as np

# Original numeric DataFrame layout validated on PandaSet 003. The layout
# signature covers opcodes and arguments except the row count and two buffers.
# No pickle instructions are ever executed.
LAYOUT = "92b5acd2e557379da065239040640f692767038a8829c9a457c116baf6a2f405"
LIMIT = 32 * 1024 * 1024
WIDTH, HEIGHT = 1280, 670


def sweep_buffers(compressed):
    with gzip.GzipFile(fileobj=io.BytesIO(compressed)) as stream:
        raw = stream.read(LIMIT + 1)
    if len(raw) > LIMIT:
        raise ValueError("sweep exceeds byte budget")
    tokens, blocks = [], []
    for op, arg, pos in pickletools.genops(raw):
        if len(tokens) >= 512:
            raise ValueError("unsupported sweep layout")
        if op.name == "BINBYTES":
            blocks.append(arg)
            tokens.append([op.name, "block"])
        else:
            tokens.append([op.name, arg.hex() if isinstance(arg, bytes) else arg])
    if len(blocks) != 2 or not tokens or pos + 1 != len(raw):
        raise ValueError("expected exactly two native numeric buffers")
    n, remainder = divmod(len(blocks[1]), 8)
    if remainder or not n or len(blocks[0]) != 5 * n * 8:
        raise ValueError("sweep dimensions do not match its payload")
    for tok in tokens:
        if tok[0] in ("BININT", "BININT1", "BININT2") and tok[1] == n:
            tok[:] = ["N", None]
    layout = json.dumps(tokens, separators=(",", ":")).encode()
    if hashlib.sha256(layout).hexdigest() != LAYOUT:
        raise ValueError("unsupported PandaSet layout; frames must use the native numeric schema")
    fields = np.frombuffer(blocks[0], dtype="<f8").reshape(5, n)
    sensor = np.frombuffer(blocks[1], dtype="<i8")
    if not np.isfinite(fields).all() or not np.isin(sensor, (0, 1)).all():
        raise ValueError("nonfinite measurement or unrecognized LiDAR sensor")
    return fields, sensor


def timestamps(path):
    values = np.array(json.loads(path.read_text(encoding="utf-8")), dtype=float)
    if (values.ndim != 1 or len(values) < 2 or not np.isfinite(values).all()
            or np.any(np.diff(values) <= 0)):
        raise ValueError("expected increasing finite timestamps")
    return values


def label(view, text, point, size=.56, color=(235, 236, 234)):
    cv2.putText(view, text, point, cv2.FONT_HERSHEY_SIMPLEX, size, color, 1, cv2.LINE_AA)


def review_frame(image, fields, sensor, origin, index, scene, delta):
    canvas = np.full((HEIGHT, WIDTH, 3), (26, 25, 21), np.uint8)
    canvas[95:581, 12:876] = cv2.resize(image, (864, 486), interpolation=cv2.INTER_AREA)
    label(canvas, f"PandaSet {scene}   /   Sensor review", (20, 36), .88)
    label(canvas, "Front camera", (20, 82))
    label(canvas, "LiDAR   /   top view", (900, 82))
    # The plot follows the LiDAR pose translation. World X points right, Y up.
    # The two views are independent; neither receives reference cuboids.
    xy = fields[:2].T - origin
    inside = (np.abs(xy) < 50).all(axis=1)
    coords = np.rint(xy[inside] * [3.6, -3.6] + [180, 180]).astype(int)
    inset = np.full((361, 361, 3), (36, 35, 30), np.uint8)
    for radius in (90, 180):
        cv2.circle(inset, (180, 180), radius, (64, 63, 57), 1)
    colors = np.array([[185, 198, 94], [80, 156, 248]], dtype=np.uint8)
    inset[coords[:, 1], coords[:, 0]] = colors[sensor[inside]]
    cv2.drawMarker(inset, (180, 180), (245, 245, 245), cv2.MARKER_CROSS, 9, 1)
    canvas[95:456, 899:1260] = inset
    counts = np.bincount(sensor, minlength=2).tolist()
    label(canvas, f"Sensor 0    {counts[0]:,} returns", (902, 494), .57, tuple(map(int, colors[0])))
    label(canvas, f"Sensor 1    {counts[1]:,} returns", (902, 525), .57, tuple(map(int, colors[1])))
    label(canvas, "Range rings   25 m / 50 m", (902, 563), .53)
    label(canvas, f"Frame {index:02d}     |     Camera minus sweep   {delta:+.2f} ms", (20, 620), .67)
    label(canvas, "PandaSet by Hesai and Scale AI. CC BY 4.0 + dataset terms. Resized camera and rendered LiDAR.", (20, 651), .49)
    return canvas, counts


def review(scene, output):
    camera, lidar = scene / "camera/front_camera", scene / "lidar"
    ct, lt = timestamps(camera / "timestamps.json"), timestamps(lidar / "timestamps.json")
    poses = json.loads((lidar / "poses.json").read_text(encoding="utf-8"))
    if len(ct) != len(lt) or len(poses) != len(ct):
        raise ValueError("camera, sweeps and LiDAR poses have different lengths")
    if output.exists():
        raise FileExistsError(output)
    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg is None:
        raise RuntimeError("FFmpeg with libx264 must be on PATH")
    output.parent.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as staging:
        dst = Path(staging) / "result"
        dst.mkdir()
        clip = dst / f"PandaSet-{scene.name}-sensor-review.mp4"
        cmd = [ffmpeg, "-v", "error", "-f", "rawvideo", "-pix_fmt", "bgr24",
               "-s", f"{WIDTH}x{HEIGHT}", "-r", "10", "-i", "-", "-an", "-c:v", "libx264",
               "-crf", "18", "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(clip)]
        rows = []
        with subprocess.Popen(cmd, stdin=subprocess.PIPE) as encoder:
            try:
                for i, (cam_time, lidar_time) in enumerate(zip(ct, lt)):
                    jpeg = (camera / f"{i:02d}.jpg").read_bytes()
                    blob = (lidar / f"{i:02d}.pkl.gz").read_bytes()
                    image = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_COLOR)
                    if image is None or image.shape != (1080, 1920, 3):
                        raise ValueError(f"invalid RGB image at {i}")
                    fields, sensor = sweep_buffers(blob)
                    pos = poses[i]["position"]
                    origin = np.array([pos["x"], pos["y"]], dtype=float)
                    if not np.isfinite(origin).all():
                        raise ValueError(f"invalid LiDAR position at {i}")
                    delta = (cam_time - lidar_time) * 1000
                    view, counts = review_frame(image, fields, sensor, origin, i, scene.name, delta)
                    encoder.stdin.write(view.tobytes())
                    rows.append({"frame": i, "camera_time_s": cam_time, "lidar_time_s": lidar_time,
                                 "camera_minus_lidar_ms": delta, "points_by_sensor": counts,
                                 "camera_sha256": hashlib.sha256(jpeg).hexdigest(),
                                 "lidar_sha256": hashlib.sha256(blob).hexdigest()})
            finally:
                encoder.stdin.close()
            if encoder.wait():
                raise RuntimeError("video encoder failed")
        offsets = np.abs((ct - lt) * 1000)
        receipt = {"sequence": scene.name, "camera": "front_camera", "pairing": "native frame index",
                   "valid_pairs": len(rows), "median_abs_offset_ms": float(np.median(offsets)),
                   "max_abs_offset_ms": float(offsets.max()),
                   "total_points_by_sensor": np.sum([r["points_by_sensor"] for r in rows], axis=0).tolist(),
                   "tracking": {"identity_recovery": None, "exit": None, "reason": "input review only"},
                   "rendered_clip_sha256": hashlib.sha256(clip.read_bytes()).hexdigest(),
                   "source": "PandaSet by Hesai and Scale AI; https://pandaset.org/",
                   "license_url": "https://creativecommons.org/licenses/by/4.0/",
                   "dataset_terms": (scene / "LICENSE.txt").read_text(encoding="utf-8"), "frames": rows}
        (dst / f"PandaSet-{scene.name}-sensor-scores.json").write_text(
            json.dumps(receipt, indent=2, allow_nan=False), encoding="utf-8")
        dst.rename(output)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scene", type=Path, help="native PandaSet scene directory")
    parser.add_argument("output", type=Path, help="new output directory")
    args = parser.parse_args()
    review(args.scene, args.output)
