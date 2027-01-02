"""Sounds tab: the list of units, each with its explanation and exercises."""

from typing import ClassVar

from rich.text import Text
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, VerticalScroll
from textual.widgets import OptionList

from loro.core.content import Unit
from loro.core.language import tr
from loro.core.study import Study
from loro.screens import theme
from loro.screens.hear import HearDifference
from loro.screens.listen_repeat import ListenRepeat
from loro.screens.playback import PlaybackScreen
from loro.screens.speaking import spoken
from loro.screens.static import Static
from loro.services import Services


class Sounds(Horizontal):
    BINDINGS: ClassVar = [
        Binding("enter", "practise", "listen and repeat", priority=True),
        Binding("c", "hear", "hear the difference"),
    ]
    DEFAULT_CSS = """
    #units { width: 26; height: 1fr; border: round $primary; }
    #detail { padding: 1 2; }
    """

    def __init__(self, services: Services, study: Study) -> None:
        super().__init__()
        self.services, self.study, self.units = services, study, study.units

    def compose(self) -> ComposeResult:
        yield OptionList(*(f"{i}  {u.title}" for i, u in enumerate(self.units, 1)), id="units")
        with VerticalScroll(can_focus=False):
            yield Static(id="detail", markup=False)

    @property
    def unit(self) -> Unit:
        return self.units[self.query_one(OptionList).highlighted or 0]

    def on_mount(self) -> None:
        self.query_one(OptionList).highlighted = 0
        self.show()

    def on_option_list_option_highlighted(self) -> None:
        self.show()

    def show(self) -> None:
        u = self.unit
        accuracy = self.services.db.pair_accuracy()
        detail = theme.lines((u.title, theme.SPANISH), (f"\n{u.explain}", ""))
        for heading, text, style in (
            (tr("German"), u.german, ""),
            (tr("English"), u.english, ""),
            (tr("Try this"), u.tip, ""),
        ):
            detail.append(f"\n\n{heading}: ", theme.HEADING).append(text, style)
        words = [spoken(Text(s.es, theme.EXAMPLE), s.es) for s in u.snippets]
        detail.append(tr("\n\nWords: "), theme.HEADING)
        detail.append_text(Text(", ", theme.EXAMPLE).join(words))
        detail.append(tr("\n\nHear the difference:"), theme.HEADING)
        for contrast in dict.fromkeys(p.contrast for p in u.pairs):
            right, total = accuracy.get(contrast, (0, 0))
            detail.append(f"\n  {contrast}  ", theme.SPANISH)
            detail.append(
                tr("{right}/{total} right", right=right, total=total)
                if total
                else tr("not tried yet"),
                theme.MUTED,
            )
        self.query_one("#detail", Static).update(detail)

    def action_practise(self) -> None:
        items = self.services.db.items_for(self.unit.snippets)
        self.open(ListenRepeat(self.services, items))

    def action_hear(self) -> None:
        self.open(HearDifference(self.services, self.study.quiz(self.unit)))

    def open(self, screen: PlaybackScreen) -> None:
        screen.came_from("sounds", str(self.query_one(OptionList).highlighted or 0))
        self.app.push_screen(screen)
