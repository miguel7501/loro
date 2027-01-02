"""Listen and repeat: play, record, compare, for a list of items."""

from typing import ClassVar

from rich.text import Text
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical
from textual.widgets import Header

from loro.core.content import Phrase
from loro.core.db import Item
from loro.core.language import tr
from loro.core.study import Turn
from loro.screens import theme
from loro.screens.answer import phrase_text
from loro.screens.ask import Card
from loro.screens.key_bar import KeyBar
from loro.screens.practice import PracticeScreen
from loro.screens.speaking import MAN, spoken
from loro.screens.static import Static
from loro.services import Services


class ListenRepeat(PracticeScreen):
    KIND = "listen"
    BINDINGS: ClassVar = [
        Binding("enter,n,l,right", "next", "next"),
        Binding("x", "example", "sentence", key_display="x/X"),
        Binding("X", "example_other", "example, other speed", show=False),
        Binding("v", "other_voice", "voice"),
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
        self.finished: set[int] = set()  # h goes back, and nothing counts twice
        self.current = items[0]
        self.example: Phrase | None = None
        self.item = self.current
        self.picked = MAN  # who says it, if they can

    def compose(self) -> ComposeResult:
        yield Header()
        with Vertical(id="card"):
            yield Static(id="es", markup=False)
            yield Static(id="gloss", markup=False)
            yield Static(id="voices", markup=False)
            yield Static(id="takes", markup=False)
            yield Static(id="status", markup=False)
        yield KeyBar()

    def on_mount(self) -> None:
        self.show_item()

    def show_item(self) -> None:
        # In Today, the items before this one are done
        items = self.items[self.index :] if self.turn else self.items
        index = 0 if self.turn else self.index
        noted = {"items": [i.id for i in items], "index": index}
        self.note_place(self.items[self.index].es, noted)
        self.example = self.services.db.example_of(self.items[self.index].id)
        self.picked = MAN
        self.refresh_bindings()
        self.show(self.items[self.index])

    def show(self, item: Item) -> None:
        self.item = self.current = item
        card = self.query_one("#card")
        card.border_title = tr("Listen and repeat")
        card.border_subtitle = f"{self.index + 1}/{len(self.items)}"
        es = self.current.es
        self.query_one("#es", Static).update(spoken(Text(es), es))
        self.query_one("#gloss", Static).update(f"{self.current.de} · {self.current.en}")
        self.show_voices()
        self.show_takes()
        self.status(tr("Press p to listen."))

    def show_voices(self) -> None:
        voices, who = self.voices(self.current.es), self.speaker()
        text = Text(tr("Voices: ") if len(voices) > 1 else tr("Voice: "), theme.MUTED)
        for number, voice in enumerate(voices):
            text.append("   " if number else "")
            style = f"bold {theme.ORANGE}" if voice == who else theme.MUTED
            text.append(f"▶ {tr(voice)}" if voice == who else tr(voice), style)
        self.query_one("#voices", Static).update(text)

    def speaker(self) -> str:
        """The one that was picked, or the best one if they do not say this."""
        voices = self.voices(self.current.es)
        return self.picked if self.picked in voices else voices[0]

    def remember(self, *texts: str) -> None:
        super().remember(*texts)
        if texts == (self.current.es,):
            self._who = self.speaker()

    def action_other_voice(self) -> None:
        """The next one in the list, which stays for p, P, c and C."""
        voices = self.voices(self.current.es)
        if len(voices) > 1 and self.may_play():
            self.picked = voices[(voices.index(self.speaker()) + 1) % len(voices)]
            self.show_voices()
            self.say(other=False)

    def check_action(self, action: str, parameters: tuple[object, ...]) -> bool | None:
        if action in ("example", "example_other"):
            return self.example is not None
        if action == "back" and self.turn is None:
            return self.index > 0
        if action == "other_voice":
            return len(self.voices(self.current.es)) > 1
        return super().check_action(action, parameters)

    def action_example(self) -> None:
        """Switch between the word and its example sentence, to hear and practise either."""
        if self.example is None:
            return
        self.finish_recording()  # it belongs to what was shown until now
        word = self.items[self.index]
        (sentence,) = self.services.db.items_for([self.example])
        self.show(sentence if self.current == word else word)
        self.refresh_bindings()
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
            said = (tr("Listened and repeated."), "")
            text = phrase_text(phrase)
            self.keep(item.es, result=said, text=text, example=example, practise=phrase)
            self.note_place()
        self.services.audio.claim()
        new = self.index not in self.finished
        self.finished.add(self.index)
        if self.turn_over(counts=new):
            return
        if self.index + 1 == len(self.items):
            self.nothing_left()
            self.dismiss(True)  # went through to the end
            return
        self.index += 1
        self.show_item()
