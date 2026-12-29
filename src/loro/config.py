"""Paths and user configuration."""

import os
import re
import tomllib
from contextlib import suppress
from dataclasses import dataclass, field, fields
from pathlib import Path

from loro.core.language import GERMAN, LANGUAGES, current, of_the_system, tr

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


# kind: its usual address
KINDS = {
    "llama.cpp": "http://127.0.0.1:8080",
    "ollama": "http://127.0.0.1:11434",
    "openai": "",
    "claude": "",
}


@dataclass(frozen=True)
class Provider:
    kind: str
    url: str = ""
    model: str = ""  # for llama.cpp only if none is loaded
    api_key: str = field(default="", repr=False)
    api_key_env: str = ""  # or the name of an environment variable with the key

    def key(self) -> str:
        return self.api_key or os.environ.get(self.api_key_env, "")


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
    memory_aids: bool = True  # Eselsbrücken for new and wrong words, never by Claude
    strict_accents: bool = False  # true: a missing accent counts as a wrong answer
    # Language models for questions, new cards, own sentences and explanations. The first one is
    # used, Ctrl+T switches. With none, everything else works.
    providers: tuple[Provider, ...] = ()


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
        if key == "language" and value not in ("", *LANGUAGES):
            raise ValueError(f'{path}: {key} must be "en" or "de"')
    if "providers" in raw:
        raw["providers"] = _providers(raw["providers"], path)
    return Config(**raw)


def _providers(tables: object, path: Path) -> tuple[Provider, ...]:
    if not isinstance(tables, list) or not all(isinstance(t, dict) for t in tables):
        raise ValueError(f"{path}: every language model needs a line [[providers]]")
    return tuple(
        _provider(t, f"{path}: providers, number {n}", path) for n, t in enumerate(tables, 1)
    )


def _provider(table: dict, where: str, path: Path) -> Provider:
    if unknown := sorted(table.keys() - {f.name for f in fields(Provider)}):
        raise ValueError(f"{where}: unknown settings: {', '.join(unknown)}")
    if not all(isinstance(v, str) for v in table.values()):
        raise ValueError(f"{where}: all settings are texts in quotation marks")
    kind = table.get("kind", "")
    if kind not in KINDS:
        raise ValueError(f"{where}: kind must be one of {', '.join(KINDS)}")
    if kind == "claude":
        if extra := sorted(table.keys() - {"kind", "model"}):
            raise ValueError(f"{where}: claude has no {', '.join(extra)}")
        return Provider(kind, model=table.get("model") or "sonnet")
    url = table.get("url") or KINDS[kind]
    if not re.fullmatch(r"https?://[^/\s:@?#]+(:\d{1,5})?(/[^\s?#]*)?", url):
        example = KINDS[kind] or "https://api.example.com/v1"
        raise ValueError(f"{where}: url must look like {example}")
    if kind != "llama.cpp" and not table.get("model", "").strip():
        raise ValueError(f"{where}: {kind} needs a model")
    if kind != "openai" and table.keys() & {"api_key", "api_key_env"}:
        raise ValueError(f"{where}: only the kind openai takes a key")
    if table.get("api_key") and path.stat().st_mode & 0o077:
        raise ValueError(f"{where}: others can read the key. Run: chmod 600 {path}")
    name = table.get("api_key_env")
    if name and not os.environ.get(name):
        raise ValueError(f"{where}: the environment variable {name} is not set")
    return Provider(**{**table, "url": url})


def write_example() -> None:
    """The settings with explanations, all switched off, for whoever has none yet."""
    file = config_file()
    with suppress(OSError):  # Loro works without the file
        if file.exists():
            return
        file.parent.mkdir(parents=True, exist_ok=True)
        folder = REPO_DATA / "de" if current() == GERMAN else REPO_DATA
        file.write_text((folder / "config.toml").read_text(encoding="utf-8"), encoding="utf-8")


def no_model() -> str:
    """The warning when one is needed."""
    file = str(config_file()).replace(str(Path.home()), "~", 1)
    return tr("No language model is set up. {file} says how.", file=file)


def interface_language(config: Config) -> str:
    """The choice in the app comes first, as it was made last."""
    file = language_file()
    chosen = file.read_text(encoding="utf-8").strip() if file.exists() else ""
    return chosen if chosen in LANGUAGES else config.language or of_the_system()
