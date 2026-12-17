"""Fit the visual heads and association network without accessing CVAT or any saved images."""

import argparse
import json
from hashlib import sha256
from pathlib import Path
import numpy as np
import torch
from torch.nn import functional as F
from safetensors.torch import save

from gateway.parts import PartsNet


def scenes(rng, n):
    # Independent random training crops, including empty scenes and clipped objects.
    y, x = np.ogrid[:56, :64]
    canvas = np.empty((n, 56, 64, 3), np.float32)
    labels = np.zeros((n, 56, 64), np.int64)
    for i in range(n):
        bg = rng.uniform(12, 96)
        canvas[i] = bg + rng.normal(0, 4, canvas[i].shape)
        if rng.random() < 0.86:
            r = rng.uniform(7, 26)
            d = (x - rng.uniform(-3, 67)) ** 2 + (y - rng.uniform(-3, 59)) ** 2
            mask = (d <= r * r) & (d >= (r * rng.uniform(0.25, 0.7)) ** 2)
            strength = rng.uniform(0.25, 1.0)
            color = (110 + 120 * strength, 105 - 32 * strength, 90 - 65 * strength)
            canvas[i, mask] = np.array(color) + rng.normal(0, 6, 3)
            labels[i, mask] = 1
        if rng.random() < 0.82:
            u, v = rng.uniform(-5, 69), rng.uniform(-5, 61)
            mask = (abs(x - u) < rng.uniform(4, 18)) & (abs(y - v) < rng.uniform(6, 27))
            canvas[i, mask] = rng.uniform([14, 125, 178], [78, 200, 245])
            labels[i, mask] = 2
    return torch.from_numpy(canvas.clip(0, 255).astype("uint8")), torch.from_numpy(
        labels
    )


def batch(rng, n):
    # Motion residuals and size changes in units of the previous box's longest side.
    # Positive pairs include clipping and sudden shifts of the visible centroid.
    features = np.abs(rng.normal(size=(512, 4)))
    match = rng.random(512) < 0.55
    features[match] *= rng.choice([0.12, 0.38], size=(match.sum(), 1), p=[0.75, 0.25])
    features[~match, :2] *= 2.5
    return (
        *scenes(rng, n),
        torch.tensor(features, dtype=torch.float32),
        torch.tensor(match, dtype=torch.float32),
    )


def losses(net, inputs):
    images, truth, features, links = inputs
    mask, x, y = net(images)
    targets = truth[:, None] == torch.tensor([1, 2])[None, :, None, None]
    boxes = (
        F.binary_cross_entropy_with_logits(x, targets.any(2).float())
        + F.binary_cross_entropy_with_logits(y, targets.any(3).float())
    ) / 2
    return dict(
        box=boxes,
        mask=F.cross_entropy(mask, truth),
        link=F.binary_cross_entropy_with_logits(
            net.association(features).flatten(), links
        ),
    )


def train(directory, steps=260, seed=731):
    directory.mkdir(parents=True, exist_ok=False)
    torch.set_num_threads(2)
    torch.manual_seed(seed)
    rng = np.random.default_rng(seed)
    val = batch(np.random.default_rng(seed + 1), 64)
    net = PartsNet()
    optimizer = torch.optim.AdamW(net.parameters(), lr=0.012)
    history = []
    for step in range(steps + 1):
        if step % 50 == 0 or step == steps:
            with torch.no_grad():
                row = dict(
                    step=step, **{k: v.item() for k, v in losses(net, val).items()}
                )
                history.append(row)
                print(row, flush=True)
        if step == steps:
            break
        optimizer.zero_grad()
        loss = sum(losses(net, batch(rng, 12)).values())
        loss.backward()
        optimizer.step()
    raw = save(net.state_dict())
    report = dict(
        seed=seed,
        training_crops=steps * 12,
        validation_crops=64,
        steps=steps,
        parameters=sum(p.numel() for p in net.parameters()),
        torch=torch.__version__,
        numpy=np.__version__,
        validation_loss=history,
        sha256=sha256(raw).hexdigest(),
    )
    (directory / "parts.safetensors").write_bytes(raw)
    (directory / "training.json").write_text(json.dumps(report, indent=2))
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    print(train(parser.parse_args().directory)["sha256"])
