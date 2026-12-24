"""Sounds: the list of units, each with its explanation and exercises."""

from typing import ClassVar

from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, VerticalScroll
from textual.screen import Screen
from textual.widgets import Footer, Header, OptionList, Static

from loro.core.content import Unit
from loro.screens.hear import HearDifference
from loro.screens.listen_repeat import ListenRepeat
from loro.services import Services


class Sounds(Screen[None]):
    BINDINGS: ClassVar = [
        Binding("enter", "practise", "listen and repeat", priority=True),
        Binding("d", "hear", "hear the difference"),
        Binding("q", "app.quit", "quit"),
    ]
    CSS = """
    #units { width: 26; height: 1fr; }
    #detail { padding: 1 2; }
    """

    def __init__(self, services: Services, units: list[Unit]) -> None:
        super().__init__()
        self.services, self.units = services, units

    def compose(self) -> ComposeResult:
        yield Header()
        with Horizontal():
            yield OptionList(*(f"{i}  {u.title}" for i, u in enumerate(self.units, 1)), id="units")
            with VerticalScroll(can_focus=False):
                yield Static(id="detail", markup=False)
        yield Footer()

    @property
    def unit(self) -> Unit:
        return self.units[self.query_one(OptionList).highlighted or 0]

    def on_mount(self) -> None:
        self.query_one(OptionList).highlighted = 0
        self.show_unit()

    def on_option_list_option_highlighted(self) -> None:
        self.show_unit()

    def on_screen_resume(self) -> None:
        self.show_unit()  # accuracy may have changed

    def show_unit(self) -> None:
        u = self.unit
        accuracy = self.services.db.pair_accuracy()
        lines = []
        for contrast in dict.fromkeys(p.contrast for p in u.pairs):
            right, total = accuracy.get(contrast, (0, 0))
            lines.append(
                f"  {contrast}  " + (f"{right}/{total} right" if total else "not tried yet")
            )
        self.query_one("#detail", Static).update(
            f"{u.title}\n\n{u.explain}\n\nGerman: {u.german}\n\nEnglish: {u.english}\n\n"
            f"Try this: {u.tip}\n\nWords: {', '.join(s.es for s in u.snippets)}\n\n"
            "Hear the difference:\n" + "\n".join(lines)
        )

    def action_practise(self) -> None:
        items = self.services.db.items_for(self.unit.snippets)
        self.app.push_screen(ListenRepeat(self.services, items))

    def action_hear(self) -> None:
        self.app.push_screen(HearDifference(self.services, self.unit))
