"""CPU-only learned parts model for one visible instance per category."""

from hashlib import sha256

import numpy as np
import torch
from torch import nn
from safetensors.torch import load

from harness.geometry import encode

LABELS = ("washer", "insert")


class PartsNet(nn.Module):
    def __init__(self):
        super().__init__()
        self.encoder = nn.Sequential(
            nn.Conv2d(3, 16, 1), nn.SiLU(), nn.Conv2d(16, 16, 3, padding=1), nn.SiLU()
        )
        self.mask = nn.Conv2d(16, 3, 1)
        self.detection = nn.Conv2d(16, 2, 1)
        self.association = nn.Sequential(nn.Linear(4, 16), nn.SiLU(), nn.Linear(16, 1))

    def forward(self, rgb):
        x = rgb.permute(0, 3, 1, 2).float() / 127.5 - 1
        features = self.encoder(x)
        logits = self.detection(features)
        return self.mask(features), logits.amax(2), logits.amax(3)

    @torch.inference_mode()
    def predict(self, rgb):
        if rgb.ndim != 3 or rgb.shape[2] != 3 or rgb.dtype != np.uint8:
            raise ValueError("expected RGB8")
        masks, x, y = self(torch.from_numpy(rgb.copy()).unsqueeze(0))
        classes = masks[0].argmax(0).numpy()
        results = []
        for k, label in enumerate(LABELS):
            cols = np.flatnonzero(x[0, k].numpy() > 0)
            rows = np.flatnonzero(y[0, k].numpy() > 0)
            if not cols.size or not rows.size:
                continue
            box = [int(cols[0]), int(rows[0]), int(cols[-1]) + 1, int(rows[-1]) + 1]
            mask = classes == k + 1
            score = torch.minimum(x[0, k].max(), y[0, k].max()).sigmoid().item()
            results.append(
                dict(
                    label=label,
                    xyxy=box,
                    score=score,
                    points=encode(mask) if mask.any() else None,
                )
            )
        return results


def restore(path, expected):
    if path.stat().st_size > 1024**2:
        raise ValueError("oversized checkpoint")
    raw = path.read_bytes()
    if sha256(raw).hexdigest() != expected:
        raise ValueError("checkpoint mismatch")
    model = PartsNet()
    model.load_state_dict(load(raw), strict=True)
    if not all(torch.isfinite(p).all() for p in model.parameters()):
        raise ValueError("nonfinite checkpoint")
    return model.eval()
