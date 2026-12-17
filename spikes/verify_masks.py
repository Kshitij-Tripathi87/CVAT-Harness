"""Check the generated synthetic XML against the v2.42.0 SDK mask codec."""
import argparse
import json
from pathlib import Path
from xml.etree import ElementTree as ET

import numpy as np

from harness.geometry import decode, encode
from harness.sample import H, W, scene


def verify(xml, codec):
    rng = np.random.default_rng(42)
    for _ in range(1000):
        mask = rng.random((int(rng.integers(1, 65)), int(rng.integers(1, 65)))) < rng.random()
        if not mask.any():
            mask[-1, -1] = True
        points = encode(mask)
        restored = codec.decode_mask(points, image_width=mask.shape[1], image_height=mask.shape[0])
        if (points != codec.encode_mask(mask) or not np.array_equal(restored, mask)
                or not np.array_equal(mask, decode(points, mask.shape[1], mask.shape[0]))):
            raise ValueError("RLE disagreement")
    root = ET.parse(xml).getroot()
    images = root.findall("image")
    if root.findtext("version") != "1.1" or len(images) != 300:
        raise ValueError("expected the full synthetic project")
    shapes = 0
    for i, image in enumerate(images):
        if int(image.get("id")) != i or image.get("name") != f"{i:06d}.png":
            raise ValueError("wrong frame")
        _, reference = scene(i)
        expected = {k: v for k, v in reference.items() if v.any()}
        for node in image:
            if node.tag != "mask" or node.get("label") not in expected:
                raise ValueError("unexpected annotation")
            x, y, w, h = (int(node.get(k)) for k in ("left", "top", "width", "height"))
            points = [int(v) for v in node.get("rle").split(",")] + [x, y, x+w-1, y+h-1]
            decode(points, W, H)  # validate allocation limits before entering SDK
            actual = codec.decode_mask(points, image_width=W, image_height=H)
            if not np.array_equal(actual, expected.pop(node.get("label"))):
                raise ValueError("mask differs from source geometry")
            shapes += 1
        if expected:
            raise ValueError("missing annotation")
    return {"sdk_mask_round_trips": 1000, "xml_frames": len(images), "pixel_exact_masks": shapes}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("xml", type=Path)
    path = parser.parse_args().xml
    from cvat_sdk import masks
    print(json.dumps(verify(path, masks)))
