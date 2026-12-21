"""Online tracker: motion prediction, occlusion hold-over, mask + appearance ID.

Infrared scenes lose targets at thermal crossover; identities are held for a
bounded number of frames instead of being killed immediately. Assignment is
motion-gated first, then scored by mask overlap (when masks are supplied) and
appearance similarity (when embeddings are supplied) for re-identification
after occlusion. When the best and second-best candidates are too close, the
match is kept but flagged ``ambiguous`` for human review rather than guessed.

Detections are dicts: ``label``, ``xyxy`` and optionally ``mask`` (boolean
array in frame coordinates) and ``embedding`` (1-D array). Passing no mask or
embedding gives exactly the original motion-only behavior.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from sentinel.eval.assignment import linear_sum_assignment

# Cost terms (all in the same normalized distance units as the motion gate).
_APPEARANCE_WEIGHT = 0.8
_MASK_WEIGHT = 0.6
_AMBIGUITY_MARGIN = 0.05
_MIN_APPEARANCE = 0.2  # below this cosine, the pairing is incompatible, not just costlier


def _iou(a: np.ndarray, b: np.ndarray) -> float:
    inter = np.logical_and(a, b).sum()
    union = np.logical_or(a, b).sum()
    return float(inter / union) if union else 0.0


def _cosine(a: np.ndarray, b: np.ndarray) -> float:
    na, nb = float(np.linalg.norm(a)), float(np.linalg.norm(b))
    if na == 0 or nb == 0:
        return 0.0
    return float(np.dot(a, b) / (na * nb))


@dataclass
class Track:
    track_id: int
    label: str
    centre: np.ndarray
    size: np.ndarray
    velocity: np.ndarray = field(default_factory=lambda: np.zeros(2))
    last_frame: int = 0
    misses: int = 0
    mask: np.ndarray | None = None
    embedding: np.ndarray | None = None
    hits: int = 1

    def update_appearance(self, detection: dict) -> None:
        """Exponential moving average, so one blurry frame cannot rewrite identity."""
        emb = detection.get("embedding")
        if emb is not None:
            emb = np.asarray(emb, float)
            self.embedding = emb if self.embedding is None else 0.7 * self.embedding + 0.3 * emb
        mask = detection.get("mask")
        if mask is not None:
            self.mask = np.asarray(mask, bool)


class Tracker:
    def __init__(self, max_gap: int = 2, distance_gate: float = 1.75,
                 lost_pool: int = 32):
        self.max_gap = max_gap
        self.distance_gate = distance_gate
        self.lost_pool = lost_pool
        self.tracks: dict[int, Track] = {}
        self.lost: dict[int, Track] = {}  # recently lost, eligible for re-identification
        self.serial = 0
        self.frame = -1

    def step(self, frame: int, detections: list[dict]) -> list[dict]:
        if frame != self.frame + 1:
            raise ValueError("supply every frame exactly once, in order")
        self.frame = frame
        for k, t in list(self.tracks.items()):
            if frame - t.last_frame > self.max_gap + 1:
                self.lost[k] = self.tracks.pop(k)
        # Bounded pool: the oldest losses fall out first.
        for k, _ in sorted(self.lost.items(), key=lambda kv: kv[1].last_frame)[: max(0, len(self.lost) - self.lost_pool)]:
            del self.lost[k]

        keys = list(self.tracks) + [k for k in self.lost if k not in self.tracks]
        pool = {**self.lost, **self.tracks}
        current = []
        for d in detections:
            a, b = np.array(d["xyxy"], float).reshape(2, 2)
            current.append((d["label"], (a + b) / 2, b - a, d))

        cost = np.full((len(keys), len(current)), 1e6, np.float32)
        for i, k in enumerate(keys):
            t = pool[k]
            predicted = t.centre + (frame - t.last_frame) * t.velocity
            for j, (label, centre, size, det) in enumerate(current):
                if label != t.label:
                    continue
                scale = max(1.0, float(t.size.max()), float(size.max()))
                dist = float(np.linalg.norm(centre - predicted) / scale)
                if dist <= self.distance_gate:
                    value = dist
                    if t.embedding is not None and det.get("embedding") is not None:
                        cos = _cosine(t.embedding, np.asarray(det["embedding"], float))
                        if cos < _MIN_APPEARANCE:
                            continue  # a different object: never re-identify across this
                    if t.mask is not None and det.get("mask") is not None:
                        value -= _MASK_WEIGHT * _iou(t.mask, np.asarray(det["mask"], bool))
                    if t.embedding is not None and det.get("embedding") is not None:
                        value -= _APPEARANCE_WEIGHT * cos
                    cost[i, j] = value

        links: dict[int, int] = {}
        ambiguous: set[int] = set()
        if cost.size and (cost < 1e5).any():
            for i, j in linear_sum_assignment(cost.tolist()):
                if cost[i, j] < 1e5:
                    links[j] = keys[i]
                    others = [cost[ii, j] for ii in range(len(keys))
                              if ii != i and cost[ii, j] < 1e5]
                    if others and min(others) - cost[i, j] < _AMBIGUITY_MARGIN:
                        ambiguous.add(j)

        out = []
        matched_tracks: set[int] = set()
        for j, d in enumerate(detections):
            label, centre, size, _det = current[j]
            if j in links:
                t = pool[links[j]]
                if links[j] in self.lost:
                    self.tracks[links[j]] = self.lost.pop(links[j])  # recovered identity
                t.velocity = 0.7 * (centre - t.centre) / (frame - t.last_frame) + 0.3 * t.velocity
                t.centre, t.size, t.last_frame, t.misses = centre, size, frame, 0
                t.hits += 1
                t.update_appearance(d)
                track_id = t.track_id
                matched_tracks.add(track_id)
            else:
                self.serial += 1
                track_id = self.serial
                track = Track(track_id, label, centre, size, np.zeros(2), frame)
                track.update_appearance(d)
                self.tracks[track_id] = track
                matched_tracks.add(track_id)
            entry = {k: v for k, v in d.items() if k not in ("mask", "embedding")}
            entry["track_id"] = f"t{track_id}"
            if j in ambiguous:
                entry["ambiguous"] = True  # needs human review, not a silent guess
            out.append(entry)
        for k, t in self.tracks.items():
            if k not in matched_tracks:
                t.misses += 1
        return out