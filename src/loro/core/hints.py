"""Hints for a vocabulary card that is still open, each one stronger than the one before. Loro makes
them from its own sentences, and the model in the ask window only passes them on: left alone, it
named the first letters, a close relative or the meaning itself."""

import random
import re
from collections.abc import Collection, Iterable, Sequence
from dataclasses import dataclass

from loro.core.content import Phrase, Word
from loro.core.grading import ARTICLES, without_accents
from loro.core.vocabulary import all_forms, word_forms

GAP = "…"
HARD = 3  # unknown words, for a sentence that is not among the easy ones
UNMET = 1  # a sentence that the user has not had is as bad as one more unknown word
BEFORE_NOUNS = ARTICLES | {"mi", "tu", "su", "mis", "tus", "sus"}
LEAST = 2  # words that a sentence has besides the gap
CLEAR = 3  # with as many, it is preferred to a shorter one
RELATED = 4  # letters. With as many at its beginning, another word would give this one away
STEM = 5  # letters that are compared at most

# What asks for a hint if nothing but small words is around it, and the words that always do
_MORE = """another again more next other noch weitere weiterer weiteren weiter nächste nächster
nächsten stuck forgot forgotten remember know vergessen weiß hilf hilfe help hilfst helfen"""
_HINT = "hint hints clue clues tip tips tipp tipps hinweis hinweise"
_SMALL = """a an any the this that it one ones word please pls can could you i me my get give have
do don t not no for with need want would like to some s m am is there ok okay yes still and how
about ein eine einen einer eines den die das der dieses wort bitte kannst du könntest mir mich ich
gib gibst hast habe hab es dafür geben brauche bräuchte möchte will kriege bekomme noch mal einmal
nochmal ja und nicht kein keine mehr zu zum dazu dem"""
_MORE_WORDS, _HINT_WORDS = frozenset(_MORE.split()), frozenset(_HINT.split())
_SMALL_WORDS = frozenset(_SMALL.split())


def asks_for_hint(question: str) -> bool:
    """Only if it is clear: nothing else is in the question."""
    words = set(word_forms(question))
    wanted = words & (_MORE_WORDS | _HINT_WORDS)
    return bool(wanted) and words <= _MORE_WORDS | _HINT_WORDS | _SMALL_WORDS


def mentions_hint(question: str) -> bool:
    return bool(_HINT_WORDS & set(word_forms(question)))


@dataclass(frozen=True)
class Hint:
    english: str  # the whole answer, for a question in English
    german: str
    marks: tuple[str, ...] = ()  # an answer with one of these has given this hint

    def given_in(self, answer: str) -> bool:
        said = f" {' '.join(word_forms(answer))} "
        return any(f" {' '.join(word_forms(m))} " in said for m in self.marks)


def next_hint(hints: Sequence[Hint], answers: Iterable[str]) -> Hint | None:
    """The first one that was not given yet. The last one stays."""
    answers = list(answers)
    for hint in hints:
        if not any(hint.given_in(a) for a in answers):
            return hint
    return hints[-1] if hints else None


