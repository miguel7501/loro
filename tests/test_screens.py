import asyncio
from collections.abc import Awaitable, Callable, Sequence
from pathlib import Path

import numpy as np
import pytest
from textual import events
from textual.pilot import Pilot
from textual.widgets import Input, OptionList, Static

from loro import app
from loro.app import LoroApp
from loro.audio.io import RECORD_RATE, Clip, write_wav
from loro.audio.recordings import Recording, Recordings
from loro.config import REPO_DATA, Config
from loro.core.content import Phrase, load_units, load_words
from loro.core.db import Database, Take
from loro.core.grading import Result
from loro.core.session import Question
from loro.core.study import Study
from loro.core.translate import Draft, TranslationError
from loro.screens.answer import comparison
from loro.screens.dictation import Dictation
from loro.screens.grammar import GrammarScreen
from loro.screens.hear import HearDifference
from loro.screens.home import Home, ReviewStart
from loro.screens.listen_repeat import ListenRepeat
from loro.screens.review import Review
from loro.screens.sentences import AddSentence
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
        self.log.append([c.rate for c in clips])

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


class FakeTranslator:
    def translate(self, german: str, known: list[str]) -> Draft:
        assert "ser" in known
        if german == "quatsch":
            raise TranslationError("Not German.")
        return Draft(
            "No tengo tiempo.", german, "I don't have time.", "From tener.", ("Yo no.",), ("tener",)
        )


class FakeTts:
    def __init__(self) -> None:
        self.said: list[str] = []

    def get(self, text: str, scale: float) -> Clip:
        self.said.append(text)
        return Clip(
            np.zeros(10, np.int16), int(scale * 1000)
        )  # the rate shows which speed was used


Script = Callable[[Pilot, FakeAudio, Database], Awaitable[None]]


