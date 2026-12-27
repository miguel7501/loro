"""Loads the checked-in learning content."""

import csv
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from loro.core import language

if TYPE_CHECKING:
    from loro.core.verbs import Verb


OWN = "own"
FOUND = "own word"  # a word from one of these sentences that was not in the deck


@dataclass(frozen=True)
class Phrase:
    es: str
    de: str
    en: str

    @property
    def gloss(self) -> str:
        return f"{self.de} · {self.en}"


@dataclass(frozen=True)
class Word:
    """An entry of the vocabulary deck."""

    es: str
    pos: str
    gender: str
    de: str
    en: str
    note: str
    example: Phrase
    tags: str
    verb: "Verb | None" = None  # how it is conjugated
    also: tuple[str, ...] = ()  # other right answers, for the user's own sentences

    @property
    def own(self) -> bool:
        """A sentence that the user added. It is its own example."""
        return self.tags == OWN

    @property
    def shown(self) -> str:
        """El agua is feminine, which its article hides."""
        return f"{self.es} (f.)" if self.gender == "f" and self.es.startswith("el ") else self.es


def load_words(folder: Path) -> list[Word]:
    """With the notes in the language of the interface."""
    from loro.core.verbs import load_verbs

    notes = language.notes()
    verbs = load_verbs(folder)
    with (folder / "starter_words.tsv").open(encoding="utf-8", newline="") as f:
        return [
            Word(
                es=r["es"],
                pos=r["pos"],
                gender=r["gender"],
                de=r["de"],
                en=r["en"],
                note=notes.get(r["es"], r["note"]),
                example=Phrase(r["example_es"], r["example_de"], r["example_en"]),
                tags=r["tags"],
                verb=verbs[r["es"]] if r["pos"] == "verb" else None,
            )
            for r in csv.DictReader(f, delimiter="\t", quoting=csv.QUOTE_NONE)
        ]


@dataclass(frozen=True)
class Pair:
    contrast: str
    a: Phrase
    b: Phrase
    sentence: str  # fits both words; {} marks the gap
    sentence_de: str
    sentence_en: str

    @property
    def sentence_gloss(self) -> str:
        return f"{self.sentence_de} · {self.sentence_en}"

    def phrase(self, word: Phrase) -> Phrase:
        """The whole sentence with one of the two words, for listen and repeat."""
        return Phrase(
            self.spoken(word), f"{self.sentence_de} ({word.de})", f"{self.sentence_en} ({word.en})"
        )

    @property
    def gapped(self) -> str:
        return self.sentence.format("___")

    def spoken(self, word: Phrase) -> str:
        text = self.sentence.format(word.es)
        return text[0].upper() + text[1:]


@dataclass(frozen=True)
class Unit:
    id: str
    title: str
    explain: str
    german: str
    english: str
    tip: str
    snippets: tuple[Phrase, ...]
    pairs: tuple[Pair, ...]


def load_units(folder: Path) -> list[Unit]:
    with (folder / "minimal_pairs.tsv").open(encoding="utf-8", newline="") as f:
        pairs = [
            Pair(
                r["contrast"],
                Phrase(r["a"], r["a_de"], r["a_en"]),
                Phrase(r["b"], r["b_de"], r["b_en"]),
                r["sentence"],
                r["sentence_de"],
                r["sentence_en"],
            )
            for r in csv.DictReader(f, delimiter="\t")
        ]
    raw = tomllib.loads((folder / "sounds.toml").read_text(encoding="utf-8"))
    texts = language.read("sounds.toml")
    return [
        Unit(
            id=u["id"],
            title=u["title"],
            explain=u["explain"].strip(),
            german=u["german"],
            english=u["english"],
            tip=u["tip"],
            snippets=tuple(Phrase(*s) for s in u["snippets"]),
            pairs=tuple(p for p in pairs if p.contrast in u["contrasts"]),
        )
        for u in ({**unit, **texts.get(unit["id"], {})} for unit in raw["unit"])
    ]
