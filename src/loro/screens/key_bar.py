"""The key bar at the bottom, with a second line on terminals that are taller than wide.

Only the most useful keys. A ? shows all of them."""

from collections.abc import Sequence

from rich.cells import cell_len
from textual.app import ComposeResult
from textual.containers import HorizontalGroup
from textual.geometry import Size
from textual.widgets import Footer, Input
from textual.widgets._footer import FooterKey

from loro.core.language import tr

LAST = ("ask", "insert", "stop_typing", "show_keys", "app.show_keys", "leave", "close", "app.quit")


AROUND = 3  # spaces around the name of a key and its description


def bar_lines(screen: Size) -> int:
    """Characters are about twice as tall as wide. This depends only on the terminal, so that the
    text above does not jump when the keys change."""
    return 2 if screen.width < 2 * screen.height else 1


def fitting(widths: Sequence[int], room: int, lines: int, spare: int) -> list[list[int]]:
    """Which keys go into which line. If there is no room for all, the ones at the end of the first
    `spare` ones are left out, one by one."""
    keys = list(range(len(widths)))
    while True:
        rows: list[list[int]] = [[]]
        for key in keys:
            if rows[-1] and sum(widths[k] for k in rows[-1]) + widths[key] > room:
                rows.append([])
            rows[-1].append(key)
        if len(rows) <= lines or spare <= 1:
            return rows[: lines - 1] + [[k for row in rows[lines - 1 :] for k in row]]
        spare -= 1
        keys.remove(spare)


class KeyBar(Footer):
    DEFAULT_CSS = """
    KeyBar.two-lines { height: 2; layout: vertical; }
    KeyBar HorizontalGroup { height: 1; }
    """

    composed_for: Size | None = None

    def keys(self) -> tuple[list[FooterKey], int]:
        """While the user types, those that work then. An action is shown once. Also how many there
        are before the ones that are the same everywhere, which come last."""
        typing = isinstance(self.screen.focused, Input)
        found: dict[str, FooterKey] = {}
        for _, binding, enabled, _ in self.screen.active_bindings.values():
            for_typing = binding.key.startswith("ctrl+") or binding.key in ("up", "pageup")
            letter = len(binding.key) == 1 or binding.key in ("space", "question_mark")
            if not binding.show or (letter if typing else for_typing) or binding.action in found:
                continue
            shown = self.app.get_key_display(binding)
            found[binding.action] = FooterKey(
                binding.key, shown, tr(binding.description), binding.action, disabled=not enabled
            ).data_bind(compact=Footer.compact)
        order = sorted(found, key=lambda action: LAST.index(action) if action in LAST else -1)
        return [found[action] for action in order], sum(action not in LAST for action in order)

    def compose(self) -> ComposeResult:
        if not self._bindings_ready:
            return
        keys, spare = self.keys()
        lines = bar_lines(self.app.size)
        widths = [cell_len(k.key_display) + cell_len(k.description) + AROUND for k in keys]
        rows = fitting(widths, self.app.size.width, lines, spare)
        if lines == 1:
            yield from (keys[k] for k in rows[0])
            return
        for row in rows:
            yield HorizontalGroup(*(keys[k] for k in row))

    def on_resize(self) -> None:
        self.set_class(bar_lines(self.app.size) == 2, "two-lines")
        if self.app.size != self.composed_for:
            self.composed_for = self.app.size
            self.refresh(recompose=True)
