"""Finds the deck words behind the word forms of a sentence, and which of them went wrong."""

import re
from collections.abc import Collection, Mapping, Sequence
from itertools import chain, pairwise

from loro.core.content import Word
from loro.core.grading import (
    ARTICLES,
    Result,
    classify,
    distance,
    normalise,
    without_accents,
)
from loro.core.verbs import ENDINGS, OTHER_ENDINGS, PRONOUNS, TENSES, Verb, find_form

_ARTICLES = {"el", "la", "los", "las", "un", "una", "unos", "unas"}


# Their endings follow no rule. With the forms for things without a name: esto, eso, aquello
_POINTING = {
    "este": ["este", "esta", "estos", "estas", "esto"],
    "ese": ["ese", "esa", "esos", "esas", "eso"],
    "aquel": ["aquel", "aquella", "aquellos", "aquellas", "aquello"],
}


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
        # After all others: el pato must not take la pata
        for w in words:
            if w.es.lower().split()[-1] in HAVE_SISTERS:
                for form in _women(w):
                    self._found.setdefault(form, w)

        # Past and future: they are found, but do not count as known
        self._others: dict[str, Word] = {}
        for w in words:
            for table in w.verb.others.values() if w.verb else ():
                for f in table.forms:
                    self._others.setdefault(f.split()[-1], w)

    def get(self, form: str) -> Word | None:
        return self._found.get(form)

    def named(self, es: str) -> Word | None:
        return self._exact.get(normalise(es))

    def words_in(self, text: str) -> list[Word]:
        found = (self._found.get(f) or self._others.get(f) for f in word_forms(text))
        return list({w.es: w for w in found if w}.values())

    def asked_about(self, question: str, common: Collection[str]) -> list[Word]:
        """Spanish words in a German or English text: first those with an article. Common are the
        words of the other two languages that also exist in Spanish."""
        spoken = re.findall(r"[^\W\d_]+", question[:1].lower() + question[1:])
        nouns = [b for a, b in pairwise(spoken) if a in _ARTICLES]
        others = [w for w in spoken if len(w) >= 4 and w.islower() and w not in common]
        found = (self._found.get(f) or self._others.get(f) for f in (*nouns, *others))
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
    if w.pos in ("det", "pron") and base in _POINTING:
        return _POINTING[base]
    if w.verb:
        forms += [f.split()[-1] for f in w.verb.forms]
    elif w.pos in ("noun", "adj", "det"):
        forms += [base + "s", base + "es"]
        if base.endswith("o") and w.pos != "noun":
            forms += [base[:-1] + "a", base[:-1] + "as"]
        if base.endswith("z"):
            forms.append(base[:-1] + "ces")
        if base.endswith("ón"):
            forms.append(base[:-2] + "ones")
    return forms


def all_forms(w: Word) -> set[str]:
    """Also those of the past and the future."""
    tables = w.verb.others.values() if w.verb else ()
    return {*_forms(w), *(f.split()[-1] for t in tables for f in t.forms)}


# People and animals. La plata is not the sister of el plato
_PEOPLE = """
abogado abuelo alumno amigo bombero camarero chico cocinero compañero cuñado dueño enemigo esposo
extranjero gato hermano hijo invitado maestro mago médico nieto niño novio novato oso perro primo
sobrino socio suegro tío vecino
"""
HAVE_SISTERS = frozenset(_PEOPLE.split())


def _women(w: Word) -> list[str]:
    """The sister of el hermano. There is no such word for things, which does no harm."""
    base = w.es.lower().split()[-1]
    return [base[:-1] + "a", base[:-1] + "as"] if base.endswith("o") else []


