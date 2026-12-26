"""Text in which the Spanish that a click would say is underlined."""

from rich.segment import Segment
from rich.style import Style
from textual import widgets
from textual.reactive import reactive
from textual.strip import Strip

UNDERLINE = Style(underline=True)
SAID = "said"  # marks the Spanish in what can be clicked, which includes the translation


class Static(widgets.Static):
    auto_links = reactive(False)  # otherwise what can be clicked looks like any other text
    hovered: reactive[str] = reactive("")  # what a click would do

    def watch_hover_style(self, _: Style, style: Style) -> None:
        self.hovered = style.meta.get("@click", "")

    def render_line(self, y: int) -> Strip:
        strip = super().render_line(y)
        if not self.hovered:
            return strip
        return Strip(
            (
                Segment(text, style + UNDERLINE, control)
                if style and SAID in style.meta and style.meta.get("@click") == self.hovered
                else Segment(text, style, control)
                for text, style, control in strip
            ),
            strip.cell_length,
        )
