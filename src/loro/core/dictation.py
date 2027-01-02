"""Dictation: hear a word, or later its short example sentence, and type it."""

import re
from collections.abc import Callable, Iterable, Sequence

from loro.core import srs
from loro.core.content import Phrase, Word
from loro.core.db import Card, Database
from loro.core.grading import ARTICLES, Grade, Result, grade, normalise
from loro.core.language import later, tr
from loro.core.session import (
    LEARN_AHEAD,
    MISTAKE_MEMORY,
    MISTAKE_WEIGHT,
    Drill,
    Question,
    ReviewSession,
    relaxed,
)
from loro.core.vocabulary import Lexicon, forgive, judge_words, pins, word_forms

DICTATE = "dictate"
MAX_WORDS = 8  # in a sentence
MAX_UNKNOWN = 1  # words of a sentence that the user has not started
OLDEST = 3  # once everything was heard, one of so many heard the longest ago comes next
# These sound like another word or are told apart only by an accent nobody can hear. They are
# dictated in a sentence or not at all.
UNCLEAR_ALONE = {
    *("a", "y", "o", "hay", "si", "sí", "tú", "él", "más", "ya", "qué", "quién", "cómo"),
    *("cuándo", "cuánto", "dónde", "cuál", "por qué", "porque", "solo", "mi", "tu", "que", "aquel"),
}


def plain(text: str) -> str:
    """Without the punctuation inside a sentence, which cannot be heard. It counts as a space, so
    that a missing one after a comma is fine."""
    return re.sub(r"[.,;:!?…\"]", " ", text)


def tokens(text: str) -> list[str]:
    return normalise(plain(text)).split()


class Sentences:
    """All sentences of the deck and of the grammar exercises, and the deck words in them."""

    def __init__(
        self,
        phrases: Iterable[Phrase],
        words: Sequence[Word],
        lexicon: Lexicon,
        small: Iterable[str],
    ) -> None:
        """Small words such as me and al need no card, and no explanation."""
        ignored = ARTICLES | set(small)
        fixed = [(w.es, word_forms(w.es)) for w in words if w.pos == "phrase" and not w.own]
        self._all: list[tuple[Phrase, dict[str, str], dict[str, set[str]]]] = []
        for phrase in {p.es: p for p in phrases}.values():
            if len(tokens(phrase.es)) > MAX_WORDS:
                continue
            forms = [f for f in word_forms(phrase.es) if f not in ignored]
            line = f" {' '.join(word_forms(phrase.es))} "
            expressions = {es: set(fs) for es, fs in fixed if f" {' '.join(fs)} " in line}
            found = {f: w.es if (w := lexicon.get(f)) else "" for f in forms}
            self._all.append((phrase, found, expressions))

    def phrases(self) -> list[Phrase]:
        return [phrase for phrase, _, _ in self._all]

    def suitable(self, known: set[str]) -> dict[str, list[tuple[Phrase, int]]]:
        """Known word -> (sentence, number of unknown words in it), without the hard ones."""
        found: dict[str, list[tuple[Phrase, int]]] = {}
        unknown = self.unknown_counts(known)
        for phrase, forms, expressions in self._all:
            if phrase.es in unknown:
                for es in known & {*forms.values(), *expressions}:
                    found.setdefault(es, []).append((phrase, unknown[phrase.es]))
        return found

    def unknown_counts(self, known: set[str]) -> dict[str, int]:
        """Sentence -> number of unknown words in it, without the hard ones."""
        counts = {}
        for phrase, forms, expressions in self._all:
            covered = {f for es, fs in expressions.items() if es in known for f in fs}
            unknown = sum(f not in covered and es not in known for f, es in forms.items())
            if unknown <= MAX_UNKNOWN:
                counts[phrase.es] = unknown
        return counts

    def unknown_forms(self, text: str, known: set[str]) -> set[str]:
        """Words of a sentence, as they stand there, that the user has not started or that are not
        in the deck, such as names."""
        for phrase, forms, expressions in self._all:
            if phrase.es == text:
                covered = {f for es, fs in expressions.items() if es in known for f in fs}
                return {f for f, es in forms.items() if f not in covered and es not in known}
        return set()

    def unknown_words(self, text: str, known: set[str]) -> list[str]:
        """Deck words of a sentence that the user has not started."""
        for phrase, forms, expressions in self._all:
            if phrase.es == text:
                covered = {f for es, fs in expressions.items() if es in known for f in fs}
                new = [es for f, es in forms.items() if es and f not in covered]
                return [es for es in dict.fromkeys(new) if es not in known]
        return []


