"""Base for screens where the user records an item and compares it with the reference."""

import sqlite3
import threading
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import ClassVar

import numpy as np
from rich.text import Text
from textual.binding import Binding
from textual.timer import Timer

from loro.audio.io import RECORD_RATE, AudioError, Clip, match_loudness, read_wav, write_wav
from loro.core.db import KEEP_TAKES, Item
from loro.core.language import later, tr
from loro.core.study import Turn
from loro.screens import theme
from loro.screens.playback import PlaybackScreen
from loro.screens.static import Static
from loro.services import Services

QUIET_PEAK = 0.01  # playback is boosted, so only a nearly empty take is a problem
CLIPPED_PEAK = 0.99
TAIL_SECONDS = 0.2  # c keeps recording this long, for the end of the word
# The reference waits this long. It is heard at least 0.06 s later, so not in the recording.
PAUSE_SECONDS = 0.15
COMPARING = later("First the reference, then you.")
PLAYING = later("Your latest recording.")
NOTHING = Clip(np.zeros(0, np.int16), RECORD_RATE)


def pause() -> Clip:
    """Runs in the playback thread."""
    time.sleep(PAUSE_SECONDS)
    return NOTHING


class PracticeScreen(PlaybackScreen):
    """Subclasses must also compose a Static with id "takes" and set `item`."""

    BINDINGS: ClassVar = [
        Binding("p,space", "play", "play", key_display="p/P"),
        Binding("P", "play_other", "play, other speed", show=False),
        Binding("r", "record", "record"),
        Binding("c", "compare", "compare", key_display="c/C"),
        Binding("C", "compare_other", "compare, other speed", show=False),
        Binding("m", "play_take", "me"),
    ]
    NO_ITEM: ClassVar[str] = ""  # shown when there is nothing to record yet

    item: Item | None = None

    def __init__(self, services: Services, turn: Turn | None = None) -> None:
        super().__init__(services, turn)
        self.tail: Timer | None = None  # runs while a recording is ending
        self.playing = COMPARING  # what is heard meanwhile
        self.saved = threading.Event()  # new_take is ready
        self.new_take: Path | None = None

    def on_mount(self) -> None:
        self.set_interval(0.1, self.tick)
        try:
            self.services.audio.open_mic()  # wake it now, so that r records at once
        except (AudioError, OSError) as error:
            self.status(tr("No microphone: {error}", error=error), "bad")

    def check_action(self, action: str, parameters: tuple[object, ...]) -> bool | None:
        if action in ("record", "compare", "compare_other", "play_take"):
            return self.services.audio.use_mic
        return super().check_action(action, parameters)

    def on_unmount(self) -> None:
        self.services.audio.close_mic()

    def action_back(self) -> None:
        self.finish_recording()
        super().action_back()

    def action_leave(self) -> None:
        self.finish_recording()  # a running recording is saved, never lost
        super().action_leave()

    def may_play(self) -> bool:
        if self.services.audio.recording:
            self.status(tr("Still recording. Press r to stop first."))
            return False
        return True

    def show_takes(self) -> None:
        if self.item is None or not self.services.audio.use_mic:
            self.query_one("#takes", Static).update("")
            return
        count = len(self.services.db.takes(self.item.id))
        dots = Text.assemble(
            (tr("Takes: "), theme.MUTED),
            (" ".join("●" * count + "○" * (KEEP_TAKES - count)), theme.ORANGE),
        )
        self.query_one("#takes", Static).update(dots)

    def action_compare(self) -> None:
        self.play_latest(COMPARING, other=False)

    def action_compare_other(self) -> None:
        self.play_latest(COMPARING, other=True)

    def action_play_take(self) -> None:
        self.play_latest(PLAYING)

    def play_latest(self, message: str, *, other: bool | None = None) -> None:
        """The latest take, after the reference if other is given: at the usual or the other speed.
        Ends a running recording."""
        if self.tail is not None:
            return  # already on its way
        item = self.item
        if item is None:
            self.status(tr(self.NO_ITEM))
            return
        self.remember(*(() if other is None else (item.es,)))
        before = [] if other is None else [self.voice(item.es, other=other, who=self._who)]
        if self.services.audio.recording:
            # Keep the end of a word that is still being said, but nothing of the reference.
            self.playing = message
            self.tail = self.set_timer(TAIL_SECONDS, self.end_tail)
            self.saved.clear()
            self.play([pause, *before, self.ending_take])
            return
        takes = self.services.db.takes(item.id)
        if not takes:
            self.status(tr("No recording yet. Press r to record."))
            return
        latest = takes[-1].wav
        self.status(message)
        self.play([*before, lambda: match_loudness(read_wav(latest))])

    def end_tail(self) -> None:
        hint = self.finish_recording()
        if hint is not None:
            self.status(self.playing + hint)

    def ending_take(self) -> Clip:
        """Runs in the playback thread. Waits for a recording that is just ending."""
        if not self.saved.wait(TAIL_SECONDS + 2) or self.new_take is None:
            return NOTHING
        return match_loudness(read_wav(self.new_take))

    # Recording

    def action_record(self) -> None:
        if self.services.audio.recording:
            self.finish_recording()
            return
        if self.item is None:
            self.status(tr(self.NO_ITEM))
            return
        self.workers.cancel_group(self, "playback")
        try:
            self.services.audio.start_recording()
        except (AudioError, OSError) as error:
            self.status(tr("Could not record: {error}", error=error), "bad")
            return
        self.tick()

    def tick(self) -> None:
        audio = self.services.audio
        if not audio.recording:
            return
        if audio.full:
            self.finish_recording()
            return
        if self.tail is not None:
            self.status(self.playing)
            return
        if not audio.awake:
            self.status(tr("Waking the microphone, wait..."))
            return
        bar = "█" * round(min(audio.level * 2, 1) * 20)
        self.status(tr("● Recording: r stops, c stops and compares\n{bar}", bar=bar), "bad")

    def finish_recording(self) -> str | None:
        """Stop and save. Returns a hint about the level ("" if fine), or None if nothing was saved."""
        item = self.item
        if item is None or not self.services.audio.recording:
            return None
        if self.tail is not None:
            self.tail.stop()
            self.tail = None
        self.new_take = None
        try:
            return self.save_recording(item)
        finally:
            self.saved.set()  # also after a failure, as playback may be waiting

    def save_recording(self, item: Item) -> str | None:
        try:
            clip = self.services.audio.stop_recording()
            if not clip.samples.size:
                self.status(tr("No sound arrived from the microphone."))
                return None
            stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%f")
            path = self.services.takes_dir / f"{item.id}-{stamp}.wav"
            write_wav(path, clip)
            self.services.db.add_take(item.id, path)
            self.new_take = path
        except (AudioError, OSError, sqlite3.Error) as error:
            self.status(tr("Could not save the recording: {error}", error=error), "bad")
            return None
        self.show_takes()
        hint = ""
        if clip.peak < QUIET_PEAK:
            hint = tr("\nVery quiet: move closer to the microphone.")
        elif clip.peak > CLIPPED_PEAK:
            hint = tr("\nToo loud: move away from the microphone.")
        self.status(
            tr(
                "Recorded {seconds:.1f} s. Press c to compare, m to hear only you.{hint}",
                seconds=clip.seconds,
                hint=hint,
            )
        )
        return hint