def is_form_of(form: str, es: str, present: Sequence[str], others: Sequence[str]) -> bool:
    """False if a dictionary entry is clearly about another word: estar is not the one of estas,
    only of estás. Many forms are not in the tables, so a similar beginning is enough."""
    form, base = form.lower(), word_forms(es)[-1]
    now = {base, *(word_forms(f)[-1] for f in present)}
    if form in now | {word_forms(f)[-1] for f in others}:
        return True
    plain = without_accents(form)
    if plain in {without_accents(f) for f in now}:
        return False
    return any(without_accents(f)[:2] == plain[:2] for f in (*now, *map(str.lower, others)))


def pins(word: Word) -> dict[str, str]:
    """The forms that belong to this word when it is the one asked for, whatever else they could
    be: como is a form of comer if comer was asked."""
    forms = word_forms(word.es)
    if word.verb:
        forms += [f.split()[-1] for f in word.verb.forms]
    return {f: word.es for f in forms if f not in ARTICLES}


_SMALL = ("prep", "conj", "det", "pron")
_SUBJECTS = {p for person in PRONOUNS for p in person}


def _is_small(word: Word | None) -> bool:
    return word is not None and word.pos in _SMALL and word.es not in _SUBJECTS


def _other_forms(word: Word) -> set[str]:
    """Without accents, and with those that would be regular but are not right."""
    if verb := word.verb:
        tables = [t for name in TENSES if (t := verb.of(name))]
        forms = {f.split()[-1] for t in tables for f in t.forms} | {verb.base}
        if len(verb.stem) > 1:
            forms |= {verb.stem + e for endings in ENDINGS.values() for e in endings}
    elif word.pos in ("noun", "adj", "det"):
        forms = {*_forms(word), *(_women(word) if word.pos == "noun" else ())}
        if word.pos == "adj":
            base = word.es.lower().split()[-1]
            forms |= {base + "a", base + "as"}  # española
    else:
        return set()
    return {without_accents(f) for f in forms}


def _wrong_ending(form: str, found: str) -> bool:
    """The stem of the verb is right, and its ending is one that does not exist: bailos. A missing,
    doubled or swapped letter is still a typo."""
    every = (without_accents(e) for e in chain(*ENDINGS.values(), *OTHER_ENDINGS.values()))
    right = max((e for e in every if form.endswith(e)), key=len, default="")
    stem = form[: len(form) - len(right)]
    typed = found.removeprefix(stem)
    if len(stem) < 2 or not right or typed == found or not re.fullmatch("[aeioumsnrt]+", typed):
        return False
    letters = iter(right)
    missing = all(x in letters for x in typed)
    doubled = re.sub(r"(.)\1", r"\1", typed) == right
    return not (missing or doubled or sorted(typed) == sorted(right))


def slip(form: str, found: str, word: Word | None) -> Result:
    """What is wrong with one word of a sentence."""
    result = classify(form, found)
    if result in (Result.EXACT, Result.ACCENT) or word is None:
        return result
    if without_accents(found) in _other_forms(word):
        return Result.FORM if word.verb else Result.AGREEMENT
    if word.verb and _wrong_ending(without_accents(form), without_accents(found)):
        return Result.FORM
    return Result.SMALL_WORD if result is Result.WRONG_WORD and _is_small(word) else result


def aim(verb: Verb, text: str) -> dict:
    """Tense and person of this verb in the text, as they are kept with a mistake."""
    for tense in TENSES:
        if (table := verb.of(tense)) and (found := find_form(text, table.forms)):
            return {"tense": tense, "person": found[0]}
    return {}


