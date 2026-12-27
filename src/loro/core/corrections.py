"""The user's corrections of translations and notes. The files of the deck stay as they are; the
corrections are kept in the database and put on top. Spanish text is what cards are recognised by,
so it can not be corrected."""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING

from loro.core.content import Phrase, Unit, Word
from loro.core.language import GERMAN, current

if TYPE_CHECKING:
    from loro.core.grammar import Grammar  # it needs the database, which needs this file

FIELDS = ("de", "en", "note")
NOTE_DE = "note_de"  # the notes of the deck exist in both languages, and so do their corrections


def saved_as(field: str) -> str:
    """The name of a field in the database."""
    return NOTE_DE if field == "note" and current() == GERMAN else field


@dataclass(frozen=True)
class Correction:
    es: str  # a word, or a whole sentence
    field: str
    value: str
    original: str


def everything(
    words: Iterable[Word], grammar: "Grammar", units: Iterable[Unit], recorded: Iterable[Phrase]
) -> Iterable[Word | Phrase]:
    """All texts with a translation."""
    for word in words:
        yield word
        yield word.example
    for verb in grammar.verbs.values():
        for table in (verb, *verb.others.values()):
            yield from (s.phrase for s in table.sentences)
    for sentences in grammar.pronouns.values():
        yield from (s.phrase for s in sentences)
    for unit in units:
        yield from unit.snippets
    yield from recorded


def apply(texts: Iterable[Word | Phrase], values: Mapping[tuple[str, str], str]) -> None:
    """Values: (Spanish text, field) -> new text. The objects are changed in place, although they
    are frozen: running sessions and lists hold the same ones, and nothing uses them as keys."""
    changed = {es for es, _ in values}
    for text in texts:
        if text.es in changed:
            for name in FIELDS:
                value = values.get((text.es, saved_as(name)))
                if value is not None and hasattr(text, name):
                    object.__setattr__(text, name, value)
