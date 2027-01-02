"""The Stats tab: accuracy next to what Loro aims for, and the report."""

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from test_screens import FakeAudio, press, run, text
from textual.pilot import Pilot
from textual.widgets import Tab, TabbedContent

from loro.config import REPO_DATA, Config
from loro.core import language, srs, stats
from loro.core.content import FOUND, Phrase, Word, load_words
from loro.core.db import Database
from loro.core.stats import EASY, HARD, ON_TARGET, TOO_EARLY, Score, collect, report
from loro.core.study import STEPS
from loro.screens.stats import StatsTab

WORDS = load_words(REPO_DATA)
NOW = datetime(2027, 1, 20, 12, tzinfo=UTC)
OWN_SENTENCE = Word(
    es="Mi gato duerme.", pos="phrase", gender="", de="Meine Katze schläft.",
    en="My cat sleeps.", note="", example=Phrase("Mi gato duerme.", "", ""), tags="own",
)  # fmt: skip


@pytest.fixture
def db(tmp_path: Path) -> Database:
    db = Database(tmp_path / "loro.db")
    db.load_deck(WORDS)
    return db


def card(db: Database, es: str, kind: str = "produce") -> int:
    state = srs.review(srs.new_card(NOW).state_json, 3, NOW)
    number = db.add_card(db.item_ids()[es], kind, state.state_json, state.due)
    assert number
    return number


def answer(db: Database, number: int, ago: timedelta, rating: int, now: datetime = NOW) -> None:
    db.conn.execute(
        """INSERT INTO review(card_id, ts, rating, answer_raw, correct, duration_ms)
           VALUES (?, ?, ?, 'secreto', ?, 1000)""",
        (number, (now - ago).isoformat(), rating, rating > 1),
    )


def days(n: float) -> timedelta:
    return timedelta(days=n)


@pytest.mark.parametrize(
    ("right", "total", "verdict"),
    [
        (19, 19, TOO_EARLY),
        (18, 20, ON_TARGET),
        (17, 20, ON_TARGET),  # one answer more or less says nothing
        (15, 20, HARD),
        (170, 200, HARD),
        (176, 200, ON_TARGET),
        (198, 200, EASY),
    ],
)
def test_verdicts_allow_for_chance(right: int, total: int, verdict: str) -> None:
    assert Score("x", right, total, 0.9).verdict == verdict


def test_only_answers_after_a_break_count_and_never_the_first(db: Database) -> None:
    number = card(db, "el hombre")
    for ago, rating in ((5, 1), (4.9, 1), (4, 2), (3, 3), (2, 1), (1.9, 3)):
        answer(db, number, days(ago), rating)
    answer(db, card(db, "la mujer"), days(1), 1)  # the first one of another card
    typed = collect(db, [], NOW).typed
    assert (typed.right, typed.total, typed.small) == (2, 3, 1)
    assert typed.target == 0.9
    assert collect(db, [], NOW).dictated.total == 0


def test_the_period_and_the_change(db: Database) -> None:
    number = card(db, "el hombre")
    for n in range(28):
        answer(db, number, days(27 - n), 1 if n % 2 and n < 14 else 3)
    assert collect(db, [], NOW).typed.total == 14
    everything = collect(db, [], NOW, days=None)
    assert (everything.typed.total, everything.typed.change, everything.length) == (27, None, 28)
    second = card(db, "la mujer")
    for n in range(29):
        answer(db, second, days(28 - n), 3)
    found = collect(db, [], NOW).typed
    assert (found.total, found.share) == (28, 1)
    assert found.before == pytest.approx(20 / 27)
    assert found.change == 26


def test_rules_and_sounds_use_their_latest_answers(db: Database) -> None:
    db.add_rule("new one", NOW, "{}")
    item = db.item_ids()["ser"]
    for n in range(10):
        db.add_rule_answer(NOW, "new one", item, "gap", "x", "y", n >= 4, 1000)
    for n in range(20):
        db.add_pair_answer("s/θ", "casa", "caza" if n < 10 else "casa")
    db.add_pair_answer("a/o", "pala", "palo")
    found = collect(db, ["persons", "new one"], NOW)
    (rule,) = found.rules
    assert (rule.name, rule.right, rule.total, rule.verdict) == ("new one", 6, 8, ON_TARGET)
    assert [(s.name, s.right, s.total) for s in found.pairs] == [("a/o", 0, 1), ("s/θ", 10, 12)]
    assert found.pairs[0].verdict == TOO_EARLY


def test_pace(db: Database) -> None:
    number = card(db, "el hombre", "recognise")
    for minutes in (0, 1, 3, 30, 31):  # two sittings, 3 minutes and 1
        answer(db, number, days(1) - timedelta(minutes=minutes), 3)
    day = (NOW - days(1)).astimezone().date().isoformat()
    for step in STEPS:
        if step.name not in ("mistakes", "voices"):  # no recording fitted that day
            db.save_step(day, step.name, step.exercises, "done")
    first, *_ = STEPS
    today = NOW.astimezone().date().isoformat()
    db.save_step(today, first.name, first.exercises, "done")
    found = collect(db, [], NOW)
    assert (found.started, found.words, found.practised, found.length) == (1, 1, 1, 2)
    assert (found.finished, found.minutes) == (1, 4)
    assert found.planned == sum(s.exercises for s in STEPS if s.name != "mistakes")


