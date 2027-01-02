"""Going on where the user left off, also after Loro was closed."""

from collections.abc import Callable
from pathlib import Path

import pytest
from test_screens import FakeAudio, answer, learn, press, run, study, text
from textual.pilot import Pilot
from textual.widgets import OptionList

from loro.core.db import Database
from loro.core.place import load
from loro.core.study import STEPS
from loro.screens.dictation import Dictation
from loro.screens.grammar import GrammarScreen
from loro.screens.hear import HearDifference
from loro.screens.home import Home
from loro.screens.listen_repeat import ListenRepeat
from loro.screens.review import Review


def test_nothing_to_go_on_with_at_first(tmp_path: Path) -> None:
    async def script(pilot: Pilot, _audio: FakeAudio, _db: Database) -> None:
        assert not pilot.app.screen.query_one("#resume").display
        await press(pilot, "c")
        assert isinstance(pilot.app.screen, Home)

    run(tmp_path, script, tab="1")


def shown(pilot: Pilot) -> object:
    """What the exercise on the screen asks."""
    screen = pilot.app.screen
    if isinstance(screen, Review | Dictation):
        assert screen.question
        return screen.question.word.es, screen.question.kind, screen.question.phrase
    if isinstance(screen, GrammarScreen):
        step = screen.exercise or screen.lesson
        assert step
        return (step.rule.id, text(pilot, "#prompt"))
    if isinstance(screen, HearDifference):
        return screen.quiz.pair, screen.quiz.target
    assert isinstance(screen, ListenRepeat)
    return screen.current.es


@pytest.mark.parametrize(
    ("tab", "keys", "way"),
    [
        ("3", ("enter", "enter", "3"), "Review · "),  # the second card
        ("4", ("enter",), "Dictation · a word to type"),
        ("6", ("enter",), "Grammar › Everything, mixed · "),
        ("6", ("enter", "enter"), "Grammar › Everything, mixed · "),
        ("6", ("j", "enter", "enter"), "Grammar › "),
        ("2", ("enter", "n", "n"), "Sounds › "),
        ("2", ("c",), "Hear the difference · "),
    ],
)
def test_the_same_card_comes_again(tmp_path: Path, tab: str, keys: tuple, way: str) -> None:
    before: list = []

    async def leave(pilot: Pilot, _audio: FakeAudio, _db: Database) -> None:
        learn(pilot, 12)
        await press(pilot, tab, *keys)
        before.extend((type(pilot.app.screen), shown(pilot)))  # and Loro is closed here

    async def go_on(pilot: Pilot, _audio: FakeAudio, _db: Database) -> None:
        assert way in text(pilot, "#resume")
        assert "Continue: " in text(pilot, "#resume")
        await press(pilot, "c")
        assert [type(pilot.app.screen), shown(pilot)] == before
        await press(pilot, "escape", "q")
        assert pilot.app.screen.query_one("TabbedContent").active == Home.TABS[int(tab) - 1]  # type: ignore

    run(tmp_path, leave)
    run(tmp_path, go_on, tab="1")


@pytest.mark.parametrize("step", ["review", "grammar", "hear", "listen", "dictation"])
def test_today_goes_on_with_the_same_kind(
    tmp_path: Path, step: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    before: list = []

    def only(pilot: Pilot, name: str) -> Callable:
        plan = study(pilot).plan
        return lambda *_a, **_k: next(p for p in plan() if p.step.name == name)

    async def leave(pilot: Pilot, _audio: FakeAudio, _db: Database) -> None:
        learn(pilot, 12)
        monkeypatch.setattr(study(pilot), "pick", only(pilot, step))
        await press(pilot, "1", "enter")
        before.extend((type(pilot.app.screen), shown(pilot)))

    async def go_on(pilot: Pilot, _audio: FakeAudio, _db: Database) -> None:
        assert "Today › " in text(pilot, "#resume")
        await press(pilot, "c")
        assert [type(pilot.app.screen), shown(pilot)] == before

    run(tmp_path, leave)
    run(tmp_path, go_on, tab="1")


@pytest.mark.parametrize("step", ["review", "hear", "mistakes"])
def test_extra_exercises_go_on_too(
    tmp_path: Path, step: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    before: list = []

    async def leave(pilot: Pilot, _audio: FakeAudio, db: Database) -> None:
        learn(pilot, 12)
        for s in STEPS:
            if s.name != "mistakes":
                study(pilot).save_step(s, s.exercises, "done")
        assert study(pilot).pick() is None
        for _ in range(2):
            session = study(pilot).drill([db.item_ids()["el hombre"]])
            question = session.next()
            assert question
            session.answer(question, "el hambre", 0)
        chosen = next(s for s in STEPS if s.name == step)
        monkeypatch.setattr(study(pilot), "pick_extra", lambda *_a, **_k: chosen)
        await press(pilot, "1", "enter")
        before.extend((type(pilot.app.screen), shown(pilot)))

    async def go_on(pilot: Pilot, _audio: FakeAudio, db: Database) -> None:
        if step == "mistakes":
            db.conn.execute("DELETE FROM error")  # fixed by now
        await press(pilot, "c")
        assert pilot.app.screen.sub_title == "Today, 0 extra"
        if step != "mistakes":
            assert [type(pilot.app.screen), shown(pilot)] == before

    run(tmp_path, leave)
    run(tmp_path, go_on, tab="1")


def test_an_answered_card_is_not_asked_again_and_a_click_works(tmp_path: Path) -> None:
    async def leave(pilot: Pilot, _audio: FakeAudio, db: Database) -> None:
        ids = db.item_ids()
        learn(pilot, 12)
        screen = Review(
            pilot.app.screen.services,  # type: ignore
            study(pilot).drill([ids["el hombre"], ids["la mujer"]]),
        )
        screen.came_from("mine")
        await pilot.app.push_screen(screen)
        await pilot.pause()
        assert screen.question
        await answer(pilot, screen.question.word.es)
        place = load(db)
        assert place
        assert place.card == {}
        assert len(place.todo) == 1

    async def go_on(pilot: Pilot, _audio: FakeAudio, db: Database) -> None:
        assert "Mine · after " in text(pilot, "#resume")
        assert not any(es in text(pilot, "#resume") for es in ("el hombre", "la mujer"))
        await pilot.click("#resume", offset=(20, 0))
        await pilot.pause()
        screen = pilot.app.screen
        assert isinstance(screen, Review)
        assert screen.question
        await answer(pilot, screen.question.word.es)
        await press(pilot, "enter")
        assert screen.phase == "done"
        assert load(db) is None
        await press(pilot, "q")
        assert not pilot.app.screen.query_one("#resume").display

    run(tmp_path, leave)
    run(tmp_path, go_on, tab="1")


def test_mistakes_go_on_as_a_list(tmp_path: Path) -> None:
    before: list = []

    async def leave(pilot: Pilot, _audio: FakeAudio, db: Database) -> None:
        learn(pilot, 12)
        ids = db.item_ids()
        session = study(pilot).drill([ids["el hombre"]])
        question = session.next()
        assert question
        session.answer(question, "el hambre", 0)
        await press(pilot, "5")
        assert pilot.app.screen.query_one("#groups", OptionList).option_count
        await press(pilot, "enter")
        before.extend((type(pilot.app.screen), shown(pilot)))

    async def go_on(pilot: Pilot, _audio: FakeAudio, _db: Database) -> None:
        assert "Errors › " in text(pilot, "#resume")
        await press(pilot, "c")
        assert [type(pilot.app.screen), shown(pilot)] == before

    run(tmp_path, leave)
    run(tmp_path, go_on, tab="1")
