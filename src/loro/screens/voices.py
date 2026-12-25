"""Listen and understand: hear a native speaker, then see the text and the meaning."""

from typing import ClassVar

from rich.text import Text
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical
from textual.widgets import Header, Static

from loro.core.listening import Heard, ListeningSession
from loro.core.study import Turn
from loro.screens import theme
from loro.screens.ask import UNANSWERED, Card
from loro.screens.key_bar import KeyBar
from loro.screens.practice import PracticeScreen
from loro.services import Services

CREDIT = "Voices: Sharvard corpus · CC BY 4.0"


class RealVoices(PracticeScreen):
    AFTER: ClassVar = {
        *("rate", "record", "play_take", "compare", "compare_other", "other_voice")
    }  # once the text is shown
    BINDINGS: ClassVar = [
        Binding("enter", "reveal", "show"),
        Binding("1", "rate(1)", "rate", key_display="1-4"),
        Binding("2", "rate(2)", "hard", show=False),
        Binding("3", "rate(3)", "good", show=False),
        Binding("4", "rate(4)", "easy", show=False),
        Binding("space", "play", "play"),
        Binding("s", "play_other", "speed"),
        Binding("r", "record", "record"),
        Binding("p", "play_take", "me"),
        Binding("c", "compare", "compare", key_display="c/C"),
        Binding("C", "compare_other", "compare, other speed", show=False),
        Binding("escape,q", "back", "back"),
    ]
    CSS = """
    RealVoices { align: center middle; }
    #card { width: 72; }
    #es { text-style: bold; color: $accent; }
    #gloss { color: $foreground; }
    #new { margin: 1 0; }
    #status { margin-top: 1; height: 2; }
    #credit { color: $text-muted; }
    """

    def __init__(
        self, services: Services, session: ListeningSession, turn: Turn | None = None
    ) -> None:
        super().__init__(services, turn)
        self.session = session
        self.heard: Heard | None = None
        self.shown = False

    def compose(self) -> ComposeResult:
        yield Header()
        with Vertical(id="card") as card:
            card.border_title = "Listen and understand"
            yield Static(id="es", markup=False)
            yield Static(id="gloss", markup=False)
            yield Static(id="new", markup=False)
            yield Static(id="takes", markup=False)
            yield Static(id="status", markup=False)
            yield Static(CREDIT, id="credit", markup=False)
        yield KeyBar()

    def on_mount(self) -> None:
        self.ask()

    def check_action(self, action: str, parameters: tuple[object, ...]) -> bool | None:
        if action in self.AFTER and not self.shown:
            return False
        if action == "reveal":
            return self.heard is not None and not self.shown
        if action in ("play", "play_other"):
            return self.heard is not None
        return super().check_action(action, parameters)

    def ask(self) -> None:
        self.item = None
        self.shown = False
        self.heard = self.session.next()
        self.query_one("#gloss", Static).update("")
        self.query_one("#new", Static).update("")
        self.show_takes()
        self.refresh_bindings()
        if self.heard is None:
            self.query_one("#es", Static).update("Nothing here yet.")
            self.status("Learn a few more words in Review first. Esc goes back.")
            return
        self.query_one("#es", Static).update("What do you hear?")
        self.status("Think of the meaning, then press Enter. s plays it slowly.")
        self.action_play()

    def action_reveal(self) -> None:
        assert self.heard
        phrase = self.heard.recording.phrase
        self.shown = True
        (self.item,) = self.services.db.items_for([phrase])
        self.query_one("#es", Static).update(phrase.es)
        self.query_one("#gloss", Static).update(phrase.gloss)
        new = Text()
        for word in self.session.new_words(self.heard):
            new.append("New: ", theme.HEADING).append(word.shown, theme.SPANISH)
            new.append(f"  {word.de} · {word.en}\n", theme.TEXT)
        new.rstrip()
        self.query_one("#new", Static).update(new)
        self.show_takes()
        self.status(
            "Did you understand it? 1 no · 2 partly · 3 yes · 4 easily\nv plays other voices."
        )
        self.refresh_bindings()

    def action_rate(self, rating: int) -> None:
        assert self.heard
        self.finish_recording()  # a running recording is saved, never lost
        self.session.rate(self.heard, rating)
        if not self.turn_over():
            self.ask()

    def card(self) -> Card | None:
        if self.heard is None:
            return None
        task = "Listening: the learner hears a Spanish sentence and thinks of its meaning."
        if not self.shown:
            hidden = (
                f"{UNANSWERED} You are not told the text either. Help with listening in general."
            )
            return Card(self.heard, self.describe(task, hidden))
        phrase = self.heard.recording.phrase
        new = "\n".join(
            f"New: {w.shown} = {w.de} / {w.en}" for w in self.session.new_words(self.heard)
        )
        return Card(self.heard, self.describe(task, f"{phrase.es}\n{phrase.gloss}", new))

    # Sound

    def say(self, *, other: bool) -> None:
        assert self.heard
        if self.may_play():
            self.say_texts(self.heard.recording.phrase.es, other=other)

    def action_play(self) -> None:
        self.say(other=False)

    def action_play_other(self) -> None:
        self.say(other=True)
