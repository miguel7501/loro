"""Listen and repeat: play, record, compare."""

import sqlite3
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import ClassVar

from textual import work
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical
from textual.screen import Screen
from textual.widgets import Footer, Header, Static
from textual.worker import get_current_worker

from loro.audio.io import MAX_SECONDS, Audio, AudioError, Clip, read_wav, write_wav
from loro.audio.tts import Tts
from loro.config import Config
from loro.core.db import KEEP_TAKES, Database, Item

QUIET_PEAK = 0.05
CLIPPED_PEAK = 0.99


class ListenRepeat(Screen[None]):
    BINDINGS: ClassVar = [
        Binding("space", "play", "play"),
        Binding("s", "play_normal", "normal speed"),
        Binding("r", "record", "record / stop"),
        Binding("c", "compare", "compare"),
        Binding("q", "app.quit", "quit"),
    ]
    CSS = """
    ListenRepeat { align: center middle; }
    #card { width: 60; height: auto; border: round $primary; padding: 1 3; }
    #es { text-style: bold; }
    #gloss { color: $text-muted; margin-bottom: 1; }
    #status { margin-top: 1; height: 2; }
    """

    def __init__(
        self, item: Item, db: Database, audio: Audio, tts: Tts, config: Config, takes: Path
    ) -> None:
        super().__init__()
        self.item, self.db, self.audio, self.tts = item, db, audio, tts
        self.config, self.takes_dir = config, takes

    def compose(self) -> ComposeResult:
        yield Header()
        with Vertical(id="card") as card:
            card.border_title = "Listen and repeat"
            yield Static(self.item.es, id="es", markup=False)
            yield Static(f"{self.item.de} · {self.item.en}", id="gloss", markup=False)
            yield Static(id="takes", markup=False)
            yield Static("Press space to listen.", id="status", markup=False)
        yield Footer()

    def on_mount(self) -> None:
        self.show_takes()
        self.set_interval(0.1, self.tick)

    def show_takes(self) -> None:
        count = len(self.db.takes(self.item.id))
        self.query_one("#takes", Static).update(
            "Takes: " + " ".join("●" * count + "○" * (KEEP_TAKES - count))
        )

    def status(self, text: str) -> None:
        self.query_one("#status", Static).update(text)

    # Playback

    def reference(self, scale: float) -> Callable[[], Clip]:
        return lambda: self.tts.get(self.item.es, scale)

    def action_play(self) -> None:
        self.start_playback([self.reference(self.config.slow_scale)], "Playing (slow)")

    def action_play_normal(self) -> None:
        self.start_playback([self.reference(self.config.normal_scale)], "Playing (normal speed)")

    def action_compare(self) -> None:
        takes = self.db.takes(self.item.id)
        if not takes:
            self.status("Nothing to compare yet. Press r to record.")
            return
        latest = takes[-1].wav
        self.start_playback(
            [self.reference(self.config.slow_scale), lambda: read_wav(latest)],
            "Reference, then you",
        )

    def start_playback(self, sources: list[Callable[[], Clip]], label: str) -> None:
        if self.audio.recording:
            self.status("Still recording. Press r to stop first.")
            return
        self.status(label)
        self.play_worker(sources, self.audio.claim())

    @work(thread=True, exclusive=True, group="playback")
    def play_worker(self, sources: list[Callable[[], Clip]], ticket: int) -> None:
        worker = get_current_worker()
        try:
            self.audio.play([source() for source in sources], ticket)
            message = ""
        except Exception as error:  # noqa: BLE001 - voice or device trouble must not end the app
            message = f"Could not play: {error}"
        if not worker.is_cancelled:
            self.app.call_from_thread(self.status, message)

    # Recording

    def action_record(self) -> None:
        if self.audio.recording:
            self.finish_recording()
            return
        self.workers.cancel_group(self, "playback")
        try:
            self.audio.start_recording()
        except (AudioError, OSError) as error:
            self.status(f"Could not record: {error}")
            return
        self.tick()

    def tick(self) -> None:
        if not self.audio.recording:
            return
        if self.audio.full:
            self.finish_recording()
            return
        bar = "█" * round(min(self.audio.level * 2, 1) * 20)
        self.status(f"● Recording, r to stop (max {MAX_SECONDS} s)\n{bar}")

    def finish_recording(self) -> None:
        try:
            clip = self.audio.stop_recording()
            if not clip.samples.size:
                self.status("No sound arrived from the microphone.")
                return
            stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%f")
            path = self.takes_dir / f"{self.item.id}-{stamp}.wav"
            write_wav(path, clip)
            self.db.add_take(self.item.id, path)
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