def judge_words(
    expected: str, typed: str, lexicon: Lexicon, pinned: Mapping[str, str]
) -> dict[str, Result]:
    """Deck word -> how it was typed, for the words of a sentence. A wrong, missing or needless
    article is a mistake with its noun. All words outside the deck are together under ""."""
    want, got = word_forms(normalise(expected)), word_forms(normalise(typed))
    results: dict[str, Result] = {}

    def add(es: str, result: Result) -> None:
        if results.get(es, Result.EXACT) is Result.EXACT:  # the first mistake counts
            results[es] = result

    def noun_from(at: int) -> str:
        """The noun of an article, perhaps behind an adjective."""
        for form in want[at : at + 2]:
            word = lexicon.get(form)
            if word and word.gender:
                return word.es
        return ""

    pairs, extra = _align(want, got)
    for at, (form, found) in enumerate(zip(want, pairs, strict=True)):
        name = pinned.get(form)
        word = lexicon.named(name) if name else lexicon.get(form)
        result = slip(form, found, word)
        if form in ARTICLES:
            if result is not Result.EXACT:
                add(noun_from(at + 1), Result.ARTICLE)
            continue
        if result in (Result.WRONG_WORD, Result.SMALL_WORD) and any(
            form in g for g in got if g not in want
        ):
            result = Result.SPELLING  # only the space is missing
        add(name or (word.es if word else ""), result)
    for form, at in extra:
        if form in ARTICLES:
            add(noun_from(at), Result.ARTICLE)
        elif (word := lexicon.get(form)) and _is_small(word):  # one that does not belong there
            add(word.es, Result.SMALL_WORD)
    return results


def forgive(expected: str, typed: str, unknown: Collection[str]) -> str:
    """What was typed, with the forms that the user cannot know put right, and the articles before
    them, as they depend on the noun. The same text if nothing was wrong there."""
    want, written = word_forms(normalise(expected)), word_forms(normalise(typed))
    places = {at for at, form in enumerate(want) if form in unknown}
    # Where a new word begins and ends cannot be heard: holaviejo is hola and a new word
    before = {want[at - 1] for at in places if at and at - 1 not in places} - set(written)
    after = {want[at + 1] for at in places if at + 1 < len(want) and at + 1 not in places}
    after -= set(written)
    got: list[str] = []
    for form in written:
        first = next((w for w in before if form.startswith(w) and form not in want), "")
        last = next((w for w in after if form[len(first) :].endswith(w) and form not in want), "")
        middle = form[len(first) : len(form) - len(last)]
        got += [w for w in (first, middle, last) if w]
    pairs, extra = _align(want, got)
    places |= {at - 1 for at in places if at and want[at - 1] in ARTICLES}
    # A new word that was typed as two
    needless = [(f, at) for f, at in extra if at in places or at - 1 in places]
    if not got or not (needless or got != written or any(pairs[at] != want[at] for at in places)):
        return typed
    line: list[str] = []
    for at in range(len(want) + 1):
        line += [f for f, place in reversed(extra) if place == at and (f, place) not in needless]
        if at < len(want):
            line.append(want[at] if at in places else pairs[at])
    return " ".join(filter(None, line))


def _align(want: list[str], got: list[str]) -> tuple[list[str], list[tuple[str, int]]]:
    """What was typed for each wanted form, "" if it is missing, and the needless forms with the
    place where they were typed."""
    skip = 0.6  # so two unlike words are rather a wrong word than one missing and one too many

    def unlike(a: str, b: str) -> float:
        return distance(a, b) / max(len(a), len(b))

    cost = [[skip * (i + j) for j in range(len(got) + 1)] for i in range(len(want) + 1)]
    for i, a in enumerate(want, 1):
        for j, b in enumerate(got, 1):
            cost[i][j] = min(
                cost[i - 1][j - 1] + unlike(a, b), cost[i - 1][j] + skip, cost[i][j - 1] + skip
            )
    pairs, extra = [""] * len(want), []
    i, j = len(want), len(got)
    while i or j:
        if i and j and cost[i][j] == cost[i - 1][j - 1] + unlike(want[i - 1], got[j - 1]):
            i, j = i - 1, j - 1
            pairs[i] = got[j]
        elif i and (not j or cost[i][j] == cost[i - 1][j] + skip):  # rounding differs at the edge
            i -= 1
        else:
            j -= 1
            extra.append((got[j], i))
    return pairs, extra
