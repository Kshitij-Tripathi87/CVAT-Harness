"""Collect inventory and observed memory use. No downloads or synthetic throughput."""
import argparse
import csv
import json
import subprocess
import time


def sample(index):
    result = subprocess.run(
        ["nvidia-smi", "-i", str(index),
         "--query-gpu=name,driver_version,memory.total,memory.used,memory.free",
         "--format=csv,noheader,nounits"],
        text=True, capture_output=True, check=True, timeout=5,
    )
    [row] = list(csv.reader(result.stdout.splitlines(), skipinitialspace=True))
    name, driver, total, used, free = row
    if not 0 <= int(used) <= int(total) or not 0 <= int(free) <= int(total):
        raise ValueError("invalid memory sample")
    return {"name": name, "driver": driver, "total_mib": int(total),
            "used_mib": int(used), "free_mib": int(free)}


def profile(index, samples, reserve):
    first = sample(index)
    peak, low = first["used_mib"], first["free_mib"]
    for _ in range(samples - 1):
        time.sleep(0.25)
        current = sample(index)
        if current["name"] != first["name"] or current["total_mib"] != first["total_mib"]:
            raise ValueError("device changed")
        peak, low = max(peak, current["used_mib"]), min(low, current["free_mib"])
    return {"first_sample": first, "samples": samples, "observed_peak_mib": peak,
            "min_free_mib": low, "reserve_mib": reserve, "reserve_preserved": low >= reserve,
            "inference_verified": False}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--device", type=int, default=0)
    parser.add_argument("--samples", type=int, default=1)
    parser.add_argument("--reserve-mib", type=int, default=2048)
    args = parser.parse_args()
    if not 1 <= args.samples <= 3600 or args.reserve_mib < 0 or args.device < 0:
        parser.error("invalid device, reserve or sample count")
    try:
        report = profile(args.device, args.samples, args.reserve_mib)
    except (OSError, subprocess.SubprocessError, ValueError):
        print(json.dumps({"status": "blocked", "reason": "gpu_inventory_unavailable"}))
        raise SystemExit(2)
    print(json.dumps(report))
    raise SystemExit(0 if report["reserve_preserved"] else 1)