def hard_cards(db: Database, now: datetime) -> None:
    """One of the deck, one own word and one own sentence, and one that is not hard."""
    db.add_own_sentence(OWN_SENTENCE, now, srs.new_card(now).state_json)
    gato = Word(
        es="el zorrito", pos="noun", gender="m", de="das Füchslein", en="the little fox",
        note="", example=Phrase("x", "y", "z"), tags=FOUND,
    )  # fmt: skip
    db.add_own_words(OWN_SENTENCE.es, [gato.es], [gato], now)
    row = db.conn.execute(
        "SELECT id FROM card WHERE kind = 'produce' AND item_id = ?",
        (db.item_ids()[OWN_SENTENCE.es],),
    ).fetchone()
    own = row[0] if row else card(db, OWN_SENTENCE.es)
    for number in (own, card(db, gato.es), card(db, "el hombre")):
        for n in range(4):
            answer(db, number, days(1) + timedelta(minutes=n), 1 if n else 3, now)
    easy = card(db, "la mujer")
    for n in range(20):
        answer(db, easy, days(1) + timedelta(minutes=n), 1 if n < 4 else 3, now)


def test_the_report_has_hard_words_only_if_wanted_and_nothing_of_the_user(db: Database) -> None:
    hard_cards(db, NOW)
    found = collect(db, [], NOW)
    assert (found.hard_cards, found.typed_cards) == (3, 4)
    assert (found.hard_mistakes, found.mistakes) == (9, 13)
    assert found.hard_words == ["el hombre"]
    plain = report(found, Config(new_per_day=5))
    full = report(found, Config(new_per_day=5), words=True)
    assert "hombre" not in plain and "HARD WORDS\nel hombre\n" in full
    for private in ("gato", "zorrito", "secreto", "mujer"):
        assert private not in full
    assert "5 new words a day, accents not strict" in plain
    assert plain.endswith("What was too easy?\n\nWhat was too hard?\n")


def test_the_report_is_in_english(db: Database) -> None:
    db.add_rule("ser-estar", NOW, "{}")
    db.add_rule_answer(NOW, "ser-estar", db.item_ids()["ser"], "gap", "x", "y", True, 1)
    db.add_error(NOW, "produce", "article", db.item_ids()["el hombre"], "x", "secreto")
    found = collect(db, ["ser-estar"], NOW)
    english = report(found, Config())
    language.use(language.GERMAN, REPO_DATA)
    assert report(found, Config()) == english
    assert "Gender and articles" in english and "ser-estar" in english


@pytest.mark.parametrize("tab", ["8", "h"])
def test_the_tab_its_keys_and_the_report(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, tab: str
) -> None:
    async def script(pilot: Pilot, _audio: FakeAudio, db: Database) -> None:
        hard_cards(db, datetime.now(UTC))
        copied: list[str] = []
        monkeypatch.setattr(pilot.app, "copy_to_clipboard", copied.append)
        await press(pilot, "l", "h")
        tabs = pilot.app.screen.query_one(TabbedContent)
        assert tabs.active == "stats"
        shown = text(pilot, "#numbers")
        assert shown.startswith(f"The last {stats.DAYS} days")
        assert "3 / 4" in shown
        for key, there in (("y", False), ("Y", True)):
            await press(pilot, key)
            assert ("el hombre" in copied[-1]) == there
            assert (tmp_path / "report.txt").read_text(encoding="utf-8") == copied[-1]
        await press(pilot, "t")
        assert text(pilot, "#numbers").startswith("Everything so far")
        view = pilot.app.screen.query_one(StatsTab)
        await press(pilot, "j", "j")
        assert view.scroll_y == 2
        await press(pilot, "G")
        bottom = view.scroll_y
        assert bottom > 10
        await press(pilot, "k", "ctrl+u")
        assert view.scroll_y < bottom - 1
        await press(pilot, "g", "g")
        assert view.scroll_y == 0
        await press(pilot, "right")
        assert tabs.active == "today"
        await press(pilot, "left")
        assert tabs.active == "stats"
        await press(pilot, "question_mark")
        keys = str(pilot.app.screen.query_one("#key-list").render())
        assert "copy report" in keys and "copy with hard words" in keys

    run(tmp_path, script, tab=tab, size=(80, 24))


def test_all_tabs_fit_into_80_columns_in_german(tmp_path: Path) -> None:
    language.use(language.GERMAN, REPO_DATA)

    async def script(pilot: Pilot, _audio: FakeAudio, _db: Database) -> None:
        last = list(pilot.app.screen.query(Tab))[-1]
        assert "Statistik" in last.label_text
        assert last.region.right <= 80

    run(tmp_path, script, tab="1", size=(80, 24))
