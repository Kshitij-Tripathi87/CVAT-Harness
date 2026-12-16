import argparse
import json
from pathlib import Path

from harness.contracts import Request
from harness.planning import load_profile, plan, windows

parser = argparse.ArgumentParser(description="Plan a run locally without contacting CVAT")
parser.add_argument("request", type=Path)
parser.add_argument("--windows", action="store_true")
args = parser.parse_args()
profile = load_profile()
request = Request.model_validate_json(args.request.read_bytes())
print(json.dumps(plan(profile, request), sort_keys=True))
if args.windows:
    for window in windows(profile, request):
        print(json.dumps(window))
