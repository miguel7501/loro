"""Spaced repetition: a thin wrapper around py-fsrs that keeps card state as JSON."""

from dataclasses import dataclass
from datetime import datetime

from fsrs import Card, Rating, Scheduler

_scheduler = Scheduler()


@dataclass(frozen=True)
class Scheduled:
    state_json: str
    due: datetime


def new_card(now: datetime) -> Scheduled:
    card = Card(due=now)
    return Scheduled(card.to_json(), card.due)


def review(state_json: str, rating: int, now: datetime) -> Scheduled:
    """Rating: 1 again, 2 hard, 3 good, 4 easy."""
    card, _log = _scheduler.review_card(Card.from_json(state_json), Rating(rating), now)
    return Scheduled(card.to_json(), card.due)
