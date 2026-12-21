"""Public Raptor Maps solar-module classification. No annotation writes."""

import argparse
from collections import Counter
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
from zipfile import ZipFile

import numpy as np
from PIL import Image, ImageFilter
from torch import nn
from safetensors.torch import load_file, save_file
import torch


def features(image):
    rgb = image.convert("RGB").resize((32, 32), Image.Resampling.BILINEAR)
    x = np.asarray(rgb, dtype=np.float32) / 255
    grid = x.reshape(4, 8, 4, 8, 3)
    gradients = np.abs(np.diff(x, axis=0)).mean(axis=(0, 1))
    return np.concatenate(
        [
            grid.mean((1, 3)).ravel(),
            grid.std((1, 3)).ravel(),
            np.quantile(x, [0.02, 0.1, 0.5, 0.9, 0.98], axis=(0, 1)).ravel(),
            gradients,
        ]
    ).astype("float32")


def degrade(image):
    buffer = BytesIO()
    image.convert("RGB").filter(ImageFilter.GaussianBlur(1.4)).save(
        buffer, "JPEG", quality=18
    )
    buffer.seek(0)
    with Image.open(buffer) as compressed:
        return compressed.convert("RGB")


class Tagger(nn.Module):
    def __init__(self, width, classes):
        super().__init__()
        self.register_buffer("mean", torch.zeros(width))
        self.register_buffer("scale", torch.ones(width))
        self.layers = nn.Sequential(
            nn.Linear(width, 40), nn.ReLU(), nn.Linear(40, classes)
        )

    def forward(self, x):
        return self.layers((x - self.mean) / self.scale)


def fit(train, validation, nclasses, checkpoint):
    torch.manual_seed(731)
    x, y = train
    model = Tagger(x.shape[1], nclasses)
    model.mean.copy_(x.mean(0))
    model.scale.copy_(x.std(0).clamp_min(0.025))
    optim = torch.optim.AdamW(model.parameters(), lr=0.003)
    loss = nn.CrossEntropyLoss()
    best_loss = float("inf")
    for epoch in range(40):
        for idx in torch.randperm(len(y)).split(64):
            optim.zero_grad()
            loss(model(x[idx]), y[idx]).backward()
            optim.step()
        with torch.no_grad():
            val_loss = loss(model(validation[0]), validation[1]).item()
            if val_loss < best_loss:
                best_loss, best_epoch = val_loss, epoch + 1
                save_file(model.state_dict(), str(checkpoint))
    model.load_state_dict(load_file(str(checkpoint)))
    return model.eval(), best_epoch


def evaluate(model, samples, labels):
    inputs, targets = zip(*samples)
    with torch.inference_mode():
        pred = model(torch.from_numpy(np.stack(inputs))).argmax(1).numpy()
    matrix = np.zeros((len(labels), len(labels)), dtype=int)
    np.add.at(matrix, (targets, pred), 1)
    tp = matrix.diagonal()
    f1 = 2 * tp / np.maximum(matrix.sum(0) + matrix.sum(1), 1)
    return dict(
        accuracy=float(tp.sum() / matrix.sum()),
        macro_f1=float(f1.mean()),
        confusion=matrix.tolist(),
        recall=dict(zip(labels, (tp / np.maximum(matrix.sum(1), 1)).tolist())),
    )


def run(archive, output):
    torch.set_num_threads(1)
    output.mkdir(parents=True, exist_ok=False)
    splits = {name: [] for name in ("train", "validation", "test")}
    stress = []
    modes = Counter()
    seen = {}
    duplicates = 0
    conflicts = set()
    with ZipFile(archive) as z:
        meta = json.loads(z.read("InfraredSolarModules/module_metadata.json"))
        labels = sorted({r["anomaly_class"] for r in meta.values()})
        for key in sorted(meta):
            row = meta[key]
            with Image.open(
                BytesIO(z.read("InfraredSolarModules/" + row["image_filepath"]))
            ) as image:
                modes[image.mode] += 1
                pixels = np.asarray(image.convert("L"))
                digest = sha256(
                    str(pixels.shape).encode() + pixels.tobytes()
                ).hexdigest()
                label = labels.index(row["anomaly_class"])
                if digest in seen:
                    if seen[digest] != label:
                        conflicts.add(digest)
                    duplicates += 1
                    continue
                seen[digest] = label
        processed = set()
        for key in sorted(meta):
            row = meta[key]
            with Image.open(
                BytesIO(z.read("InfraredSolarModules/" + row["image_filepath"]))
            ) as image:
                pixels = np.asarray(image.convert("L"))
                digest = sha256(
                    str(pixels.shape).encode() + pixels.tobytes()
                ).hexdigest()
                if digest in processed or digest in conflicts:
                    continue
                processed.add(digest)
                label = labels.index(row["anomaly_class"])
                bucket = int(digest[:8], 16) % 10
                split = (
                    "test" if bucket < 2 else "validation" if bucket == 2 else "train"
                )
                splits[split].append((features(image), label))
                if split == "test":
                    stress.append((features(degrade(image)), label))

    def tensors(rows):
        x, y = zip(*rows)
        return torch.from_numpy(np.stack(x)), torch.tensor(y)

    path = output / "solar.safetensors"
    model, epoch = fit(
        tensors(splits["train"]), tensors(splits["validation"]), len(labels), path
    )
    report = dict(
        labels=labels,
        counts={k: len(v) for k, v in splits.items()},
        duplicate_images=duplicates,
        conflicting_groups_excluded=len(conflicts),
        input_modes=dict(modes),
        epoch=epoch,
        checkpoint_sha256=sha256(path.read_bytes()).hexdigest(),
        original=evaluate(model, splits["test"], labels),
        blur_jpeg=evaluate(model, stress, labels),
    )
    (output / "metrics.json").write_text(json.dumps(report, indent=2) + "\n")
    print(
        json.dumps(
            {
                k: report[k]
                for k in ("counts", "duplicate_images", "epoch", "input_modes")
            }
        )
    )
    for case in ("original", "blur_jpeg"):
        print(case, report[case]["accuracy"], report[case]["macro_f1"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    run(args.archive, args.output)
