"""The start screen with its tabs."""

from typing import ClassVar

from rich.text import Text
from textual.app import ComposeResult
from textual.binding import Binding
from textual.screen import Screen
from textual.widgets import Header, OptionList, Static, TabbedContent, TabPane

from loro.core.study import Study
from loro.screens import theme
from loro.screens.dictation import Dictation
from loro.screens.errors import Errors
from loro.screens.grammar import GrammarTab
from loro.screens.key_bar import KeyBar
from loro.screens.review import Review
from loro.screens.sentences import SentencesTab
from loro.screens.sounds import Sounds
from loro.screens.today import Today
from loro.screens.voices import VoicesStart
from loro.services import Services

SHOWN = 6  # waiting words that are named


class ReviewStart(Static, can_focus=True):
    """Review tab: what is waiting, and the key to start."""

    BINDINGS: ClassVar = [Binding("enter", "start", "start review")]
    DEFAULT_CSS = "ReviewStart { padding: 1 2; height: 1fr; }"

    def __init__(self, services: Services, study: Study) -> None:
        super().__init__(markup=False)
        self.services, self.study = services, study

    def show(self) -> None:
        session = self.study.review()
        due, _left, known = session.counts()
        text = Text().append("Spaced repetition\n", theme.HEADING)
        for number, label in (
            (due, "due"),
            (session.new_today(), "new words today"),
            (known, "words started so far"),
            (len(session.resting()), "known well, resting for a day or more"),
        ):
            text.append(f"\n{number:>5}  ", theme.SPANISH).append(label)
        text.append("\n\nNew words waiting\n", theme.HEADING)
        met, others = self.study.new_words()
        text.append(f"\n{len(met):>5}  ", theme.SPANISH).append(
            "from your sentences and grammar exercises, asked first"
        )
        if met:
            names = ", ".join(met[:SHOWN]) + (", ..." if len(met) > SHOWN else "")
            text.append(f"\n       {names}", theme.MUTED)
        text.append(f"\n{others:>5}  ", theme.SPANISH).append("others")
        text.append("\n\nPress Enter to start.\n\n", theme.CYAN)
        text.append(
            "It goes on for as long as you like: when nothing is due and you do well, more new "
            "words come in. Words you got wrong come up more often. Those you know rest for a day, "
            "then for 2, 4, 8 days and so on.\n"
            "Want new words at once? Press + during the session, for 5 more.\n"
            "Every answer is saved at once, so you can stop at any point.",
            theme.MUTED,
        )
        self.update(text)

    def action_start(self) -> None:
        self.app.push_screen(Review(self.services, self.study.review()))


class DictationStart(Static, can_focus=True):
    """Dictation tab: what is waiting, and the key to start."""

    BINDINGS: ClassVar = [Binding("enter", "start", "start dictation")]
    DEFAULT_CSS = "DictationStart { padding: 1 2; height: 1fr; }"

    def __init__(self, services: Services, study: Study) -> None:
        super().__init__(markup=False)
        self.services, self.study = services, study

    def show(self) -> None:
        text = Text().append("Dictation\n\n", theme.HEADING)
        text.append(self.study.dictation().progress(), theme.SPANISH)
        text.append("\n\nPress Enter to start.\n\n", theme.CYAN)
        text.append(
            "You hear a word you have learned and type it. Once you got it right, you hear its "
            "short example sentence instead. Capitals and punctuation do not matter, accents do.",
            theme.MUTED,
        )
        self.update(text)

    def action_start(self) -> None:
        self.app.push_screen(Dictation(self.services, self.study.dictation()))


class Home(Screen[None]):
    TABS: ClassVar = (
        "today",
        "sounds",
        "review",
        "dictation",
        "errors",
        "grammar",
        "mine",
        "voices",
    )
    BINDINGS: ClassVar = [
        *(Binding(str(i), f"tab('{name}')", name, show=False) for i, name in enumerate(TABS, 1)),
        Binding("ctrl+n", "app.add_sentence", "add sentence", key_display="^n"),
        Binding("m", "microphone", "mic on/off"),
        Binding("q", "app.quit", "quit"),
    ]

    def __init__(self, services: Services, study: Study) -> None:
        super().__init__()
        self.services, self.study = services, study
        self.show_microphone()

    def show_microphone(self) -> None:
        self.sub_title = "" if self.services.audio.use_mic else "no microphone"

    def action_microphone(self) -> None:
        self.services.audio.use_mic = not self.services.audio.use_mic
        self.show_microphone()
        self.refresh_tab()

    def compose(self) -> ComposeResult:
        yield Header()
        with TabbedContent(initial="today"):
            for i, (name, widget) in enumerate(
                zip(
                    self.TABS,
                    (
                        Today(self.services, self.study),
                        Sounds(self.services, self.study.units),
                        ReviewStart(self.services, self.study),
                        DictationStart(self.services, self.study),
                        Errors(self.services, self.study),
                        GrammarTab(self.services, self.study),
                        SentencesTab(self.services, self.study),
                        VoicesStart(self.services, self.study),
                    ),
                    strict=True,
                ),
                1,
            ):
                with TabPane(f"{i} {name.capitalize()}", id=name):
                    yield widget
        yield KeyBar()

    def on_mount(self) -> None:
        self.refresh_tab()

    def action_tab(self, name: str) -> None:
        self.query_one(TabbedContent).active = name
        self.refresh_tab()

    def on_tabbed_content_tab_activated(self) -> None:
        self.refresh_tab()

    def on_screen_resume(self) -> None:
        self.refresh_tab()  # accuracy and counts may have changed

    def refresh_tab(self) -> None:
        """Show current numbers and focus the tab, so that its keys work."""
        pane = self.query_one(TabbedContent).active_pane
        assert pane
        widget = pane.children[0]
        assert isinstance(
            widget,
            Today
            | Sounds
            | ReviewStart
            | DictationStart
            | Errors
            | GrammarTab
            | SentencesTab
            | VoicesStart,
        )
        widget.show()
        (widget if widget.can_focus else widget.query_one(OptionList)).focus()
