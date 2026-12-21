"""Out-of-process hard deadline enforcement for non-mutating stage workers.

Workers write an atomic deadline marker before startup or stage execution.
A separate process kills the child even if a native call prevents Python
threads from running. The durable lease expires and is reclaimed normally.
The production orchestrator is responsible for bounded restart/backoff.
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time


WATCHDOG_ENV = "PVH_WATCHDOG_FILE"


def _marker():
    path = os.environ.get(WATCHDOG_ENV)
    return Path(path) if path else None


@contextmanager
def hard_deadline(seconds: float):
    path = _marker()
    if path is None:
        # Embedded/test-only workers still have the existing soft budget.
        yield
        return
    if not 0 < seconds <= 86400:
        raise ValueError("invalid watchdog deadline")
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps({"deadline": time.monotonic() + seconds}), encoding="utf-8")
    os.replace(tmp, path)
    try:
        yield
    finally:
        path.unlink(missing_ok=True)


def require_supervisor():
    if _marker() is None:
        raise RuntimeError("worker launcher requires sentinel.runtime.supervisor")


def _kill(proc):
    if proc.poll() is None:
        if os.name == "posix":
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        else:
            proc.kill()
    proc.wait(timeout=10)


def supervise(command: list[str], *, startup_seconds=120, interval=0.05) -> int:
    if not 0 < startup_seconds <= 86400 or not 0 < interval <= 1:
        raise ValueError("invalid supervisor timing")
    with tempfile.TemporaryDirectory(prefix="harness-watchdog-") as directory:
        path = Path(directory) / "deadline.json"
        # Startup cannot hang indefinitely before the child publishes a deadline.
        path.write_text(json.dumps({"deadline": time.monotonic() + startup_seconds}))
        env = {**os.environ, WATCHDOG_ENV: str(path)}
        proc = subprocess.Popen(command, env=env, start_new_session=(os.name == "posix"))
        try:
            while proc.poll() is None:
                try:
                    data = json.loads(path.read_text(encoding="utf-8"))
                    deadline = data["deadline"]
                    if type(deadline) not in (int, float) or not 0 < deadline < float("inf"):
                        raise ValueError("malformed deadline")
                    if time.monotonic() >= deadline:
                        _kill(proc)
                        return 124
                except FileNotFoundError:
                    # Idle worker; no stage in progress.
                    pass
                except (ValueError, KeyError, TypeError):
                    _kill(proc)
                    return 125
                time.sleep(interval)
            return int(proc.returncode)
        finally:
            _kill(proc)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("profile", choices=("local", "aws"))
    args = parser.parse_args()
    module = f"sentinel.runtime.{args.profile}.worker_entrypoint"
    raise SystemExit(supervise([sys.executable, "-m", module]))


if __name__ == "__main__":
    main()
