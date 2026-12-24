"""Base for screens where the user records an item and compares it with the reference."""

import sqlite3
from datetime import UTC, datetime
from typing import ClassVar

from rich.text import Text
from textual.widgets import Static

from loro.audio.io import AudioError, match_loudness, read_wav, write_wav
from loro.core.db import KEEP_TAKES, Item
from loro.screens import theme
from loro.screens.playback import PlaybackScreen

QUIET_PEAK = 0.01  # playback is boosted, so only a nearly empty take is a problem
CLIPPED_PEAK = 0.99


class PracticeScreen(PlaybackScreen):
    """Subclasses must also compose a Static with id "takes" and set `item`."""

    SLOW: ClassVar[bool] = True  # speed of the reference when comparing
    NO_ITEM: ClassVar[str] = ""  # shown when there is nothing to record yet

    item: Item | None = None

    def on_mount(self) -> None:
        self.set_interval(0.1, self.tick)
        try:
            self.services.audio.open_mic()  # wake it now, so that r records at once
        except (AudioError, OSError) as error:
            self.status(f"No microphone: {error}", "bad")

    def on_unmount(self) -> None:
        self.services.audio.close_mic()

    def action_back(self) -> None:
        self.finish_recording()  # a running recording is saved, never lost
        self.app.pop_screen()

    def may_play(self) -> bool:
        if self.services.audio.recording:
            self.status("Still recording. Press r to stop first.")
            return False
        return True

    def show_takes(self) -> None:
        if self.item is None:
            self.query_one("#takes", Static).update("")
            return
        count = len(self.services.db.takes(self.item.id))
        dots = Text.assemble(
            ("Takes: ", theme.MUTED),
            (" ".join("●" * count + "○" * (KEEP_TAKES - count)), theme.ORANGE),
        )
        self.query_one("#takes", Static).update(dots)

    def action_compare(self) -> None:
        hint = ""
        if self.services.audio.recording:
            saved = self.finish_recording()
            if saved is None:
                return
            hint = saved
        item = self.item
        if item is None:
            self.status(self.NO_ITEM)
            return
        takes = self.services.db.takes(item.id)
        if not takes:
            self.status("Nothing to compare yet. Press r to record.")
            return
        latest = takes[-1].wav
        self.status(f"First the reference, then you.{hint}")
        self.play([self.voice(item.es, slow=self.SLOW), lambda: match_loudness(read_wav(latest))])

    # Recording

    def action_record(self) -> None:
        if self.services.audio.recording:
            self.finish_recording()
            return
        if self.item is None:
            self.status(self.NO_ITEM)
            return
        self.workers.cancel_group(self, "playback")
        try:
            self.services.audio.start_recording()
        except (AudioError, OSError) as error:
            self.status(f"Could not record: {error}", "bad")
            return
        self.tick()

    def tick(self) -> None:
        audio = self.services.audio
        if not audio.recording:
            return
        if audio.full:
            self.finish_recording()
            return
        if not audio.awake:
            self.status("Waking the microphone, wait...")
            return
        bar = "█" * round(min(audio.level * 2, 1) * 20)
        self.status(f"● Recording: r stops, c stops and compares\n{bar}", "bad")

    def finish_recording(self) -> str | None:
        """Stop and save. Returns a hint about the level ("" if fine), or None if nothing was saved."""
        item = self.item
        if item is None or not self.services.audio.recording:
            return None
        try:
            clip = self.services.audio.stop_recording()
            if not clip.samples.size:
                self.status("No sound arrived from the microphone.")
                return None
            stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%f")
            path = self.services.takes_dir / f"{item.id}-{stamp}.wav"
            write_wav(path, clip)
            self.services.db.add_take(item.id, path)
        except (AudioError, OSError, sqlite3.Error) as error:
            self.status(f"Could not save the recording: {error}", "bad")
            return None
        self.show_takes()
        hint = ""
        if clip.peak < QUIET_PEAK:
            hint = "\nVery quiet: move closer to the microphone."
        elif clip.peak > CLIPPED_PEAK:
            hint = "\nToo loud: move away from the microphone."
        self.status(f"Recorded {clip.seconds:.1f} s. Press c to compare.{hint}")
        return hint
