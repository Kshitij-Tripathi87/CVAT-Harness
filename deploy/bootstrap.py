"""Run once at repository root. Never echo credentials or overwrite an environment."""
import os
import secrets

keys = ("PG_PASSWORD", "PLANNER_PASSWORD", "CVAT_DB_PASSWORD")
with os.fdopen(os.open(".env", os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "w") as out:
    for key in keys:
        print(f"{key}={secrets.token_hex(32)}", file=out)
    # One token per person, never a shared one. Mint with:
    #   python -c "import secrets; print('alice:' + secrets.token_hex(32))"
    print("# HARNESS_TOKENS=alice:<token>,bob:<token>", file=out)
