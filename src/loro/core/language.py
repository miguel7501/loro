"""The language of the interface. English texts are in the code and are the keys of the German ones in
data/de. What the learner knows, German and English, does not depend on it."""

import csv
import os
import tomllib
from pathlib import Path

ENGLISH, GERMAN = "en", "de"
LANGUAGES = (ENGLISH, GERMAN)

_now = ENGLISH
_folder = Path()
_texts: dict[str, str] = {}


def use(language: str, data: Path) -> None:
    """For everything that is loaded and shown from now on."""
    global _now, _folder, _texts
    _now, _folder = language, data / language
    _texts = {} if language == ENGLISH else read("interface.toml")["texts"]


def current() -> str:
    return _now


def of_the_system() -> str:
    """German if the computer is set to German."""
    names = (os.environ.get(name, "") for name in ("LC_ALL", "LC_MESSAGES", "LANG"))
    return GERMAN if next(filter(None, names), "").startswith("de") else ENGLISH


def tr(text: str, **values: object) -> str:
    """The text in the language of the interface, with the values filled in."""
    text = _texts.get(text, text)
    return text.format(**values) if values else text


def later(text: str) -> str:
    """Marks a text that is translated with tr() where it is shown, as the language is not known yet
    when the module is loaded. Names of keys need no mark."""
    return text


def read(name: str) -> dict:
    """A file with translations, or nothing in English."""
    if _now == ENGLISH:
        return {}
    return tomllib.loads((_folder / name).read_text(encoding="utf-8"))


def notes() -> dict[str, str]:
    """Deck word -> its explanation."""
    if _now == ENGLISH:
        return {}
    with (_folder / "words.tsv").open(encoding="utf-8", newline="") as f:
        rows = csv.DictReader(f, delimiter="\t", quoting=csv.QUOTE_NONE)
        return {r["es"]: r["note"] for r in rows}
