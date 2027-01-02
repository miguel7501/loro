"""Stats tab: how well it goes, and what Loro aims for."""

from datetime import UTC, datetime
from typing import ClassVar

from rich.cells import cell_len, set_cell_size
from rich.text import Text
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import VerticalScroll

from loro.core import stats
from loro.core.grammar import SETTLED
from loro.core.language import later, tr
from loro.core.stats import DAYS, PAIR_MEMORY, Score, Stats, collect, report
from loro.core.study import Study
from loro.screens import theme
from loro.screens.static import Static
from loro.services import Services

NAME, BAR = 24, 20  # columns
COLOURS = {
    stats.ON_TARGET: theme.GREEN,
    stats.HARD: theme.PINK,
    stats.EASY: theme.CYAN,
    stats.TOO_EARLY: theme.MUTED,
}
SCROLL = {
    "cursor_down": "scroll_down",
    "cursor_up": "scroll_up",
    "first": "scroll_home",
    "last": "scroll_end",
}
TYPED, DICTATED, LISTENED = later("Words, typed"), later("Dictation"), later("Real voices")


class StatsTab(VerticalScroll, can_focus=True):
    BINDINGS: ClassVar = [
        Binding("t", "period", "period"),
        Binding("y", "copy(False)", "copy report"),
        Binding("Y", "copy(True)", "copy with hard words"),
    ]
    DEFAULT_CSS = "StatsTab { padding: 1 2; height: 1fr; }"

    def __init__(self, services: Services, study: Study) -> None:
        super().__init__()
        self.services, self.study = services, study
        self.days: int | None = DAYS

    def compose(self) -> ComposeResult:
        yield Static(id="numbers", markup=False)

    def collected(self) -> Stats:
        return collect(
            self.services.db,
            [r.id for r in self.study.grammar_data.rules],
            datetime.now(UTC),
            days=self.days,
            mic=self.services.audio.use_mic,
        )

    def show(self) -> None:
        titles = {r.id: r.title for r in self.study.grammar_data.rules}
        self.query_one("#numbers", Static).update(stats_text(self.collected(), titles))

    def move(self, where: str) -> None:
        """As in the lists of the other tabs."""
        getattr(self, SCROLL[where])(animate=False)

    def action_period(self) -> None:
        self.days = None if self.days else DAYS
        self.show()
        self.scroll_home(animate=False)

    def action_copy(self, words: bool) -> None:
        text = report(self.collected(), self.services.config, words=words)
        folder = self.services.takes_dir.parent
        folder.mkdir(parents=True, exist_ok=True)
        file = folder / "report.txt"
        file.write_text(text, encoding="utf-8")
        self.app.copy_to_clipboard(text)
        message = (
            tr("Copied, with your hard words. Nothing was sent. Also saved as {file}", file=file)
            if words
            else tr("Copied. Nothing was sent. Also saved as {file}", file=file)
        )
        self.notify(message, timeout=6)


def stats_text(s: Stats, titles: dict[str, str]) -> Text:
    period = tr("The last {days} days", days=s.days) if s.days else tr("Everything so far")
    other = tr("all") if s.days else tr("{days} days", days=DAYS)
    text = Text().append(period, theme.SPANISH)
    text.append(tr("   t: {other}\n", other=other), theme.MUTED)
    text.append(tr("│ is what Loro aims for.\n"), theme.MUTED)

    _heading(text, tr("Remembering"), tr("12 hours or more after the last time"))
    for name, score in ((TYPED, s.typed), (DICTATED, s.dictated)):
        _row(text, tr(name), score)
    _heading(text, tr("Listen and understand"), tr("your own rating"))
    _row(text, tr(LISTENED), s.listened)

    _heading(text, tr("Hard cards"), tr("3 mistakes or more in the last 12 answers"))
    _fact(text, tr("Typed cards that are hard"), f"{s.hard_cards} / {s.typed_cards}")
    _fact(text, tr("Their share of the mistakes"), f"{s.hard_mistakes} / {s.mistakes}")

    _heading(text, tr("Grammar"), tr("last {count} answers each", count=SETTLED))
    for score in s.rules:
        _row(text, titles[score.name], score)
    _nothing(text, s.rules)

    _heading(text, tr("Hear the difference"), tr("last {count} answers each", count=PAIR_MEMORY))
    for score in s.pairs:
        _row(text, score.name, score)
    _nothing(text, s.pairs)

    _heading(text, tr("What goes wrong"), "")
    most = max((count for _, count in s.skills), default=1)
    for skill, count in s.skills:
        text.append(_name(tr(skill)))
        text.append("█" * max(1, round(BAR * count / most)), theme.ORANGE)
        text.append(f" {count}\n")
    _nothing(text, s.skills)

    _heading(text, tr("Pace"), "")
    _fact(text, tr("Words started"), tr("{new}, {all} in all", new=s.started, all=s.words))
    _fact(text, tr("Words learned so far"), str(s.learned))
    _fact(text, tr("Days practised"), f"{s.practised} / {s.length}")
    _fact(
        text,
        tr("Exercises a day"),
        tr("{count}, the plan has {planned}", count=round(s.exercises), planned=s.planned),
    )
    _fact(text, tr("Plans finished"), str(s.finished))
    _fact(text, tr("Minutes a day"), str(round(s.minutes)))

    _heading(text, tr("Report"), "")
    text.append(
        tr(
            "y copies these numbers as a text in English, for someone who wants to know how Loro works for you. Y adds your hard words from Loro's vocabulary. Your answers and your own words and sentences are never in it, and Loro sends nothing."
        ),
        theme.MUTED,
    )
    return text


def _heading(text: Text, title: str, note: str) -> None:
    text.append(f"\n{title}", theme.HEADING)
    text.append(f"  {note}\n" if note else "\n", theme.MUTED)


def _name(name: str) -> str:
    if cell_len(name) >= NAME:
        name = set_cell_size(name, NAME - 2).rstrip() + "…"
    return set_cell_size(name, NAME)


def _fact(text: Text, name: str, value: str) -> None:
    text.append(f"{name:<30}", theme.TEXT).append(f"{value}\n", theme.SPANISH)


def _nothing(text: Text, rows: list) -> None:
    if not rows:
        text.append(tr("Nothing yet.\n"), theme.MUTED)


def _row(text: Text, name: str, s: Score) -> None:
    text.append(_name(name), theme.TEXT)
    full, mark, colour = round(BAR * s.share), round(BAR * s.target), COLOURS[s.verdict]
    for cell in range(BAR + 1):
        if cell == mark:
            text.append("│", theme.YELLOW)
        else:
            done = cell - (cell > mark) < full
            text.append("█" if done else "░", colour if done else theme.SELECTED)
    share = f"{s.share:.0%}" if s.total else "–"
    text.append(f" {share:>4}", theme.TEXT).append(f" {s.right}/{s.total}".ljust(9), theme.MUTED)
    text.append(tr(s.verdict), colour)
    if change := s.change:
        text.append(f" {'↑' if change > 0 else '↓'}{abs(change)}", theme.MUTED)
    text.append("\n")
    if s.small:
        text.append(" " * NAME)
        text.append(tr("{count} of them with a small mistake\n", count=s.small), theme.MUTED)
