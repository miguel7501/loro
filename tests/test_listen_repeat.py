import asyncio
from collections.abc import Awaitable, Callable
from pathlib import Path

import numpy as np
from textual.pilot import Pilot
from textual.widgets import Static

from loro.app import LoroApp
from loro.audio.io import RECORD_RATE, Clip
from loro.config import REPO_DATA, Config
from loro.core.db import Database


class FakeAudio:
    def __init__(self) -> None:
        self.recording = self.full = False
        self.level = 0.5
        self.log: list[object] = []
        self.sample = 9000

    def claim(self) -> int:
        return 1

    def play(self, clips: list[Clip], _ticket: int) -> None:
        self.log.append([c.rate for c in clips])

    def start_recording(self) -> None:
        self.recording = True

    def stop_recording(self) -> Clip:
        self.recording = self.full = False
        return Clip(np.full(RECORD_RATE, self.sample, np.int16), RECORD_RATE)

    def close(self) -> None: ...


class FakeTts:
    def get(self, _text: str, scale: float) -> Clip:
        return Clip(
            np.zeros(10, np.int16), int(scale * 1000)
        )  # the rate shows which speed was used


Script = Callable[[Pilot, FakeAudio, Database], Awaitable[None]]


def run(tmp_path: Path, script: Script) -> None:
    async def go() -> None:
        db, audio = Database(tmp_path / "loro.db"), FakeAudio()
        db.import_phrases(REPO_DATA / "phrases.tsv")
        item = db.first_item()
        assert item
        app = LoroApp(item, db, audio, FakeTts(), Config(), tmp_path / "takes")  # type: ignore
        async with app.run_test() as pilot:
            await script(pilot, audio, db)

    asyncio.run(go())


async def press(pilot: Pilot, *keys: str) -> None:
    for key in keys:
        await pilot.press(key)
        await pilot.app.workers.wait_for_complete()
        await pilot.pause()


def text(pilot: Pilot, selector: str) -> str:
    return str(pilot.app.screen.query_one(selector, Static).content)


def test_space_is_slow_and_s_is_normal(tmp_path: Path) -> None:
    async def script(pilot: Pilot, audio: FakeAudio, _db: Database) -> None:
        await press(pilot, "space", "s")
        assert audio.log == [[1500], [1000]]

    run(tmp_path, script)


def test_record_then_compare_writes_no_error(tmp_path: Path) -> None:
    async def script(pilot: Pilot, audio: FakeAudio, db: Database) -> None:
        await press(pilot, "c")
        assert "Nothing to compare" in text(pilot, "#status")
        await press(pilot, "r", "r", "c")
        assert audio.log == [[1500, RECORD_RATE]]
        assert text(pilot, "#takes") == "Takes: ● ○ ○ ○ ○"
        (take,) = db.takes(1)
        assert take.wav.exists()
        assert not take.judged
        assert db.conn.execute("SELECT count(*) FROM error").fetchone()[0] == 0

    run(tmp_path, script)


def test_no_playback_while_recording(tmp_path: Path) -> None:
    async def script(pilot: Pilot, audio: FakeAudio, _db: Database) -> None:
        await press(pilot, "r", "space", "s", "c")
        assert audio.recording
        assert audio.log == []

    run(tmp_path, script)


def test_recording_stops_by_itself_when_full(tmp_path: Path) -> None:
    async def script(pilot: Pilot, audio: FakeAudio, db: Database) -> None:
        await press(pilot, "r")
        audio.full = True
        await pilot.pause(0.3)
        assert not audio.recording
        assert len(db.takes(1)) == 1

    run(tmp_path, script)


def test_quiet_take_gets_a_hint(tmp_path: Path) -> None:
    async def script(pilot: Pilot, audio: FakeAudio, _db: Database) -> None:
        audio.sample = 100
        await press(pilot, "r", "r")
        assert "Very quiet" in text(pilot, "#status")

    run(tmp_path, script)
