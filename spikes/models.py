import json
from pathlib import Path

from gateway.artifacts import verify
from harness.planning import load_profile

if __name__ == "__main__":
    try:
        print(json.dumps(verify(load_profile(), Path("/weights"))))
    except (OSError, ValueError):
        print(json.dumps({"status": "blocked", "reason": "missing_or_invalid_artifacts"}))
        raise SystemExit(2)
