"""The review session. All state is in the database, so it can stop and continue at any time."""

import re
import unicodedata
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from loro.core import srs
from loro.core.content import Word
from loro.core.db import Card, Database
from loro.core.grading import Grade, Result, grade, normalise

RECOGNISE, PRODUCE = "recognise", "produce"
# Freshly learned cards come back after 1 to 10 minutes. With nothing else to do, show them early
# instead of making the user wait.
LEARN_AHEAD = timedelta(minutes=20)


@dataclass(frozen=True)
class Question:
    word: Word
    item_id: int
    kind: str
    card: Card | None  # None for a new word


def _meanings(gloss: str) -> set[str]:
    return {normalise(part) for part in re.split(r"[,/]", re.sub(r"\(.*?\)", "", gloss))} - {""}


class ReviewSession:
    def __init__(
        self,
        db: Database,
        words: Sequence[Word],
        *,
        new_per_day: int = 8,
        strict_accents: bool = False,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._db, self._clock = db, clock
        self._new_per_day, self._strict = new_per_day, strict_accents
        ids = db.item_ids()
        self._words = {ids[w.es]: w for w in words}
        self._last_item: int | None = None

    def _new_left(self) -> int:
        midnight = self._clock().astimezone().replace(hour=0, minute=0, second=0, microsecond=0)
        if self._db.next_new_item() is None:
            return 0
        return max(0, self._new_per_day - self._db.words_started_since(midnight))

    def counts(self) -> tuple[int, int]:
        """(cards due now, new words left today)"""
        due = self._db.cards_due(self._clock(), (RECOGNISE, PRODUCE))
        return len(due), self._new_left()

    def next(self) -> Question | None:
        """Due cards first, then new words, then cards that are due very soon."""
        now = self._clock()
        if card := self._pick(self._db.cards_due(now, (RECOGNISE, PRODUCE))):
            return self._question(card)
        if self._new_left() and (item_id := self._db.next_new_item()) is not None:
            return Question(self._words[item_id], item_id, RECOGNISE, None)
        soon = self._db.cards_due(now + LEARN_AHEAD, (RECOGNISE, PRODUCE))
        card = self._pick(soon) or next(iter(soon), None)
        return self._question(card) if card else None

    def _pick(self, cards: list[Card]) -> Card | None:
        """The first card that is not about the word just shown, which would give it away."""
        return next((c for c in cards if c.item_id != self._last_item), None)

    def _question(self, card: Card) -> Question:
        return Question(self._words[card.item_id], card.item_id, card.kind, card)

    def also_correct(self, question: Question, typed: str) -> bool:
        """Is this a different deck word that shares a German and an English meaning?"""
        want = question.word
        return any(
            w.es != want.es
            and normalise(w.es) == normalise(typed)
            and _meanings(w.de) & _meanings(want.de)
            and _meanings(w.en) & _meanings(want.en)
            for w in self._words.values()
        )

    def rate(self, question: Question, rating: int, duration_ms: int) -> None:
        """Record a self-graded answer."""
        with self._db.transaction():
            self._save(question, rating, None, rating > 1, duration_ms)

    def answer(self, question: Question, typed: str, duration_ms: int) -> Grade:
        """Grade and record a typed answer. The text is stored exactly as typed."""
        result = grade(question.word.es, typed, strict_accents=self._strict)
        with self._db.transaction():
            self._save(question, result.rating, typed, result.correct, duration_ms)
            if result.result is not Result.EXACT and unicodedata.normalize("NFC", typed).strip():
                self._db.add_error(
                    self._clock(),
                    question.kind,
                    result.result,
                    question.item_id,
                    question.word.es,
                    typed,
                )
        return result

    def _save(
        self, question: Question, rating: int, typed: str | None, correct: bool, duration_ms: int
    ) -> None:
        now = self._clock()
        card_id, state = (
            (question.card.id, question.card.state_json)
            if question.card
            else (None, srs.new_card(now).state_json)
        )
        after = srs.review(state, rating, now)
        if card_id is None:
            card_id = self._db.add_card(
                question.item_id, question.kind, after.state_json, after.due
            )
            if card_id is None:
                raise RuntimeError(f"{question.word.es} already has a card")
        else:
            self._db.update_card(card_id, after.state_json, after.due)
        self._db.add_review(card_id, now, rating, typed, correct, duration_ms)
        if question.kind == RECOGNISE and rating > 1:
            fresh = srs.new_card(now)  # does nothing if it is already unlocked
            self._db.add_card(question.item_id, PRODUCE, fresh.state_json, fresh.due)
        self._last_item = question.item_id
