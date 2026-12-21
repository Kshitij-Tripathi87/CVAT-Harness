"""Render the reviewed single-car draft for PandaSet 001, right camera, on a local CPU."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import tempfile

import cv2
import numpy as np


def rectangle(value, frame):
    if not isinstance(value, list) or len(value) != 4 or any(type(x) is not int for x in value):
        raise ValueError(f"invalid rectangle at frame {frame}")
    x, y, right, bottom = value
    if not (0 <= x < right <= 1920 and 0 <= y < bottom <= 1080):
        raise ValueError(f"rectangle exceeds the RGB image at frame {frame}")
    return x, y, right, bottom


def outline(image, edges):
    x, y, right, bottom = edges
    cv2.rectangle(image, (x, y), (right-1, bottom-1), (18, 24, 24), 4, cv2.LINE_AA)
    cv2.rectangle(image, (x, y), (right-1, bottom-1), (47, 240, 222), 2, cv2.LINE_AA)


def caption(image, text, point, size, color=(235, 237, 235)):
    cv2.putText(image, text, point, cv2.FONT_HERSHEY_SIMPLEX, size, color, 1, cv2.LINE_AA)


def render_frame(image, row):
    frame = row["frame"]
    if image is None or image.shape != (1080, 1920, 3):
        raise ValueError(f"missing or invalid source image at frame {frame}")
    state = row["review_state"]
    if state not in ("Visible", "Partially visible", "Outside right camera",
                     "Fully occluded", "Visibility uncertain"):
        raise ValueError(f"invalid visibility at frame {frame}")
    box = row["visible_box_xyxy"]
    if (box is not None) != (state in ("Visible", "Partially visible")):
        raise ValueError(f"geometry contradicts visibility at frame {frame}")
    left, top, right, bottom = rectangle(row["detail_crop_xyxy"], frame)
    detail = image[top:bottom, left:right].copy()
    canvas = np.full((900, 1280, 3), (29, 26, 22), np.uint8)
    canvas[:720] = cv2.resize(image, (1280, 720), interpolation=cv2.INTER_AREA)
    if box is not None:
        edges = np.array(rectangle(box, frame))
        outline(detail, edges - [left, top, left, top])
        scaled = np.rint(edges * 2 / 3).astype(int)
        outline(canvas[:720], scaled)
        x, y = min(scaled[0], 1193), max(scaled[1] - 4, 25)
        cv2.rectangle(canvas, (x, y-24), (x+82, y), (25, 30, 30), -1)
        caption(canvas, "CAR 01", (x+6, y-5), .55, (47, 240, 222))
    canvas[732:887, 20:330] = cv2.resize(detail, (310, 155))
    caption(canvas, f"CAR 01   /   {state}", (357, 769), .91, (47, 240, 222))
    caption(canvas, f"PandaSet 001  /  Right camera  /  Frame {frame:02d} of 79", (358, 810), .7)
    caption(canvas, "Reference-assisted box draft  |  awaiting annotator review", (358, 845), .57)
    caption(canvas, "PandaSet by Hesai and Scale AI. CC BY 4.0 + dataset terms. Cropped and annotated.",
            (358, 879), .45)
    return canvas


def render(frames_dir, draft, output):
    rows = json.loads(draft.read_text(encoding="utf-8"))["frames"]
    if len(rows) != 80 or any(r["frame"] != i or r["track"] != "car-01" for i, r in enumerate(rows)):
        raise ValueError("expected 80 ordered frames of the car-01 draft")
    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg is None:
        raise RuntimeError("add FFmpeg with libx264 to PATH to render an MP4")
    with tempfile.TemporaryDirectory(dir=output.parent) as folder:
        temp = Path(folder) / "review.mp4"
        cmd = [ffmpeg, "-v", "error", "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", "1280x900",
               "-r", "10", "-i", "-", "-an", "-c:v", "libx264", "-preset", "fast", "-crf", "17",
               "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(temp)]
        with subprocess.Popen(cmd, stdin=subprocess.PIPE) as encoder:
            try:
                for i, row in enumerate(rows):
                    source = (frames_dir / f"{i:02d}.jpg").read_bytes()
                    if hashlib.sha256(source).hexdigest() != row["source_sha256"]:
                        raise ValueError(f"source image mismatch at frame {i}")
                    image = cv2.imdecode(np.frombuffer(source, np.uint8), cv2.IMREAD_COLOR)
                    encoder.stdin.write(render_frame(image, row).tobytes())
            finally:
                encoder.stdin.close()
            if encoder.wait():
                raise RuntimeError("video encoding failed")
        temp.replace(output)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("frames_dir", type=Path)
    parser.add_argument("draft", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    render(args.frames_dir, args.draft, args.output)
