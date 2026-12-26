"""Text in which the example under the mouse is underlined, if a click says it."""

from rich.segment import Segment
from rich.style import Style
from textual import widgets
from textual.reactive import reactive
from textual.strip import Strip

UNDERLINE = Style(underline=True)
SAYING = ("screen.say_text(", "screen.play_example(")  # other clicks open a tense


class Static(widgets.Static):
    auto_links = reactive(False)  # otherwise what can be clicked looks like any other text
    hovered: reactive[str] = reactive("")  # what a click would say

    def watch_hover_style(self, _: Style, style: Style) -> None:
        action = style.meta.get("@click", "")
        self.hovered = action if action.startswith(SAYING) else ""

    def render_line(self, y: int) -> Strip:
        strip = super().render_line(y)
        if not self.hovered:
            return strip
        return Strip(
            (
                Segment(text, style + UNDERLINE, control)
                if style and style.meta.get("@click") == self.hovered
                else Segment(text, style, control)
                for text, style, control in strip
            ),
            strip.cell_length,
        )
