import random
import unicodedata
from datetime import UTC, datetime, timedelta
from pathlib import Path

import fsrs
import pytest

from loro.config import REPO_DATA
from loro.core import srs
from loro.core.content import Phrase, load_words
from loro.core.db import Database
from loro.core.grading import normalise
from loro.core.session import PRODUCE, RECOGNISE, ReviewSession

WORDS = load_words(REPO_DATA)


class Clock:
    def __init__(self) -> None:
        self.now = datetime(2026, 12, 24, 11, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        self.now += timedelta(seconds=5)  # every look at the clock takes a moment
        return self.now


def start(path: Path, clock: Clock, **options: object) -> tuple[Database, ReviewSession]:
    """Without automatic new words, unless asked for."""
    db = Database(path / "loro.db")
    db.load_deck(WORDS)
    options.setdefault("auto_new", False)
    return db, ReviewSession(db, WORDS, clock=clock, **options)  # type: ignore


def count(db: Database, table: str) -> int:
    return db.conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0]


def do_one(session: ReviewSession) -> tuple[str, str] | None:
    q = session.next()
    if q is None:
        return None
    if q.kind == RECOGNISE:
        session.rate(q, 3, 1000)
    else:
        assert session.answer(q, q.word.es, 1000).correct
    return q.word.es, q.kind


def test_card_state_survives_json() -> None:
    now = datetime(2026, 12, 24, tzinfo=UTC)
    first = srs.review(srs.new_card(now).state_json, 3, now)
    again = srs.review(first.state_json, 3, first.due)
    assert now < first.due < again.due
    assert again.due - first.due > first.due - now


def test_full_session_survives_a_restart_after_every_answer(tmp_path: Path) -> None:
    def play(folder: Path, restart: bool) -> list[tuple[str, str]]:
        folder.mkdir()
        clock = Clock()
        db, session = start(folder, clock, new_per_day=5)
        seen = []
        for _ in range(60):
            step = do_one(session)
            assert step
            seen.append(step)
            if restart:
                db.close()
                db, session = start(folder, clock, new_per_day=5)
        assert count(db, "review") == len(seen)
        assert count(db, "card") == 10
        assert session.counts() == (0, 0, 5)
        db.close()
        return seen

    for name, restart in (("straight", False), ("restarted", True)):
        seen = play(tmp_path / name, restart)
        new = [w.es for w in WORDS[:5]]
        assert {es for es, kind in seen if kind == RECOGNISE} == set(new)
        assert {es for es, kind in seen if kind == PRODUCE} == set(new)


def test_new_words_come_back_tomorrow(tmp_path: Path) -> None:
    clock = Clock()
    db, session = start(tmp_path, clock, new_per_day=2)
    for _ in range(20):
        do_one(session)
    assert session.counts()[1] == 0
    clock.now += timedelta(days=1)
    assert session.counts()[1] == 2
    assert count(db, "card") == 4


