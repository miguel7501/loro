"""The start screen with its tabs."""

from time import monotonic
from typing import ClassVar

from rich.style import Style
from rich.text import Text
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import VerticalScroll
from textual.screen import Screen
from textual.widgets import Header, OptionList, TabbedContent, TabPane

from loro.config import no_model
from loro.core.language import tr
from loro.core.place import Place, load, save
from loro.core.study import Study
from loro.screens import theme
from loro.screens.dictation import Dictation
from loro.screens.errors import Errors
from loro.screens.grammar import GrammarTab
from loro.screens.key_bar import KeyBar
from loro.screens.keys import TWICE_SECONDS, TypingMode
from loro.screens.resume import screen_for
from loro.screens.review import Review
from loro.screens.sentences import SentencesTab
from loro.screens.sounds import Sounds
from loro.screens.speaking import Speaking
from loro.screens.static import Static
from loro.screens.stats import StatsTab
from loro.screens.today import Today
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
        text = Text().append(tr("Spaced repetition\n"), theme.HEADING)
        for number, label in (
            (due, tr("due")),
            (session.new_today(), tr("new words today")),
            (known, tr("words started so far")),
            (len(session.resting()), tr("known well, resting for a day or more")),
        ):
            text.append(f"\n{number:>5}  ", theme.SPANISH).append(label)
        text.append(tr("\n\nNew words waiting\n"), theme.HEADING)
        met, others = self.study.new_words()
        text.append(f"\n{len(met):>5}  ", theme.SPANISH).append(
            tr("from your sentences and grammar exercises, asked first")
        )
        if met:
            names = ", ".join(met[:SHOWN]) + (", ..." if len(met) > SHOWN else "")
            text.append(f"\n       {names}", theme.MUTED)
        text.append(f"\n{others:>5}  ", theme.SPANISH).append(tr("others"))
        text.append(tr("\n\nPress Enter to start.\n\n"), theme.CYAN)
        text.append(
            tr(
                "It goes on for as long as you like: when nothing is due and you do well, more new words come in. Words you got wrong come up more often. Those you know rest for a day, then for 2, 4, 8 days and so on.\nEvery fourth word, a sentence spoken by a real person is mixed in.\nWant new words at once? Press + during the session, for 5 more.\nEvery answer is saved at once, so you can stop at any point."
            ),
            theme.MUTED,
        )
        self.update(text)

    def action_start(self) -> None:
        screen = Review(self.services, self.study.review(), listening=self.study.listening())
        screen.came_from("review")
        self.app.push_screen(screen)


class DictationStart(Static, can_focus=True):
    """Dictation tab: what is waiting, and the key to start."""

    BINDINGS: ClassVar = [Binding("enter", "start", "start dictation")]
    DEFAULT_CSS = "DictationStart { padding: 1 2; height: 1fr; }"

    def __init__(self, services: Services, study: Study) -> None:
        super().__init__(markup=False)
        self.services, self.study = services, study

    def show(self) -> None:
        text = Text().append(tr("Dictation"), theme.HEADING)
        text.append("\n\n" + self.study.dictation().progress(), theme.SPANISH)
        text.append(tr("\n\nPress Enter to start.\n\n"), theme.CYAN)
        text.append(
            tr(
                "You hear a word you have learned and type it. Once you got it right, you hear its short example sentence instead. Capitals and punctuation do not matter, accents do."
            ),
            theme.MUTED,
        )
        self.update(text)

    def action_start(self) -> None:
        screen = Dictation(self.services, self.study.dictation())
        screen.came_from("dictation")
        self.app.push_screen(screen)