class Hints:
    def __init__(self, words: Sequence[Word], phrases: Iterable[Phrase]) -> None:
        self._phrases = list(phrases)
        self._owners: dict[str, set[str]] = {}
        for w in words:
            if not w.own:
                for form in all_forms(w):
                    self._owners.setdefault(form, set()).add(w.es)

    def for_word(
        self,
        word: Word,
        *,
        recognising: bool,
        unknown: dict[str, int],
        met: Collection[str],
        rng: random.Random,
    ) -> tuple[Hint, ...]:
        """Unknown: how many unknown words the easy sentences have. Met: those the user has had."""
        if word.own:
            return () if recognising else _of_sentence(word.es)
        found = self._sentences(word, unknown, met, rng)
        if recognising:
            return (*(_shown(p) for p, _ in found[:2]), _meaning(word))
        gap = [h for p, gapped in found[:1] for h in _gapped(word, p, gapped)]
        return (*gap, _letters(word))

    def _sentences(
        self, word: Word, unknown: dict[str, int], met: Collection[str], rng: random.Random
    ) -> list[tuple[Phrase, str]]:
        """With the gap, best first. Among equally good ones it is not always the same."""
        found = []
        for phrase in {p.es: p for p in (word.example, *self._phrases)}.values():
            own = phrase.es == word.example.es
            if gapped := self.gapped(word, phrase.es, sure=own):
                bad = unknown.get(phrase.es, HARD) + (0 if own or phrase.es in met else UNMET)
                vague = len(word_forms(gapped)) < CLEAR  # nearly anything fits into it
                found.append((bad, vague, rng.random(), phrase, gapped))
        return [(phrase, gapped) for *_, phrase, gapped in sorted(found, key=lambda f: f[:3])]

    def gapped(self, word: Word, es: str, *, sure: bool = False) -> str:
        """The sentence without the word and its article, or nothing if it is not in there or
        another word gives it away. Sure: a form in there is of this word, not of one that is
        written alike, such as la cocina and ella cocina."""
        parts = list(re.finditer(r"[^\W\d_]+", es))
        said = [p[0].lower() for p in parts]
        sought = word_forms(word.es)
        if word.gender and len(sought) > 1 and sought[0] in ARTICLES:
            sought = sought[1:]
        size, forms = len(sought), all_forms(word)
        places, at = [], 0
        while at <= len(said) - size:
            here = said[at : at + size]
            if here == sought or (size == 1 and here[0] in forms):
                shared = bool(self._owners.get(here[0], set()) - {word.es})
                is_noun = at > 0 and said[at - 1] in BEFORE_NOUNS and bool(word.gender)
                if size == 1 and shared and not sure and not is_noun:
                    return ""
                places.append(at)
                at += size
            else:
                at += 1
        gone = {n for p in places for n in range(p, p + size)}
        others = [w for n, w in enumerate(said) if n not in gone]
        if not places or len(others) < LEAST or any(_related(w, sought[-1], word) for w in others):
            return ""
        for at in reversed(places):
            first = at - 1 if word.gender and at and said[at - 1] in ARTICLES else at
            es = es[: parts[first].start()] + GAP + es[parts[at + size - 1].end() :]
        return es.replace(f"{GAP}.", GAP)


def _related(other: str, base: str, word: Word) -> bool:
    base = without_accents(base)
    stem = re.sub(r"[aei]r(se)?$" if word.verb else r"[aeo]$", "", base)[:STEM]
    return len(stem) >= RELATED and without_accents(other).startswith(stem)


def _shown(phrase: Phrase) -> Hint:
    return Hint(
        f'The word in a sentence: "{phrase.es}"',
        f'Das Wort in einem Satz: "{phrase.es}"',
        (phrase.es,),
    )


def _gapped(word: Word, phrase: Phrase, gapped: str) -> list[Hint]:
    same = set(word_forms(word.es)) - ARTICLES <= set(word_forms(phrase.es))
    english, german = ("", "") if same else (", in another form", ", in einer anderen Form")
    return [
        Hint(
            f'The word is missing here{english}: "{gapped}"',
            f'Hier fehlt das Wort{german}: "{gapped}"',
            (gapped,),
        ),
        Hint(
            f'The whole sentence means "{phrase.en}" The gap is still: "{gapped}"',
            f'Der ganze Satz heißt "{phrase.de}" Die Lücke ist noch: "{gapped}"',
            (phrase.en, phrase.de),
        ),
    ]


def _letters(word: Word) -> Hint:
    *article, base = word.es.split() if word.gender else [word.es]
    letters = re.findall(r"[^\W\d_]", base)
    english, german = (", without the article", ", ohne den Artikel") if article else ("", "")
    return Hint(
        f'It begins with "{letters[0]}" and has {len(letters)} letters{english}.',
        f'Es beginnt mit "{letters[0]}" und hat {len(letters)} Buchstaben{german}.',
    )


def _meaning(word: Word) -> Hint:
    english = re.sub(r"^(to|the|an?) ", "", _first(word.en))
    german = re.sub(r"^(der|die|das|ein|eine) ", "", _first(word.de))
    return Hint(
        f'The English word begins with "{english[0]}" and has {len(english)} letters.',
        f'Das deutsche Wort beginnt mit "{german[0]}" und hat {len(german)} Buchstaben.',
    )


def _first(meanings: str) -> str:
    """The first meaning, without remarks in brackets."""
    return re.split(r"[,;/]", re.sub(r" *\([^)]*\)", "", meanings))[0].strip() or meanings


def _of_sentence(es: str) -> tuple[Hint, ...]:
    said = re.findall(r"[^\W\d_]+", es)
    begins = " ".join(f"{w[0]}{GAP}" for w in said)
    return (
        Hint(
            f'It has {len(said)} words, and the first one is "{said[0]}".',
            f'Es sind {len(said)} Wörter, und das erste ist "{said[0]}".',
            (said[0],),
        ),
        Hint(f'The words begin like this: "{begins}"', f'So fangen die Wörter an: "{begins}"'),
    )
