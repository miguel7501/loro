"""Compares typed answers with the expected text. Pure functions."""

import re
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass
from difflib import SequenceMatcher
from enum import StrEnum

ARTICLES = {"el", "la", "los", "las", "un", "una", "unos", "unas"}
ACUTE_AND_DIAERESIS = {"\u0301", "\u0308"}
TILDE = "\u0303"


class Result(StrEnum):
    """The values other than EXACT are also the categories of the error table."""

    EXACT = "exact"
    ACCENT = "accent"
    SPELLING = "spelling"
    ARTICLE = "article"
    WRONG_WORD = "wrong_word"
    FORM = "form"  # only in grammar exercises: the wrong form of the verb, or the wrong verb
    PRONOUN = "pronoun"  # the same for object pronouns


@dataclass(frozen=True)
class Grade:
    result: Result
    rating: int  # FSRS: 1 again, 2 hard, 3 good

    @property
    def correct(self) -> bool:
        return self.rating > 1


def normalise(text: str) -> str:
    """What is compared: NFC, without case, outer or repeated spaces, ¿¡ and final punctuation."""
    text = unicodedata.normalize("NFC", text).casefold()
    text = re.sub(r"[¿¡]", "", text).strip()
    text = re.sub(r"[\s.,;:!?…]+$", "", text)
    return re.sub(r"\s+", " ", text)


def _without(text: str, marks: set[str]) -> str:
    kept = (c for c in unicodedata.normalize("NFD", text) if c not in marks)
    return unicodedata.normalize("NFC", "".join(kept))


def split_article(text: str) -> tuple[str, str]:
    first, _, rest = text.partition(" ")
    return (first, rest) if rest and first in ARTICLES else ("", text)


def distance(a: str, b: str) -> int:
    """Levenshtein distance."""
    row = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        previous, row[0] = row[0], i
        for j, y in enumerate(b, 1):
            previous, row[j] = row[j], min(row[j] + 1, row[j - 1] + 1, previous + (x != y))
    return row[-1]


def classify(expected: str, typed: str) -> Result:
    want, got = normalise(expected), normalise(typed)
    if want == got:
        return Result.EXACT
    if _without(want, ACUTE_AND_DIAERESIS) == _without(got, ACUTE_AND_DIAERESIS):
        return Result.ACCENT
    (want_article, want_word), (got_article, got_word) = split_article(want), split_article(got)
    want_word, got_word = (_without(w, ACUTE_AND_DIAERESIS) for w in (want_word, got_word))
    if want_word == got_word and want_article != got_article:
        return Result.ARTICLE
    if _without(want_word, {TILDE}) == _without(got_word, {TILDE}):
        return Result.SPELLING  # ñ is a letter of its own, not an accented n
    if got_word and distance(want_word, got_word) <= len(want_word) // 4:
        return Result.SPELLING
    return Result.WRONG_WORD


def grade(expected: str, typed: str, *, strict_accents: bool = False) -> Grade:
    result = classify(expected, typed)
    if result is Result.EXACT:
        return Grade(result, 3)
    if result is Result.ACCENT and not strict_accents:
        return Grade(result, 2)
    return Grade(result, 1)


def closest(options: Sequence[str], typed: str) -> str:
    """The right answer that is nearest to what was typed."""
    return min(options, key=lambda text: distance(normalise(text), normalise(typed)))


def _lower(a: str, b: str) -> tuple[str, str]:
    low = a.lower(), b.lower()
    return low if (len(low[0]), len(low[1])) == (len(a), len(b)) else (a, b)


def diff(expected: str, typed: str) -> tuple[list[tuple[str, bool]], list[tuple[str, bool]]]:
    """Both texts as (piece, is it the same in the other text) for display, exactly as written.
    Capital letters are ignored in the comparison, as in grading."""
    a, b = (unicodedata.normalize("NFC", t) for t in (expected, typed))
    want: list[tuple[str, bool]] = []
    got: list[tuple[str, bool]] = []
    for tag, i1, i2, j1, j2 in SequenceMatcher(None, *_lower(a, b), autojunk=False).get_opcodes():
        if i2 > i1:
            want.append((a[i1:i2], tag == "equal"))
        if j2 > j1:
            got.append((b[j1:j2], tag == "equal"))
    return want, got
