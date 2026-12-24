"""Listen and repeat: play, record, compare, for a list of items."""

from typing import ClassVar

from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical
from textual.widgets import Footer, Header, Static

from loro.core.db import Item
from loro.core.study import Stopwatch
from loro.screens.practice import PracticeScreen
from loro.services import Services


class ListenRepeat(PracticeScreen):
    BINDINGS: ClassVar = [
        Binding("space", "play", "play"),
        Binding("s", "play_normal", "normal speed"),
        Binding("r", "record", "record/stop"),
        Binding("c", "compare", "compare"),
        Binding("n", "next", "next"),
        Binding("escape,q", "back", "back"),
    ]
    CSS = """
    ListenRepeat { align: center middle; }
    #card { width: 64; }
    #es { text-style: bold; color: $accent; }
    #gloss { color: $foreground; margin-bottom: 1; }
    #status { margin-top: 1; height: 2; }
    """

    def __init__(
        self, services: Services, items: list[Item], watch: Stopwatch | None = None
    ) -> None:
        super().__init__(services, watch)
        self.items = items
        self.index = 0
        self.current = items[0]
        self.item = self.current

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

    def show_item(self) -> None:
        self.item = self.current = self.items[self.index]
        card = self.query_one("#card")
        card.border_title = "Listen and repeat"
        card.border_subtitle = f"{self.index + 1}/{len(self.items)}"
        self.query_one("#es", Static).update(self.current.es)
        self.query_one("#gloss", Static).update(f"{self.current.de} · {self.current.en}")
        self.show_takes()
        self.status("Press space to listen.")

    def action_play(self) -> None:
        self.say(slow=True)

    def action_play_normal(self) -> None:
        self.say(slow=False)

    def say(self, *, slow: bool) -> None:
        if self.may_play():
            self.status("")
            self.play([self.voice(self.current.es, slow=slow)])

    def action_next(self) -> None:
        self.finish_recording()  # a running recording is saved, never lost
        self.services.audio.claim()
        if self.time_up():
            return
        if self.index + 1 == len(self.items):
            self.dismiss(True)  # went through to the end
            return
        self.index += 1
        self.show_item()
