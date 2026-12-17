"""Single-host admission and an offline CPU reference for the synthetic project."""
import fcntl
from contextlib import contextmanager
from pathlib import Path
from typing import Protocol

import numpy as np


class Segmenter(Protocol):
    revision: str

    def segment(self, rgb: np.ndarray) -> dict[str, np.ndarray]: ...


class ColourBaseline:
    revision = "synthetic-colour-v1"

    def segment(self, rgb):
        if rgb.ndim != 3 or rgb.shape[2] != 3 or rgb.dtype != np.uint8:
            raise ValueError("expected RGB8")
        red, green, blue = rgb.transpose(2, 0, 1)
        return {"washer": (red > 180) & (green < 120),
                "insert": (blue > 180) & (red < 100)}


@contextmanager
def gpu_slot(lock_dir: Path, device: int, required_mib: int, probe, reserve_mib=2048):
    """Only for cooperating stage workers sharing the same trusted local lock mount."""
    if any(type(v) is not int or v < 0 for v in (device, required_mib, reserve_mib)) or not required_mib:
        raise ValueError("invalid budget")
    with (lock_dir / f"gpu-{device}.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        state = probe(device)
        total, free = state["total_mib"], state["free_mib"]
        if (type(total) is not int or type(free) is not int or not 0 <= free <= total
                or min(total, 24576) - (total-free) < required_mib + reserve_mib):
            raise MemoryError("24 GiB stage budget exceeded")
        yield state


class ChromaSegmenter:
    """A second CPU rule based on channel separation for this two-colour fixture."""

    revision = "synthetic-chroma-v1"

    def segment(self, rgb):
        if rgb.ndim != 3 or rgb.shape[2] != 3 or rgb.dtype != np.uint8:
            raise ValueError("expected RGB8")
        red, green, blue = rgb.astype(np.int16).transpose(2, 0, 1)
        return {"washer": red - np.maximum(green, blue) > 25,
                "insert": blue - np.maximum(red, green) > 25}
