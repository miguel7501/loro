"""Finds the deck words behind the word forms of a sentence."""

import re
from collections.abc import Mapping, Sequence

from loro.core.content import Word
from loro.core.grading import normalise


def word_forms(text: str) -> list[str]:
    return re.findall(r"[^\W\d_]+", text.lower())


class Lexicon:
    def __init__(self, words: Sequence[Word], forms: Mapping[str, str]) -> None:
        """With forms, a few extra ones that the endings do not explain: form -> deck word."""
        self._exact = {normalise(w.es): w for w in words if not w.own}
        self._found: dict[str, Word] = {}
        by_name = {w.es: w for w in words}
        for form, es in forms.items():
            if es in by_name:
                self._found[form] = by_name[es]
        for w in words:
            if w.pos != "phrase" and not (w.gender and " " not in w.es):
                for form in _forms(w):
                    self._found.setdefault(form, w)

    def get(self, form: str) -> Word | None:
        return self._found.get(form)

    def words_in(self, text: str) -> list[Word]:
        found = (self._found.get(form) for form in word_forms(text))
        return list({w.es: w for w in found if w}.values())

    def match(self, es: str, pos: str, gender: str) -> Word | None:
        """The deck word for a dictionary entry, if there is one."""
        if word := self._exact.get(normalise(es)):
            return word
        word = self._found.get(es.lower().split()[-1]) if es.strip() else None
        if word is None or word.pos != pos or " " in es.removeprefix("el ").removeprefix("la "):
            return None
        same = word.es.split()[-1] == es.lower().split()[-1]
        return None if same and word.gender != gender else word  # el capital, la capital


def _forms(w: Word) -> list[str]:
    base = w.es.lower().split()[-1]
    forms = [base]
    if w.verb:
        forms += [f.split()[-1] for f in w.verb.forms]
    elif w.pos in ("noun", "adj", "det"):
        forms += [base + "s", base + "es"]
        if base.endswith("o"):
            forms += [base[:-1] + "a", base[:-1] + "as"]
        if base.endswith("z"):
            forms.append(base[:-1] + "ces")
        if base.endswith("ón"):
            forms.append(base[:-2] + "ones")
    return forms
