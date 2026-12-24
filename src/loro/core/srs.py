"""Spaced repetition: a thin wrapper around py-fsrs that keeps card state as JSON."""

from dataclasses import dataclass
from datetime import datetime, timedelta

from fsrs import Card, Rating, Scheduler, State

# One learning step instead of the usual two: each word is already asked in two directions.
STEP = timedelta(minutes=10)
_scheduler = Scheduler(learning_steps=[STEP], relearning_steps=[STEP])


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


def review(state_json: str, rating: int, now: datetime) -> Scheduled:
    """Rating: 1 again, 2 hard, 3 good, 4 easy."""
    card, _log = _scheduler.review_card(Card.from_json(state_json), Rating(rating), now)
    return Scheduled(card.to_json(), card.due)
