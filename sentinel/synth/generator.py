"""Seeded synthetic frames with ground truth and distractor zones.

Every scene is identified by (scenario, seed). Splits are built over scene IDs,
never over frames, so adjacent frames can never leak across train/cal/test.
Ground truth is generated analytically from the scene layout, not from a model.
"""

from __future__ import annotations

from dataclasses import dataclass

import cv2
import numpy as np

SCENARIO_IDS = ("clear_eo", "foggy_degraded", "infrared_thermal", "seasonal_shift")
LABELS = ("person", "vehicle_wheeled", "aircraft", "vessel")
WIDTH, HEIGHT = 320, 240

# Class-conditional size profiles (w range, h range). At low resolution,
# shape is the only honest discriminator, so the generator makes classes
# separable by aspect ratio instead of assigning labels at random.
CLASS_PROFILES = {
    "person": ((10, 14), (24, 34)),            # tall, narrow
    "vehicle_wheeled": ((20, 28), (11, 15)),   # compact, wide-ish
    "aircraft": ((26, 34), (8, 12)),           # wide span
    "vessel": ((28, 38), (6, 9)),              # long, flat
}


@dataclass(frozen=True)
class SceneObject:
    label: str
    bbox: tuple[int, int, int, int]  # half-open raw pixels


@dataclass(frozen=True)
class SyntheticFrame:
    scenario: str
    scene_id: str
    frame_idx: int
    image: np.ndarray  # BGR uint8, or uint16 for thermal
    objects: tuple[SceneObject, ...]
    distractor_zones: tuple[tuple[int, int, int, int], ...]

    def digest(self) -> str:
        from hashlib import sha256

        return sha256(self.image.tobytes()).hexdigest()


def _background(rng: np.random.Generator, scenario: str) -> np.ndarray:
    base = np.full((HEIGHT, WIDTH, 3), 90, np.uint8)
    noise = rng.integers(-8, 9, (HEIGHT, WIDTH, 3), dtype=np.int16)
    base = np.clip(base.astype(np.int16) + noise, 0, 255).astype(np.uint8)
    if scenario == "seasonal_shift":
        base[: HEIGHT // 3] = (235, 235, 235)  # snow field
    return base


def generate_scene(scenario: str, seed: int, length: int = 20) -> list[SyntheticFrame]:
    """One continuous scene: objects drift slowly, so frames are correlated."""
    if scenario not in SCENARIO_IDS:
        raise ValueError(f"unknown scenario {scenario}")
    rng = np.random.default_rng(seed)
    scene_id = f"{scenario}-s{seed:04d}"
    count = int(rng.integers(2, 5))
    specs = []
    for _ in range(count):
        label = str(rng.choice(LABELS))
        (w_lo, w_hi), (h_lo, h_hi) = CLASS_PROFILES[label]
        w = int(rng.integers(w_lo, w_hi + 1))
        h = int(rng.integers(h_lo, h_hi + 1))
        x = int(rng.integers(0, WIDTH - w))
        y = int(rng.integers(HEIGHT // 4, HEIGHT - h))
        vx = float(rng.uniform(-1.5, 1.5))
        vy = float(rng.uniform(-0.5, 0.5))
        specs.append((label, x, y, w, h, vx, vy))
    zones = []
    for _ in range(2):
        zx, zy = int(rng.integers(0, WIDTH - 40)), int(rng.integers(0, HEIGHT - 40))
        zones.append((zx, zy, zx + 40, zy + 30))  # reflection / plume / snowbank

    frames = []
    for t in range(length):
        img = _background(rng, scenario).copy()
        for zx1, zy1, zx2, zy2 in zones:
            img[zy1:zy2, zx1:zx2] = cv2.add(img[zy1:zy2, zx1:zx2], 45)
        objects = []
        for label, x, y, w, h, vx, vy in specs:
            cx, cy = x + vx * t, y + vy * t
            x1, y1 = max(0, int(cx)), max(0, int(cy))
            x2, y2 = min(WIDTH, x1 + w), min(HEIGHT, y1 + h)
            if x2 - x1 < 4 or y2 - y1 < 4:
                continue
            color = (40, 40, 40) if label != "person" else (30, 80, 200)
            if scenario == "infrared_thermal":
                img[y1:y2, x1:x2] = 250  # hot target
            else:
                img[y1:y2, x1:x2] = color
            objects.append(SceneObject(label, (x1, y1, x2, y2)))
        if scenario == "foggy_degraded":
            fog = np.full_like(img, 210)
            img = cv2.addWeighted(img, 0.55, fog, 0.45, 0)
        if scenario == "infrared_thermal":
            gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
            img16 = (gray.astype(np.uint16) * 257)  # 16-bit thermal
            img = img16
        frames.append(SyntheticFrame(scenario, scene_id, t, img, tuple(objects), tuple(zones)))
    return frames


def generate_pack(scenario: str, seeds: list[int], length: int = 20) -> dict[str, list[SyntheticFrame]]:
    """All scenes for a scenario keyed by scene_id."""
    pack = {}
    for seed in seeds:
        for frame in generate_scene(scenario, seed, length):
            pack.setdefault(frame.scene_id, []).append(frame)
    return pack