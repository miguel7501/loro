"""The key bar at the bottom, with a second line on terminals that are taller than wide.

Only the most useful keys. A ? shows all of them."""

from textual.app import ComposeResult
from textual.containers import HorizontalGroup
from textual.geometry import Size
from textual.widget import Widget
from textual.widgets import Footer, Input
from textual.widgets._footer import FooterKey

LAST = ("ask", "insert", "stop_typing", "show_keys", "app.show_keys", "leave", "close", "app.quit")


def bar_lines(screen: Size) -> int:
    """Characters are about twice as tall as wide. This depends only on the terminal, so that the
    text above does not jump when the keys change."""
    return 2 if screen.width < 2 * screen.height else 1


class KeyBar(Footer):
    DEFAULT_CSS = """
    KeyBar.two-lines { height: 2; layout: vertical; }
    KeyBar HorizontalGroup { height: 1; }
    """

    def keys(self) -> list[Widget]:
        """While the user types, those that work then. An action is shown once."""
        typing = isinstance(self.screen.focused, Input)
        found: dict[str, Widget] = {}
        for _, binding, enabled, _ in self.screen.active_bindings.values():
            for_typing = binding.key.startswith("ctrl+") or binding.key in ("up", "pageup")
            letter = len(binding.key) == 1 or binding.key in ("space", "question_mark")
            if not binding.show or (letter if typing else for_typing) or binding.action in found:
                continue
            shown = self.app.get_key_display(binding)
            found[binding.action] = FooterKey(
                binding.key, shown, binding.description, binding.action, disabled=not enabled
            ).data_bind(compact=Footer.compact)
        # What is the same everywhere comes last
        order = sorted(found, key=lambda action: LAST.index(action) if action in LAST else -1)
        return [found[action] for action in order]

    def compose(self) -> ComposeResult:
        if not self._bindings_ready:
            return
        keys = self.keys()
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