def run(
    tmp_path: Path,
    script: Script,
    tab: str = "2",
    size: tuple[int, int] = (100, 40),
    recordings: Sequence[Recording] = (),
) -> None:
    async def go() -> None:
        db, audio = Database(tmp_path / "loro.db"), FakeAudio()
        services = Services(
            db,
            audio,  # type: ignore
            FakeTts(),  # type: ignore
            Config(),
            tmp_path / "takes",
            FakeTranslator(),  # type: ignore
            Recordings(recordings),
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
        await press(pilot, "enter", "space", "s")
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
        assert not take.judged
        assert errors(db) == 0

    run(tmp_path, script)


def test_no_playback_while_recording(tmp_path: Path) -> None:
    async def script(pilot: Pilot, audio: FakeAudio, _db: Database) -> None:
        await press(pilot, "enter", "r", "space", "s")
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
        await press(pilot, "enter", "p")
        assert "No recording yet" in text(pilot, "#status")
        await press(pilot, "r", "p")  # stops the recording first
        assert not audio.recording
        assert len(takes(db, LA_CAMA)) == 1
        assert audio.log == [[RECORD_RATE]]
        assert text(pilot, "#status") == "Your latest recording."
        await press(pilot, "p", "C", "c")
        assert audio.log[1:] == [[RECORD_RATE], [1000, RECORD_RATE], [1500, RECORD_RATE]]
        await press(pilot, "r", "C")
        assert audio.log[-1] == [1000, RECORD_RATE]
        assert len(takes(db, LA_CAMA)) == 2

    run(tmp_path, script)


def test_c_records_the_end_of_the_word(tmp_path: Path) -> None:
    async def script(pilot: Pilot, audio: FakeAudio, db: Database) -> None:
        await press(pilot, "enter", "r")
        await pilot.press("c", "c")  # a second c changes nothing
        await pilot.pause(0.1)
        assert audio.recording
        assert "First the reference" in text(pilot, "#status")
        await pilot.app.workers.wait_for_complete()
        assert not audio.recording
        assert audio.log == [[1500, RECORD_RATE]]
        # Moving on during the last half second saves the take and spares the next recording.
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
        await press(pilot, "r", "escape")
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
        await press(pilot, "d", "r", "c")
        assert not audio.recording
        assert "Answer first" in text(pilot, "#status")
        screen = pilot.app.screen
        assert isinstance(screen, HearDifference)
        pair, target = screen.quiz.pair, screen.quiz.target
        await press(pilot, str(target), "r", "c")
        assert audio.log[-1] == [1000, RECORD_RATE]  # reference at normal speed, then the take
        await press(pilot, "p")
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
        await press(pilot, "down", "d")
        screen = pilot.app.screen
        assert isinstance(screen, HearDifference)
        assert audio.log == [[1000]]  # the question plays by itself, at normal speed
        assert "___" in text(pilot, "#sentence")
        await press(pilot, "s")
        assert audio.log[-1] == [1500]
        wrong = 3 - screen.quiz.target
        await press(pilot, str(wrong))
        assert "Not quite" in text(pilot, "#status")
        assert "___" not in text(pilot, "#sentence")
        await press(pilot, str(screen.quiz.target))  # now only plays the word
        assert db.pair_accuracy() == {"s/θ": (0, 1)}
        await press(pilot, "n", str(screen.quiz.target))
        assert "This round: 0/1" not in text(pilot, "#score")
        await press(pilot, "escape")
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
        await press(pilot, "enter")  # practise saying it, then come back
        assert text(pilot, "#es") == "el hombre"
        await press(pilot, "q")  # back to the answer
        assert pilot.app.screen is screen
        assert screen.phase == "answered"
        await press(pilot, "enter", "n")  # n goes straight to the next question
        assert pilot.app.screen is screen
        assert screen.phase == "ask"
        await press(pilot, "escape")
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
        await press(pilot, "escape")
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
        await press(pilot, "s", "enter")
        assert text(pilot, "#es") == word.es
        await press(pilot, "n")
        assert pilot.app.screen is screen
        assert screen.phase == "ask"
        assert screen.done == 1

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
        await press(pilot, "escape", "enter")
        await answer(pilot, "el hombre")
        await press(pilot, "n", "escape")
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


def test_today_mixes_everything_and_continues_later(tmp_path: Path) -> None:
    async def first(pilot: Pilot, audio: FakeAudio, _db: Database) -> None:
        assert "Today, 66 exercises" in text(pilot, "Today")
        await press(pilot, "enter")
        started = pilot.app.screen
        assert audio.mic_open
        await press(pilot, "escape")  # stop early
        assert isinstance(pilot.app.screen, Home)
        assert not audio.mic_open
        assert "go on" not in text(pilot, "Today")  # nothing was answered yet
        await press(pilot, "enter")  # the same kind goes on
        assert type(pilot.app.screen) is type(started)
        assert pilot.app.screen.sub_title == "Today, 66 left"
        await one_question(pilot)
        await press(pilot, "escape")
        assert "1 of " in text(pilot, "Today")

    async def second(pilot: Pilot, audio: FakeAudio, _db: Database) -> None:
        assert "1 of " in text(pilot, "Today")
        kinds, words = [], []
        await press(pilot, "enter")
        while not isinstance(screen := pilot.app.screen, Home):
            assert audio.mic_open
            if not kinds or kinds[-1] != type(screen):
                kinds.append(type(screen))
            if isinstance(screen, ListenRepeat):
                words.append(text(pilot, "#es"))
            await one_question(pilot)
            assert len(kinds) < 100
        assert set(kinds) == {ListenRepeat, Review, HearDifference, Dictation, GrammarScreen}
        assert len(kinds) > 8
        assert len(set(words)) == len(words)  # each turn has another word
        assert not audio.mic_open
        assert "Done for today" in text(pilot, "Today")
        assert "new words" in text(pilot, "Today")
        await press(pilot, "enter", "escape", "s")
        assert "skipped" in text(pilot, "Today")

    run(tmp_path, first, tab="1")
    run(tmp_path, second, tab="1")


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
        await press(pilot, "enter", "X")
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
        assert "p practises" in text(pilot, "#status")
        await press(pilot, "p")
        assert isinstance(pilot.app.screen, ListenRepeat)
        assert text(pilot, "#es") == "el hombre"
        await press(pilot, "r", "c")
        assert len(takes(db, "el hombre")) == 1
        await press(pilot, "n")  # back to rate it, with the meaning shown
        assert pilot.app.screen is screen
        assert screen.phase == "grade"
        assert "der Mann" in text(pilot, "#reveal")
        await press(pilot, "p", "q", "3")
        assert screen.phase == "ask"
        # p is a letter while typing, and must not give away the meaning of a known word
        while screen.question and screen.question.kind != "produce":
            await press(pilot, "enter", "3")
        await press(pilot, "p")
        assert pilot.app.screen is screen
        assert screen.query_one(Input).value == "p"
        await press(pilot, "enter", "p")
        assert isinstance(pilot.app.screen, ListenRepeat)

    run(tmp_path, script)


def test_p_does_not_give_away_a_known_word(tmp_path: Path) -> None:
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
        await press(pilot, "p")
        assert pilot.app.screen is screen
        assert screen.phase == "ask"

    run(tmp_path, script)


def test_no_mic_mode(tmp_path: Path) -> None:
    async def script(pilot: Pilot, audio: FakeAudio, db: Database) -> None:
        learn(pilot, 4)
        await press(pilot, "m")
        assert pilot.app.screen.sub_title == "no microphone"
        assert "Today, 62 exercises" in text(pilot, "Today")
        assert "needs the microphone" in text(pilot, "Today")
        # Listening still works, without recording
        await press(pilot, "2", "enter", "space", "r", "c")
        assert audio.log == [[1500]]
        assert not audio.recording
        assert text(pilot, "#takes") == ""
        await press(pilot, "q", "d", "1")
        assert "records" not in text(pilot, "#status")
        await press(pilot, "q", "1", "enter")
        kinds = set()
        while not isinstance(screen := pilot.app.screen, Home):
            assert not audio.mic_open
            kinds.add(type(screen))
            await one_question(pilot)
        assert kinds == {Review, HearDifference, Dictation, GrammarScreen}
        assert "except for what needs the microphone" in text(pilot, "Today")
        await press(pilot, "m")  # the rest of the plan is still there
        assert "with: Listen and repeat" in text(pilot, "Today")

    run(tmp_path, script, tab="1")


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
        await press(pilot, "ctrl+g")
        assert "drop -ar" in text(pilot, "#reveal")
        await press(pilot, "ctrl+g")
        assert text(pilot, "#reveal") == ""
        await answer(pilot, ex.sentence.verb)  # the infinitive
        assert "Not the right verb form" in text(pilot, "#status")
        assert "is the basic form" in text(pilot, "#reveal")
        assert "▶" in text(pilot, "#reveal")
        assert tts.said[-1] == ex.phrase.es
        await press(pilot, "p")
        assert isinstance(pilot.app.screen, ListenRepeat)
        await press(pilot, "n")  # goes on to the next exercise
        assert screen.phase == "ask"
        assert screen.exercise
        await answer(pilot, screen.exercise.expected)
        assert "Right" in text(pilot, "#status")
        await press(pilot, "plus")  # the next rule at once
        assert screen.phase == "lesson"
        await press(pilot, "q", "5")
        assert "Verb forms · grammar" in str(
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
        assert "space play" in first
        assert "esc back" in second
        await pilot.resize_terminal(100, 30)
        await pilot.pause()
        above, only = bar(pilot, 2)
        assert "space play" in only
        assert "esc back" in only
        assert "play" not in above
        await pilot.resize_terminal(50, 45)
        await pilot.pause()
        await press(pilot, "q", "3", "enter", "enter")  # a card with an answer
        first, second = bar(pilot, 2)
        assert "rate" in first
        assert "esc back" in second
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
        before = status.region
        await press(pilot, "down", "pagedown")
        assert card.scroll_y == 18
        assert status.region == before  # stays in place
        await press(pilot, "3")
        assert card.scroll_y == 0

    run(tmp_path, script, size=(80, 24))


def test_add_a_sentence_in_the_middle_of_a_review(tmp_path: Path) -> None:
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
            b.binding.description == "add sentence" and b.binding.show
            for b in home.active_bindings.values()
        )
        await press(pilot, "3", "enter")
        review = pilot.app.screen
        assert isinstance(review, Review)
        await press(pilot, "ctrl+n", "ctrl+n")  # twice opens it only once
        await answer(pilot, "quatsch")
        await translated(pilot)
        assert "Not German." in text(pilot, "#status")
        assert pilot.app.screen.query_one(Input).value == "quatsch"  # to be corrected
        pilot.app.screen.query_one(Input).value = ""
        await answer(pilot, "Ich habe keine Zeit.")
        await translated(pilot)
        shown = text(pilot, "#reveal")
        for part in ("No tengo tiempo.", "Ich habe", "From tener.", "Yo no.", "tener = haben"):
            assert part in shown
        assert db.own_sentences() == []  # not before Enter
        await press(pilot, "enter")
        assert "Added" in text(pilot, "#status")
        assert len(db.own_sentences()) == 1
        await answer(pilot, "Noch einmal")
        await translated(pilot)
        assert "already" in text(pilot, "#status")
        await press(pilot, "d", "escape")
        assert pilot.app.screen is review
        await one_question(pilot)
        assert review.question
        assert review.question.word.own
        assert "My sentence" in str(review.query_one("#card").border_title)
        await answer(pilot, "yo no")
        assert "Right" in text(pilot, "#status")
        assert "x plays" not in text(pilot, "#reveal")
        await press(pilot, "plus")
        assert "Next: tener, " in text(pilot, "#status")
        await press(pilot, "q", "3")
        assert "from your sentences and grammar exercises" in text(pilot, "ReviewStart")
        await press(pilot, "7")
        assert "From tener." in text(pilot, "#sentence")
        await press(pilot, "enter")
        assert isinstance(pilot.app.screen, Review)
        await press(pilot, "escape", "d")
        assert "Press d again" in text(pilot, "#sentence")
        assert len(db.own_sentences()) == 1
        await press(pilot, "d")
        assert db.own_sentences() == []

    run(tmp_path, script)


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
        await press(pilot, "v", "r", "c", "C", "p", "3")  # nothing gives the text away
        assert audio.log == [[32000]]
        assert not audio.recording
        assert text(pilot, "#es") == "What do you hear?"
        assert text(pilot, "#gloss") == ""
        await press(pilot, "s", "enter")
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


def test_the_man_comes_first_and_v_plays_the_others(tmp_path: Path) -> None:
    async def script(pilot: Pilot, audio: FakeAudio, _db: Database) -> None:
        said = pilot.app.screen.services.tts.said  # type: ignore
        await press(pilot, "enter")  # el hombre, which has no recording
        assert said == ["el hombre"]
        await press(pilot, "v", "enter")  # its example has one, so it follows with the meaning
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
        await press(pilot, "escape")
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
        await focus(events.AppFocus(), 0.5)  # back before the time is up
        assert "rest" not in audio.log
        audio.recording = True
        await focus(events.AppBlur(), 0.5)
        assert "rest" not in audio.log
        audio.recording = False
        await pilot.pause(0.5)
        assert audio.log.count("rest") == 1
        audio.log.clear()
        await focus(events.AppFocus(), 0.1)
        assert audio.log == ["resume"]

    monkeypatch.setattr(app, "AWAY_SECONDS", 0.2)
    run(tmp_path, script)
