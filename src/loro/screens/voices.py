"""Real voices: hear a native speaker, understand, then see the text and compare the voices."""

from typing import ClassVar

from rich.text import Text
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical
from textual.widgets import Header, Static

from loro.audio.io import match_loudness, read_wav
from loro.core.db import Item
from loro.core.listening import Heard, ListeningSession
from loro.core.study import Study, Turn
from loro.screens import theme
from loro.screens.key_bar import KeyBar
from loro.screens.playback import Source
from loro.screens.practice import PracticeScreen
from loro.services import Services

CREDIT = "Voice: arh, from Castile · tatoeba.org · CC BY-NC-ND 3.0"


class RealVoices(PracticeScreen):
    SLOW = False
    AFTER: ClassVar = {"rate", "both", "record", "play_take", "compare"}  # once the text is shown
    BINDINGS: ClassVar = [
        Binding("enter", "reveal", "show"),
        Binding("1", "rate(1)", "rate", key_display="1-4"),
        Binding("2", "rate(2)", "hard", show=False),
        Binding("3", "rate(3)", "good", show=False),
        Binding("4", "rate(4)", "easy", show=False),
        Binding("space", "play", "play"),
        Binding("s", "play_slow", "slow"),
        Binding("v", "both", "both"),
        Binding("r", "record", "record"),
        Binding("p", "play_take", "me"),
        Binding("c", "compare", "compare"),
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
            card.border_title = "Real voices"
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
        if action in ("play", "play_slow"):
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
            "Did you understand it? 1 no · 2 partly · 3 yes · 4 easily\n"
            "v plays the real voice, then the computer voice."
        )
        self.refresh_bindings()

    def action_rate(self, rating: int) -> None:
        assert self.heard
        self.finish_recording()  # a running recording is saved, never lost
        self.session.rate(self.heard, rating)
        if not self.turn_over():
            self.ask()

    # Sound

    def real(self, *, slow: bool = False) -> Source:
        assert self.heard
        path = self.heard.recording.path(slow=slow)
        return lambda: match_loudness(read_wav(path))

    def reference(self, item: Item, *, slow: bool) -> Source:
        return self.real(slow=slow)

    def action_play(self) -> None:
        if self.may_play():
            self.play([self.real()])

    def action_play_slow(self) -> None:
        if self.may_play():
            self.play([self.real(slow=True)])

    def action_both(self) -> None:
        assert self.heard
        if self.may_play():
            self.status("First the real voice, then the computer voice.")
            self.play([self.real(), self.voice(self.heard.recording.phrase.es, slow=False)])


class VoicesStart(Static, can_focus=True):
    """Voices tab: what is waiting, and the key to start."""

    BINDINGS: ClassVar = [Binding("enter", "start", "start listening")]
    DEFAULT_CSS = "VoicesStart { padding: 1 2; height: 1fr; }"

    def __init__(self, services: Services, study: Study) -> None:
        super().__init__(markup=False)
        self.services, self.study = services, study

    def show(self) -> None:
        text = Text().append("Real voices\n", theme.HEADING)
        due, new, heard = self.study.listening().counts()
        for number, label in (
            (due, "due"),
            (new, "new sentences that fit your words"),
            (heard, "heard so far"),
        ):
            text.append(f"\n{number:>5}  ", theme.SPANISH).append(label)
        there, listed = len(self.study.recordings()), len(self.services.recordings)
        text.append("\n\nPress Enter to start.\n\n", theme.CYAN)
        if there < listed:
            text.append(
                f"{there} of {listed} recordings are downloaded. "
                "This gets the others: uv run loro setup\n\n",
                theme.TEXT,
            )
        text.append(
            "You hear a native speaker from Castile at natural speed. Work out what it means, then "
            "look. v plays the same sentence with both voices, so you can judge the computer "
            f"voice. More sentences fit as you learn more words.\n\n{CREDIT}",
            theme.MUTED,
        )
        self.update(text)

    def action_start(self) -> None:
        self.app.push_screen(RealVoices(self.services, self.study.listening()))
