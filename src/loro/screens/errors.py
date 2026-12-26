"""Errors tab: mistakes by kind, each group with the key to practise it."""

from itertools import groupby
from typing import ClassVar

from rich.text import Text
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, VerticalScroll
from textual.widgets import OptionList

from loro.core.db import RIGHT_TO_FIX, Mistake
from loro.core.dictation import DICTATE, DictationSession
from loro.core.grading import Result
from loro.core.grammar import GRAMMAR, GrammarSession
from loro.core.study import Study
from loro.screens import theme
from loro.screens.answer import comparison
from loro.screens.dictation import Dictation
from loro.screens.grammar import GrammarScreen
from loro.screens.review import Review
from loro.screens.speaking import spoken
from loro.screens.static import Static
from loro.services import Services

KINDS = {
    Result.ACCENT: "Accents",
    Result.SPELLING: "Spelling",
    Result.ARTICLE: "Articles",
    Result.WRONG_WORD: "Wrong word",
    Result.FORM: "Verb forms",
    Result.PRONOUN: "Pronouns",
}
SHOWN = 12


class Errors(Horizontal):
    BINDINGS: ClassVar = [Binding("enter", "practise", "practise these", priority=True)]
    DEFAULT_CSS = """
    #groups { width: 30; height: 1fr; border: round $primary; }
    #mistakes { padding: 1 2; }
    """

    def __init__(self, services: Services, study: Study) -> None:
        super().__init__()
        self.services, self.study = services, study
        self.groups: list[list[Mistake]] = []

    def compose(self) -> ComposeResult:
        yield OptionList(id="groups")
        with VerticalScroll(can_focus=False):
            yield Static(id="mistakes", markup=False)

    def show(self) -> None:
        """Groups with the most open mistakes first."""

        def key(m: Mistake) -> tuple[str, str]:
            return m.source, m.category

        mistakes = sorted(self.services.db.mistakes(), key=key)
        self.groups = [list(group) for _, group in groupby(mistakes, key)]
        self.groups.sort(key=lambda g: -sum(not m.fixed for m in g))
        options = self.query_one(OptionList)
        before = options.highlighted or 0
        options.clear_options()
        for group in self.groups:
            still = sum(not m.fixed for m in group)
            line = Text(KINDS[Result(group[0].category)])
            if group[0].source in (DICTATE, GRAMMAR):
                line.append(" · dictation" if group[0].source == DICTATE else " · grammar")
            options.add_option(line.append(f"  {still}" if still else "  ✓", theme.HEADING))
        options.highlighted = min(before, len(self.groups) - 1) if self.groups else None
        self.show_group()

    def on_option_list_option_highlighted(self) -> None:
        self.show_group()

    @property
    def group(self) -> list[Mistake]:
        index = self.query_one(OptionList).highlighted
        return self.groups[index] if index is not None and index < len(self.groups) else []

    def show_group(self) -> None:
        text = Text()
        group = self.group
        if not group:
            text.append("No mistakes yet. They appear here once you type answers.", theme.MUTED)
        else:
            still = sum(not m.fixed for m in group)
            text.append(f"{still} to fix, {len(group) - still} fixed\n", theme.HEADING)
            text.append(f"Fixed means {RIGHT_TO_FIX} right answers since.\n", theme.MUTED)
        for m in sorted(group, key=lambda m: m.fixed)[:SHOWN]:
            text.append("\n")
            if len(m.expected.split()) > len(m.es.split()):  # which word of the sentence it was
                text.append_text(spoken(Text(m.es, theme.SPANISH), m.es)).append("\n")
            text.append_text(comparison(m.expected, m.actual, Result(m.category)))
            extra = [f"{m.count} times"] * (m.count > 1) + ["fixed"] * m.fixed
            text.append(f"   {', '.join(extra)}\n", theme.MUTED)
        if len(group) > SHOWN:
            text.append(f"\nand {len(group) - SHOWN} more", theme.MUTED)
        self.query_one("#mistakes", Static).update(text)

    def action_practise(self) -> None:
        if not self.group:
            return
        session = self.study.fix(self.group)
        if isinstance(session, DictationSession):
            self.app.push_screen(Dictation(self.services, session))
        elif isinstance(session, GrammarSession):
            self.app.push_screen(GrammarScreen(self.services, session))
        else:
            self.app.push_screen(Review(self.services, session))
