import random
from datetime import UTC, date, datetime, timedelta
from itertools import pairwise
from pathlib import Path

from test_study import GRAMMAR, UNITS, WORDS, Clock

from loro.config import Config
from loro.core.db import Database
from loro.core.rest import Resting
from loro.core.study import Study

DAY = date(2026, 12, 25)


def database(path: Path) -> Database:
    db = Database(path / "loro.db")
    db.load_deck(WORDS)
    return db


def add(db: Database, day: int, *results: bool, item: int = 1) -> None:
    now = datetime(2026, 12, 25, 12, tzinfo=UTC) + timedelta(days=day)
    for right in results:
        db.add_word_results(now, {item: right})


def test_rests_get_longer_and_a_mistake_ends_them(tmp_path: Path) -> None:
    db = database(tmp_path)
    resting = Resting(db)

    def rests() -> list[int]:
        """The days on which the word is left out."""
        return [d for d in range(40) if resting.items(DAY + timedelta(days=d))]

    add(db, 0, True, True)
    assert rests() == []
    add(db, 0, True)
    assert rests() == [0]
    add(db, 0, True, True, True)  # more on the same day do not help
    assert rests() == [0]
    add(db, 1, True)
    assert 1 not in rests()
    add(db, 1, True)
    assert rests() == [0, 1, 2]
    add(db, 3, True, True)
    assert max(rests()) == 6  # 4 days
    assert Resting(db).items(DAY) == {1}  # the same after a restart
    add(db, 5, False)
    assert rests() == []
    add(db, 5, True, True)
    assert rests() == []
    add(db, 5, True)
    assert max(rests()) == 5


def test_known_words_make_room_for_new_ones(tmp_path: Path) -> None:
    random.seed(1)
    db, clock = database(tmp_path), Clock()
    study = Study(db, UNITS, WORDS, Config(), GRAMMAR, clock, random.Random(1))
    started = []
    for _ in range(4):
        answers: dict[int, int] = {}
        session = study.review()
        for _ in range(80):
            resting = session.resting()
            q = session.next()
            assert q
            assert q.item_id not in resting
            answers[q.item_id] = answers.get(q.item_id, 0) + 1
            if q.kind == "recognise":
                session.rate(q, 3, 0)
            else:
                session.answer(q, q.expected, 0)
        assert max(answers.values()) <= 3
        started.append(session.counts()[2])
        clock.now += timedelta(days=1)
    assert started[0] >= 20
    assert all(b > a + 8 for a, b in pairwise(started))


def test_mistakes_keep_a_word_in_practice(tmp_path: Path) -> None:
    random.seed(1)
    db, clock = database(tmp_path), Clock()
    study = Study(db, UNITS, WORDS, Config(), GRAMMAR, clock, random.Random(1))
    session, hard = study.review(), db.item_ids()["el hombre"]
    asked = 0
    for _ in range(100):
        q = session.next()
        assert q
        asked += q.item_id == hard
        session.rate(q, 1 if q.item_id == hard else 3, 0)
    assert asked >= 7


def test_new_words_wait_while_many_reviews_are_due(tmp_path: Path) -> None:
    random.seed(1)
    db, clock = database(tmp_path), Clock()
    study = Study(db, UNITS, WORDS, Config(), GRAMMAR, clock, random.Random(1))
    session = study.review()
    session.add_new_words(30)
    for _ in range(70):
        q = session.next()
        assert q
        session.rate(q, 3, 0)
    clock.now += timedelta(days=10)
    session = study.review()
    assert session.counts()[0] > 20
    seen_new = []
    for _ in range(60):
        due = session.counts()[0]
        q = session.next()
        assert q
        if q.card is None:
            seen_new.append(due)
        session.rate(q, 3, 0)
    assert seen_new
    assert max(seen_new) <= 20
    clock.now += timedelta(days=30)
    session = study.review()
    assert session.counts()[0] > 20
    session.add_new_words(5)  # on demand at any time
    q = session.next()
    assert q
    assert q.card is None
