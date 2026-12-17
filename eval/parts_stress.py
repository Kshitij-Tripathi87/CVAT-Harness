"""Replay original geometry with altered appearance and the unchanged pinned checkpoint."""

import argparse
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
from zipfile import ZipFile

import numpy as np
from PIL import Image, ImageFilter
import torch

from eval.parts import read, score
from gateway.parts import restore
from gateway.temporal import Tracker


def replay(directory, weights):
    torch.set_num_threads(2)
    manifest, original, reference = read(directory)
    pin = Path("deploy/parts.sha256").read_text().strip()
    if manifest["checkpoint"] != pin:
        raise ValueError("unexpected model")
    model = restore(weights, pin)
    variants = {
        "original": lambda im: im,
        "blur_sigma_1": lambda im: im.filter(ImageFilter.GaussianBlur(radius=1)),
        "grayscale": lambda im: im.convert("L").convert("RGB"),
    }
    results = {}
    with ZipFile(directory / "images.zip") as z:
        for name, transform in variants.items():
            tracker = Tracker(model)
            frames = []
            for item in original:
                idx = item["frame"]
                raw = z.read(f"{idx:06d}.png")
                if sha256(raw).hexdigest() != item["sha256"]:
                    raise ValueError("unexpected input")
                with Image.open(BytesIO(raw)) as image:
                    output = tracker.step(
                        idx, model.predict(np.asarray(transform(image)))
                    )
                frames.append(dict(item, detections=output))
            if name == "original" and frames != original:
                raise ValueError("non-identical replay")
            results[name] = score(manifest, frames, reference)
    return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--weights", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(replay(args.directory, args.weights), indent=2))
