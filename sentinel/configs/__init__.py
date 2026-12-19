"""Configuration loaders. All tunables live in YAML, never in code."""

from pathlib import Path

import yaml

CONFIG_ROOT = Path(__file__).resolve().parent


def load(name: str) -> dict:
    """Load a config by stem, e.g. ``load("scenarios")``."""
    with (CONFIG_ROOT / f"{name}.yaml").open(encoding="utf-8") as handle:
        return yaml.safe_load(handle)