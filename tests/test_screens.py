import asyncio
import json
import random
import threading
from collections.abc import Awaitable, Callable, Iterator, Sequence
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pytest
from rich.color import Color
from rich.style import Style
from rich.text import Text
from textual import events
from textual.containers import VerticalScroll
from textual.pilot import Pilot
from textual.widgets import Input, OptionList, Static, TabbedContent

from loro import app
from loro.app import LoroApp
from loro.audio.io import RECORD_RATE, Clip, write_wav
from loro.audio.recordings import Recording, Recordings
from loro.config import REPO_DATA, Config
from loro.core import srs
from loro.core.ask import AskError, Call, Message
from loro.core.content import Phrase, load_units, load_words
from loro.core.db import Database, Take
from loro.core.grading import Result
from loro.core.grammar import make
from loro.core.quiz import PairQuiz
from loro.core.session import Question
from loro.core.study import STEPS, Study
from loro.core.translate import Draft
from loro.core.verbs import PRESENT
from loro.screens import practice, theme
from loro.screens.answer import comparison, details, examples
from loro.screens.ask import AskScreen, Card
from loro.screens.dictation import Dictation
from loro.screens.grammar import GrammarScreen
from loro.screens.hear import HearDifference
from loro.screens.home import Home, ReviewStart
from loro.screens.listen_repeat import ListenRepeat
from loro.screens.new_card import CardCorrection, CardPreview, WordOffer
from loro.screens.past import PastCard
from loro.screens.review import Review
from loro.screens.sentences import AddSentence
from loro.screens.speaking import spoken
from loro.screens.static import SAID
from loro.screens.voices import RealVoices
from loro.services import Services


class FakeAudio:
    def __init__(self) -> None:
        self.recording = self.full = self.mic_open = self.kept = False
        self.awake = self.use_mic = True
        self.level = 0.5
        self.log: list[object] = []
        self.sample = 9000

    def claim(self) -> int:
        return 1

    def cancel(self, _ticket: int) -> None: ...

    def play(self, clips: list[Clip], _ticket: int) -> None:
        self.log.append([c.rate for c in clips if c.samples.size])

    def wake_output(self) -> None: ...

    def rest(self) -> None:
        self.log.append("rest")

    def resume(self) -> None:
        self.log.append("resume")

    def open_mic(self) -> None:
        self.mic_open = self.use_mic

    def close_mic(self) -> None:
        self.mic_open = self.kept

    def keep_mic(self, keep: bool) -> None:
        self.mic_open = self.kept = keep and self.use_mic

    def start_recording(self) -> None:
        self.recording = True

    def stop_recording(self) -> Clip:
        self.recording = self.full = False
        return Clip(np.full(RECORD_RATE, self.sample, np.int16), RECORD_RATE)

    def close(self) -> None: ...


class FakeAsker:
    """Answers in two pieces, the second one only after go is set."""

    def __init__(self, name: str, answer: str = "Porque **sí**, claro.") -> None:
        self.name, self.reply = name, answer
        self.asked: list[tuple[str, list[Message]]] = []
        self.calls: list[Call] = []
        self.go = threading.Event()
        self.go.set()

    def ask(self, system: str, messages: Sequence[Message], call: Call) -> Iterator[str]:
        self.asked.append((system + call.last, list(messages)))
        self.calls.append(call)
        call.on_stop(self.go.set)
        if self.reply == "broken":
            raise AskError("It is broken.")
        half = len(self.reply) // 2
        yield self.reply[:half]
        assert self.go.wait(5)
        yield self.reply[half:]


class FakeTts:
    def __init__(self) -> None:
        self.said: list[str] = []

    def get(self, text: str, scale: float) -> Clip:
        self.said.append(text)
        return Clip(
            np.zeros(10, np.int16), int(scale * 1000)
        )  # the rate shows which speed was used


Script = Callable[[Pilot, FakeAudio, Database], Awaitable[None]]


QUIET = Config(memory_aids=False)  # so that a FakeAsker is only asked what the test is about


def run(
    tmp_path: Path,
    script: Script,
    tab: str = "2",
    size: tuple[int, int] = (100, 40),
    recordings: Sequence[Recording] = (),
    askers: list | None = None,
    config: Config = QUIET,
) -> None:
    async def go() -> None:
        db, audio = Database(tmp_path / "loro.db"), FakeAudio()
        services = Services(
            db,
            audio,  # type: ignore
            FakeTts(),  # type: ignore
            config,
            tmp_path / "takes",
            Recordings(recordings),
            askers or [],
        )
        app = LoroApp(services, load_units(REPO_DATA), load_words(REPO_DATA))
        async with app.run_test(size=size) as pilot:
            await pilot.pause()
            await press(pilot, tab)
            await script(pilot, audio, db)

    asyncio.run(go())


async def press(pilot: Pilot, *keys: str) -> None:
    for key in keys:
        await pilot.press(key)
        await pilot.app.workers.wait_for_complete()
        await pilot.pause()


def text(pilot: Pilot, selector: str) -> str:
    return str(pilot.app.screen.query_one(selector, Static).content)


LA_CAMA = "la cama"  # the first snippet of the first unit


def takes(db: Database, es: str) -> list[Take]:
    (item_id,) = db.conn.execute("SELECT id FROM item WHERE es = ?", (es,)).fetchone()
    return db.takes(item_id)


def errors(db: Database) -> int:
    return db.conn.execute("SELECT count(*) FROM error").fetchone()[0]


# Listen and repeat (enter opens the first unit)


def test_space_is_slow_and_s_is_normal(tmp_path: Path) -> None:
    async def script(pilot: Pilot, audio: FakeAudio, _db: Database) -> None:
        await press(pilot, "enter", "space", "P")
        assert audio.log == [[1500], [1000]]

    run(tmp_path, script)


def test_record_then_compare_writes_no_error(tmp_path: Path) -> None:
    async def script(pilot: Pilot, audio: FakeAudio, db: Database) -> None:
        await press(pilot, "enter", "c")
        assert "No recording yet" in text(pilot, "#status")
        await press(pilot, "r", "r", "c")
        assert audio.log == [[1500, RECORD_RATE]]
        assert text(pilot, "#takes") == "Takes: ● ○ ○ ○ ○"
        (take,) = takes(db, LA_CAMA)
        assert take.wav.exists()
        assert errors(db) == 0

    run(tmp_path, script)


def test_no_playback_while_recording(tmp_path: Path) -> None:
    async def script(pilot: Pilot, audio: FakeAudio, _db: Database) -> None:
        await press(pilot, "enter", "r", "space", "P")
        assert audio.recording
        assert audio.log == []

    run(tmp_path, script)


def test_c_stops_the_recording_and_compares(tmp_path: Path) -> None:
    async def script(pilot: Pilot, audio: FakeAudio, db: Database) -> None:
        await press(pilot, "enter", "r", "c")
        assert not audio.recording
        assert len(takes(db, LA_CAMA)) == 1
        assert audio.log == [[1500, RECORD_RATE]]

    run(tmp_path, script)


def test_p_plays_only_the_recording_and_shift_c_compares_faster(tmp_path: Path) -> None:
    async def script(pilot: Pilot, audio: FakeAudio, db: Database) -> None:
        await press(pilot, "enter", "m")
        assert "No recording yet" in text(pilot, "#status")
        await press(pilot, "r", "m")  # stops the recording first
        assert not audio.recording
        assert len(takes(db, LA_CAMA)) == 1
        assert audio.log == [[RECORD_RATE]]
        assert text(pilot, "#status") == "Your latest recording."
        await press(pilot, "m", "C", "c")
        assert audio.log[1:] == [[RECORD_RATE], [1000, RECORD_RATE], [1500, RECORD_RATE]]
        await press(pilot, "r", "C")
        assert audio.log[-1] == [1000, RECORD_RATE]
        assert len(takes(db, LA_CAMA)) == 2

    run(tmp_path, script)


