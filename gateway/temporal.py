"""Online motion prediction, learned association and one-to-one assignment."""

from dataclasses import dataclass
import numpy as np
from scipy.optimize import linear_sum_assignment
import torch


@dataclass
class State:
    frame: int
    label: str
    centre: np.ndarray
    size: np.ndarray
    velocity: np.ndarray


class Tracker:
    def __init__(self, model, max_gap=2):
        self.association = model.association
        self.gap = max_gap
        self.states = {}
        self.serial = 0
        self.frame = -1

    @torch.inference_mode()
    def step(self, frame, detections):
        if frame != self.frame + 1:
            raise ValueError("supply every frame exactly once, in order")
        self.frame = frame
        self.states = {
            i: s for i, s in self.states.items() if frame - s.frame <= self.gap + 1
        }
        keys = list(self.states)
        current = []
        for d in detections:
            a, b = np.array(d["xyxy"], float).reshape(2, 2)
            current.append(State(frame, d["label"], (a + b) / 2, b - a, np.zeros(2)))
        pairs = []
        features = []
        for i, k in enumerate(keys):
            s = self.states[k]
            predicted = s.centre + (frame - s.frame) * s.velocity
            for j, d in enumerate(current):
                if d.label != s.label:
                    continue
                # Symmetric scale permits objects to emerge from a clipped sliver.
                scale = max(1.0, s.size.max(), d.size.max())
                delta = np.abs(np.r_[d.centre - predicted, d.size - s.size]) / scale
                if np.linalg.norm(delta[:2]) <= 1.75:
                    features.append(delta)
                    pairs.append((i, j))
        links = {}
        if pairs:
            scores = self.association(
                torch.from_numpy(np.asarray(features, np.float32))
            ).sigmoid()
            benefit = np.zeros((len(keys), len(current)))
            for (i, j), score in zip(pairs, scores.flatten().tolist(), strict=True):
                benefit[i, j] = max(0, score - 0.5)
            rows, columns = linear_sum_assignment(benefit, maximize=True)
            links = {
                int(j): (keys[i], float(benefit[i, j] + 0.5))
                for i, j in zip(rows, columns)
                if benefit[i, j] > 0
            }
        output = []
        for j, d in enumerate(current):
            if j in links:
                key, score = links[j]
                s = self.states[key]
                d.velocity = (
                    0.7 * (d.centre - s.centre) / (frame - s.frame) + 0.3 * s.velocity
                )
            else:
                self.serial += 1
                key, score = self.serial, None
            self.states[key] = d
            output.append(dict(detections[j], track=key, link_score=score))
        return output
