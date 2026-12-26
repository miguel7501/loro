"""Where yo, tú, nosotros or vosotros was left out in a sentence of the deck. The app shows them in
grey and the computer voice says them, at the user's request; recordings stay as they are."""

import re
from dataclasses import dataclass
from functools import cache

from loro.config import REPO_DATA


@dataclass(frozen=True)
class Subject:
    at: int  # in the sentence without it
    text: str  # with the space that belongs to it
    first: bool  # the next word loses its capital letter


class _Shown:
    on = True  # subject_pronouns in the settings


def show_subjects(on: bool) -> None:
    _Shown.on = on


def subject(es: str) -> Subject | None:
    return _load().get(es) if _Shown.on else None


def with_subject(es: str) -> str:
    return _put_in(es, subject(es))


def both_ways(es: str) -> list[str]:
    """The sentence, and with or without its subject: neither is ever a mistake."""
    left_out = _load().get(es)
    without = re.sub(
        r"^(¿?)(?:Yo|Tú|Nosotr[oa]s|Vosotr[oa]s) (\w)", lambda m: m[1] + m[2].upper(), es
    )
    return list(dict.fromkeys([es, _put_in(es, left_out), without]))


def _put_in(es: str, s: Subject | None) -> str:
    if s is None:
        return es
    rest = es[s.at :]
    return es[: s.at] + s.text + (rest[0].lower() + rest[1:] if s.first else rest)


@cache
def _load() -> dict[str, Subject]:
    lines = (REPO_DATA / "subjects.tsv").read_text(encoding="utf-8").splitlines()[1:]
    return dict(map(_read, lines))


def _read(line: str) -> tuple[str, Subject]:
    """The pronoun is in square brackets: "[Yo] tengo hambre.", "¿Qué quieres [tú]?" """
    found = re.fullmatch(r"(.*)\[(\w+)\](.*)", line)
    if found is None:
        raise ValueError(f"subjects.tsv: {line}")
    before, pronoun, after = found.groups()
    if before.endswith(" ") and not after.startswith(" "):  # at the end or before a comma
        return before[:-1] + after, Subject(len(before) - 1, f" {pronoun}", first=False)
    first = pronoun[0].isupper()
    rest = after.removeprefix(" ")
    es = before + (rest[0].upper() + rest[1:] if first else rest)
    return es, Subject(len(before), f"{pronoun} ", first)
