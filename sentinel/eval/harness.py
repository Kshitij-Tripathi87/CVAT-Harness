"""Compare baseline / phase1 / phase2 runs on the same frozen ground truth.

Reports per scenario: P@50, R@50, tight F1@75, mean matched IoU,
distractor-zone phantom FPs and track ID switches.
"""

from __future__ import annotations

import argparse
import json
from collections import defaultdict
from pathlib import Path

import numpy as np

from sentinel.eval.assignment import linear_sum_assignment


def box_iou(a, b) -> float:
    x1, y1 = max(a[0], b[0]), max(a[1], b[1])
    x2, y2 = min(a[2], b[2]), min(a[3], b[3])
    inter = max(0.0, x2 - x1) * max(0.0, y2 - y1)
    union = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / union if union > 0 else 0.0


def center_in_zone(box, zone) -> bool:
    cx, cy = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
    return zone[0] <= cx <= zone[2] and zone[1] <= cy <= zone[3]


def evaluate_run(gt: dict, pred: dict) -> dict:
    preds = {f["frame_id"]: f for f in pred["frames"]}
    buckets = defaultdict(lambda: {"gt": 0, "pred": 0, "tp50": 0, "tp75": 0, "iou": 0.0, "dfp": 0, "idsw": 0})
    last: dict[tuple[str, str], str] = {}
    for gf in sorted(gt["frames"], key=lambda f: (f.get("video_id", ""), f.get("frame_idx", 0))):
        b = buckets[gf["scenario"]]
        pf = preds.get(gf["frame_id"], {"objects": []})
        go, po = gf["objects"], pf["objects"]
        zones = gf.get("distractor_zones", [])
        b["gt"] += len(go)
        b["pred"] += len(po)
        if go and po:
            mat = np.zeros((len(go), len(po)), np.float32)
            for i, g in enumerate(go):
                for j, p in enumerate(po):
                    if g["label"] == p["label"]:
                        mat[i, j] = box_iou(g["bbox"], p["bbox"])
            pairs = linear_sum_assignment((1.0 - mat).tolist())
            matched = set()
            for r, c in pairs:
                iou = float(mat[r, c])
                if iou < 0.5:
                    continue
                matched.add(c)
                b["tp50"] += 1
                b["iou"] += iou
                if iou >= 0.75:
                    b["tp75"] += 1
                g_tid, p_tid = go[r].get("track_id"), po[c].get("track_id")
                if g_tid is not None and p_tid is not None:
                    key = (gf.get("video_id", ""), str(g_tid))
                    if key in last and last[key] != str(p_tid):
                        b["idsw"] += 1
                    last[key] = str(p_tid)
        else:
            matched = set()
        for j, p in enumerate(po):
            if j not in matched and any(center_in_zone(p["bbox"], z) for z in zones):
                b["dfp"] += 1
    out = {"sec_per_frame": pred.get("runtime_sec_per_frame"), "scenarios": {}}
    for sc, b in buckets.items():
        out["scenarios"][sc] = {
            "gt_count": b["gt"],
            "pred_count": b["pred"],
            "precision_50": round(b["tp50"] / max(1, b["pred"]), 4),
            "recall_50": round(b["tp50"] / max(1, b["gt"]), 4),
            "f1_75_tight": round(2 * b["tp75"] / max(1, b["gt"] + b["pred"]), 4),
            "mean_matched_iou": round(b["iou"] / max(1, b["tp50"]), 4),
            "distractor_fp": b["dfp"],
            "id_switches": b["idsw"],
        }
    return out


def render_markdown(results: dict[str, dict]) -> str:
    lines = [
        "# CVAT SentinEL: 4-Scenario Scorecard",
        "",
        "| Run | Scenario | P@50 | R@50 | F1@75 tight | Mean IoU | Distractor FP | IDSW | sec/frame |",
        "| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |",
    ]
    for run, data in results.items():
        spf = data["sec_per_frame"]
        spf_s = f"{spf:.3f}" if isinstance(spf, (int, float)) else "-"
        for sc, m in sorted(data["scenarios"].items()):
            lines.append(
                f"| {run} | {sc} | {m['precision_50']:.3f} | {m['recall_50']:.3f} | "
                f"**{m['f1_75_tight']:.3f}** | {m['mean_matched_iou']:.3f} | "
                f"{m['distractor_fp']} | {m['id_switches']} | {spf_s} |"
            )
    return "\n".join(lines) + "\n"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--gt", required=True)
    ap.add_argument("--run", action="append", required=True, help="name=path/to/pred.json")
    ap.add_argument("--out-dir", default="sentinel/eval/reports")
    args = ap.parse_args()
    gt = json.loads(Path(args.gt).read_text())
    results = {}
    for spec in args.run:
        name, path = spec.split("=", 1)
        results[name] = evaluate_run(gt, json.loads(Path(path).read_text()))
    out = Path(args.out_dir)
    out.mkdir(parents=True, exist_ok=True)
    (out / "scorecard.json").write_text(json.dumps(results, indent=2))
    md = render_markdown(results)
    (out / "scorecard.md").write_text(md)
    print(md)


if __name__ == "__main__":
    main()