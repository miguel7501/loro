"""The key bar at the bottom, with a second line on terminals that are taller than wide."""

from textual.app import ComposeResult
from textual.containers import HorizontalGroup
from textual.geometry import Size
from textual.widget import Widget
from textual.widgets import Footer


def bar_lines(screen: Size) -> int:
    """Characters are about twice as tall as wide. This depends only on the terminal, so that the
    text above does not jump when the keys change."""
    return 2 if screen.width < 2 * screen.height else 1


class KeyBar(Footer):
    DEFAULT_CSS = """
    KeyBar.two-lines { height: 2; layout: vertical; }
    KeyBar HorizontalGroup { height: 1; }
    """

    def compose(self) -> ComposeResult:
        keys = list(super().compose())
        if bar_lines(self.app.size) == 1:
            yield from keys
            return
        first: list[Widget] = []
        width = 0
        for key in keys:
            width += len(getattr(key, "key_display", "")) + len(getattr(key, "description", "")) + 3
            if width > self.app.size.width:
                break
            first.append(key)
        yield HorizontalGroup(*first)
        yield HorizontalGroup(*keys[len(first) :])

    def on_resize(self) -> None:
        two = bar_lines(self.app.size) == 2
        if two or self.has_class("two-lines"):
            self.set_class(two, "two-lines")
            self.refresh(recompose=True)
