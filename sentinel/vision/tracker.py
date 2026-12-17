"""Online box tracker with motion prediction and occlusion hold-over.

Infrared scenes lose targets at thermal crossover; identities are held for a
bounded number of frames instead of being killed immediately. This mirrors
the learned tracker's contract in the repo's Phase 2 work, without the model.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from sentinel.eval.assignment import linear_sum_assignment


@dataclass
class Track:
    track_id: int
    label: str
    centre: np.ndarray
    size: np.ndarray
    velocity: np.ndarray = field(default_factory=lambda: np.zeros(2))
    last_frame: int = 0
    misses: int = 0


class Tracker:
    def __init__(self, max_gap: int = 2, distance_gate: float = 1.75):
        self.max_gap = max_gap
        self.distance_gate = distance_gate
        self.tracks: dict[int, Track] = {}
        self.serial = 0
        self.frame = -1

    def step(self, frame: int, detections: list[dict]) -> list[dict]:
        if frame != self.frame + 1:
            raise ValueError("supply every frame exactly once, in order")
        self.frame = frame
        self.tracks = {k: t for k, t in self.tracks.items() if frame - t.last_frame <= self.max_gap + 1}

        keys = list(self.tracks)
        current = []
        for d in detections:
            a, b = np.array(d["xyxy"], float).reshape(2, 2)
            current.append((d["label"], (a + b) / 2, b - a))

        cost = np.full((len(keys), len(current)), 1e6, np.float32)
        for i, k in enumerate(keys):
            t = self.tracks[k]
            predicted = t.centre + (frame - t.last_frame) * t.velocity
            for j, (label, centre, size) in enumerate(current):
                if label != t.label:
                    continue
                scale = max(1.0, float(t.size.max()), float(size.max()))
                dist = float(np.linalg.norm(centre - predicted) / scale)
                if dist <= self.distance_gate:
                    cost[i, j] = dist

        links: dict[int, int] = {}
        if cost.size and (cost < 1e5).any():
            for i, j in linear_sum_assignment(cost.tolist()):
                if cost[i, j] < 1e5:
                    links[j] = keys[i]

        out = []
        matched_tracks: set[int] = set()
        for j, d in enumerate(detections):
            label, centre, size = current[j]
            if j in links:
                t = self.tracks[links[j]]
                t.velocity = 0.7 * (centre - t.centre) / (frame - t.last_frame) + 0.3 * t.velocity
                t.centre, t.size, t.last_frame, t.misses = centre, size, frame, 0
                track_id = t.track_id
                matched_tracks.add(track_id)
            else:
                self.serial += 1
                track_id = self.serial
                self.tracks[track_id] = Track(track_id, label, centre, size, np.zeros(2), frame)
                matched_tracks.add(track_id)
            out.append(dict(d, track_id=f"t{track_id}"))
        for k, t in self.tracks.items():
            if k not in matched_tracks:
                t.misses += 1
        return out