class DictationSession(ReviewSession):
    """Due cards, then learned words that were never dictated, then extra practice. Once a word
    went well, it is dictated in sentences, each time in the one not heard for the longest."""

    more_words = False
    forgiven = False  # was a new word wrong in the last answer? That is no mistake.
    empty = later("Learn a few words in Review first.")

    def __init__(
        self,
        db: Database,
        words: Sequence[Word],
        *,
        only: Sequence[int] = (),
        sentences: Sentences | None = None,
        recorded: Callable[[], set[str]] = set,
        **options,
    ) -> None:
        super().__init__(db, words, **options)
        self._sentences = sentences or Sentences(
            [w.example for w in words], words, self._lexicon(), ()
        )
        self._recorded = recorded  # texts that a real person says, which are preferred
        self._drill = Drill(only) if only else None
        if only:
            self.empty = later("All done.")

    @property
    def todo(self) -> list[int]:
        return self._drill.todo if self._drill else []

    @property
    def drilling(self) -> bool:
        return self._drill is not None

    def progress(self) -> str:
        if self._drill:
            return tr("{todo} to go", todo=len(self._drill.todo))
        due = len(self._db.cards_due(self._clock(), (DICTATE,)))
        return tr(
            "{due} due · {never} not dictated yet", due=due, never=len(self._db.never_dictated())
        )

    def _choose(self, recent: list[int]) -> Question | None:
        self._heard, self._real = self._db.dictated(), self._recorded()
        self._suitable = self._sentences.suitable(self._db.started_words())
        cards = {c.item_id: c for c in self._db.cards((DICTATE,))}
        if self._drill:
            item_id = self._drill.next(recent)
            if item_id is None:
                return None
            card = cards.get(item_id)
            # The item may have been unclear alone: in a drill, better that than nothing.
            return self._ask(item_id, card, extra=True) or Question(
                self._words[item_id], item_id, DICTATE, card, extra=True
            )
        now = self._clock()
        due = [c.item_id for c in self._db.cards_due(now, (DICTATE,))]
        soon = [c.item_id for c in self._db.cards_due(now + LEARN_AHEAD, (DICTATE,))]
        resting = self.resting()
        for skip in (resting, set()):
            for early in relaxed(recent):
                avoid = {*early, *skip}
                for item_id in [*due, *self._db.never_dictated(), *soon]:
                    if item_id not in avoid and (q := self._ask(item_id, cards.get(item_id))):
                        return q
                if q := self._least_heard([c for i, c in cards.items() if i not in avoid]):
                    return q
                # A well-known word in a new sentence is better than a repetition
                rested = [c for i, c in cards.items() if i in skip and i not in early]
                if (q := self._least_heard(rested)) and q.expected not in self._heard:
                    return q
        return None

    def _least_heard(self, cards: Sequence[Card]) -> Question | None:
        """Extra practice with something new, or else heard long ago. Words with recent mistakes
        are more likely."""
        questions = [q for c in cards if (q := self._ask(c.item_id, c, extra=True))]
        if not questions:
            return None
        questions.sort(key=lambda q: self._heard.get(q.expected, 0))
        new = [q for q in questions if q.expected not in self._heard]
        mistakes = self._db.recent_mistakes(MISTAKE_MEMORY)
        pool = new or questions[:OLDEST]
        weights = [1 + MISTAKE_WEIGHT * mistakes.get(q.item_id, 0) for q in pool]
        return self._rng.choices(pool, weights)[0]

    def _ask(self, item_id: int, card: Card | None, *, extra: bool = False) -> Question | None:
        """The word at first, sentences once the word went well. None if neither is fair."""
        word = self._words[item_id]
        if word.own:
            fair = len(tokens(word.es)) <= MAX_WORDS
            return Question(word, item_id, DICTATE, card, extra) if fair else None
        unclear = normalise(word.es) in UNCLEAR_ALONE
        if unclear or (card and srs.is_learned(card.state_json)):
            options = list(self._suitable.get(word.es, []))
            if len(tokens(word.example.es)) <= MAX_WORDS:  # known from the card of the word
                options = [(p, n) for p, n in options if p.es != word.example.es]
                options.append((word.example, 0))
            if options:
                phrase, _ = min(
                    options,
                    key=lambda o: (
                        self._heard.get(o[0].es, 0),
                        o[0].es not in self._real,
                        o[1],
                        self._rng.random(),
                    ),
                )
                return Question(word, item_id, DICTATE, card, extra, phrase)
        return None if unclear else Question(word, item_id, DICTATE, card, extra)

    def new_words(self, question: Question) -> list[Word]:
        """Words of the dictated sentence that the user has not started, to be explained."""
        if question.phrase is None:
            return []
        names = self._sentences.unknown_words(question.phrase.es, self._db.started_words())
        return [w for w in self._words.values() if w.es in names]

    def answer(self, question: Question, typed: str, duration_ms: int) -> Grade:
        self._db.add_dictated(self._clock(), question.expected)
        self.forgiven = self._known_part(question, typed) != typed
        return super().answer(question, typed, duration_ms)

    def _grade(self, question: Question, typed: str) -> Grade:
        typed = self._known_part(question, typed)
        return grade(plain(question.nearest(typed)), plain(typed), strict_accents=self._strict)

    def _known_part(self, question: Question, typed: str) -> str:
        """Nobody can spell a word that they have never seen, so these are put right."""
        if question.phrase is None:
            return typed
        unknown = self._sentences.unknown_forms(question.phrase.es, self._db.started_words())
        asked = set(word_forms(question.word.es))
        return forgive(question.nearest(typed), typed, unknown - asked)

    def _judge(self, question: Question, typed: str, result: Grade) -> dict[str, Result]:
        words = super()._judge(question, self._known_part(question, typed), result)
        if not self.forgiven:
            return words
        # What was put right does not count as known either
        before = judge_words(question.nearest(typed), typed, self._lexicon(), pins(question.word))
        known = self._db.started_words()
        return {
            es: r
            for es, r in words.items()
            if es == question.word.es or es in known or before.get(es) is Result.EXACT
        }

    def _after(self, question: Question, result: Grade) -> None:
        if self._drill:
            self._drill.answered(question.item_id, right=result.rating > 2)
