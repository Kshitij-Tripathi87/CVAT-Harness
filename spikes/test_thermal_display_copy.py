from hashlib import sha256
import json

import numpy as np
from PIL import Image
import pytest

from spikes.thermal_display_copy import convert


def test_fixed_window_keeps_original(tmp_path):
    source = tmp_path / "raw.png"
    Image.fromarray(np.array([[0, 100, 150, 200, 65535]], dtype="uint16")).save(source)
    original = source.read_bytes()
    preview = tmp_path / "derived"
    convert(source, preview, 100, 200)
    assert source.read_bytes() == original
    assert np.asarray(Image.open(preview / "display.png")).tolist() == [
        [0, 0, 128, 255, 255]
    ]
    receipt = json.loads((preview / "receipt.json").read_text())
    assert receipt["source_sha256"] == sha256(original).hexdigest()
    assert (
        receipt["display_sha256"]
        == sha256((preview / "display.png").read_bytes()).hexdigest()
    )
    with pytest.raises(FileExistsError):
        convert(source, preview, 100, 200)


def test_rejects_eight_bit_and_invalid_window(tmp_path):
    source = tmp_path / "image.png"
    Image.new("L", (2, 2)).save(source)
    with pytest.raises(ValueError, match="16-bit"):
        convert(source, tmp_path / "out", 0, 255)
    with pytest.raises(ValueError, match="window"):
        convert(source, tmp_path / "out", 50, 50)