class Home(Speaking, TypingMode, Screen[None]):
    TABS: ClassVar = (
        "today",
        "sounds",
        "review",
        "dictation",
        "errors",
        "grammar",
        "mine",
        "stats",
    )
    BINDINGS: ClassVar = [
        *(
            Binding(str(i), f"tab('{name}')", name.capitalize(), show=False)
            for i, name in enumerate(TABS, 1)
        ),
        Binding("h,left", "next_tab(-1)", "tab", key_display="h/l"),
        Binding("l,right", "next_tab(1)", "next tab", show=False),
        Binding("j", "move('cursor_down')", "down", show=False),
        Binding("k", "move('cursor_up')", "up", show=False),
        Binding("g", "g", "top", key_display="gg", show=False),
        Binding("G", "move('last')", "bottom", show=False),
        Binding("ctrl+d", "scroll_half(1)", "text beside the list: down", show=False),
        Binding("ctrl+u", "scroll_half(-1)", "text beside the list: up", show=False),
        Binding("v", "other_voice", "other voice", show=False),
        Binding("c", "resume", "continue"),
        Binding("o", "app.add_sentence", "add"),
        Binding("M", "microphone", "mic"),
        Binding("x", "explanations", "explain"),
        Binding("L", "app.switch_language", "Deutsch"),
        Binding("q,escape", "quit", "quit", key_display="q"),
    ]
    CSS = """
    Tab { padding: 0 1 0 0; }  /* all eight fit into 80 columns in German */
    Home TabbedContent { height: 1fr; }
    #resume { height: 1; padding: 0 2; text-wrap: nowrap; text-overflow: ellipsis; }
    """

    def __init__(self, services: Services, study: Study) -> None:
        super().__init__()
        self.services, self.study = services, study
        self.place: Place | None = None  # where the user left off
        self.show_switches()

    async def action_quit(self) -> None:
        """Not right after Esc has closed a window: one press too many must not end Loro."""
        if monotonic() - self.app.escaped_at > TWICE_SECONDS:  # type: ignore
            await self.app.action_quit()

    def show_switches(self) -> None:
        mic = "" if self.services.audio.use_mic else tr("no microphone")
        explained = tr("mistakes explained") if self.explaining else ""
        self.sub_title = " · ".join(filter(None, (mic, explained)))

    @property
    def explaining(self) -> bool:
        return self.services.explainer.on and bool(self.services.askers)

    def action_explanations(self) -> None:
        """Until the app ends. The settings say how it starts."""
        if not self.services.askers:
            self.notify(no_model(), severity="warning")
            return
        self.services.explainer.on = not self.services.explainer.on
        self.show_switches()
        text = (
            tr("Mistakes are explained.") if self.explaining else tr("Mistakes are not explained.")
        )
        self.notify(text, timeout=2)

    def action_microphone(self) -> None:
        self.services.audio.use_mic = not self.services.audio.use_mic
        self.show_switches()
        self.refresh_tab()

    def compose(self) -> ComposeResult:
        yield Header()
        with TabbedContent(initial="today"):
            for i, (name, widget) in enumerate(
                zip(
                    self.TABS,
                    (
                        Today(self.services, self.study),
                        Sounds(self.services, self.study),
                        ReviewStart(self.services, self.study),
                        DictationStart(self.services, self.study),
                        Errors(self.services, self.study),
                        GrammarTab(self.services, self.study),
                        SentencesTab(self.services, self.study),
                        StatsTab(self.services, self.study),
                    ),
                    strict=True,
                ),
                1,
            ):
                with TabPane(f"{i} {tr(name.capitalize())}", id=name):
                    yield widget
        yield Static(id="resume", markup=False)
        yield KeyBar()

    def on_mount(self) -> None:
        self.refresh_tab()

    # Going on where the user left off

    def check_action(self, action: str, parameters: tuple[object, ...]) -> bool | None:
        if action == "resume":
            return self.place is not None
        return super().check_action(action, parameters)

    def show_place(self) -> None:
        self.place = load(self.services.db)
        line = self.query_one("#resume", Static)
        line.display = self.place is not None
        if self.place:
            # In Sounds, c is hear the difference
            key = "" if self.query_one(TabbedContent).active == "sounds" else "c  "
            text = Text(key, f"bold {theme.ORANGE}")
            text.append(tr("Continue: "), theme.MUTED)
            link = Text(self.place.way(self.study), f"underline {theme.CYAN}")
            card = (
                self.place.label if self.place.card else tr("after {card}", card=self.place.label)
            )
            link.append(f" · {card}")
            link.stylize(Style(meta={"@click": "screen.resume"}))
            line.update(text.append_text(link))
        self.refresh_bindings()

    def action_resume(self) -> None:
        place = self.place
        if place is None:
            return
        self.action_tab(place.tab)
        if place.tab == "today":
            self.query_one(Today).resume(place)
        elif screen := screen_for(self.services, self.study, place):
            self.app.push_screen(screen)
        else:  # its cards were deleted
            save(self.services.db, None)
            self.show_place()

    def action_tab(self, name: str) -> None:
        self.query_one(TabbedContent).active = name
        self.refresh_tab()

    def action_next_tab(self, step: int) -> None:
        at = self.TABS.index(self.query_one(TabbedContent).active)
        self.action_tab(self.TABS[(at + step) % len(self.TABS)])

    def action_move(self, where: str) -> None:
        if isinstance(self.focused, OptionList):
            getattr(self.focused, f"action_{where}")()
        elif isinstance(self.focused, StatsTab):
            self.focused.move(where)

    def go_to_top(self) -> None:
        self.action_move("first")

    def action_scroll_half(self, direction: int) -> None:
        pane = self.query_one(TabbedContent).active_pane
        for text in pane.query(VerticalScroll) if pane else ():
            text.scroll_relative(y=direction * max(1, text.size.height // 2), animate=False)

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
            | StatsTab,
        )
        widget.show()
        self.show_place()
        (widget if widget.can_focus else widget.query_one(OptionList)).focus()
