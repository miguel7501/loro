"""The start screen with its tabs."""

from collections.abc import Callable
from typing import ClassVar

from rich.text import Text
from textual.app import ComposeResult
from textual.binding import Binding
from textual.screen import Screen
from textual.widgets import Footer, Header, OptionList, Static, TabbedContent, TabPane

from loro.core.content import Unit
from loro.core.session import ReviewSession
from loro.screens import theme
from loro.screens.review import Review
from loro.screens.sounds import Sounds
from loro.services import Services


class ReviewStart(Static, can_focus=True):
    """Review tab: what is waiting, and the key to start."""

    BINDINGS: ClassVar = [Binding("enter", "start", "start review")]
    DEFAULT_CSS = "ReviewStart { padding: 1 2; height: 1fr; }"

    def __init__(self, services: Services, new_session: Callable[[], ReviewSession]) -> None:
        super().__init__(markup=False)
        self.services, self.new_session = services, new_session

    def show(self) -> None:
        due, new, known = self.new_session().counts()
        text = Text().append("Spaced repetition\n", theme.HEADING)
        for number, label in (
            (due, "due"),
            (new, "new words left today"),
            (known, "words learned so far"),
        ):
            text.append(f"\n{number:>5}  ", theme.SPANISH).append(label)
        text.append("\n\nPress Enter to start.\n\n", theme.CYAN)
        text.append(
            "It goes on for as long as you like: when nothing is due, you practise words you know, "
            "and those you got wrong come up more often.\n"
            "Want more new words? Press + during the session.\n"
            "Every answer is saved at once, so you can stop at any point.",
            theme.MUTED,
        )
        self.update(text)

    def action_start(self) -> None:
        self.app.push_screen(Review(self.services, self.new_session()))


class Home(Screen[None]):
    BINDINGS: ClassVar = [
        Binding("1", "tab('sounds')", "sounds"),
        Binding("2", "tab('review')", "review"),
        Binding("q", "app.quit", "quit"),
    ]

    def __init__(
        self, services: Services, units: list[Unit], new_session: Callable[[], ReviewSession]
    ) -> None:
        super().__init__()
        self.services, self.units, self.new_session = services, units, new_session

    def compose(self) -> ComposeResult:
        yield Header()
        with TabbedContent(initial="sounds"):
            with TabPane("1 Sounds", id="sounds"):
                yield Sounds(self.services, self.units)
            with TabPane("2 Review", id="review"):
                yield ReviewStart(self.services, self.new_session)
        yield Footer()

    def on_mount(self) -> None:
        self.action_tab("sounds")

    def action_tab(self, name: str) -> None:
        self.query_one(TabbedContent).active = name
        self.refresh_tab()

    def on_tabbed_content_tab_activated(self) -> None:
        self.refresh_tab()

    def on_screen_resume(self) -> None:
        self.refresh_tab()  # accuracy and counts may have changed

    def refresh_tab(self) -> None:
        if self.query_one(TabbedContent).active == "sounds":
            self.query_one(Sounds).show_unit()
            self.query_one(OptionList).focus()
        else:
            self.query_one(ReviewStart).show()
            self.query_one(ReviewStart).focus()
