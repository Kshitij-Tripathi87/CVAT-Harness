"""Run once at repository root. Never echo credentials or overwrite an environment."""
import os
import secrets

keys = ("PG_PASSWORD", "PLANNER_PASSWORD", "CVAT_DB_PASSWORD", "HARNESS_TOKEN")
with os.fdopen(os.open(".env", os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "w") as out:
    for key in keys:
        print(f"{key}={secrets.token_hex(32)}", file=out)
