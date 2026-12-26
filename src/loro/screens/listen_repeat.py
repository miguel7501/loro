"""Listen and repeat: play, record, compare, for a list of items."""

from typing import ClassVar

from rich.text import Text
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical
from textual.widgets import Header

from loro.core.content import Phrase
from loro.core.db import Item
from loro.core.study import Turn
from loro.screens.answer import phrase_text
from loro.screens.ask import Card
from loro.screens.key_bar import KeyBar
from loro.screens.practice import PracticeScreen
from loro.screens.speaking import spoken
from loro.screens.static import Static
from loro.services import Services


class ListenRepeat(PracticeScreen):
    BINDINGS: ClassVar = [
        Binding("enter,n,l,right", "next", "next"),
        Binding("e", "example", "sentence", key_display="e/E"),
        Binding("E", "example_other", "example, other speed", show=False),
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
        es = self.current.es
        self.query_one("#es", Static).update(spoken(Text(es), es))
        self.query_one("#gloss", Static).update(f"{self.current.de} · {self.current.en}")
        self.show_takes()
        voices = " v plays other voices." if self.recorded(item.es) else ""
        self.status(f"Press p to listen.{voices}")

    def check_action(self, action: str, parameters: tuple[object, ...]) -> bool | None:
        if action in ("example", "example_other"):
            return self.example is not None
        if action == "back" and self.turn is None:
            return self.index > 0
        return super().check_action(action, parameters)

    def action_example(self) -> None:
        """Switch between the word and its example sentence, to hear and practise either."""
        if self.example is None:
            return
        self.finish_recording()  # it belongs to what was shown until now
        word = self.items[self.index]
        (sentence,) = self.services.db.items_for([self.example])
        self.show(sentence if self.current == word else word)
        self.say(other=False)

    def action_example_other(self) -> None:
        if self.example and self.may_play():
            self.say_texts(self.example.es, other=True)

    def action_play(self) -> None:
        self.say(other=False)

    def action_play_other(self) -> None:
        self.say(other=True)

    def say(self, *, other: bool) -> None:
        if self.may_play():
            self.status("")
            self.say_texts(self.current.es, other=other)

    def card(self) -> Card | None:
        item, example = self.current, self.example
        more = (
            f"Example: {example.es} = {example.gloss}" if example and example.es != item.es else ""
        )
        task = "Pronunciation: the learner hears this, says it, and compares."
        return Card(
            self.items[self.index],
            self.describe(task, f"{item.es}\n{item.de} / {item.en}", more),
            Phrase(item.es, item.de, item.en),
        )

    def action_back(self) -> None:
        self.finish_recording()  # a running recording is saved, never lost
        if self.turn:  # these come in between other exercises
            super().action_back()
            return
        self.services.audio.claim()
        self.index -= 1
        self.show_item()

    def action_next(self) -> None:
        self.finish_recording()  # a running recording is saved, never lost
        if self.turn:
            item = self.items[self.index]
            phrase = Phrase(item.es, item.de, item.en)
            example = self.example.es if self.example else ""
            said = ("Listened and repeated.", "")
            text = phrase_text(phrase)
            self.keep(item.es, result=said, text=text, example=example, practise=phrase)
        self.services.audio.claim()
        if self.turn_over():
            return
        if self.index + 1 == len(self.items):
            self.dismiss(True)  # went through to the end
            return
        self.index += 1
        self.show_item()