def test_c_records_the_end_of_the_word(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(practice, "TAIL_SECONDS", 0.5)  # enough time to look

    async def script(pilot: Pilot, audio: FakeAudio, db: Database) -> None:
        await press(pilot, "enter", "r")
        await pilot.press("c", "c")  # a second c changes nothing
        await pilot.pause(0.1)
        assert audio.recording
        assert "First the reference" in text(pilot, "#status")
        await pilot.app.workers.wait_for_complete()
        assert not audio.recording
        assert audio.log == [[1500, RECORD_RATE]]
        # Moving on during the last moment saves the take and spares the next recording.
        await press(pilot, "r")
        await pilot.press("c", "n", "r")
        await pilot.pause(0.8)
        assert len(takes(db, LA_CAMA)) == 2
        assert audio.recording
        assert text(pilot, "#es") == "la mesa"

    run(tmp_path, script)


def test_a_failed_save_does_not_block_playback(tmp_path: Path) -> None:
    async def script(pilot: Pilot, audio: FakeAudio, db: Database) -> None:
        (tmp_path / "takes").write_text("a file where the folder should be")
        await press(pilot, "enter", "r", "c")
        assert "Could not save" in text(pilot, "#status")
        assert not audio.recording
        assert takes(db, LA_CAMA) == []

    run(tmp_path, script)


def test_recording_stops_by_itself_when_full(tmp_path: Path) -> None:
    async def script(pilot: Pilot, audio: FakeAudio, db: Database) -> None:
        await press(pilot, "enter", "r")
        audio.full = True
        await pilot.pause(0.3)
        assert not audio.recording
        assert len(takes(db, LA_CAMA)) == 1

    run(tmp_path, script)


def test_quiet_take_gets_a_hint(tmp_path: Path) -> None:
    async def script(pilot: Pilot, audio: FakeAudio, _db: Database) -> None:
        audio.sample = 200
        await press(pilot, "enter", "r", "r")
        assert "Very quiet" in text(pilot, "#status")

    run(tmp_path, script)


def test_next_works_untouched_and_ends_at_the_unit_list(tmp_path: Path) -> None:
    async def script(pilot: Pilot, _audio: FakeAudio, db: Database) -> None:
        snippets = load_units(REPO_DATA)[0].snippets
        await press(pilot, "enter")
        for snippet in snippets:
            assert text(pilot, "#es") == snippet.es
            await press(pilot, "n")
        assert isinstance(pilot.app.screen, Home)
        assert errors(db) == 0

    run(tmp_path, script)


def test_leaving_while_recording_saves_to_the_right_item(tmp_path: Path) -> None:
    async def script(pilot: Pilot, audio: FakeAudio, db: Database) -> None:
        await press(pilot, "enter", "r", "n")
        assert text(pilot, "#takes") == "Takes: ○ ○ ○ ○ ○"
        await press(pilot, "r", "escape", "q")
        assert not audio.recording
        assert [len(takes(db, es)) for es in (LA_CAMA, "la mesa")] == [1, 1]

    run(tmp_path, script)


def test_mic_is_open_only_on_this_screen(tmp_path: Path) -> None:
    async def script(pilot: Pilot, audio: FakeAudio, _db: Database) -> None:
        assert not audio.mic_open
        await press(pilot, "enter")
        assert audio.mic_open
        await press(pilot, "q")
        assert isinstance(pilot.app.screen, Home)
        assert not audio.mic_open

    run(tmp_path, script)


def test_sleeping_mic_is_announced(tmp_path: Path) -> None:
    async def script(pilot: Pilot, audio: FakeAudio, _db: Database) -> None:
        audio.awake = False
        await press(pilot, "enter", "r")
        assert "Waking the microphone" in text(pilot, "#status")
        audio.awake = True
        await pilot.pause(0.3)
        assert "Recording" in text(pilot, "#status")

    run(tmp_path, script)


# Sounds and hear the difference


def test_choosing_another_unit(tmp_path: Path) -> None:
    async def script(pilot: Pilot, _audio: FakeAudio, _db: Database) -> None:
        await press(pilot, "down", "down", "down")
        assert text(pilot, "#detail").startswith("Rolled rr")
        await press(pilot, "enter")
        assert text(pilot, "#es") == "el perro"

    run(tmp_path, script)


def test_record_and_compare_in_hear_the_difference(tmp_path: Path) -> None:
    async def script(pilot: Pilot, audio: FakeAudio, db: Database) -> None:
        await press(pilot, "c", "r", "c")
        assert not audio.recording
        assert "Answer first" in text(pilot, "#status")
        screen = pilot.app.screen
        assert isinstance(screen, HearDifference)
        pair, target = screen.quiz.pair, screen.quiz.target
        await press(pilot, str(target), "r", "c")
        assert audio.log[-1] == [1000, RECORD_RATE]  # reference at normal speed, then the take
        await press(pilot, "m")
        assert audio.log[-1] == [RECORD_RATE]
        # The other version keeps its own takes.
        await press(pilot, str(3 - target))
        assert text(pilot, "#sentence") == pair.spoken(screen.quiz.word(3 - target))
        assert screen.quiz.word(3 - target).es in text(pilot, "#status")
        assert text(pilot, "#takes") == "Takes: ○ ○ ○ ○ ○"
        await press(pilot, "r", "n")
        assert not audio.recording
        assert text(pilot, "#takes") == ""
        (first, second) = db.items_for([pair.phrase(pair.a), pair.phrase(pair.b)])
        assert [len(db.takes(i.id)) for i in (first, second)] == [1, 1]
        assert db.pair_accuracy()[pair.contrast] == (1, 1)
        assert errors(db) == 0
        await press(pilot, "q")
        assert isinstance(pilot.app.screen, Home)

    run(tmp_path, script)


def test_hear_the_difference(tmp_path: Path) -> None:
    async def script(pilot: Pilot, audio: FakeAudio, db: Database) -> None:
        await press(pilot, "down", "c")
        screen = pilot.app.screen
        assert isinstance(screen, HearDifference)
        assert audio.log == [[1000]]  # the question plays by itself, at normal speed
        assert "___" in text(pilot, "#sentence")
        await press(pilot, "P")
        assert audio.log[-1] == [1500]
        wrong = 3 - screen.quiz.target
        await press(pilot, str(wrong))
        assert "Not quite" in text(pilot, "#status")
        assert "___" not in text(pilot, "#sentence")
        await press(pilot, str(screen.quiz.target))  # now only plays the word
        assert db.pair_accuracy() == {"s/θ": (0, 1)}
        await press(pilot, "n", str(screen.quiz.target))
        assert "This round: 0/1" not in text(pilot, "#score")
        await press(pilot, "escape", "q")
        assert "s/θ" in text(pilot, "#detail")
        assert db.pair_accuracy()["s/θ"][1] == 2
        assert f"{db.pair_accuracy()['s/θ'][0]}/2 right" in text(pilot, "#detail")

    run(tmp_path, script)


# Review


async def answer(pilot: Pilot, typed: str) -> None:
    pilot.app.screen.query_one(Input).value = typed
    await press(pilot, "enter")


def test_review_from_new_word_to_typed_answer(tmp_path: Path) -> None:
    async def script(pilot: Pilot, audio: FakeAudio, db: Database) -> None:
        await press(pilot, "3")
        assert "0  new words today" in str(pilot.app.screen.query_one(ReviewStart).content)
        await press(pilot, "enter")
        screen = pilot.app.screen
        assert isinstance(screen, Review)
        assert text(pilot, "#prompt") == "el hombre"
        assert audio.log == [[1500]]
        await press(pilot, "3")  # cannot grade before seeing the answer
        assert screen.phase == "ask"
        await press(pilot, "enter")
        assert "der Mann" in text(pilot, "#reveal")
        await press(pilot, "4")  # easy: the word is done, its typed card unlocks
        # Never the same word twice in a row, so another word comes first.
        assert screen.question
        assert screen.question.word.es != "el hombre"
        while screen.question.kind != "produce":
            await press(pilot, "enter", "4")
        assert text(pilot, "#prompt").startswith("der Mann")
        await answer(pilot, "")
        assert "Nothing typed" in text(pilot, "#status")
        await answer(pilot, "la hombre")
        assert "article" in text(pilot, "#status")
        row = db.conn.execute("SELECT source, category, expected, actual FROM error").fetchall()
        assert row == [("produce", "article", "el hombre", "la hombre")]
        await press(pilot, "s")  # practise saying it, then come back
        assert text(pilot, "#es") == "el hombre"
        await press(pilot, "q")  # back to the answer
        assert pilot.app.screen is screen
        assert screen.phase == "answered"
        await press(pilot, "s", "n")  # n goes straight to the next question
        assert pilot.app.screen is screen
        assert screen.phase == "ask"
        await press(pilot, "escape", "q")
        assert isinstance(pilot.app.screen, Home)

    run(tmp_path, script)


def test_more_new_words_and_n_as_good(tmp_path: Path) -> None:
    async def script(pilot: Pilot, _audio: FakeAudio, db: Database) -> None:
        await press(pilot, "3", "enter")
        screen = pilot.app.screen
        assert isinstance(screen, Review)
        started = "SELECT count(*) FROM card WHERE kind = 'recognise'"
        for _ in range(60):
            if screen.session.counts()[1] == 0:
                break
            if screen.recognising:
                await press(pilot, "enter", "n")
            else:
                assert screen.question
                await answer(pilot, screen.question.word.es)
                await press(pilot, "n")
        assert db.conn.execute(started).fetchone()[0] == 8
        assert db.conn.execute("SELECT min(rating), max(rating) FROM review").fetchone() == (3, 3)
        while screen.recognising:  # + must also work while typing
            await press(pilot, "enter", "n")
        await press(pilot, "plus")
        assert pilot.app.screen.query_one(Input).value == ""
        assert "5 more new words today" in text(pilot, "#status")
        assert screen.question
        await answer(pilot, screen.question.word.es)
        await press(pilot, "n")
        assert screen.question
        assert screen.question.card is None

    run(tmp_path, script)


def test_letters_reach_the_answer_field(tmp_path: Path) -> None:
    async def script(pilot: Pilot, audio: FakeAudio, _db: Database) -> None:
        await press(pilot, "3", "enter")
        screen = pilot.app.screen
        assert isinstance(screen, Review)
        assert screen.question
        while screen.question.kind != "produce":
            await press(pilot, "enter", "4")
        before = len(audio.log)
        await press(pilot, "q", "s", "n", "x", "1", "space", "alt+n", "alt+question_mark")
        assert pilot.app.screen.query_one(Input).value == "qsnx1 ñ¿"
        assert pilot.app.screen is screen
        assert len(audio.log) == before

    run(tmp_path, script)


# Dictation, Errors and Today


def study(pilot: Pilot) -> Study:
    app = pilot.app
    assert isinstance(app, LoroApp)
    return app.study


def learn(pilot: Pilot, count: int) -> None:
    """Start some words and type each one right."""
    session = study(pilot).review()
    for _ in range(2 * count):
        q = session.next()
        assert q
        if q.kind == "recognise":
            session.rate(q, 3, 0)
        else:
            session.answer(q, q.word.es, 0)


def test_dictation(tmp_path: Path) -> None:
    async def script(pilot: Pilot, audio: FakeAudio, db: Database) -> None:
        await press(pilot, "4", "enter")
        assert "Learn a few words" in text(pilot, "#prompt")
        await press(pilot, "escape", "q")
        learn(pilot, 4)
        await press(pilot, "enter")
        screen = pilot.app.screen
        assert isinstance(screen, Dictation)
        assert screen.question
        word = screen.question.word
        assert word.es not in text(pilot, "#prompt")  # audio only
        assert audio.log == [[1500]]
        await press(pilot, "ctrl+space", "ctrl+s", "s", "space")
        assert audio.log == [[1500], [1500], [1000]]
        assert screen.query_one(Input).value == "s "
        await answer(pilot, "xyz")
        assert "different word" in text(pilot, "#status")
        assert word.de in text(pilot, "#reveal")
        assert db.mistakes()[0].source == "dictate"
        await press(pilot, "P", "s")
        assert text(pilot, "#es") == word.es
        await press(pilot, "n")
        assert pilot.app.screen is screen
        assert screen.phase == "ask"
        assert screen.done == 1

    run(tmp_path, script)


def test_a_new_word_in_dictation_shows_its_spelling_but_is_no_mistake(tmp_path: Path) -> None:
    async def script(pilot: Pilot, _audio: FakeAudio, db: Database) -> None:
        learn(pilot, 4)
        await press(pilot, "4", "enter")
        screen = pilot.app.screen
        assert isinstance(screen, Dictation)
        word = next(w for w in study(pilot).words if w.es == "hola")
        screen.question = Question(word, db.item_ids()["hola"], "dictate", None, True, word.example)
        assert "viejo" not in db.started_words()
        await answer(pilot, "hola biejo amigo")
        assert "hola biejo amigo" in text(pilot, "#reveal")
        assert word.example.es in text(pilot, "#reveal")
        assert "New words do not count." in text(pilot, "#status")
        assert screen.query_one("#status").has_class("good")
        assert db.mistakes() == []

    run(tmp_path, script)


def test_errors_are_grouped_and_practised(tmp_path: Path) -> None:
    async def script(pilot: Pilot, _audio: FakeAudio, db: Database) -> None:
        await press(pilot, "5", "enter")
        assert isinstance(pilot.app.screen, Home)
        assert "No mistakes yet" in text(pilot, "#mistakes")
        learn(pilot, 6)
        session = study(pilot).drill([db.item_ids()["el hombre"]])
        q = session.next()
        assert q
        session.answer(q, "la hombre", 0)
        await press(pilot, "1", "5")
        assert "1 to fix, 0 fixed" in text(pilot, "#mistakes")
        assert "la hombre" in text(pilot, "#mistakes")
        await press(pilot, "enter")
        screen = pilot.app.screen
        assert isinstance(screen, Review)
        assert text(pilot, "#prompt").startswith("der Mann")
        await answer(pilot, "el hombre")
        await press(pilot, "n")
        assert text(pilot, "#prompt") == "All done."
        await press(pilot, "escape", "q", "enter")
        await answer(pilot, "el hombre")
        await press(pilot, "n", "escape", "q")
        assert "0 to fix, 1 fixed" in text(pilot, "#mistakes")

    run(tmp_path, script)


async def one_question(pilot: Pilot) -> None:
    """Answer whatever is on the screen and go on."""
    screen = pilot.app.screen
    if isinstance(screen, Dictation) or (isinstance(screen, Review) and not screen.recognising):
        assert screen.question
        await answer(pilot, screen.question.expected)
    elif isinstance(screen, GrammarScreen):
        if screen.phase == "lesson":
            await press(pilot, "enter")
        assert screen.exercise
        await answer(pilot, screen.exercise.expected)
    elif isinstance(screen, HearDifference):
        await press(pilot, "1")
    elif isinstance(screen, Review):
        await press(pilot, "enter")
    await press(pilot, "n")


async def leave_a_third(pilot: Pilot) -> int:
    """Of every kind, so that the rest of the day does not take long. Returns how many."""
    left = 0
    for step in [p.step for p in study(pilot).plan()]:
        third = -(-step.exercises // 3)
        study(pilot).save_step(step, step.exercises - third)
        left += third
    await press(pilot, "1")
    return left


def test_today_continues_later(tmp_path: Path) -> None:
    async def first(pilot: Pilot, audio: FakeAudio, _db: Database) -> None:
        assert "Today, 46 exercises" in text(pilot, "Today")
        await press(pilot, "enter")
        started = pilot.app.screen
        assert audio.mic_open
        await press(pilot, "escape", "q")  # stop early
        assert isinstance(pilot.app.screen, Home)
        assert not audio.mic_open
        assert "go on" not in text(pilot, "Today")  # nothing was answered yet
        await press(pilot, "enter")  # the same kind goes on
        assert type(pilot.app.screen) is type(started)
        assert pilot.app.screen.sub_title == "Today, 46 left"
        await one_question(pilot)
        await press(pilot, "escape", "q")
        assert "1 of " in text(pilot, "Today")

    async def second(pilot: Pilot, _audio: FakeAudio, _db: Database) -> None:
        assert "1 of " in text(pilot, "Today")
        await press(pilot, "enter")
        assert pilot.app.screen.sub_title == "Today, 45 left"

    run(tmp_path, first, tab="1")
    run(tmp_path, second, tab="1")


@pytest.mark.parametrize("known", [0, 4, 10])
def test_today_mixes_everything(tmp_path: Path, known: int) -> None:
    async def script(pilot: Pilot, audio: FakeAudio, _db: Database) -> None:
        learn(pilot, known)
        left = await leave_a_third(pilot)
        turns, words, shown = [], [], []
        await press(pilot, "enter")
        assert pilot.app.screen.sub_title == f"Today, {left} left"
        while not isinstance(screen := pilot.app.screen, Home):
            assert audio.mic_open
            if not turns or turns[-1] != type(screen):
                turns.append(type(screen))
            if isinstance(screen, ListenRepeat):
                words.append(text(pilot, "#es"))
            shown.append(int((screen.sub_title or "").split()[1]))
            await one_question(pilot)
            assert len(turns) < 100
        assert shown == list(range(left, 0, -1))  # after every answer, also within a turn
        assert set(turns) == {ListenRepeat, Review, HearDifference, Dictation, GrammarScreen}
        assert len(turns) > 5
        assert len(set(words)) == len(words) == 2  # each turn has another word
        assert not audio.mic_open
        assert "Done for today" in text(pilot, "Today")
        assert "new words" in text(pilot, "Today")
        assert "Extra" not in text(pilot, "Today")
        await press(pilot, "enter")  # goes on without an end
        turns = []
        for number in range(25):
            screen = pilot.app.screen
            assert screen.sub_title == f"Today, {number} extra"
            turns.append(type(screen))
            await one_question(pilot)
        assert len(set(turns)) >= 4
        assert all(len(set(turns[i : i + 3])) > 1 for i in range(len(turns) - 2))
        await press(pilot, "escape", "q")
        assert "Done for today" in text(pilot, "Today")
        assert "Extra exercises today: 25" in text(pilot, "Today")

    run(tmp_path, script)


def today_line(pilot: Pilot, title: str) -> str:
    return next(x for x in text(pilot, "Today").splitlines() if x[5:].startswith(title))


def marked(pilot: Pilot) -> str:
    """The kind with the pointer."""
    lines = [x for x in text(pilot, "Today").splitlines() if x.startswith("  ▶")]
    assert len(lines) <= 1
    return lines[0][5:27].strip() if lines else ""


async def click_today(pilot: Pilot, title: str) -> None:
    today = pilot.app.screen.query_one("Today")
    y = text(pilot, "Today").splitlines().index(today_line(pilot, title))
    await pilot.click("Today", offset=(today.styles.padding.left + 8, today.styles.padding.top + y))
    await pilot.pause()


def planned(name: str) -> int:
    return next(s.exercises for s in STEPS if s.name == name)


def progress(pilot: Pilot, name: str) -> tuple[int, str]:
    return next((p.answered, p.state) for p in study(pilot).plan() if p.step.name == name)


def test_a_kind_can_be_skipped_and_taken_back(tmp_path: Path) -> None:
    async def script(pilot: Pilot, _audio: FakeAudio, _db: Database) -> None:
        learn(pilot, 4)
        review = next(s for s in STEPS if s.name == "review")
        study(pilot).save_step(review, 3)
        await click_today(pilot, "Review")
        assert marked(pilot) == "Review"
        await press(pilot, "s")
        assert today_line(pilot, "Review").endswith("skipped")
        assert marked(pilot) not in ("", "Review")
        await click_today(pilot, "Review")
        assert progress(pilot, "review") == (3, "")
        assert marked(pilot) == "Review"
        await press(pilot, "s", "s")  # s alone skips the next one, too
        assert sum(p.state == "skipped" for p in study(pilot).plan()) == 2
        while marked(pilot) != "Review":
            await press(pilot, "down")
        assert "take this back" in text(pilot, "Today")
        await press(pilot, "s")
        assert progress(pilot, "review") == (3, "")
        await press(pilot, "s")
        while marked(pilot) != "Review":
            await press(pilot, "up")
        await press(pilot, "enter")
        assert isinstance(pilot.app.screen, Review)
        assert progress(pilot, "review") == (3, "")

    run(tmp_path, script, tab="1")


def test_all_skipped_and_one_taken_back(tmp_path: Path) -> None:
    async def script(pilot: Pilot, _audio: FakeAudio, _db: Database) -> None:
        learn(pilot, 4)
        await press(pilot, "1", *"s" * len(study(pilot).plan()))
        assert all(p.state == "skipped" for p in study(pilot).plan())
        assert marked(pilot) == ""
        assert "Done for today" in text(pilot, "Today")
        await press(pilot, "s")  # nothing is marked
        await click_today(pilot, "Grammar")
        assert progress(pilot, "grammar") == (0, "")
        await press(pilot, "n")
        assert isinstance(pilot.app.screen, GrammarScreen)
        assert pilot.app.screen.sub_title == f"Today, {planned('grammar')} left"

    run(tmp_path, script, tab="1")


@pytest.mark.parametrize("key", ["enter", "n"])
def test_today_starts_with_what_was_chosen(tmp_path: Path, key: str) -> None:
    async def script(pilot: Pilot, _audio: FakeAudio, _db: Database) -> None:
        learn(pilot, 4)
        await press(pilot, "1")
        seen = []
        for _ in study(pilot).plan():
            await press(pilot, "j")
            seen.append(marked(pilot))
        assert len(set(seen)) == len(study(pilot).plan())
        await press(pilot, "k", "up", "down", "j")
        assert marked(pilot) == seen[-1]
        while marked(pilot) != "Dictation":
            await press(pilot, "down")
        await press(pilot, key)
        assert isinstance(pilot.app.screen, Dictation)
        for _ in range(next(s.in_a_row for s in STEPS if s.name == "dictation")):
            await one_question(pilot)
        assert not isinstance(pilot.app.screen, Dictation | Home)  # the plan goes on

    run(tmp_path, script, tab="1")


def test_a_kind_that_is_done_gives_an_extra_turn(tmp_path: Path) -> None:
    async def first(pilot: Pilot, _audio: FakeAudio, _db: Database) -> None:
        learn(pilot, 4)
        hear = next(s for s in STEPS if s.name == "hear")
        study(pilot).save_step(hear, hear.exercises)
        await press(pilot, "1")
        await click_today(pilot, "Hear the difference")
        assert "Press Enter for extra exercises: Hear the difference." in text(pilot, "Today")
        await press(pilot, "s")  # nothing to skip
        assert progress(pilot, "hear") == (hear.exercises, "done")
        await press(pilot, "enter")
        assert isinstance(pilot.app.screen, HearDifference)
        assert pilot.app.screen.sub_title == "Today, 0 extra"

    async def second(pilot: Pilot, _audio: FakeAudio, _db: Database) -> None:
        await press(pilot, "c")  # the same one, although it is not in the plan any more
        assert isinstance(pilot.app.screen, HearDifference)
        assert pilot.app.screen.sub_title == "Today, 0 extra"
        await one_question(pilot)
        assert not isinstance(pilot.app.screen, HearDifference | Home)
        assert (pilot.app.screen.sub_title or "").endswith(" left")  # the plan goes on

    run(tmp_path, first, tab="1")
    run(tmp_path, second, tab="1")


def test_what_has_nothing_to_ask_can_not_be_chosen(tmp_path: Path) -> None:
    async def script(pilot: Pilot, _audio: FakeAudio, _db: Database) -> None:
        pilot.app.services.audio.use_mic = False  # type: ignore
        await press(pilot, "2", "1")
        seen = set()
        for _ in range(2 * len(STEPS)):
            await press(pilot, "down")
            seen.add(marked(pilot))
        assert seen == {"Review", "Grammar", "Hear the difference"}
        before = marked(pilot)
        await click_today(pilot, "Listen and repeat")
        await click_today(pilot, "Dictation")  # no word was learnt yet
        assert marked(pilot) == before

    run(tmp_path, script, tab="1")


def test_exercises_from_other_tabs_count_for_today(tmp_path: Path) -> None:
    async def script(pilot: Pilot, _audio: FakeAudio, db: Database) -> None:
        def done(kind: str) -> int:
            return next(p.answered for p in study(pilot).plan() if p.step.name == kind)

        learn(pilot, 4)
        await press(pilot, "3", "enter")
        await one_question(pilot)
        assert done("review") == 1
        await press(pilot, "escape", "q", "2", "enter")  # listen and repeat
        await press(pilot, "n", "n")
        assert done("listen") == 2
        await press(pilot, "h", "n")  # the same again
        assert done("listen") == 2
        await press(pilot, "n", "n", "n", "q", "c", "n")  # hear the difference, without an answer
        assert (done("listen"), done("hear")) == (5, 0)
        await press(pilot, "1", "n", "q")
        assert done("hear") == 1
        item = db.item_ids()["el hombre"]
        session = study(pilot).drill([item])
        for _ in range(2):
            question = session.next()
            assert question
            session.answer(question, "la hombre", 0)
        await press(pilot, "5", "enter")
        await one_question(pilot)
        assert (done("mistakes"), done("review")) == (1, 1)
        await press(pilot, "escape", "q", "1")
        assert "1 of 24" in text(pilot, "Today")
        assert "Extra exercises today: 1" in text(pilot, "Today")

    run(tmp_path, script)


def test_a_verb_that_is_the_same_in_german_is_named(tmp_path: Path) -> None:
    async def script(pilot: Pilot, _audio: FakeAudio, db: Database) -> None:
        grammar = study(pilot).grammar_data
        rule = next(r for r in grammar.rules if r.id == "persons")
        verb = grammar.verbs["estudiar"]
        sentence = next(s for s in verb.sentences if s.phrase.es == "Estudio español.")
        exercise = make(rule, "translate", sentence, verb, random.Random(0), ())
        now = datetime.now(UTC)
        db.add_rule("persons", now, srs.new_card(now).state_json)
        screen = GrammarScreen(pilot.app.services, study(pilot).grammar(rule="persons"))  # type: ignore
        screen.first = exercise
        await pilot.app.push_screen(screen)
        await pilot.pause()
        await answer(pilot, "Yo aprendo español")
        shown = "Almost: aprender is the same in German, but here it is estudiar."
        assert shown in text(pilot, "#status")
        assert not screen.query_one("#status").has_class("bad")

    run(tmp_path, script)


def test_the_other_order_of_a_question_can_be_heard(tmp_path: Path) -> None:
    async def script(pilot: Pilot, _audio: FakeAudio, db: Database) -> None:
        grammar = study(pilot).grammar_data
        rule = next(r for r in grammar.rules if r.id == "ser")
        verb = grammar.verbs["ser"]
        sentence = next(s for s in verb.sentences if s.phrase.es == "¿Eres de aquí?")
        now = datetime.now(UTC)
        db.add_rule("ser", now, srs.new_card(now).state_json)
        screen = GrammarScreen(pilot.app.services, study(pilot).grammar(rule="ser"))  # type: ignore
        screen.first = make(rule, "translate", sentence, verb, random.Random(0), ())
        await pilot.app.push_screen(screen)
        await pilot.pause()
        await answer(pilot, "Eres tú de aquí?")
        shown = text(pilot, "#reveal")
        assert "Correct: ¿Eres tú de aquí?" in shown
        assert "Also right:\n¿Tú eres de aquí?" in shown
        await click(pilot, "¿Tú eres de aquí?")
        assert pilot.app.services.tts.said[-1] == "¿Tú eres de aquí?"  # type: ignore

        await press(pilot, "n")
        screen.exercise = make(rule, "translate", sentence, verb, random.Random(0), ())
        await answer(pilot, "Eres de aquí?")
        shown = text(pilot, "#reveal")
        assert "Also right, to stress who:\n¿Eres tú de aquí?" in shown
        assert "¿Tú eres de aquí?" in shown

    run(tmp_path, script)


def test_a_subject_before_the_verb_of_a_question_is_told(tmp_path: Path) -> None:
    async def script(pilot: Pilot, _audio: FakeAudio, db: Database) -> None:
        grammar = study(pilot).grammar_data
        rule = next(r for r in grammar.rules if r.id == "persons")
        verb = grammar.verbs["trabajar"]
        sentence = next(s for s in verb.sentences if s.phrase.es == "¿Por qué trabajas aquí?")
        now = datetime.now(UTC)
        db.add_rule("persons", now, srs.new_card(now).state_json)
        screen = GrammarScreen(pilot.app.services, study(pilot).grammar(rule="persons"))  # type: ignore
        screen.first = make(rule, "translate", sentence, verb, random.Random(0), ())
        await pilot.app.push_screen(screen)
        await pilot.pause()
        await answer(pilot, "Por qué tú trabajas aquí?")
        told = "After a question word, the subject comes after the verb: "
        assert f"{told}¿Por qué trabajas tú aquí?" in text(pilot, "#status")
        assert not screen.query_one("#status").has_class("bad")
        await press(pilot, "escape", "q")

        es = "¿Dónde compras pan?"
        study(pilot).add_sentence(Draft(es, "Wo kaufst du Brot?", "Where do you buy bread?", ""))
        review = Review(pilot.app.services, study(pilot).drill([db.item_ids()[es]]))  # type: ignore
        await pilot.app.push_screen(review)
        await pilot.pause()
        await answer(pilot, "Dónde tú compras pan")
        assert f"{told}¿Dónde compras tú pan?" in text(pilot, "#status")
        assert review.query_one("#status").has_class("bad")
        mistakes = {(m.es, m.category) for m in db.mistakes()}
        assert mistakes == {("trabajar", "small_word"), (es, "small_word")}

    run(tmp_path, script)


def test_a_missing_space_is_visible_in_dictation() -> None:
    shown = comparison("Esa mujer es mi jefa.", "Esa mujeres mi jefa.", Result.SPELLING).plain
    assert shown == "You:     Esa mujeres mi jefa.\nCorrect: Esa mujer␣es mi jefa."


def test_example_sentences_can_be_heard_and_practised_in_review(tmp_path: Path) -> None:
    async def script(pilot: Pilot, audio: FakeAudio, db: Database) -> None:
        tts = pilot.app.services.tts  # type: ignore
        example = next(w.example for w in study(pilot).words if w.es == "el hombre")
        sentence = example.es
        await press(pilot, "3", "enter", "enter", "x")
        assert tts.said[-1] == sentence
        assert "(x plays it, X at another speed)" in text(pilot, "#reveal")
        await press(pilot, "X")
        assert (tts.said[-1], audio.log[-1]) == (sentence, [1000])
        await press(pilot, "s", "X")
        assert (tts.said[-1], audio.log[-1]) == (sentence, [1000])
        assert text(pilot, "#es") == "el hombre"
        await press(pilot, "x")
        assert text(pilot, "#es") == sentence
        assert example.de in text(pilot, "#gloss")
        assert tts.said[-1] == sentence
        await press(pilot, "r", "c")
        assert len(takes(db, sentence)) == 1
        assert tts.said[-1] == sentence
        await press(pilot, "r", "x")  # a running recording stays with the sentence
        assert not audio.recording
        assert len(takes(db, sentence)) == 2
        assert text(pilot, "#es") == "el hombre"
        assert text(pilot, "#takes") == "Takes: ○ ○ ○ ○ ○"

    run(tmp_path, script)


def test_sound_snippets_have_no_example_key(tmp_path: Path) -> None:
    async def script(pilot: Pilot, _audio: FakeAudio, db: Database) -> None:
        await press(pilot, "enter")
        for _ in load_units(REPO_DATA)[0].snippets:
            shown = text(pilot, "#es")
            await press(pilot, "x")
            in_deck = shown in db.item_ids()
            assert (text(pilot, "#es") != shown) is in_deck
            await press(pilot, "n")

    run(tmp_path, script)


def test_new_words_can_be_practised_at_once(tmp_path: Path) -> None:
    async def script(pilot: Pilot, audio: FakeAudio, db: Database) -> None:
        await press(pilot, "3", "enter")
        screen = pilot.app.screen
        assert isinstance(screen, Review)
        assert "s practises" in text(pilot, "#status")
        await press(pilot, "s")
        assert isinstance(pilot.app.screen, ListenRepeat)
        assert text(pilot, "#es") == "el hombre"
        await press(pilot, "r", "c")
        assert len(takes(db, "el hombre")) == 1
        await press(pilot, "n")  # back to rate it, with the meaning shown
        assert pilot.app.screen is screen
        assert screen.phase == "grade"
        assert "der Mann" in text(pilot, "#reveal")
        await press(pilot, "s", "q", "3")
        assert screen.phase == "ask"
        # s is a letter while typing, and must not give away the meaning of a known word
        while screen.question and screen.question.kind != "produce":
            await press(pilot, "enter", "3")
        await press(pilot, "s")
        assert pilot.app.screen is screen
        assert screen.query_one(Input).value == "s"
        await press(pilot, "enter", "s")
        assert isinstance(pilot.app.screen, ListenRepeat)

    run(tmp_path, script)


def test_s_does_not_give_away_a_known_word(tmp_path: Path) -> None:
    async def script(pilot: Pilot, _audio: FakeAudio, db: Database) -> None:
        learn(pilot, 1)
        await press(pilot, "3", "enter")
        screen = pilot.app.screen
        assert isinstance(screen, Review)
        card = db.cards(("recognise",))[0]
        word = next(w for w in study(pilot).words if w.es == db.item(card.item_id).es)
        screen.session.next = lambda: Question(  # type: ignore
            word, card.item_id, "recognise", card
        )
        screen.ask()
        await press(pilot, "s")
        assert pilot.app.screen is screen
        assert screen.phase == "ask"

    run(tmp_path, script)


def test_no_mic_mode(tmp_path: Path) -> None:
    async def script(pilot: Pilot, audio: FakeAudio, _db: Database) -> None:
        learn(pilot, 4)
        await press(pilot, "M")
        assert pilot.app.screen.sub_title == "no microphone"
        assert "Today, 42 exercises" in text(pilot, "Today")
        assert "needs the microphone" in text(pilot, "Today")
        # Listening still works, without recording
        await press(pilot, "2", "enter", "space", "r", "c")
        assert audio.log == [[1500]]
        assert not audio.recording
        assert text(pilot, "#takes") == ""
        await press(pilot, "q", "c", "1")
        assert "records" not in text(pilot, "#status")

    run(tmp_path, script, tab="1")


@pytest.mark.parametrize("known", [4, 7, 10])
def test_today_without_a_microphone(tmp_path: Path, known: int) -> None:
    async def script(pilot: Pilot, audio: FakeAudio, _db: Database) -> None:
        learn(pilot, known)
        await leave_a_third(pilot)
        await press(pilot, "M", "enter")
        kinds = set()
        while not isinstance(screen := pilot.app.screen, Home):
            assert not audio.mic_open
            kinds.add(type(screen))
            await one_question(pilot)
        assert kinds == {Review, HearDifference, Dictation, GrammarScreen}
        assert "except for what needs the microphone" in text(pilot, "Today")
        await press(pilot, "M")  # the rest of the plan is still there
        assert "with: Listen and repeat" in text(pilot, "Today")

    run(tmp_path, script)


def test_grammar_lesson_exercise_and_mistake(tmp_path: Path) -> None:
    async def script(pilot: Pilot, audio: FakeAudio, db: Database) -> None:
        tts = pilot.app.services.tts  # type: ignore
        assert "The ending says who" in str(
            pilot.app.screen.query_one("#rules", OptionList).get_option_at_index(1).prompt
        )
        await press(pilot, "enter")
        screen = pilot.app.screen
        assert isinstance(screen, GrammarScreen)
        assert screen.phase == "lesson"
        assert "hablamos" in text(pilot, "#reveal")
        await press(pilot, "space")
        assert tts.said == ["Hablo español.", "¿Hablas español?", "Ana habla español."]
        await press(pilot, "enter")
        ex = screen.exercise
        assert ex
        assert "___" in text(pilot, "#prompt")
        await press(pilot, "ctrl+k")
        assert "drop -ar" in text(pilot, "#reveal")
        await press(pilot, "ctrl+k")
        assert text(pilot, "#reveal") == ""
        await answer(pilot, ex.sentence.verb)  # the infinitive
        assert "Not the right verb form" in text(pilot, "#status")
        assert "is the basic form" in text(pilot, "#reveal")
        assert "▶" in text(pilot, "#reveal")
        assert tts.said[-1] == ex.phrase.es
        new = [w.es for w in screen.session.new_words(ex)]
        assert ex.sentence.verb in new
        assert set(new) <= set(study(pilot).met_words())  # what the card says is true
        assert "New words, they come next" in text(pilot, "#reveal")
        assert all(f"{es} = " in text(pilot, "#reveal") for es in new)
        for es in new:
            db.refuse_word(es, datetime.now(UTC))
        assert screen.session.new_words(ex) == []
        await press(pilot, "s")
        assert isinstance(pilot.app.screen, ListenRepeat)
        await press(pilot, "n")  # goes on to the next exercise
        assert screen.phase == "ask"
        assert screen.exercise
        await answer(pilot, screen.exercise.expected)
        assert "Right" in text(pilot, "#status")
        await press(pilot, "plus")  # the next rule at once
        assert screen.phase == "lesson"
        await press(pilot, "q", "5")
        assert "Conjugation  1" in str(
            pilot.app.screen.query_one("#groups", OptionList).get_option_at_index(0).prompt
        )
        await press(pilot, "enter")
        assert isinstance(pilot.app.screen, GrammarScreen)

    run(tmp_path, script, tab="6")


def bar(pilot: Pilot, lines: int) -> list[str]:
    """The last lines of the screen."""
    strips = pilot.app.screen._compositor.render_strips()
    return ["".join(segment.text for segment in strip) for strip in strips[-lines:]]


def test_tall_terminals_get_two_lines_of_keys(tmp_path: Path) -> None:
    async def script(pilot: Pilot, _audio: FakeAudio, db: Database) -> None:
        await press(pilot, "enter")
        first, second = bar(pilot, 2)
        assert "p/P play" in first
        assert "q back" in second
        await pilot.resize_terminal(100, 30)
        await pilot.pause()
        above, only = bar(pilot, 2)
        assert "p/P play" in only
        assert "q back" in only
        assert "play" not in above
        await pilot.resize_terminal(50, 45)
        await pilot.pause()
        await press(pilot, "q", "3", "enter", "enter")  # a card with an answer
        first, second = bar(pilot, 2)
        assert "rate" in first
        assert "q back" in second
        card = pilot.app.screen.query_one("#card")
        assert card.region.bottom <= 43
        screen, words = pilot.app.screen, {w.es: w for w in study(pilot).words}
        assert isinstance(screen, Review)
        question = Question(words["tener"], db.item_ids()["tener"], "recognise", None)
        screen.session.next = lambda: question  # type: ignore
        for width in (50, 42, 30):
            await pilot.resize_terminal(width, 45)
            screen.ask()
            await press(pilot, "enter")
            assert "tengo" in text(pilot, "#reveal")

    run(tmp_path, script, size=(50, 45))


def test_a_note_says_when_there_are_too_few_words(tmp_path: Path) -> None:
    async def script(pilot: Pilot, _audio: FakeAudio, _db: Database) -> None:
        await press(pilot, "enter")
        screen = pilot.app.screen
        assert isinstance(screen, Review)
        for _ in range(8):
            assert "Too few" not in text(pilot, "#status")
            await press(pilot, "enter", "3")
        assert "only 7 others since. Press + for new ones." in text(pilot, "#status")
        assert screen.query_one("#status").size.height == 2

    run(tmp_path, script, tab="3")


def test_verb_cards_use_the_whole_screen_before_they_scroll(tmp_path: Path) -> None:
    async def script(pilot: Pilot, _audio: FakeAudio, db: Database) -> None:
        words = {w.es: w for w in study(pilot).words}
        await press(pilot, "enter")
        screen = pilot.app.screen
        assert isinstance(screen, Review)
        card = screen.query_one("#card")

        async def show(es: str) -> str:
            question = Question(words[es], db.item_ids()[es], "recognise", None)
            screen.session.next = lambda: question  # type: ignore
            screen.ask()
            await press(pilot, "enter")
            return text(pilot, "#reveal")

        shown = await show("tener")
        assert card.max_scroll_y == 0
        assert card.outer_size.width > 120
        assert "e → ie" in shown
        await show("el hombre")  # a short one stays narrow
        assert card.outer_size.width == 84
        await show("tener")
        await pilot.resize_terminal(80, 24)
        await pilot.pause()
        assert card.outer_size.width == 80
        assert card.max_scroll_y > 0
        await pilot.resize_terminal(135, 35)
        await pilot.pause()
        assert card.max_scroll_y == 0

    run(tmp_path, script, tab="3", size=(135, 35))


def test_verb_cards_show_the_conjugation_and_scroll(tmp_path: Path) -> None:
    async def script(pilot: Pilot, _audio: FakeAudio, db: Database) -> None:
        word = next(w for w in study(pilot).words if w.es == "tener")
        await press(pilot, "3", "enter")
        screen = pilot.app.screen
        assert isinstance(screen, Review)
        screen.session.next = lambda: Question(  # type: ignore
            word, db.item_ids()["tener"], "recognise", None
        )
        screen.ask()
        await press(pilot, "enter")
        shown = text(pilot, "#reveal")
        for part in ("tenéis", "e → ie", "yo is special", "¿Tienes tiempo?"):
            assert part in shown
        card, status = screen.query_one("#card"), screen.query_one("#status")
        assert card.max_scroll_y > 0
        assert card.scroll_y == 0
        for _ in range(100):  # the scroll bar takes its room a moment later
            if status.region.width == card.content_region.width - 2:
                break
            await pilot.pause(0.01)
        assert status.region.width == card.content_region.width - 2
        before = status.region
        await press(pilot, "down", "pagedown")
        assert card.scroll_y == 18
        assert status.region == before  # stays in place
        await press(pilot, "3")
        assert card.scroll_y == 0

    run(tmp_path, script, size=(80, 24))


def test_add_a_sentence_in_the_middle_of_a_review(tmp_path: Path) -> None:
    asker = FakeAsker("llama.cpp")
    sentence = {
        "german": "Ich habe keine Zeit.",
        "spanish": "No tengo tiempo.",
        "english": "I don't have time.",
        "note": "From tener.",
        "also": ["Yo no."],
        "words": ["tener"],
        "filler": "x" * 200,  # so that the translation is in the first half
    }

    async def translated(pilot: Pilot) -> None:
        screen = pilot.app.screen
        assert isinstance(screen, AddSentence)
        for _ in range(100):
            await pilot.pause(0.02)
            if screen.phase != "working":
                return

    async def script(pilot: Pilot, audio: FakeAudio, db: Database) -> None:
        learn(pilot, 2)
        home = pilot.app.screen
        assert any(
            b.binding.description == "add" and b.binding.show for b in home.active_bindings.values()
        )
        await press(pilot, "3", "enter")
        review = pilot.app.screen
        assert isinstance(review, Review)
        await press(pilot, "ctrl+o", "ctrl+o")  # twice opens it only once
        assert "with llama.cpp" in text(pilot, "#status")
        await press(pilot, "ctrl+t")
        assert "with Claude" in text(pilot, "#status")
        await press(pilot, "ctrl+t")
        asker.reply = json.dumps({"problem": "Not German."})
        await answer(pilot, "quatsch")
        await translated(pilot)
        assert "; ser; " in asker.asked[-1][0]  # the basic words of the deck
        assert "Not German." in text(pilot, "#status")
        assert pilot.app.screen.query_one(Input).value == "quatsch"  # to be corrected
        pilot.app.screen.query_one(Input).value = ""
        asker.reply = json.dumps(sentence)
        asker.go.clear()
        pilot.app.screen.query_one(Input).value = "ich habe keine zeit"
        await pilot.press("enter")
        for _ in range(100):
            await pilot.pause(0.02)
            if "No tengo tiempo." in text(pilot, "#reveal"):
                break
        assert "Looking up its words" in text(pilot, "#status")
        assert pilot.app.screen.check_action("save", ()) is False  # not all of it is there
        asker.go.set()
        await translated(pilot)
        shown = text(pilot, "#reveal")
        for part in ("No tengo tiempo.", "Ich habe", "From tener.", "Yo no.", "tener = haben"):
            assert part in shown
        assert db.own_sentences() == []  # not before Enter
        await press(pilot, "enter")
        assert "New word 1 of 1 · tener" in str(pilot.app.screen.query_one("#card").border_title)
        await press(pilot, "y")
        assert "Added" in text(pilot, "#status")
        assert len(db.own_sentences()) == 1
        await answer(pilot, "Noch einmal")
        await translated(pilot)
        assert "already" in text(pilot, "#status")
        await press(pilot, "d", "d", "escape", "q")
        assert pilot.app.screen is review
        await one_question(pilot)
        assert review.question
        assert review.question.word.own
        assert "My sentence" in str(review.query_one("#card").border_title)
        await answer(pilot, "yo no")
        assert "Right" in text(pilot, "#status")
        assert "e plays" not in text(pilot, "#reveal")
        await press(pilot, "plus")
        assert "Next: tener, " in text(pilot, "#status")
        await press(pilot, "q", "3")
        assert "from your sentences and grammar exercises" in text(pilot, "ReviewStart")
        await press(pilot, "7")
        assert "From tener." in text(pilot, "#sentence")
        await press(pilot, "enter")
        assert isinstance(pilot.app.screen, Review)
        await press(pilot, "escape", "q", "d")
        assert "Press d again" in text(pilot, "#sentence")
        assert len(db.own_sentences()) == 1
        await press(pilot, "d")
        assert db.own_sentences() == []

        asker.go.clear()
        await press(pilot, "o")
        await pilot.press("x", "enter")
        await pilot.pause()
        await pilot.press("q")  # stops the model
        await pilot.pause()
        assert asker.calls[-1].stopped

    run(tmp_path, script, askers=[asker, FakeAsker("Claude")])


def test_without_a_model_nothing_is_translated(tmp_path: Path) -> None:
    async def script(pilot: Pilot, _audio: FakeAudio, _db: Database) -> None:
        await press(pilot, "o", "x", "enter")
        assert "No language model is set up" in text(pilot, "#status")

    run(tmp_path, script)


def test_without_a_model_the_key_says_what_is_missing(tmp_path: Path) -> None:
    async def script(pilot: Pilot, _audio: FakeAudio, _db: Database) -> None:
        await press(pilot, "x", "enter", "a")
        said = [n.message for n in pilot.app._notifications]
        assert len(said) == 2
        assert all("No language model is set up" in m for m in said)
        assert not isinstance(pilot.app.screen, AskScreen)

    run(tmp_path, script, tab="3")


# Real voices


def recordings(folder: Path, *sentences: tuple[str, str, str]) -> list[Recording]:
    """Natural ones have the rate 32000, slow ones 22000, those of the woman 1 more."""
    found = [Recording(i, Phrase(*s), folder) for i, s in enumerate(sentences, 1)]
    found += [Recording(r.audio_id, Phrase(r.phrase.es, "", ""), folder, woman=True) for r in found]
    for r in found:
        write_wav(r.path(), Clip(np.full(3200, 4000, np.int16), 32000 + r.woman))
        write_wav(r.path(slow=True), Clip(np.full(3200, 4000, np.int16), 22000 + r.woman))
    return found


def test_listen_and_understand(tmp_path: Path) -> None:
    sentences = (
        ("Soy yo.", "Ich bin es.", "It's me."),
        ("Yo soy alto.", "Ich bin groß.", "I'm tall."),
    )

    async def script(pilot: Pilot, audio: FakeAudio, db: Database) -> None:
        services, own = pilot.app.screen.services, study(pilot)  # type: ignore
        for es in ("ser", "yo"):
            word = next(w for w in own.words if w.es == es)
            own.review().rate(Question(word, db.item_ids()[es], "recognise", None), 3, 0)
        await pilot.app.push_screen(RealVoices(services, own.listening()))
        await pilot.app.workers.wait_for_complete()
        await pilot.pause()
        assert audio.log == [[32000]]  # people speak at normal speed first
        await press(pilot, "v", "r", "c", "C", "m", "3")  # nothing gives the text away
        assert audio.log == [[32000]]
        assert not audio.recording
        assert text(pilot, "#es") == "What do you hear?"
        assert text(pilot, "#gloss") == ""
        await press(pilot, "P", "enter")
        assert audio.log[-1] == [22000]
        assert text(pilot, "#es") == "Soy yo."
        assert "Ich bin es." in text(pilot, "#gloss")
        assert services.tts.said == []
        await press(pilot, "v")
        assert audio.log[-1] == [32001]
        assert services.tts.said == []
        await press(pilot, "v")
        assert audio.log[-1] == [1500]
        assert services.tts.said == ["Soy yo."]
        await press(pilot, "r", "c", "C")
        assert audio.log[-2:] == [[32000, RECORD_RATE], [22000, RECORD_RATE]]
        assert len(takes(db, "Soy yo.")) == 1
        await press(pilot, "3", "enter")
        assert text(pilot, "#es") == "Yo soy alto."
        assert "New: alto" in text(pilot, "#new")
        for width, lines in ((80, 24), (50, 45)):
            await pilot.resize_terminal(width, lines)
            await pilot.pause()
            assert "back" in " ".join(bar(pilot, 2))
            card = pilot.app.screen.query_one("#card")
            assert card.region.right <= width
            assert card.region.bottom <= lines - 1
        assert errors(db) == 0

    run(tmp_path, script, tab="3", recordings=recordings(tmp_path, *sentences))


def test_the_voice_is_picked_from_a_list(tmp_path: Path) -> None:
    async def script(pilot: Pilot, audio: FakeAudio, _db: Database) -> None:
        await press(pilot, "3", "enter", "enter", "s")
        assert text(pilot, "#voices") == "Voice: ▶ Computer"  # the word has no recording
        await press(pilot, "v", "x")
        assert text(pilot, "#voices") == "Voices: ▶ Studio man   Studio woman   Computer"
        assert audio.log[-1] == [32000]
        await press(pilot, "v")
        assert text(pilot, "#voices") == "Voices: Studio man   ▶ Studio woman   Computer"
        assert audio.log[-1] == [32001]
        await press(pilot, "p", "P")
        assert audio.log[-2:] == [[32001], [22001]]
        await press(pilot, "r", "r", "c")  # the reference is hers, too
        assert audio.log[-1][:1] == [32001]  # type: ignore
        await press(pilot, "v", "P")
        assert audio.log[-2:] == [[1500], [1000]]
        await press(pilot, "v")
        assert text(pilot, "#voices").startswith("Voices: ▶ Studio man")

    example = next(w.example.es for w in load_words(REPO_DATA) if w.es == "el hombre")
    run(tmp_path, script, recordings=recordings(tmp_path, (example, "", "")))


def test_an_answer_says_the_word_even_if_only_the_example_was_recorded(tmp_path: Path) -> None:
    async def script(pilot: Pilot, audio: FakeAudio, db: Database) -> None:
        said = pilot.app.services.tts.said  # type: ignore
        session = study(pilot).drill([db.item_ids()["el hombre"]])
        await pilot.app.push_screen(Review(pilot.app.services, session))  # type: ignore
        await pilot.pause()
        await answer(pilot, "el hombre")
        assert (said, audio.log) == (["el hombre"], [[1500]])

    example = next(w.example.es for w in load_words(REPO_DATA) if w.es == "el hombre")
    run(tmp_path, script, recordings=recordings(tmp_path, (example, "", "")))


def test_the_man_comes_first_and_v_plays_the_others(tmp_path: Path) -> None:
    async def script(pilot: Pilot, audio: FakeAudio, _db: Database) -> None:
        said = pilot.app.screen.services.tts.said  # type: ignore
        await press(pilot, "enter")  # el hombre, which has no recording
        assert said == ["el hombre"]
        await press(pilot, "v", "enter")  # its example has one, but only plays with x
        assert audio.log == [[1500]]
        await press(pilot, "x")
        assert said == ["el hombre"]
        assert audio.log == [[1500], [32000]]
        assert "v other voices" in text(pilot, "#reveal")
        await press(pilot, "v")
        assert audio.log[-1] == [32001]
        shown = [n.message for n in pilot.app._notifications]
        assert shown == ["Studio woman"]
        await press(pilot, "X")  # her again, slowly
        assert audio.log[-1] == [22001]
        await press(pilot, "v")
        assert (said[-1], audio.log[-1]) == (example, [1500])
        await press(pilot, "X", "v")  # after the computer comes the man
        assert audio.log[-2:] == [[1000], [32000]]
        await press(pilot, "v", "x")  # x starts with the best one again
        assert audio.log[-2:] == [[32001], [32000]]
        count = len(audio.log)
        await press(pilot, "space", "v")  # the word again: there is only the computer
        assert audio.log[count:] == [[1500]]

    example = next(w.example.es for w in load_words(REPO_DATA) if w.es == "el hombre")
    run(tmp_path, script, tab="3", recordings=recordings(tmp_path, (example, "", "")))


def test_review_mixes_in_sentences_to_listen_to(tmp_path: Path) -> None:
    async def script(pilot: Pilot, _audio: FakeAudio, _db: Database) -> None:
        await press(pilot, "enter")
        seen = []
        for _ in range(12):
            screen = pilot.app.screen
            seen.append(type(screen))
            if isinstance(screen, RealVoices):
                await press(pilot, "enter", "3")
            else:
                await one_question(pilot)
        assert seen[4] is RealVoices
        assert seen.count(RealVoices) == 2
        while not isinstance(pilot.app.screen, RealVoices):
            await one_question(pilot)
        await press(pilot, "escape", "q")
        assert isinstance(pilot.app.screen, Home)

    found = recordings(
        tmp_path,
        ("¡Hombre!", "Mensch!", "Man!"),
        ("Yo, el hombre.", "Ich, der Mann.", "I, the man."),
    )
    run(tmp_path, script, tab="3", recordings=found)


def test_nobody_there_releases_the_sound_devices(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def script(pilot: Pilot, audio: FakeAudio, _db: Database) -> None:
        async def focus(event: events.Event, seconds: float) -> None:
            pilot.app.post_message(event)
            await pilot.pause(seconds)

        await focus(events.AppBlur(), 0.01)
        await focus(events.AppFocus(), 1.5)  # back before the time is up
        assert "rest" not in audio.log
        audio.recording = True
        await focus(events.AppBlur(), 1.5)
        assert "rest" not in audio.log
        audio.recording = False
        await pilot.pause(1.5)
        assert audio.log.count("rest") == 1
        audio.log.clear()
        await focus(events.AppFocus(), 0.1)
        assert audio.log == ["resume"]

    monkeypatch.setattr(app, "AWAY_SECONDS", 1)  # shorter fails on a busy computer
    run(tmp_path, script)


# Questions to a language model


def last_card(asker: FakeAsker) -> str:
    return asker.asked[-1][1][-1].text


async def ask(pilot: Pilot, question: str) -> None:
    pilot.app.screen.query_one(Input).value = question
    await press(pilot, "enter")


def test_ask_about_a_card(tmp_path: Path) -> None:
    local, claude = FakeAsker("llama.cpp"), FakeAsker("Claude", "broken")

    async def script(pilot: Pilot, audio: FakeAudio, _db: Database) -> None:
        await press(pilot, "enter")  # a new word, el hombre
        review = pilot.app.screen
        height = review.query_one("#card").outer_size.height
        await press(pilot, "a")
        assert isinstance(pilot.app.screen, AskScreen)
        assert pilot.app.screen.query_one("#ask").outer_size.height == 3  # only the question
        assert review.query_one("#card").outer_size.height == height
        await press(pilot, "n", "q", "1", "space")  # letters, not keys of the card
        assert pilot.app.screen.query_one("#question", Input).value == "nq1 "
        await ask(pilot, "Warum el?")
        assert text(pilot, "#answers") == "Warum el?\nPorque sí, claro."
        assert pilot.app.screen.query_one("#ask").outer_size.height >= 8
        system, (message,) = local.asked[0]
        assert "vosotros" in system
        assert "My question: Warum el?\n" in message.text
        assert "NOT ANSWERED YET" in message.text
        assert "el hombre" in message.text
        await ask(pilot, "Und la?")
        messages = local.asked[1][1]
        assert [m.role for m in messages] == ["user", "assistant", "user"]
        assert messages[-1].text.startswith("Und la?\n")  # the card has not changed
        played = len(audio.log)
        await press(pilot, "escape", "q")
        assert pilot.app.screen is review
        assert review.query_one("#card").outer_size.height == height
        assert len(audio.log) == played

        await press(pilot, "enter", "a")  # revealed: the talk goes on, with the new card
        assert "Und la?" in text(pilot, "#answers")
        await ask(pilot, "Beispiel?")
        assert "The card now" in last_card(local)
        assert "der Mann" in last_card(local)
        assert "NOT ANSWERED" not in last_card(local)
        assert "e plays" not in last_card(local)

        await press(pilot, "ctrl+t")
        await ask(pilot, "Hallo?")
        assert "It is broken.\nEnter tries again, Ctrl+T switches to llama.cpp." in text(
            pilot, "#answers"
        )
        assert pilot.app.screen.query_one("#question", Input).value == "Hallo?"
        await press(pilot, "ctrl+t", "enter")
        assert text(pilot, "#answers").endswith("Hallo?\nPorque sí, claro.")
        assert len(claude.asked) == 1

        await press(pilot, "escape", "q", "3", "a")  # another card, another talk
        assert "Hallo" not in text(pilot, "#answers")

    run(tmp_path, script, tab="3", askers=[local, claude])


def test_escape_stops_an_answer(tmp_path: Path) -> None:
    asker = FakeAsker("llama.cpp")

    async def script(pilot: Pilot, _audio: FakeAudio, _db: Database) -> None:
        await press(pilot, "enter", "a")
        asker.go.clear()
        pilot.app.screen.query_one("#question", Input).value = "Eins?"
        await pilot.press("enter")
        for _ in range(100):
            await pilot.pause(0.01)
            if "Porque" in text(pilot, "#answers"):
                break
        box = pilot.app.screen.query_one("#ask")
        assert "answering" in str(box.border_subtitle)
        await pilot.press("ctrl+t")  # not in the middle of an answer
        assert pilot.app.screen.services.askers[0] is asker  # type: ignore
        await pilot.press("escape", "q")
        await pilot.pause()
        assert asker.calls[0].stopped
        assert isinstance(pilot.app.screen, Review)
        await press(pilot, "a")
        assert "claro" not in text(pilot, "#answers")  # what came until then stays

    run(tmp_path, script, tab="3", askers=[asker])


def test_the_keys_of_the_card_work_beside_the_box(tmp_path: Path) -> None:
    async def script(pilot: Pilot, audio: FakeAudio, db: Database) -> None:
        await press(pilot, "3", "enter", "enter", "s")
        practice = pilot.app.screen
        assert isinstance(practice, ListenRepeat)
        await press(pilot, "a", "v", "n")
        box = pilot.app.screen
        assert isinstance(box, AskScreen)
        assert box.query_one(Input).value == "vn"  # typing is still typing
        await press(pilot, "backspace", "backspace", "escape")
        await press(pilot, "X")
        assert audio.log[-1] == [22000]
        assert practice.item
        await press(pilot, "r")
        assert audio.recording
        await press(pilot, "r")
        assert len(takes(db, practice.item.es)) == 1
        played = len(audio.log)
        await press(pilot, "p")  # there is no answer with examples, so it is the card
        assert len(audio.log) == played + 1
        assert pilot.app.screen is box
        await press(pilot, "n")
        assert isinstance(pilot.app.screen, Review)  # the only item is done
        await press(pilot, "a", "escape")
        assert isinstance(pilot.app.screen, AskScreen)
        review = pilot.app.screen.owner
        assert isinstance(review, Review)
        before = review.question
        await press(pilot, "enter")
        if pilot.app.screen is review and review.question is before:
            await press(pilot, "a", "escape", "3")  # it was not rated yet
        assert pilot.app.screen is review
        assert review.question is not before

    example = next(w.example.es for w in load_words(REPO_DATA) if w.es == "el hombre")
    run(
        tmp_path,
        script,
        askers=[FakeAsker("llama.cpp")],
        recordings=recordings(tmp_path, (example, "", "")),
    )


def test_escape_closes_the_box_once_typing_has_ended(tmp_path: Path) -> None:
    async def script(pilot: Pilot, _audio: FakeAudio, _db: Database) -> None:
        await press(pilot, "3", "enter", "enter", "a", "x", "escape")
        box = pilot.app.screen
        assert isinstance(box, AskScreen)
        await press(pilot, "i", "escape")
        assert pilot.app.screen is box
        await press(pilot, "escape")
        assert isinstance(pilot.app.screen, Review)
        await press(pilot, "a")
        assert pilot.app.screen.query_one(Input).value == "x"

    run(tmp_path, script, askers=[FakeAsker("llama.cpp")])


@pytest.mark.parametrize("keys", [("ctrl+n",), ("escape", "ctrl+n"), ("escape", "o")])
def test_own_cards_from_the_box(tmp_path: Path, keys: tuple[str, ...]) -> None:
    async def script(pilot: Pilot, _audio: FakeAudio, _db: Database) -> None:
        await press(pilot, "3", "enter", "enter", "a")
        await ask(pilot, "Why?")
        box = pilot.app.screen
        await press(pilot, *keys)
        assert isinstance(pilot.app.screen, AddSentence)
        await press(pilot, "x", "escape", "q")
        assert pilot.app.screen is box
        assert "Porque sí, claro." in text(pilot, "#answers")

    run(tmp_path, script, askers=[FakeAsker("llama.cpp")])


def test_closing_the_box_by_mistake_loses_nothing(tmp_path: Path) -> None:
    asker = FakeAsker("llama.cpp")

    async def script(pilot: Pilot, _audio: FakeAudio, _db: Database) -> None:
        def typed() -> str:
            assert isinstance(pilot.app.screen, AskScreen)
            return pilot.app.screen.query_one(Input).value

        await press(pilot, "3", "enter", "enter", "a")
        await ask(pilot, "Why?")
        await press(pilot, *"And", "escape", "3")  # rated, so the next card comes
        assert isinstance(pilot.app.screen, Review)
        await press(pilot, "a")
        assert typed() == ""
        assert "Why?" not in text(pilot, "#answers")
        await press(pilot, "escape", "q", "h", "a")
        assert typed() == "And"
        assert "Porque sí, claro." in text(pilot, "#answers")

        asker.go.clear()
        pilot.app.screen.query_one(Input).value = "How?"
        await pilot.press("enter")
        await pilot.pause()
        await pilot.press("escape", "q")  # the answer is not complete
        await pilot.pause()
        assert asker.calls[-1].stopped
        await press(pilot, "a")
        assert typed() == "How?"

    run(tmp_path, script, askers=[asker])


def test_ask_while_typing(tmp_path: Path) -> None:
    asker = FakeAsker("llama.cpp")

    async def script(pilot: Pilot, _audio: FakeAudio, _db: Database) -> None:
        await press(pilot, "enter")
        for _ in range(30):
            if pilot.app.screen.phase == "ask" and not pilot.app.screen.recognising:  # type: ignore
                break
            await press(pilot, "enter", "3")
        review = pilot.app.screen
        assert isinstance(review, Review)
        field = review.query_one("#answer", Input)
        await press(pilot, "a")
        assert field.value == "a"
        started = review.started
        await press(pilot, "ctrl+a")
        assert isinstance(pilot.app.screen, AskScreen)
        await ask(pilot, "Is it a verb?")
        assert "NOT ANSWERED YET. Solution: " in last_card(asker)
        await press(pilot, "escape", "q")
        assert review.started > started  # asking does not make the answer slow
        assert review.focused is field
        assert field.value == "a"
        await press(pilot, "enter")
        assert review.phase == "answered"
        await press(pilot, "a")
        await ask(pilot, "Why?")
        assert "Typed 'a'. Verdict: That is a different word." in last_card(asker)

    run(tmp_path, script, tab="3", askers=[asker])


def test_every_kind_of_card_can_be_asked_about(tmp_path: Path) -> None:
    asker = FakeAsker("llama.cpp")

    async def script(pilot: Pilot, _audio: FakeAudio, db: Database) -> None:
        services, own = pilot.app.screen.services, study(pilot)  # type: ignore
        for es in ("ser", "yo"):
            word = next(w for w in own.words if w.es == es)
            own.review().rate(Question(word, db.item_ids()[es], "recognise", None), 3, 0)

        async def card_of(*keys: str) -> str:
            await press(pilot, *keys, "ctrl+a")
            await ask(pilot, "Why?")
            await press(pilot, "escape", "q")
            return last_card(asker)

        await pilot.app.push_screen(RealVoices(services, own.listening()))
        shown = await card_of()
        assert "not told the text" in shown
        assert "Soy yo" not in shown
        shown = await card_of("enter")
        assert "Soy yo.\nIch bin es." in shown
        await press(pilot, "escape", "q")

        dictation = Dictation(services, own.dictation())
        await pilot.app.push_screen(dictation)
        await pilot.pause()
        assert "not told the text" in await card_of()
        shown = await card_of("z", "z", "enter")
        assert f"The text: {dictation.heard.es}" in shown
        assert "Typed 'zz'" in shown
        await press(pilot, "escape", "q")

        grammar = GrammarScreen(services, own.grammar())
        await pilot.app.push_screen(grammar)
        await pilot.pause()
        assert "a new rule" in await card_of()
        await press(pilot, "enter")
        assert grammar.exercise
        assert f"Solution: {grammar.exercise.phrase.es}" in await card_of()
        shown = await card_of("z", "z", "enter")
        assert "Typed 'zz'" in shown
        assert "NOT ANSWERED" not in shown
        await press(pilot, "escape", "q")

        await press(pilot, "2", "enter")
        assert LA_CAMA in await card_of()
        await press(pilot, "escape", "q")

    run(
        tmp_path,
        script,
        recordings=recordings(tmp_path, ("Soy yo.", "Ich bin es.", "It's me.")),
        askers=[asker],
    )


def test_hearing_does_not_give_the_answer_away(tmp_path: Path) -> None:
    asker = FakeAsker("llama.cpp")

    async def script(pilot: Pilot, _audio: FakeAudio, _db: Database) -> None:
        services, own = pilot.app.screen.services, study(pilot)  # type: ignore
        quiz = PairQuiz(own.units[0].pairs)
        await pilot.app.push_screen(HearDifference(services, quiz))
        await press(pilot, "a")
        await ask(pilot, "Which?")
        assert "not told which one" in last_card(asker)
        await press(pilot, "escape", "q", "1", "a")
        await ask(pilot, "Why?")
        assert f"Heard '{quiz.word(quiz.target).es}'" in last_card(asker)
        assert "NOT ANSWERED" not in last_card(asker)

    run(tmp_path, script, askers=[asker])


def test_card_and_question_are_both_visible(tmp_path: Path) -> None:
    long = FakeAsker("llama.cpp", "Una frase larga que sigue. " * 40)

    async def script(pilot: Pilot, _audio: FakeAudio, _db: Database) -> None:
        await press(pilot, "enter", "enter")
        review = pilot.app.screen
        assert isinstance(review, Review)
        for width, lines in ((80, 24), (50, 45), (160, 50), (100, 30)):
            await pilot.resize_terminal(width, lines)
            await pilot.pause()
            await press(pilot, "a")
            await ask(pilot, "¿Por qué?")
            card, box = review.query_one("#card"), pilot.app.screen.query_one("#ask")
            field = pilot.app.screen.query_one("#question")
            for _ in range(250):  # the card makes room a moment after the box has grown
                if card.region.bottom <= box.region.y:
                    break
                await pilot.pause(0.02)
            assert card.region.height >= 5, (width, lines)
            assert card.region.bottom <= box.region.y, (width, lines)
            assert box.region.bottom <= lines - 1
            assert box.region.right <= width
            assert box.region.contains_region(field.region)
            await press(pilot, "pagedown", "down", "up", "pageup", "escape", "q")
            assert "ask" in " ".join(bar(pilot, 2 if width < 2 * lines else 1))

    run(tmp_path, script, tab="3", askers=[long])


def test_card_makes_room_although_a_wake_up_was_lost(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    long = FakeAsker("llama.cpp", "Una frase larga que sigue. " * 40)
    wake, lost = Review.check_idle, []

    def lose_some(self: Review) -> None:
        if len(lost) < 3:
            lost.append(1)
        else:
            wake(self)

    async def script(pilot: Pilot, _audio: FakeAudio, _db: Database) -> None:
        await press(pilot, "enter", "enter")
        review = pilot.app.screen
        await press(pilot, "a")
        await pilot.pause(0.3)
        monkeypatch.setattr(Review, "check_idle", lose_some)
        await ask(pilot, "¿Por qué?")
        card, box = review.query_one("#card"), pilot.app.screen.query_one("#ask")
        for _ in range(100):
            if card.region.bottom <= box.region.y:
                break
            await pilot.pause(0.02)
        assert card.region.bottom <= box.region.y
        assert lost

    run(tmp_path, script, tab="3", askers=[long], size=(80, 24))


def test_a_word_from_an_answer_is_added(tmp_path: Path) -> None:
    asker = FakeAsker("llama.cpp", "Es unregelmäßig.\nADD: estar")

    async def script(pilot: Pilot, _audio: FakeAudio, db: Database) -> None:
        await press(pilot, "enter", "a", "ctrl+o")  # nothing is suggested yet, so an own one
        assert isinstance(pilot.app.screen, AddSentence)
        await press(pilot, "escape", "q")
        assert isinstance(pilot.app.screen, AskScreen)
        await ask(pilot, "Warum estoy?")
        shown = text(pilot, "#answers")
        assert "Es unregelmäßig.\n\nCtrl+O adds estar = " in shown
        assert "ADD" not in shown
        assert db.wanted_words() == []  # only when the user says so
        await press(pilot, "ctrl+o")
        preview = pilot.app.screen
        assert isinstance(preview, CardPreview)
        assert preview.query_one("#card").border_title.startswith("New word · [bold #FF628C]irr")  # type: ignore
        assert "Present" in text(pilot, "#reveal")
        await ask(pilot, "Was heißt das?")  # not JSON
        assert "unexpected" in text(pilot, "#status")
        assert preview.query_one(Input).value == "Was heißt das?"  # to try again
        assert db.wanted_words() == []
        await press(pilot, "ctrl+o")
        assert db.wanted_words() == ["estar"]
        assert isinstance(pilot.app.screen, AskScreen)
        assert study(pilot).met_words()[0] == "estar"
        assert "Ctrl+O" not in text(pilot, "#answers")
        await ask(pilot, "Noch mal?")  # it is there already
        assert "Ctrl+O" not in text(pilot, "#answers")
        await press(pilot, "escape", "q", "enter", "3")
        review = pilot.app.screen
        assert isinstance(review, Review)
        assert review.session.coming(1) == ["estar"] or (
            review.question and review.question.word.es == "estar"
        )

    run(tmp_path, script, tab="3", askers=[asker])


def test_a_word_without_a_card_gets_one(tmp_path: Path) -> None:
    asker = FakeAsker("llama.cpp", "Ja.\nADD: roncar")
    forms = ["ronco", "roncas", "ronca", "roncamos", "roncáis", "roncan"]
    card = {
        "es": "roncar",
        "pos": "verb",
        "gender": "",
        "de": "rauchen",
        "en": "to smoke",
        "note": "",
        "forms": forms,
        "problem": "",
        "sentence": "El hombre ronca.",
        "sentence_de": "Der Mann raucht.",
        "sentence_en": "The man smokes.",
    }

    async def script(pilot: Pilot, _audio: FakeAudio, db: Database) -> None:
        await press(pilot, "enter", "a")
        await ask(pilot, "Was heißt rauchen? Bitte hinzufügen.")
        assert "Ctrl+O makes a card for roncar." in text(pilot, "#answers")
        asker.reply = "Sorry"
        await press(pilot, "ctrl+o")
        preview = pilot.app.screen
        assert isinstance(preview, CardPreview)
        assert "Enter tries again" in text(pilot, "#status")
        await press(pilot, "ctrl+o")  # there is nothing to save
        assert pilot.app.screen is preview
        asker.reply = json.dumps(card)
        await press(pilot, "enter")
        assert preview.query_one("#card").border_title == "New word"
        assert text(pilot, "#reveal").startswith("roncar")
        assert "ronco, roncas, " in text(pilot, "#reveal")
        assert "El hombre ronca." in text(pilot, "#reveal")
        await press(pilot, *"mein vater", "escape")
        asker.reply = json.dumps({"reply": "Neuer Satz.", "sentence": "Mi padre ronca."})
        await press(pilot, "enter")  # sends what was typed, and does not save
        assert "Mi padre ronca." in text(pilot, "#reveal")
        assert text(pilot, "#status").startswith("Neuer Satz.\nCtrl+O saves it.")
        await press(pilot, "x")
        assert pilot.app.screen.services.tts.said[-1] == "Mi padre ronca."  # type: ignore
        await press(pilot, "q")  # without saving; it is still there
        assert isinstance(pilot.app.screen, AskScreen)
        asked = len(asker.asked)
        await press(pilot, "ctrl+o")
        assert "Mi padre ronca." in text(pilot, "#reveal")
        assert len(asker.asked) == asked
        assert db.own_words() == []  # not before the user says so
        await press(pilot, "ctrl+o")
        assert isinstance(pilot.app.screen, AskScreen)
        assert [w.es for w in db.own_words()] == ["roncar"]
        assert db.own_sentences() == []
        assert "roncar" in study(pilot).met_words()

    run(tmp_path, script, tab="3", askers=[asker])


def test_the_sentence_goes_along_with_the_word(tmp_path: Path) -> None:
    asker = FakeAsker(
        "llama.cpp", "- Los hombres calvos cantan. = Kahle Männer singen.\nADD: calvos"
    )

    async def script(pilot: Pilot, _audio: FakeAudio, _db: Database) -> None:
        await press(pilot, "enter", "a")
        await ask(pilot, "Beispiel?")
        await press(pilot, "ctrl+o")
        assert "met the word: Los hombres calvos cantan." in str(asker.asked[-1])

    run(tmp_path, script, tab="3", askers=[asker])


def test_an_open_card_is_not_given_away(tmp_path: Path) -> None:
    asker = FakeAsker("llama.cpp")

    async def script(pilot: Pilot, _audio: FakeAudio, _db: Database) -> None:
        await press(pilot, "enter", "a")
        screen = pilot.app.screen
        assert isinstance(screen, AskScreen)
        solution = screen.card.text.partition("Solution: ")[2]
        assert solution
        screen.card = Card(screen.card.subject, "NOT ANSWERED YET. Solution: estar")
        asker.reply = "Hm.\nADD: estar"
        await ask(pilot, "Tipp?")
        assert "estar" not in text(pilot, "#answers")

    run(tmp_path, script, tab="3", askers=[asker])


def test_hints_get_stronger_until_the_card_is_answered(tmp_path: Path) -> None:
    asker = FakeAsker("llama.cpp")

    async def script(pilot: Pilot, _audio: FakeAudio, _db: Database) -> None:
        await press(pilot, "enter", "a")
        screen = pilot.app.screen
        assert isinstance(screen, AskScreen)
        first, second, *_ = screen.card.hints
        await ask(pilot, "Tipp bitte")
        await ask(pilot, "noch ein Tipp bitte")
        shown = " ".join(text(pilot, "#answers").split())
        assert shown.index(first.german) < shown.index(second.german)
        assert not asker.asked  # Loro knows them itself
        await press(pilot, "escape", "q", "enter", "a")
        assert screen.card.hints
        assert isinstance(pilot.app.screen, AskScreen)
        assert not pilot.app.screen.card.hints

    run(tmp_path, script, tab="3", askers=[asker])


def test_a_quoted_word_is_offered_if_the_model_forgets(tmp_path: Path) -> None:
    asker = FakeAsker("llama.cpp", "It is irregular.")

    async def script(pilot: Pilot, _audio: FakeAudio, _db: Database) -> None:
        await press(pilot, "enter", "a")
        await ask(pilot, "why is it 'Estoy en casa' when most verbs end in o?")
        assert "Ctrl+O adds estar = " in text(pilot, "#answers")
        assert "<facts>\nSpanish estar = German " in last_card(asker)
        assert "Present tense of estar" in last_card(asker)
        await ask(pilot, "And estoy without quotes?")
        assert "Ctrl+O" not in text(pilot, "#answers")

    run(tmp_path, script, tab="3", askers=[asker])


def test_examples_can_be_heard_and_added(tmp_path: Path) -> None:
    asker = FakeAsker(
        "llama.cpp", "Klar:\n- Soy alto. = Ich bin groß.\n- Eres alto. = Du bist groß."
    )

    async def script(pilot: Pilot, audio: FakeAudio, db: Database) -> None:
        said = pilot.app.screen.services.tts.said  # type: ignore
        await press(pilot, "enter", "a", "ctrl+p")  # nothing to play yet
        count = len(audio.log)
        await ask(pilot, "Beispiele?")
        assert "• Soy alto.  Ich bin groß.\n• Eres alto." in text(pilot, "#answers")
        assert len(audio.log) == count  # only when asked for
        await press(pilot, "ctrl+p")
        assert (said[-1], audio.log[-1]) == ("Soy alto.", [1500])
        assert "▶ Soy alto." in text(pilot, "#answers")
        await press(pilot, "ctrl+s")
        assert (said[-1], audio.log[-1]) == ("Soy alto.", [1000])
        await press(pilot, "ctrl+s")
        assert audio.log[-1] == [1500]
        await press(pilot, "ctrl+p")
        assert said[-1] == "Eres alto."
        assert "Ctrl+O makes a card for Eres alto." in text(pilot, "#answers")
        raw = {"spanish": "Eres alto.", "german": "Du bist groß.", "english": "You are tall."}
        asker.reply = json.dumps(raw)
        await press(pilot, "ctrl+o")
        assert isinstance(pilot.app.screen, CardPreview)
        assert pilot.app.screen.query_one("#card").border_title == "New sentence"
        assert "Eres alto." in text(pilot, "#reveal")
        await press(pilot, "ctrl+o")
        assert [w.es for w in db.own_sentences()] == ["Eres alto."]
        assert "1 of 2 · ser" in str(pilot.app.screen.query_one("#card").border_title)
        await press(pilot, "y", "n")
        assert db.words_of_own_sentences() == ["ser"]
        await press(pilot, "ctrl+p", "ctrl+p")
        assert "Ctrl+O" not in text(pilot, "#answers")  # it has a card now

    run(tmp_path, script, tab="3", askers=[asker])


def test_irregular_verbs_have_a_red_label(tmp_path: Path) -> None:
    async def script(pilot: Pilot, _audio: FakeAudio, _db: Database) -> None:
        home = pilot.app.screen
        assert isinstance(home, Home)
        words = {w.es: w for w in pilot.app.study.words}  # type: ignore
        ids = home.services.db.item_ids()
        for es, label in (("ser", True), ("hablar", False), ("el hombre", False)):
            session = pilot.app.study.drill([ids[words[es].es]])  # type: ignore
            screen = Review(home.services, session)
            await pilot.app.push_screen(screen)
            await pilot.pause()
            card = screen.query_one("#card")
            top = pilot.app.screen._compositor.render_strips()[card.region.y]
            red = [s.text for s in top if s.style and s.style.color == Color.parse(theme.PINK)]
            assert ("irregular" in "".join(red)) == label, es

    run(tmp_path, script, tab="3")


def test_x_goes_through_the_examples_of_a_verb(tmp_path: Path) -> None:
    async def script(p: Pilot[None], audio: FakeAudio, db: Database) -> None:
        services, own = p.app.screen.services, study(p)  # type: ignore
        db.add_rule("past", datetime(2026, 12, 2, tzinfo=UTC), "{}")
        word = next(w for w in own.words if w.es == "tener")
        screen = Review(services, own.drill([db.item_ids()["tener"]]))
        await p.app.push_screen(screen)
        await p.pause()
        await press(p, *"tener", "enter")
        found = examples(word)
        assert len(found) > 2

        def marked() -> str:
            (line,) = [x for x in text(p, "#reveal").splitlines() if "◀" in x]
            return line.removesuffix("   ◀ x")

        async def plays(key: str, number: int, speed: int) -> None:
            await press(p, key)
            assert services.tts.said[-1] == found[number]
            assert audio.log[-1] == [speed]

        first, second, third = found[:3]
        assert marked() == first
        await plays("x", 0, 1500)
        assert marked() == second
        await plays("X", 0, 1000)  # the same one at the other speed
        assert marked() == first
        await plays("X", 1, 1000)
        await plays("x", 1, 1500)
        assert marked() == third
        card = screen.card()
        assert card
        assert "◀" not in card.text
        for number in [*range(2, len(found)), 0]:  # and around
            await plays("x", number, 1500)
        await press(p, "t")  # other sentences, but the first stays
        other = examples(word, [PRESENT, "past"], ["past"])[1]
        assert marked() == other
        await press(p, "x")
        assert services.tts.said[-1] == other

    run(tmp_path, script, size=(100, 60))


def test_tenses_of_a_verb_unfold(tmp_path: Path) -> None:
    async def script(p: Pilot[None], audio: FakeAudio, db: Database) -> None:
        study = p.app.study  # type: ignore
        db.add_rule("perfect", datetime(2026, 12, 1, tzinfo=UTC), "{}")
        db.add_rule("past", datetime(2026, 12, 2, tzinfo=UTC), "{}")
        ids = db.item_ids()
        services = p.app.screen.services  # type: ignore
        screen = Review(services, study.drill([ids["hacer"]]))
        await p.app.push_screen(screen)
        await p.pause()
        await press(p, *"hacer", "enter")

        def heads() -> list[str]:
            return [
                x.split(" ·")[0] for x in text(p, "#reveal").splitlines() if x[:1] in "▾▸" and x
            ]

        async def click(tense: str) -> None:
            strips = p.app.screen._compositor.render_strips()
            lines = ["".join(part.text for part in line) for line in strips]
            y = next(i for i, x in enumerate(lines) if f"▸ {tense}" in x or f"▾ {tense}" in x)
            await p.click(offset=(lines[y].index(tense) + 1, y))
            await p.pause()

        assert heads() == ["▾ Present", "▸ Perfect", "▸ Simple past"]
        await press(p, "t")
        assert heads() == ["▸ Present", "▾ Perfect", "▸ Simple past"]
        await click("Present")
        assert heads() == ["▾ Present", "▾ Perfect", "▸ Simple past"]
        await press(p, "t")
        assert heads() == ["▸ Present", "▸ Perfect", "▾ Simple past"]
        card = screen.card()
        assert card
        assert "habéis hecho" in card.text  # folded, but the model is told
        await press(p, "t")
        assert heads() == ["▾ Present", "▸ Perfect", "▸ Simple past"]

    run(tmp_path, script, size=(100, 60))


def test_the_card_scrolls_while_asking(tmp_path: Path) -> None:
    async def script(p: Pilot[None], audio: FakeAudio, db: Database) -> None:
        study, services = p.app.study, p.app.screen.services  # type: ignore
        screen = Review(services, study.drill([db.item_ids()["hacer"]]))
        await p.app.push_screen(screen)
        await p.pause()
        await press(p, *"hacer", "enter", "a")
        card = screen.query_one("#card")

        async def wheel(event: type[events.MouseEvent], y: int) -> None:
            await p._post_mouse_events([event], None, (20, y), button=0)
            await p.pause()

        await wheel(events.MouseScrollDown, 5)
        assert card.scroll_y == 3
        await wheel(events.MouseScrollUp, 5)
        assert card.scroll_y == 0
        await press(p, "down")
        assert card.scroll_y == 3
        await press(p, "pagedown")  # there is no answer yet
        assert card.scroll_y > 3
        await press(p, "pageup")
        await ask(p, "Why?")
        await p.pause()
        at = card.scroll_y
        await wheel(events.MouseScrollDown, 27)  # over the answer
        await press(p, "pagedown")
        assert card.scroll_y == at
        await wheel(events.MouseScrollDown, 5)
        assert card.scroll_y == at + 3

    run(tmp_path, script, size=(100, 30), askers=[FakeAsker("llama.cpp")])


def test_a_click_plays_an_example(tmp_path: Path) -> None:
    asker = FakeAsker(
        "llama.cpp", "Klar:\n- Soy alto. = Ich bin groß.\n- Eres alto. = Du bist groß."
    )

    async def script(pilot: Pilot, audio: FakeAudio, _db: Database) -> None:
        said = pilot.app.screen.services.tts.said  # type: ignore

        await press(pilot, "enter", "a")
        await ask(pilot, "Beispiele?")
        await click(pilot, "Eres alto.")
        assert said[-1] == "Eres alto."
        assert "▶ Eres alto." in text(pilot, "#answers")
        assert "Ctrl+O makes a card for Eres alto." in text(pilot, "#answers")
        slow = audio.log[-1]
        await click(pilot, "Eres alto.", control=True)
        assert said[-1] == "Eres alto."
        assert slow == [1500]
        assert audio.log[-1] == [1000]
        await press(pilot, "ctrl+s")  # and back
        assert audio.log[-1] == slow
        await click(pilot, "Ich bin groß.")  # the translation belongs to it
        assert said[-1] == "Soy alto."
        assert audio.log[-1] == slow
        await press(pilot, "x")  # typing goes on
        assert pilot.app.screen.query_one("#question", Input).value == "x"

        asker.reply = "- Es alto. = Er ist groß."
        await ask(pilot, "Und er?")
        await press(pilot, "pageup", "pageup")
        await click(pilot, "Eres alto.")  # in the older answer
        assert said[-1] == "Eres alto."
        assert text(pilot, "#answers").count("▶") == 1
        await press(pilot, "ctrl+p")
        assert said[-1] == "Soy alto."
        await ask(pilot, "Und jetzt?")
        await press(pilot, "ctrl+p")
        assert said[-1] == "Es alto."  # the latest answer again

    run(tmp_path, script, tab="3", askers=[asker], size=(100, 50))


def test_typing_is_a_mode_as_in_vim(tmp_path: Path) -> None:
    async def script(pilot: Pilot, audio: FakeAudio, db: Database) -> None:
        services, ids = pilot.app.screen.services, db.item_ids()  # type: ignore
        screen = Review(services, study(pilot).drill([ids["hacer"], ids["ser"]]))
        await pilot.app.push_screen(screen)
        await pilot.pause()
        field = screen.query_one(Input)
        await press(pilot, "h", "q", "escape")
        assert pilot.app.screen is screen
        assert "i type" in bar(pilot, 1)[0]
        await press(pilot, "j", "n", "x")  # not letters now, and there is no next yet
        assert field.value == "hq"
        await press(pilot, "question_mark")
        assert "check" in text(pilot, "#key-list")
        await press(pilot, "q")
        assert not field.has_focus  # still not typing
        await press(pilot, "i", "backspace", *"acer")
        assert field.value == "hacer"
        await press(pilot, "escape", "enter")  # Enter checks in both modes
        assert screen.phase == "answered"
        card = screen.query_one("#card")
        await press(pilot, "j")
        assert card.scroll_y == 3
        await press(pilot, "G")
        assert card.scroll_y == card.max_scroll_y > 3
        await press(pilot, "ctrl+u")
        assert card.scroll_y < card.max_scroll_y
        await press(pilot, "g")
        assert card.scroll_y > 0
        await press(pilot, "g")
        assert card.scroll_y == 0
        await press(pilot, "enter")
        assert screen.phase == "ask"
        assert field.has_focus
        await press(pilot, "escape", "escape", "escape")  # never leaves an exercise
        assert pilot.app.screen is screen
        await press(pilot, "q")
        assert isinstance(pilot.app.screen, Home)
        await press(pilot, "o", "x", "escape")
        assert isinstance(pilot.app.screen, AddSentence)
        await press(pilot, "escape", "escape", "q")  # closes it, but one too many does not quit
        assert isinstance(pilot.app.screen, Home)
        assert pilot.app.return_code is None
        pilot.app.escaped_at -= 5  # type: ignore
        await pilot.press("escape")
        assert pilot.app.return_code == 0

    run(tmp_path, script, size=(80, 24))


def test_vim_keys_on_the_start_screen(tmp_path: Path) -> None:
    async def script(pilot: Pilot, _audio: FakeAudio, _db: Database) -> None:
        tabs = pilot.app.screen.query_one(TabbedContent)
        await press(pilot, "h", "h")
        assert tabs.active == "stats"  # around the end
        await press(pilot, "l", "6", "j", "j")
        rules = pilot.app.screen.query_one("#rules", OptionList)
        assert rules.highlighted == 2
        await press(pilot, "G", "k")
        assert rules.highlighted == rules.option_count - 2
        preview = pilot.app.screen.query_one("#preview").parent
        assert isinstance(preview, VerticalScroll)
        for _ in range(40):  # on a busy computer, the text may not be laid out yet
            if preview.max_scroll_y:
                break
            await pilot.pause(0.05)
        await press(pilot, "ctrl+d")
        assert preview.scroll_y > 0
        await press(pilot, "g", "g")
        assert rules.highlighted == 0

    run(tmp_path, script, size=(80, 24))


def test_clickable_text_looks_like_other_text(tmp_path: Path) -> None:
    asker = FakeAsker("llama.cpp", "- Soy alto. = Ich bin groß.")

    async def script(pilot: Pilot, _audio: FakeAudio, _db: Database) -> None:
        await press(pilot, "enter", "a")
        await ask(pilot, "Beispiele?")
        parts = [s for line in pilot.app.screen._compositor.render_strips() for s in line]
        (example,) = [s.style for s in parts if "Soy alto." in s.text]
        assert example
        assert not example.underline
        assert example.color == Color.parse(theme.EXAMPLE)

    run(tmp_path, script, tab="3", askers=[asker])


def styles(pilot: Pilot, *, underline: bool = True) -> list[tuple[str, Style]]:
    """Every character on the screen."""
    strips = pilot.app.screen._compositor.render_strips()
    plain = Style(underline=False)
    return [
        (c, (part.style or Style()) + (Style() if underline else plain))
        for line in strips
        for part in line
        for c in part.text
    ]


def underlined(pilot: Pilot) -> str:
    return "".join(c for c, style in styles(pilot) if style.underline)


def test_the_example_under_the_mouse_is_underlined(tmp_path: Path) -> None:
    async def script(pilot: Pilot, _audio: FakeAudio, db: Database) -> None:
        db.add_rule("perfect", datetime(2026, 12, 1, tzinfo=UTC), "{}")
        own = study(pilot)
        word = next(w for w in own.words if w.es == "hacer")
        services = pilot.app.screen.services  # type: ignore
        await pilot.app.push_screen(Review(services, own.drill([db.item_ids()["hacer"]])))
        await pilot.pause()
        await press(pilot, *"hacer", "enter")

        async def hover(words: str) -> None:
            strips = pilot.app.screen._compositor.render_strips()
            lines = ["".join(part.text for part in line) for line in strips]
            y = next(i for i, x in enumerate(lines) if words in x)
            await pilot.hover(offset=(lines[y].index(words) + 1, y))
            await pilot.pause()

        assert not underlined(pilot)
        before = styles(pilot, underline=False)
        await hover(word.example.es)
        assert underlined(pilot) == word.example.es
        assert styles(pilot, underline=False) == before  # nothing else changes
        await hover(word.example.de)  # says the Spanish too
        assert underlined(pilot) == word.example.es
        await hover("Was machst du hier?")
        assert underlined(pilot) == "¿Qué haces aquí?"
        await hover("Correct: ")
        assert underlined(pilot) == "hacer"
        await hover("▸ Perfect")  # opens the tense, but says nothing
        assert not underlined(pilot)
        assert styles(pilot, underline=False) == before

    run(tmp_path, script, size=(100, 60))


def test_the_spanish_is_found_in_what_can_be_clicked() -> None:
    def said(text: Text) -> list[str]:
        return [
            text.plain[s.start : s.end] for s in text.spans if SAID in getattr(s.style, "meta", {})
        ]

    assert said(comparison("o", "", Result.WRONG_WORD)) == ["o"]  # not the one in "Correct"
    assert said(comparison("¿Qué es?", "Quées", Result.WRONG_WORD)) == ["¿Qué␣es?"]
    for word in load_words(REPO_DATA):
        found = said(details(word))
        assert word.own or word.example.es in found
        assert said(spoken(Text(f"New: {word.shown}  {word.de}"), word.es)) == [word.es]


async def click(pilot: Pilot, words: str, *, control: bool = False) -> None:
    strips = pilot.app.screen._compositor.render_strips()
    lines = ["".join(part.text for part in line) for line in strips]
    y = next(i for i, x in enumerate(lines) if words in x)
    spot = (lines[y].index(words) + 1, y)
    await pilot.hover(offset=spot)
    await pilot.pause()
    assert underlined(pilot)
    await pilot.click(offset=spot, control=control)
    await pilot.app.workers.wait_for_complete()
    await pilot.pause()


@pytest.mark.parametrize("width", [140, 100, 60])
def test_a_button_closes_the_ask_window(tmp_path: Path, width: int) -> None:
    async def script(pilot: Pilot, _audio: FakeAudio, _db: Database) -> None:
        await press(pilot, "enter", "a", *"why")
        box = pilot.app.screen
        assert isinstance(box, AskScreen)
        strips = box._compositor.render_strips()
        lines = ["".join(part.text for part in line) for line in strips]
        y, line = next((y, x) for y, x in enumerate(lines) if "✕" in x)
        assert "Ask about this card" in line
        end = box.query_one("#ask").region.right
        assert line[:end].endswith("─  ✕  ─╮")
        await pilot.click(offset=(line.index("✕"), y))
        await pilot.pause()
        assert not isinstance(pilot.app.screen, AskScreen)
        await press(pilot, "a")  # what was typed is still there
        assert pilot.app.screen.query_one(Input).value == "why"

    run(tmp_path, script, tab="3", size=(width, 40), askers=[FakeAsker("llama.cpp")])


def test_a_click_says_the_word_that_is_asked(tmp_path: Path) -> None:
    async def script(pilot: Pilot, _audio: FakeAudio, _db: Database) -> None:
        said = pilot.app.services.tts.said  # type: ignore
        await press(pilot, "3", "enter")
        for keys in ((), ("enter",), ("3", "h")):  # as a question, revealed, and as an earlier card
            await press(pilot, *keys)
            said.clear()
            await click(pilot, "el hombre")
            assert said == ["el hombre"]

    run(tmp_path, script)


def test_a_click_plays_any_example(tmp_path: Path) -> None:
    async def script(pilot: Pilot, audio: FakeAudio, db: Database) -> None:
        home = pilot.app.screen
        services, own, ids = home.services, study(pilot), db.item_ids()  # type: ignore
        said = services.tts.said
        await press(pilot, "2")
        await click(pilot, own.units[0].snippets[1].es)
        assert said[-1] == own.units[0].snippets[1].es
        await press(pilot, "6", "j")
        example = own.grammar_data.rules[0].examples[0]
        await press(pilot, *["ctrl+d"] * 9)
        await click(pilot, example.es)
        assert said[-1] == example.es
        await press(pilot, "j")  # the list still has the focus
        rules = home.query_one("#rules", OptionList)
        assert rules.highlighted == 2

        word = next(w for w in own.words if w.es == "hacer")
        review = Review(services, own.drill([ids["hacer"]]))
        await pilot.app.push_screen(review)
        await pilot.pause()
        await press(pilot, *"hacen", "enter")
        await click(pilot, word.example.de)  # the translation belongs to it
        assert said[-1] == word.example.es
        assert word.verb
        more = next(x.phrase for x in word.verb.sentences if x.phrase.es != word.example.es)
        await click(pilot, more.es)
        assert said[-1] == more.es
        for shown, form in (("nosotros ", "nosotros hacemos"), ("él, ella", "él hace")):
            await click(pilot, shown)
            assert said[-1] == form
            assert audio.log[-1] == [1500]
            for _ in range(2):  # always the other speed, not back and forth
                await click(pilot, shown, control=True)
                assert said[-1] == form
                assert audio.log[-1] == [1000]
        await click(pilot, "Correct: ")
        assert said[-1] == "hacer"
        assert pilot.app.screen is review
        await press(pilot, "q", "5")
        count = len(said)
        await click(pilot, "Correct: ")
        assert said[count:] == ["hacer"]

        grammar = GrammarScreen(services, own.grammar())
        await pilot.app.push_screen(grammar)
        await pilot.pause()
        await click(pilot, example.es)
        assert said[-1] == example.es
        await press(pilot, "enter", "ctrl+k")
        await click(pilot, example.es)  # the rule below an exercise
        assert said[-1] == example.es
        assert grammar.typing

    run(tmp_path, script, size=(120, 70))


def test_go_back_to_earlier_cards(tmp_path: Path) -> None:
    asker = FakeAsker("llama.cpp")

    async def script(pilot: Pilot, audio: FakeAudio, db: Database) -> None:
        services, own, ids = pilot.app.screen.services, study(pilot), db.item_ids()  # type: ignore
        said = services.tts.said
        db.add_rule("perfect", datetime(2026, 12, 1, tzinfo=UTC), "{}")
        review = Review(services, own.drill([ids["hacer"], ids["el hombre"], ids["ser"]]))
        await pilot.app.push_screen(review)
        await pilot.pause()
        await press(pilot, "escape", "h")
        assert pilot.app.screen is review  # there is nothing yet
        first = review.question
        assert first
        await press(pilot, "i", *"xx", "enter", "a")
        await ask(pilot, "Why?")
        await press(pilot, "escape", "q", "right")
        await press(pilot, *"yy", "enter", "l")
        answers = db.conn.execute("SELECT count(*) FROM review").fetchone()
        await press(pilot, *"half", "left", "h")  # keys of the field while typing
        assert review.query_one(Input).value == "halhf"
        await press(pilot, "escape", "left")
        past = pilot.app.screen
        assert isinstance(past, PastCard)
        assert "1 card back" in str(past.query_one("#card").border_subtitle)
        assert "yy" in text(pilot, "#reveal")
        await press(pilot, "h", "h")  # stops at the first
        assert "2 cards back" in str(past.query_one("#card").border_subtitle)
        assert first.word.de in text(pilot, "#prompt")
        assert "different word" in text(pilot, "#status")
        assert ("irregular" in str(past.query_one("#card").border_title)) == bool(first.word.verb)
        await press(pilot, "p")
        assert said[-1] == first.word.es
        await press(pilot, "x")
        assert said[-1] == first.word.example.es
        await press(pilot, "a")
        assert "Why?" in text(pilot, "#answers")  # the talk is still there
        await press(pilot, "escape", "q", "s")
        assert isinstance(pilot.app.screen, ListenRepeat)
        await press(pilot, "q", "l")
        assert "1 card back" in str(past.query_one("#card").border_subtitle)
        await press(pilot, "right")  # past the last one: where the user was
        assert pilot.app.screen is review
        assert review.query_one(Input).value == "halhf"
        assert review.phase == "ask"
        assert db.conn.execute("SELECT count(*) FROM review").fetchone() == answers
        await press(pilot, "h", "h", "q")
        assert pilot.app.screen is review

    run(tmp_path, script, askers=[asker], size=(100, 50))


def test_go_back_in_every_kind_of_exercise(tmp_path: Path) -> None:
    async def script(pilot: Pilot, audio: FakeAudio, db: Database) -> None:
        home = pilot.app.screen
        services, own = home.services, study(pilot)  # type: ignore
        for es in ("ser", "yo"):
            word = next(w for w in own.words if w.es == es)
            own.review().rate(Question(word, db.item_ids()[es], "recognise", None), 3, 0)

        async def back() -> str:
            if pilot.app.screen.typing:  # type: ignore
                await press(pilot, "escape")
            await press(pilot, "h")
            assert isinstance(pilot.app.screen, PastCard)
            shown = text(pilot, "#prompt") + text(pilot, "#reveal") + text(pilot, "#status")
            await press(pilot, "p", "l", "escape", "q")
            assert pilot.app.screen is home
            return shown

        await pilot.app.push_screen(Dictation(services, own.dictation()))
        await pilot.pause()
        await press(pilot, "z", "enter", "n")
        assert "Correct: " in await back()
        await pilot.app.push_screen(GrammarScreen(services, own.grammar()))
        await pilot.pause()
        await press(pilot, "enter")
        assert "A rule." in await back()
        await pilot.app.push_screen(GrammarScreen(services, own.grammar()))
        await pilot.pause()
        await press(pilot, "z", "enter", "n")
        assert "You:     z" in await back()
        await pilot.app.push_screen(RealVoices(services, own.listening()))
        await pilot.pause()
        await press(pilot, "enter", "2")
        assert "Understood: partly." in await back()
        await pilot.app.push_screen(HearDifference(services, PairQuiz(own.units[0].pairs)))
        await pilot.pause()
        await press(pilot, "1", "n")
        assert "it was" in await back()

        await press(pilot, "2", "enter")  # a list of sounds simply goes back in the list
        before = text(pilot, "#es")
        await press(pilot, "h", "l")
        assert text(pilot, "#es") != before
        await press(pilot, "r", "left")
        assert text(pilot, "#es") == before
        assert not audio.recording
        assert isinstance(pilot.app.screen, ListenRepeat)

    run(tmp_path, script, recordings=recordings(tmp_path, ("Soy yo.", "Ich bin es.", "It's me.")))


def test_the_box_for_changes_stays_below_the_card(tmp_path: Path) -> None:
    asker = FakeAsker("llama.cpp", "Ja.\nADD: estar")

    async def script(pilot: Pilot, _audio: FakeAudio, _db: Database) -> None:
        await press(pilot, "enter", "a")
        await ask(pilot, "Und?")
        await press(pilot, "ctrl+o")
        preview = pilot.app.screen
        assert isinstance(preview, CardPreview)
        for width, lines in ((100, 30), (60, 40), (80, 20), (200, 60)):
            await pilot.resize_terminal(width, lines)
            await pilot.pause()
            await pilot.pause()
            card, box = preview.query_one("#card").region, preview.query_one("#change").region
            assert box.y == card.bottom, (width, lines)
            assert (box.x, box.width) == (card.x, card.width)
            assert box.height == 3
            assert card.y >= 1
            assert box.bottom <= lines - 1
        asker.go.clear()
        await pilot.press("x", "enter")
        await pilot.pause()
        assert "changing it" in str(preview.query_one("#change").border_subtitle)
        await pilot.press("ctrl+o")  # not while it is being changed
        assert pilot.app.screen is preview
        await pilot.press("escape", "q")
        await pilot.pause()
        assert asker.calls[-1].stopped

    run(tmp_path, script, tab="3", askers=[asker])


def test_a_card_can_be_corrected(tmp_path: Path) -> None:
    asker = FakeAsker("llama.cpp", "No.")

    async def script(pilot: Pilot, _audio: FakeAudio, db: Database) -> None:
        own, ids = study(pilot), db.item_ids()
        services = pilot.app.screen.services  # type: ignore
        review = Review(services, own.drill([ids["la carta"]]))
        await pilot.app.push_screen(review)
        await pilot.pause()
        await press(pilot, "ctrl+a", "ctrl+e")  # it would show the solution
        assert isinstance(pilot.app.screen, AskScreen)
        await press(pilot, "escape", "q", "i", *"xx", "enter", "a")
        word = next(w for w in own.words if w.es == "la carta")
        german, example = word.de, word.example
        await ask(pilot, "Not die Karte?")
        sent = asker.asked[-1][1][-1].text
        assert f"Spanish: la carta\nGerman: {german}\nEnglish: " in sent
        asker.reply = json.dumps({"check": "x", "reply": "It is right."})
        await press(pilot, "ctrl+e")
        screen = pilot.app.screen
        assert isinstance(screen, CardCorrection)
        assert screen.query_one("#card").region.x == (screen.size.width - 84) // 2  # centred
        assert "Learner: Not die Karte?" in asker.asked[-1][1][0].text
        assert "It is right.\nNothing is changed." in text(pilot, "#status")
        await press(pilot, "ctrl+o")
        assert pilot.app.screen is screen  # nothing to save
        asker.reply = json.dumps(
            {"check": "x", "reply": "Done.", "de": "der Brief", "sentence_de": "Morgen."}
        )
        await ask(pilot, "Only der Brief")
        assert f"der Brief\nwas: {german}" in text(pilot, "#reveal")
        assert db.corrections() == []
        await press(pilot, "ctrl+o")
        assert isinstance(pilot.app.screen, AskScreen)
        assert (word.de, word.example.de) == ("der Brief", "Morgen.")
        assert {(c.es, c.original) for c in db.corrections()} == {
            ("la carta", german),
            (example.es, "Ich werde morgen einen Brief schreiben."),
        }
        asker.reply = json.dumps({"check": "x", "reply": "Back.", "de": german})
        await press(pilot, "ctrl+e")
        assert "Corrected before" in asker.asked[-1][1][0].text
        await press(pilot, "ctrl+o")
        assert [c.es for c in db.corrections()] == [example.es]  # the original is no correction

    run(tmp_path, script, askers=[asker])
    # The next start. The files of the deck know nothing of it.
    db = Database(tmp_path / "loro.db")
    services = Services(db, FakeAudio(), FakeTts(), Config(), tmp_path)  # type: ignore
    app = LoroApp(services, load_units(REPO_DATA), load_words(REPO_DATA))
    word = next(w for w in app.study.words if w.es == "la carta")
    assert word.example.de == "Morgen."
    assert db.conn.execute(
        "SELECT de FROM example WHERE es = ?", (word.example.es,)
    ).fetchall() == [("Morgen.",)]


def test_the_box_grows_with_the_answer(tmp_path: Path) -> None:
    asker = FakeAsker("llama.cpp", "\n".join(f"Zeile {n}." for n in range(20)))

    async def script(pilot: Pilot, _audio: FakeAudio, _db: Database) -> None:
        await press(pilot, "enter", "a")
        await ask(pilot, "Lang?")
        box, talk = pilot.app.screen.query_one("#ask"), pilot.app.screen.query_one("#talk")
        first = box.region.height
        assert first == 24  # the question, 20 lines, the field and the border
        assert talk.max_scroll_y == 0
        await ask(pilot, "Und?")
        await ask(pilot, "Und?")
        card = pilot.app.screen.owner.query_one("#card").region  # type: ignore
        assert box.region.height > first
        assert box.region.y - card.bottom <= 1  # all of the space below the card
        assert talk.max_scroll_y > 0

    run(tmp_path, script, tab="3", askers=[asker], size=(120, 60))


def test_the_new_word_on_the_card_is_not_offered_again(tmp_path: Path) -> None:
    asker = FakeAsker("llama.cpp")
    asker.reply = json.dumps(
        {
            "german": "Der Mann reist.",
            "spanish": "El hombre viaja.",
            "english": "The man travels.",
            "words": ["el hombre", "viajar"],
            "new": [],
        }
    )

    async def script(pilot: Pilot, _audio: FakeAudio, db: Database) -> None:
        def offered() -> list[str]:
            return text(pilot, "#reveal").partition("New words.")[2].split("\n")[1:]

        await press(pilot, "3", "enter", "enter")
        assert text(pilot, "#prompt") == "el hombre"
        assert db.started_words() == set()  # not rated yet
        await press(pilot, "ctrl+n")
        await answer(pilot, "Der Mann reist.")
        assert [line.split(" = ")[0] for line in offered()] == ["viajar"]
        await press(pilot, "enter")
        assert "1 of 1 · viajar" in str(pilot.app.screen.query_one("#card").border_title)
        await press(pilot, "y")
        assert set(db.words_of_own_sentences()) == {"el hombre", "viajar"}
        await press(pilot, "escape", "escape", "q")
        assert study(pilot).on_card() == set()  # left without an answer, so it is new again

    run(tmp_path, script, askers=[asker])


def test_each_word_of_a_sentence_is_asked_about(tmp_path: Path) -> None:
    asker = FakeAsker("llama.cpp")
    forms = ["ronco", "roncas", "ronca", "roncamos", "roncáis", "roncan"]
    word = {"pos": "", "gender": "", "note": "", "forms": []}
    sentence = {
        "german": "Wir reisen nach Japan.",
        "spanish": "Viajamos a Japón.",
        "english": "We are travelling to Japan.",
        "words": ["viajar", "a", "el robot", "roncar", "el dragón"],
        "new": [
            word | {"es": "el robot", "pos": "noun", "gender": "m", "de": "x", "en": "x"},
            word
            | {"es": "roncar", "pos": "verb", "de": "schnarchen", "en": "to snore", "forms": forms},
        ],
    }

    async def offer(pilot: Pilot, title: str) -> WordOffer:
        for _ in range(100):
            await pilot.pause(0.02)
            screen = pilot.app.screen
            if isinstance(screen, WordOffer) and any(
                title in str(card.border_title) for card in screen.query("#card")
            ):
                return screen
        raise AssertionError(title)

    async def script(pilot: Pilot, _audio: FakeAudio, db: Database) -> None:
        asker.reply = json.dumps(sentence)
        await press(pilot, "o")
        await answer(pilot, "Wir reisen nach Japan.")
        adding = pilot.app.screen
        assert isinstance(adding, AddSentence)
        assert "You are asked about each one" in text(pilot, "#reveal")
        assert db.own_sentences() == []
        await press(pilot, "enter")
        assert [w.es for w in db.own_sentences()] == ["Viajamos a Japón."]
        assert db.own_words() == []
        assert db.words_of_own_sentences() == []

        await offer(pilot, "New word 1 of 4 · el robot")
        await press(pilot, "n")
        screen = await offer(pilot, "2 of 4 · roncar")
        asker.reply = json.dumps({"reply": "Easier.", "sentence": "Mi padre ronca."})
        await press(pilot, "i", *"easier", "enter")
        assert "Mi padre ronca." in text(pilot, "#reveal")
        assert screen.query_one(Input).value == ""
        await press(pilot, "escape", "y")
        assert [(w.es, w.example.es) for w in db.own_words()] == [("roncar", "Mi padre ronca.")]

        await offer(pilot, "3 of 4 · viajar")
        verdict = {"verdict": "wish", "reply": "Kürzer.", "de": "reisen (weit)"}
        asker.reply = json.dumps(verdict)
        await press(pilot, "i", *"far", "enter")
        assert "reisen (weit)" in text(pilot, "#reveal")
        await press(pilot, "escape", "enter")
        assert [c.value for c in db.corrections()] == ["reisen (weit)"]

        await offer(pilot, "4 of 4 · a")
        await press(pilot, "n")
        assert pilot.app.screen is adding
        assert "New words: roncar, viajar." in text(pilot, "#status")
        assert db.refused_words() == {"a"}
        assert db.words_of_own_sentences() == ["roncar", "viajar"]
        assert "a" not in db.new_items()
        assert "a" not in study(pilot).met_words()
        word = study(pilot).find("a")  # but it can still be had
        assert word
        study(pilot).want(word)
        assert next(iter(db.new_items(study(pilot).met_words()))) == "a"

    run(tmp_path, script, askers=[asker])


def test_the_other_words_can_all_be_left_out(tmp_path: Path) -> None:
    asker = FakeAsker("llama.cpp")
    raw = {"spanish": "Voy a casa.", "german": "Ich gehe nach Hause.", "english": "I go home."}

    async def script(pilot: Pilot, _audio: FakeAudio, db: Database) -> None:
        asker.reply = json.dumps(raw | {"words": ["ir", "a", "la casa"]})
        await press(pilot, "o")
        await answer(pilot, "Ich gehe nach Hause.")
        await press(pilot, "enter", "y", "q")
        assert isinstance(pilot.app.screen, AddSentence)
        assert db.words_of_own_sentences() == ["ir"]
        assert db.refused_words() == set()  # they come when it is their turn
        await answer(pilot, "Ich gehe nach Hause.")
        assert "You have a card for this already" in text(pilot, "#status")

    run(tmp_path, script, askers=[asker])


def test_the_model_can_change_the_kind_of_a_mistake(tmp_path: Path) -> None:
    asker = FakeAsker("llama.cpp", "Ich habe es geändert.\nKIND 1: Spelling -> Conjugation")

    async def script(pilot: Pilot, _audio: FakeAudio, db: Database) -> None:
        own, ids = study(pilot), db.item_ids()
        screen = Review(pilot.app.services, own.drill([ids["bailar"]]))  # type: ignore
        await pilot.app.push_screen(screen)
        await pilot.pause()
        await press(pilot, "escape", "a")
        await ask(pilot, "Ist das ein Verb?")
        assert "KIND" not in asker.asked[-1][0]  # nothing is saved yet
        await press(pilot, "escape", "escape", "i")
        assert pilot.app.screen is screen
        await answer(pilot, "bialar")
        assert [m.category for m in db.mistakes()] == ["spelling"]
        await press(pilot, "a")
        await ask(pilot, "Ich brauche Konjugation.")
        assert "KIND 1" in asker.asked[-1][0]
        shown = text(pilot, "#answers")
        assert "Saved as Conjugation: bailar. You practise the form." in shown
        assert "KIND" not in shown
        assert [m.category for m in db.mistakes()] == ["form"]

    run(tmp_path, script, askers=[asker])