def test_due_reviews_come_before_new_words(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    clock = Clock()
    db, session = start(tmp_path, clock, new_per_day=3)
    first = session.next()
    assert first
    session.rate(first, 1, 0)
    second = session.next()
    assert second
    session.rate(second, 1, 0)
    clock.now += timedelta(minutes=11)
    monkeypatch.setattr(db, "recent_items", lambda _count: [])  # long enough ago
    third = session.next()
    assert third
    assert (third.item_id, third.card is not None) == (first.item_id, True)


def test_ten_others_come_before_the_same_word(tmp_path: Path) -> None:
    db, session = start(tmp_path, Clock(), new_per_day=12)
    seen = []
    for _ in range(150):
        q = session.next()
        assert q
        assert q.others is None
        assert q.item_id not in seen[-10:]
        seen.append(q.item_id)
        session.rate(q, 3, 0)
    assert db.recent_items(3) == seen[:-4:-1]
    first = [seen.index(i) for i in dict.fromkeys(seen)]
    assert first[:11] == list(range(11))  # nothing else to ask yet


def test_too_few_words_come_back_as_late_as_possible(tmp_path: Path) -> None:
    _db, session = start(tmp_path, Clock(), new_per_day=4)
    others = []
    for _ in range(40):
        q = session.next()
        assert q
        others.append(q.others)
        session.rate(q, 3, 0)
    assert others == [None] * 4 + [3] * 36


def test_a_forgotten_word_comes_back_after_a_few_questions(tmp_path: Path) -> None:
    _db, session = start(tmp_path, Clock())
    first = session.next()
    assert first
    session.rate(first, 1, 0)
    seen = [step for _ in range(8) if (step := do_one(session))]
    assert (first.word.es, RECOGNISE) in seen[5:]
    assert first.word.es not in [es for es, _ in seen[:5]]


def test_typing_counts_for_the_meaning_too(tmp_path: Path) -> None:
    for name, right in (("right", True), ("wrong", False)):
        (tmp_path / name).mkdir()
        db, session = start(tmp_path / name, Clock())
        first = session.next()
        assert first
        session.rate(first, 3, 0)
        (before,) = db.cards((RECOGNISE,))
        while (typed := session.next()) and typed.item_id != first.item_id:
            do_one(session)
        assert typed
        assert typed.kind == PRODUCE
        session.answer(typed, typed.word.es if right else "nada que ver", 0)
        after = next(c for c in db.cards((RECOGNISE,)) if c.id == before.id)
        assert (after != before) is right


@pytest.mark.parametrize("seed", range(3))
def test_mostly_typing(tmp_path: Path, seed: int) -> None:
    random.seed(seed)  # the scheduler spreads due dates with the global generator
    clock = Clock()
    _db, session = start(tmp_path, clock, rng=random.Random(seed))
    kinds = []
    for _ in range(8):
        for n in range(40):
            q = session.next()
            assert q
            if q.card:
                kinds.append(q.kind)
            if n % 7 == 0:  # a mistake now and then
                session.rate(q, 1, 0)
            else:
                do_one(session)
        clock.now += timedelta(days=1)
    assert 0.8 < kinds.count(PRODUCE) / len(kinds) < 1


def test_new_words_on_demand(tmp_path: Path) -> None:
    clock = Clock()
    _db, session = start(tmp_path, clock, new_per_day=2)
    for _ in range(10):
        do_one(session)
    assert session.counts()[1] == 0
    assert session.add_new_words(5) == 5
    q = session.next()
    assert q
    assert q.card is None
    for _ in range(30):
        do_one(session)
    assert session.counts() == (0, 0, 7)
    _, tomorrow = start(tmp_path, clock, new_per_day=2)
    assert tomorrow.counts()[1] == 0  # still today
    clock.now += timedelta(days=1)
    assert tomorrow.counts()[1] == 2


def test_cards_from_the_old_two_step_schedule_still_work() -> None:
    now = datetime(2026, 12, 24, tzinfo=UTC)
    card = fsrs.Card(due=now)
    card, _ = fsrs.Scheduler().review_card(card, fsrs.Rating.Good, now)
    assert card.step == 1
    for rating in (1, 2, 3, 4):
        assert srs.review(card.to_json(), rating, now + timedelta(minutes=10)).due > now


def test_new_words_are_mixed_in(tmp_path: Path) -> None:
    clock = Clock()
    _db, session = start(tmp_path, clock, new_per_day=10)
    for _ in range(40):
        do_one(session)
    clock.now += timedelta(days=30)  # everything is due, and there are new words again
    asked = []
    for _ in range(9):
        q = session.next()
        assert q
        asked.append(q.card is None)
        do_one(session)
    assert asked == [True, False, False] * 3


def test_extra_practice_goes_on_and_leaves_the_schedule_alone(tmp_path: Path) -> None:
    clock = Clock()
    db, session = start(tmp_path, clock, new_per_day=4)
    for _ in range(60):
        do_one(session)
    schedule = "SELECT id, due, fsrs_state_json FROM card ORDER BY id"
    before, reviews = db.conn.execute(schedule).fetchall(), count(db, "review")
    for _ in range(30):
        q = session.next()
        assert q
        assert q.extra
        do_one(session)
    assert db.conn.execute(schedule).fetchall() == before
    assert count(db, "review") == reviews + 30
    # A mistake does count: the card is due again soon.
    q = session.next()
    assert q
    assert q.card
    session._save(q, 1, None, False, 0)
    soon = db.cards_due(clock.now + timedelta(minutes=15), (RECOGNISE, PRODUCE))
    assert [c.id for c in soon] == [q.card.id]


def test_words_with_mistakes_come_up_more_often(tmp_path: Path) -> None:
    clock = Clock()
    db, session = start(tmp_path, clock, new_per_day=20, rng=random.Random(1))
    for _ in range(200):
        do_one(session)
    bad = db.cards((RECOGNISE,))[0].item_id
    other = db.cards((RECOGNISE,))[1].item_id

    def shown(times: int = 3000) -> tuple[int, int]:
        picks = [c.item_id for _ in range(times) if (c := session._pick_extra([]))]
        return picks.count(bad), picks.count(other)

    for _ in range(3):
        db.add_word_results(clock(), {bad: False})
    often, normal = shown()
    assert often > 4 * normal  # 3 mistakes: weight 7 instead of 1
    for _ in range(8):
        db.add_word_results(clock(), {bad: True})
    often, normal = shown()
    assert often < 2 * normal  # forgiven after enough right answers


def test_typed_card_unlocks_after_the_first_success(tmp_path: Path) -> None:
    db, session = start(tmp_path, Clock())
    q = session.next()
    assert q
    session.rate(q, 1, 0)
    assert count(db, "card") == 1
    (card,) = db.cards_due(datetime(2027, 1, 1, tzinfo=UTC), (RECOGNISE,))
    session.rate(session._question(card), 2, 0)
    kinds = [k for (k,) in db.conn.execute("SELECT kind FROM card ORDER BY id")]
    assert kinds == [RECOGNISE, PRODUCE]


def produce(session: ReviewSession, es: str):
    """A typed question for any word, whatever the schedule."""
    item_id, word = next((i, w) for i, w in session._words.items() if w.es == es)
    question = session.next()
    assert question
    return type(question)(word, item_id, PRODUCE, None)


def test_answers_are_stored_exactly_as_typed(tmp_path: Path) -> None:
    db, session = start(tmp_path, Clock())
    typed = unicodedata.normalize("NFD", "  EL  ano ")
    session.answer(produce(session, "el año"), typed, 1234)
    row = db.conn.execute("SELECT answer_raw, correct, rating, duration_ms FROM review").fetchone()
    assert row == (typed, 0, 1, 1234)
    row = db.conn.execute("SELECT source, category, expected, actual FROM error").fetchone()
    assert row == ("produce", "spelling", "el año", typed)


def test_giving_up_is_not_logged_as_an_error(tmp_path: Path) -> None:
    db, session = start(tmp_path, Clock())
    assert session.answer(produce(session, "el año"), "", 0).rating == 1
    assert (count(db, "review"), count(db, "error")) == (1, 0)


@pytest.mark.parametrize(
    ("asked", "typed", "accepted"),
    [
        ("estudiar", "aprender", False),  # lernen, but to study is not to learn
        ("el billete", "la entrada", False),
        ("la gente", "la gente", False),  # the word itself is graded normally
        ("bonito", "guapo", False),
    ],
)
def test_also_correct(tmp_path: Path, asked: str, typed: str, accepted: bool) -> None:
    _, session = start(tmp_path, Clock())
    assert session.also_correct(produce(session, asked), typed) is accepted


def test_also_correct_accepts_a_real_synonym(tmp_path: Path) -> None:
    extra = type(WORDS[0])(
        "el automóvil", "noun", "m", "das Auto", "the car", "", Phrase("", "", ""), ""
    )
    db = Database(tmp_path / "loro.db")
    words = [*WORDS, extra]
    db.load_deck(words)
    session = ReviewSession(db, words, clock=Clock())
    assert session.also_correct(produce(session, "el coche"), "El automóvil")


def test_a_failed_save_leaves_nothing_behind(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db, session = start(tmp_path, Clock())

    def broken(*_: object) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(db, "add_review", broken)
    q = session.next()
    assert q
    with pytest.raises(OSError):
        session.rate(q, 3, 0)
    assert (count(db, "card"), count(db, "review")) == (0, 0)


def test_deck_reload_keeps_history_and_glosses(tmp_path: Path) -> None:
    db, session = start(tmp_path, Clock())
    do_one(session)
    ids = db.item_ids()
    db.items_for([Phrase("la cama", "etwas anderes", "something else")])
    db.load_deck(WORDS[10:])  # the first words were removed from the file
    assert len(db.item_ids()) == len(WORDS) - 10
    assert not db.cards_due(datetime(2030, 1, 1, tzinfo=UTC), (RECOGNISE, PRODUCE))
    db.load_deck(WORDS)
    assert db.item_ids() == ids
    assert db.item(ids["la cama"]).de == "das Bett"
    assert count(db, "example") == len(WORDS)


def test_deck_file() -> None:
    assert len(WORDS) >= 300
    assert len({normalise(w.es) for w in WORDS}) == len(WORDS)
    for w in WORDS:
        assert 60 <= len(w.note) <= 200, w.es
        assert all((w.es, w.pos, w.de, w.en, w.example.es, w.example.de, w.example.en)), w.es
        month = w.es in ("marzo", "abril", "mayo", "junio")  # said without an article
        assert (w.pos == "noun" and not month) == bool(w.gender), w.es
        if w.gender:
            assert w.es.split()[0] in ("el", "la", "las", "los"), w.es
    assert next(w.shown for w in WORDS if w.es == "el agua") == "el agua (f.)"


@pytest.mark.parametrize("auto_new", [True, False])
def test_new_words_on_demand_always_work(tmp_path: Path, auto_new: bool) -> None:
    clock = Clock()
    for started in (0, 5, 10, 15):  # a new session each time, as after a restart
        _db, session = start(tmp_path, clock, new_per_day=0, auto_new=auto_new)
        before = session.new_today()
        assert before >= started
        assert session.add_new_words(5) == 5
        assert session.add_new_words(5) == 10  # twice adds up
        for _ in range(30):
            do_one(session)
        assert session.new_today() >= before + 5
    _db, session = start(tmp_path, clock, new_per_day=8)
    assert session.add_new_words(5) == 5
    q = session.next()
    assert q
    assert q.card is None


def test_more_new_words_when_nothing_is_due(tmp_path: Path) -> None:
    clock = Clock()
    _db, session = start(tmp_path, clock, auto_new=True)
    for _ in range(120):
        do_one(session)
    learned = session.counts()[2]
    assert 25 < learned < 50  # not only the 8 of the day
    clock.now += timedelta(days=3)
    due = session.counts()[0]
    assert due > 5
    while session.counts()[1]:  # the daily words are mixed in as always
        do_one(session)
    before = session.counts()[2]
    assert before == learned + 8
    while session.counts()[0] > 12:  # but no extra ones as long as reviews are waiting
        do_one(session)
    assert session.counts()[2] == before


@pytest.mark.parametrize(("wrong", "ready"), [(2, True), (3, False)])
def test_90_percent_right_is_enough_for_more_words(tmp_path: Path, wrong: int, ready: bool) -> None:
    _db, session = start(tmp_path, Clock(), auto_new=True)
    for n in range(20):
        q = session.next()
        assert q
        session.rate(q, 1 if n < wrong else 3, 0)
    assert session._ready_for_more() is ready


def test_no_automatic_new_words_after_many_mistakes(tmp_path: Path) -> None:
    _db, session = start(tmp_path, Clock(), auto_new=True)
    for n in range(100):
        q = session.next()
        assert q
        if n % 3 == 0 and q.card:
            session.rate(q, 1, 0)
        else:
            do_one(session)
    assert session.counts()[2] == 8


def test_the_meaning_is_not_asked_once_the_word_was_typed(tmp_path: Path) -> None:
    clock = Clock()
    db, session = start(tmp_path, clock, rng=random.Random(1))
    for _ in range(16):
        do_one(session)
    item = db.item_ids()["el hombre"]
    clock.now += timedelta(days=60)

    def kinds() -> set[str]:
        due = {c.kind for c in session._due(clock.now) if c.item_id == item}
        picks = (session._pick_extra([]) for _ in range(500))
        return due | {c.kind for c in picks if c and c.item_id == item}

    def translate(typed: str) -> None:
        card = next(c for c in db.cards((PRODUCE,)) if c.item_id == item)
        session.answer(session._question(card), typed, 0)

    translate("el hombre")
    assert RECOGNISE not in kinds()
    translate("la mujer")
    assert RECOGNISE in kinds()


def test_a_card_with_many_mistakes_has_to_be_right_three_times(tmp_path: Path) -> None:
    clock = Clock()
    db, session = start(tmp_path, clock, rng=random.Random(1))
    for _ in range(16):
        do_one(session)
    item = db.item_ids()["el hombre"]

    def translate(typed: str) -> timedelta:
        card = next(c for c in db.cards((PRODUCE,)) if c.item_id == item)
        session.answer(session._question(card), typed, 0)
        row = db.conn.execute("SELECT due FROM card WHERE id = ?", (card.id,)).fetchone()
        due = datetime.fromisoformat(row[0])
        wait, clock.now = due - clock.now, due
        return timedelta(minutes=round(wait / timedelta(minutes=1)))  # the clock ticks

    translate("el hombre")
    translate("x")
    assert translate("el hombre") > timedelta(hours=12)  # once is enough at first
    translate("x")
    translate("el hombre")
    assert translate("x") == timedelta(minutes=10)  # the third mistake
    assert translate("el hombre") == timedelta(hours=1)
    assert translate("el hombre") == timedelta(hours=4)
    assert translate("el hombre") > timedelta(hours=12)


def test_sure_words_postpone_the_meaning_question(tmp_path: Path) -> None:
    clock = Clock()
    db, session = start(tmp_path, clock)
    for _ in range(16):
        do_one(session)
    item = db.item_ids()["el hombre"]

    def due() -> datetime:
        row = db.conn.execute(
            "SELECT due FROM card WHERE item_id = ? AND kind = ?", (item, RECOGNISE)
        ).fetchone()
        return datetime.fromisoformat(row[0])

    before = due()
    clock.now = before - timedelta(hours=1)
    card = next(c for c in db.cards((PRODUCE,)) if c.item_id == item)
    after = []
    for _ in range(6):
        session.answer(session._question(card, extra=True), "el hombre", 0)
        after.append(due())
    assert after[0] == before  # two in a row are not enough
    assert after[1] > before + timedelta(days=1)
    assert len(set(after[1:])) == 1  # many times in one day do not add up
