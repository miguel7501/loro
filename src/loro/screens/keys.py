"""Keys as in vim: typing is a mode of its own. Esc ends it, and then single letters are keys."""

from dataclasses import replace
from time import monotonic
from typing import TYPE_CHECKING, ClassVar

from rich.text import Text
from textual.actions import parse
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import VerticalScroll
from textual.screen import ModalScreen, Screen
from textual.widgets import Input, OptionList

from loro.core.language import tr
from loro.screens import theme
from loro.screens.static import Static

NOT_LISTED = ("tab", "shift+tab", "ctrl+c", "super+c", "ctrl+q")  # Textual's own
TWICE_SECONDS = 1.0  # between the two presses of gg, or of Esc and q

# For every screen with a field. Enter has to be in the same list as the other meanings of Enter.
TYPING_KEYS: list[Binding] = [
    Binding("enter", "submit", "check", show=False),
    Binding("alt+n", "type('ñ')", "ñ", show=False, priority=True),
    Binding("alt+question_mark", "type('¿')", "¿", show=False, priority=True),
    Binding("alt+exclamation_mark", "type('¡')", "¡", show=False, priority=True),
]
MODE_KEYS: list[Binding] = [
    Binding("i", "insert", "type"),
    Binding("escape", "stop_typing", "stop typing", key_display="esc"),
]
# For windows on top of another screen: once Esc has ended typing, it closes them. Both meanings have
# to be in the same list, too.
CLOSE_KEYS: list[Binding] = [MODE_KEYS[1], Binding("escape", "escape", "close", show=False)]

if TYPE_CHECKING:
    _Base = Screen
else:
    _Base = object


class TypingMode(_Base):
    """For screens. While the field has the focus, letters are typed. Otherwise they are keys."""

    _g_at = 0.0  # when g was pressed

    def on_mount(self) -> None:
        for field in self.query(Input):
            field.select_on_focus = False  # or the first letter would replace what is there

    @property
    def field(self) -> Input | None:
        """Where something can be typed now."""
        return next((f for f in self.query(Input) if f.display and not f.disabled), None)

    @property
    def typing(self) -> bool:
        return isinstance(self.focused, Input)

    def check_action(self, action: str, parameters: tuple[object, ...]) -> bool | None:
        if action in ("insert", "submit"):
            return self.field is not None and not self.typing
        if action == "stop_typing":
            return self.typing
        if action == "type":
            return self.field is not None
        return super().check_action(action, parameters)

    def action_insert(self) -> None:
        if self.field:
            self.field.focus()

    def action_stop_typing(self) -> None:
        self.set_focus(None)

    async def action_submit(self) -> None:
        if self.field:
            await self.field.action_submit()

    def action_type(self, letter: str) -> None:
        if self.field:
            self.field.insert_text_at_cursor(letter)

    def action_g(self) -> None:
        """The second g goes to the top."""
        if monotonic() - self._g_at < TWICE_SECONDS:
            self._g_at = 0.0
            self.go_to_top()
        else:
            self._g_at = monotonic()

    def go_to_top(self) -> None:
        raise NotImplementedError


class KeyList(ModalScreen[None]):
    """All keys of the screen below."""

    BINDINGS: ClassVar = [
        Binding("q,escape,question_mark,enter", "dismiss", "close"),
        Binding("j,down", "scroll(2)", "scroll", show=False),
        Binding("k,up", "scroll(-2)", "scroll", show=False),
    ]
    CSS = f"""
    KeyList {{ align: center middle; background: {theme.BACKGROUND} 60%; }}
    #keys {{
        width: 56; max-width: 100%; height: auto; max-height: 100%; padding: 0 2;
        background: {theme.DARK}; border: round {theme.ORANGE};
        border-title-color: {theme.ORANGE}; border-title-style: bold;
        border-subtitle-color: {theme.MUTED};
    }}
    """

    def __init__(self, below: Screen) -> None:
        super().__init__()
        self.text = key_list(below)

    def compose(self) -> ComposeResult:
        with VerticalScroll(id="keys", can_focus=False) as box:
            box.border_title = tr("Keys")
            box.border_subtitle = tr("q closes")
            yield Static(self.text, id="key-list", markup=False)

    def action_scroll(self, lines: int) -> None:
        self.query_one("#keys").scroll_relative(y=lines, animate=False)


def key_list(screen: Screen) -> Text:
    """One line for each action, with all of its keys. Those that do nothing now come last."""
    nodes = list((screen.focused or screen).ancestors_with_self)
    found: dict[str, tuple[list[str], bool]] = {}
    for node in nodes:
        if isinstance(node, Input | OptionList) or (screen.is_modal and node is screen.app):
            continue
        for bindings in node._bindings.key_to_bindings.values():
            for b in bindings:
                if b.system or not b.description or b.key in NOT_LISTED:
                    continue
                _, name, parameters = parse(b.action)
                works = bool(node.check_action(name, parameters))
                key = replace(b, key_display=None) if "/" in (b.key_display or "") else b
                keys, before = found.get(tr(b.description), ([], False))
                found[tr(b.description)] = (
                    [*keys, screen.app.get_key_display(key)],
                    before or works,
                )
    text = Text()
    for works in (True, False):
        lines = [(keys, what) for what, (keys, w) in found.items() if w == works]
        if not works and lines:
            text.append(tr("\nNot at the moment\n"), theme.MUTED)
        for keys, what in lines:
            names = " ".join(dict.fromkeys(keys))
            text.append(f"{names:<16}", theme.ORANGE if works else theme.MUTED)
            text.append(f"{what}\n", theme.TEXT if works else theme.MUTED)
    text.append(tr("\nEsc ends typing, then these keys work. i types again."), theme.MUTED)
    return text
