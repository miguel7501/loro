"""Paths and user configuration."""

import os
import re
import tomllib
from dataclasses import dataclass, fields
from pathlib import Path

from loro.core.language import LANGUAGES, of_the_system

REPO_DATA = Path(__file__).parents[2] / "data"


def _xdg(var: str, fallback: str) -> Path:
    value = os.environ.get(var)
    return (Path(value) if value else Path.home() / fallback) / "loro"


def data_dir() -> Path:
    return _xdg("XDG_DATA_HOME", ".local/share")


def config_file() -> Path:
    return _xdg("XDG_CONFIG_HOME", ".config") / "config.toml"


def language_file() -> Path:
    """What was chosen with L on the start screen."""
    return data_dir() / "language"


@dataclass(frozen=True)
class Config:
    language: str = ""  # "en" or "de" for the interface. Empty: that of the system
    # Length scales: larger is slower. Slow is the default speed (see spikes/RESULTS.md).
    slow_scale: float = 1.5
    normal_scale: float = 1.0
    new_per_day: int = 8
    auto_new_words: bool = True  # more new words when nothing is due and most answers are right
    subject_pronouns: bool = True  # yo, tú, ... are shown in grey and said where they are left out
    explain_mistakes: bool = True  # by the language model; x on the start screen switches it
    strict_accents: bool = False  # true: a missing accent counts as a wrong answer
    # Questions about a card, new cards, and translations of your own sentences
    ask_first: str = "llama.cpp"  # or "claude"; Ctrl+T switches
    claude_model: str = "sonnet"
    llama_url: str = "http://127.0.0.1:9931"
    llama_model: str = "gemma-4-26B-A4B-it-qat-Q4_0"  # only if no model is loaded


def load_config(path: Path | None = None) -> Config:
    path = path or config_file()
    if not path.exists():
        return Config()
    raw = tomllib.loads(path.read_text(encoding="utf-8"))
    known = {f.name for f in fields(Config)}
    if unknown := sorted(raw.keys() - known):
        raise ValueError(f"{path}: unknown settings: {', '.join(unknown)}")
    for key, value in raw.items():
        number = isinstance(value, int | float) and not isinstance(value, bool)
        if key.endswith("_scale") and not (number and 0.3 <= value <= 4):
            raise ValueError(f"{path}: {key} must be a number from 0.3 to 4")
        if key == "new_per_day" and not (number and isinstance(value, int) and 0 <= value <= 200):
            raise ValueError(f"{path}: {key} must be a whole number from 0 to 200")
        if isinstance(getattr(Config, key), bool) and type(value) is not bool:
            raise ValueError(f"{path}: {key} must be true or false")
        if key.endswith("_model") and not (isinstance(value, str) and value.strip()):
            raise ValueError(f"{path}: {key} must be the name of a model")
        if key == "language" and value not in ("", *LANGUAGES):
            raise ValueError(f'{path}: {key} must be "en" or "de"')
        if key == "ask_first" and value not in ("llama.cpp", "claude"):
            raise ValueError(f'{path}: {key} must be "llama.cpp" or "claude"')
        if key == "llama_url" and not re.fullmatch(r"http://[^/\s:]+(:\d+)?(/\S*)?", str(value)):
            raise ValueError(f"{path}: {key} must look like http://127.0.0.1:9931")
    return Config(**raw)


def interface_language(config: Config) -> str:
    """The choice in the app comes first, as it was made last."""
    file = language_file()
    chosen = file.read_text(encoding="utf-8").strip() if file.exists() else ""
    return chosen if chosen in LANGUAGES else config.language or of_the_system()
