"""Listen and repeat: play, record, compare, for a list of items."""

from typing import ClassVar

from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical
from textual.widgets import Header, Static

from loro.core.content import Phrase
from loro.core.db import Item
from loro.core.study import Turn
from loro.screens.key_bar import KeyBar
from loro.screens.practice import PracticeScreen
from loro.services import Services


class ListenRepeat(PracticeScreen):
    BINDINGS: ClassVar = [
        Binding("space", "play", "play"),
        Binding("s", "play_normal", "normal"),
        Binding("r", "record", "record"),
        Binding("p", "play_take", "me"),
        Binding("c", "compare", "compare", key_display="c/C"),
        Binding("C", "compare_normal", "compare at normal speed", show=False),
        Binding("x", "example", "sentence"),
        Binding("X", "example_normal", "example, normal speed", show=False),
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

    def __init__(self, services: Services, items: list[Item], turn: Turn | None = None) -> None:
        super().__init__(services, turn)
        self.items = items
        self.index = 0
        self.current = items[0]
        self.example: Phrase | None = None
        self.item = self.current

    def compose(self) -> ComposeResult:
        yield Header()
        with Vertical(id="card"):
            yield Static(id="es", markup=False)
            yield Static(id="gloss", markup=False)
            yield Static(id="takes", markup=False)
            yield Static(id="status", markup=False)
        yield KeyBar()

    def on_mount(self) -> None:
        self.show_item()

    def show_item(self) -> None:
        self.example = self.services.db.example_of(self.items[self.index].id)
        self.refresh_bindings()
        self.show(self.items[self.index])

    def show(self, item: Item) -> None:
        self.item = self.current = item
        card = self.query_one("#card")
        card.border_title = "Listen and repeat"
        card.border_subtitle = f"{self.index + 1}/{len(self.items)}"
        self.query_one("#es", Static).update(self.current.es)
        self.query_one("#gloss", Static).update(f"{self.current.de} · {self.current.en}")
        self.show_takes()
        voices = " A real voice; v plays the computer voice." if self.recorded(item.es) else ""
        self.status(f"Press space to listen.{voices}")

    def check_action(self, action: str, parameters: tuple[object, ...]) -> bool | None:
        if action in ("example", "example_normal"):
            return self.example is not None
        return super().check_action(action, parameters)

    def action_example(self) -> None:
        """Switch between the word and its example sentence, to hear and practise either."""
        if self.example is None:
            return
        self.finish_recording()  # it belongs to what was shown until now
        word = self.items[self.index]
        (sentence,) = self.services.db.items_for([self.example])
        self.show(sentence if self.current == word else word)
        self.say(slow=True)

    def action_example_normal(self) -> None:
        if self.example and self.may_play():
            self.say_texts(self.example.es, slow=False)

    def action_play(self) -> None:
        self.say(slow=True)

    def action_play_normal(self) -> None:
        self.say(slow=False)

    def say(self, *, slow: bool) -> None:
        if self.may_play():
            self.status("")
            self.say_texts(self.current.es, slow=slow)

    def action_next(self) -> None:
        self.finish_recording()  # a running recording is saved, never lost
        self.services.audio.claim()
        if self.turn_over():
            return
        if self.index + 1 == len(self.items):
            self.dismiss(True)  # went through to the end
            return
        self.index += 1
        self.show_item()
