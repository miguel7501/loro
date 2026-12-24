"""Listen and repeat: play, record, compare, for a list of items."""

import sqlite3
from datetime import UTC, datetime
from typing import ClassVar

from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical
from textual.widgets import Footer, Header, Static

from loro.audio.io import MAX_SECONDS, AudioError, read_wav, write_wav
from loro.core.db import KEEP_TAKES, Item
from loro.screens.playback import PlaybackScreen
from loro.services import Services

QUIET_PEAK = 0.05
CLIPPED_PEAK = 0.99


class ListenRepeat(PlaybackScreen):
    BINDINGS: ClassVar = [
        Binding("space", "play", "play"),
        Binding("s", "play_normal", "normal speed"),
        Binding("r", "record", "record / stop"),
        Binding("c", "compare", "compare"),
        Binding("n", "next", "next"),
        Binding("escape", "back", "back"),
    ]
    CSS = """
    ListenRepeat { align: center middle; }
    #card { width: 60; height: auto; border: round $primary; padding: 1 3; }
    #es { text-style: bold; }
    #gloss { color: $text-muted; margin-bottom: 1; }
    #status { margin-top: 1; height: 2; }
    """

    def __init__(self, services: Services, items: list[Item]) -> None:
        super().__init__(services)
        self.items = items
        self.index = 0

    @property
    def item(self) -> Item:
        return self.items[self.index]

    def compose(self) -> ComposeResult:
        yield Header()
        with Vertical(id="card"):
            yield Static(id="es", markup=False)
            yield Static(id="gloss", markup=False)
            yield Static(id="takes", markup=False)
            yield Static(id="status", markup=False)
        yield Footer()

    def on_mount(self) -> None:
        self.show_item()
        self.set_interval(0.1, self.tick)
        try:
            self.services.audio.open_mic()  # wake it now, so that r records at once
        except (AudioError, OSError) as error:
            self.status(f"No microphone: {error}")

    def on_unmount(self) -> None:
        self.services.audio.close_mic()

    def show_item(self) -> None:
        card = self.query_one("#card")
        card.border_title = "Listen and repeat"
        card.border_subtitle = f"{self.index + 1}/{len(self.items)}"
        self.query_one("#es", Static).update(self.item.es)
        self.query_one("#gloss", Static).update(f"{self.item.de} · {self.item.en}")
        self.show_takes()
        self.status("Press space to listen.")

    def show_takes(self) -> None:
        count = len(self.services.db.takes(self.item.id))
        dots = " ".join("●" * count + "○" * (KEEP_TAKES - count))
        self.query_one("#takes", Static).update(f"Takes: {dots}")

    # Playback

    def action_play(self) -> None:
        if self.may_play():
            self.play([self.voice(self.item.es)])

    def action_play_normal(self) -> None:
        if self.may_play():
            self.play([self.voice(self.item.es, slow=False)])

    def action_compare(self) -> None:
        if not self.may_play():
            return
        takes = self.services.db.takes(self.item.id)
        if not takes:
            self.status("Nothing to compare yet. Press r to record.")
            return
        latest = takes[-1].wav
        self.status("First the reference, then you.")
        self.play([self.voice(self.item.es), lambda: read_wav(latest)])

    def may_play(self) -> bool:
        if self.services.audio.recording:
            self.status("Still recording. Press r to stop first.")
            return False
        self.status("")
        return True

    # Moving on. A running recording is saved first, never lost.

    def action_next(self) -> None:
        self.finish_recording()
        self.services.audio.claim()
        if self.index + 1 == len(self.items):
            self.app.pop_screen()
            return
        self.index += 1
        self.show_item()

    def action_back(self) -> None:
        self.finish_recording()
        self.app.pop_screen()

    # Recording

    def action_record(self) -> None:
        if self.services.audio.recording:
            self.finish_recording()
            return
        self.workers.cancel_group(self, "playback")
        try:
            self.services.audio.start_recording()
        except (AudioError, OSError) as error:
            self.status(f"Could not record: {error}")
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
        self.status(f"● Recording, r to stop (max {MAX_SECONDS} s)\n{bar}")

    def finish_recording(self) -> None:
        if not self.services.audio.recording:
            return
        try:
            clip = self.services.audio.stop_recording()
            if not clip.samples.size:
                self.status("No sound arrived from the microphone.")
                return
            stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%f")
            path = self.services.takes_dir / f"{self.item.id}-{stamp}.wav"
            write_wav(path, clip)
            self.services.db.add_take(self.item.id, path)
        except (AudioError, OSError, sqlite3.Error) as error:
            self.status(f"Could not save the recording: {error}")
            return
        self.show_takes()
        hint = ""
        if clip.peak < QUIET_PEAK:
            hint = "\nVery quiet: move closer to the microphone."
        elif clip.peak > CLIPPED_PEAK:
            hint = "\nToo loud: move away from the microphone."
        self.status(f"Recorded {clip.seconds:.1f} s. Press c to compare.{hint}")
