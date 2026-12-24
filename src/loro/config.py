"""Paths and user configuration."""

import os
import tomllib
from dataclasses import dataclass, fields
from pathlib import Path

REPO_DATA = Path(__file__).parents[2] / "data"


def _xdg(var: str, fallback: str) -> Path:
    value = os.environ.get(var)
    return (Path(value) if value else Path.home() / fallback) / "loro"


def data_dir() -> Path:
    return _xdg("XDG_DATA_HOME", ".local/share")


def config_file() -> Path:
    return _xdg("XDG_CONFIG_HOME", ".config") / "config.toml"


@dataclass(frozen=True)
class Config:
    # Length scales: larger is slower. Slow is the default speed (see spikes/RESULTS.md).
    slow_scale: float = 1.5
    normal_scale: float = 1.0


def load_config(path: Path | None = None) -> Config:
    path = path or config_file()
    if not path.exists():
        return Config()
    raw = tomllib.loads(path.read_text(encoding="utf-8"))
    known = {f.name for f in fields(Config)}
    if unknown := sorted(raw.keys() - known):
        raise ValueError(f"{path}: unknown settings: {', '.join(unknown)}")
    for key, value in raw.items():
        if isinstance(value, bool) or not isinstance(value, int | float) or not 0.3 <= value <= 4:
            raise ValueError(f"{path}: {key} must be a number from 0.3 to 4")
    return Config(**{k: float(v) for k, v in raw.items()})
