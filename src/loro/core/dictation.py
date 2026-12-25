"""Dictation: hear a word, or later its short example sentence, and type it."""

import re
from collections.abc import Sequence

from loro.core import srs
from loro.core.content import Word
from loro.core.db import Card, Database
from loro.core.grading import Grade, grade, normalise
from loro.core.session import LEARN_AHEAD, RECOGNISE, Drill, Question, ReviewSession, relaxed

DICTATE = "dictate"
MAX_WORDS = 5  # in a sentence
MAX_OWN = 8  # in a sentence that the user added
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


class DictationSession(ReviewSession):
    """Due cards, then learned words that were never dictated, then extra practice."""

    more_words = False
    empty = "Learn a few words in Review first."

    def __init__(
        self, db: Database, words: Sequence[Word], *, only: Sequence[int] = (), **options
    ) -> None:
        super().__init__(db, words, **options)
        self._drill = Drill(only) if only else None
        if only:
            self.empty = "All done."

    @property
    def drilling(self) -> bool:
        return self._drill is not None

    def progress(self) -> str:
        if self._drill:
            return f"{len(self._drill.todo)} to go"
        due = len(self._db.cards_due(self._clock(), (DICTATE,)))
        return f"{due} due · {len(self._db.never_dictated())} not dictated yet"

    def _choose(self, recent: list[int]) -> Question | None:
        if self._drill:
            item_id = self._drill.next(recent)
            if item_id is None:
                return None
            card = next((c for c in self._db.cards((DICTATE,)) if c.item_id == item_id), None)
            # The item may have been unclear alone: in a drill, better that than nothing.
            return self._ask(item_id, card, self._known_tokens(), extra=True) or Question(
                self._words[item_id], item_id, DICTATE, card, extra=True
            )
        known = self._known_tokens()
        now = self._clock()
        for avoid in relaxed(recent):
            for card in self._db.cards_due(now, (DICTATE,)):
                if card.item_id not in avoid and (q := self._ask(card.item_id, card, known)):
                    return q
            for item_id in self._db.never_dictated():
                if item_id not in avoid and (q := self._ask(item_id, None, known)):
                    return q
            for card in self._db.cards_due(now + LEARN_AHEAD, (DICTATE,)):
                if card.item_id not in avoid and (q := self._ask(card.item_id, card, known)):
                    return q
            card = self._pick_extra(avoid, (DICTATE,))
            if card and (q := self._ask(card.item_id, card, known, extra=True)):
                return q
        return None

    def _ask(
        self, item_id: int, card: Card | None, known: set[str], *, extra: bool = False
    ) -> Question | None:
        """The word at first, its sentence once the word went well. None if neither is fair."""
        word = self._words[item_id]
        if word.own and len(tokens(word.es)) > MAX_OWN:
            return None
        unclear = normalise(word.es) in UNCLEAR_ALONE
        if unclear or (card and srs.is_learned(card.state_json)):
            heard = tokens(word.example.es)
            familiar = known | set(tokens(word.es))
            if len(heard) <= MAX_WORDS and sum(t in familiar for t in heard) * 2 > len(heard):
                return Question(word, item_id, DICTATE, card, extra, word.example)
        return None if unclear else Question(word, item_id, DICTATE, card, extra)

    def _known_tokens(self) -> set[str]:
        """Every word form seen in Review so far, examples included."""
        started = [self._words[c.item_id] for c in self._db.cards((RECOGNISE,))]
        return {t for w in started for text in (w.es, w.example.es) for t in tokens(text)}

    def _grade(self, question: Question, typed: str) -> Grade:
        return grade(plain(question.expected), plain(typed), strict_accents=self._strict)

    def _after(self, question: Question, result: Grade) -> None:
        if self._drill:
            self._drill.answered(question.item_id, right=result.rating > 2)
