"""Create a fixed-window, 8-bit display PNG alongside a provenance receipt."""

import argparse
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path

import numpy as np
from PIL import Image


def convert(source, output, low, high):
    if not 0 <= low < high <= 65535:
        raise ValueError("Expected a sensor-count window within 0..65535")
    raw = source.read_bytes()
    with Image.open(BytesIO(raw)) as image:
        a = np.asarray(image)
        if a.ndim != 2 or a.dtype.kind != "u" or a.dtype.itemsize != 2:
            raise ValueError("Expected one unsigned 16-bit channel")
        display = np.rint(
            (np.clip(a.astype(np.float64), low, high) - low) * 255 / (high - low)
        )
    preview = BytesIO()
    Image.fromarray(display.astype(np.uint8)).save(preview, format="PNG")
    output.mkdir(parents=True, exist_ok=False)
    data = preview.getvalue()
    (output / "display.png").write_bytes(data)
    receipt = dict(
        source_sha256=sha256(raw).hexdigest(),
        display_sha256=sha256(data).hexdigest(),
        low=low,
        high=high,
        width=a.shape[1],
        height=a.shape[0],
    )
    (output / "receipt.json").write_text(json.dumps(receipt, indent=2) + "\n")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("source", type=Path)
    p.add_argument("new_directory", type=Path)
    p.add_argument("--low", required=True, type=int)
    p.add_argument("--high", required=True, type=int)
    args = p.parse_args()
    convert(args.source, args.new_directory, args.low, args.high)
