"""Spaced repetition: a thin wrapper around py-fsrs that keeps card state as JSON."""

from dataclasses import dataclass
from datetime import datetime, timedelta

from fsrs import Card, Rating, Scheduler, State

# One learning step instead of the usual two: each word is already asked in two directions.
STEP = timedelta(minutes=10)
# A card that goes wrong again and again has to be right three times, usually on the same day,
# before it waits for longer
HARD_STEPS = [STEP, timedelta(hours=1), timedelta(hours=4)]
_scheduler = Scheduler(learning_steps=[STEP], relearning_steps=[STEP])
_hard_scheduler = Scheduler(learning_steps=HARD_STEPS, relearning_steps=HARD_STEPS)


@dataclass(frozen=True)
class Scheduled:
    state_json: str
    due: datetime


def new_card(now: datetime) -> Scheduled:
    card = Card(due=now)
    return Scheduled(card.to_json(), card.due)


def is_learned(state_json: str) -> bool:
    """Past the learning steps, and not forgotten since."""
    return Card.from_json(state_json).state == State.Review


def is_new(state_json: str) -> bool:
    return Card.from_json(state_json).last_review is None


def review(state_json: str, rating: int, now: datetime, *, hard: bool = False) -> Scheduled:
    """Rating: 1 again, 2 hard, 3 good, 4 easy. Hard: a card with many mistakes."""
    scheduler = _hard_scheduler if hard else _scheduler
    card, _log = scheduler.review_card(Card.from_json(state_json), Rating(rating), now)
    return Scheduled(card.to_json(), card.due)
