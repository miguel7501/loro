"""Text in which the Spanish that a click would say is underlined."""

from rich.segment import Segment
from rich.style import Style
from textual import widgets
from textual.events import Event, MouseEvent
from textual.reactive import reactive
from textual.strip import Strip

UNDERLINE = Style(underline=True)
SAID = "said"  # marks the Spanish in what can be clicked, which includes the translation
OTHER = "other"  # what Ctrl+Click does


def says(action: str) -> Style:
    """For text that is said with a click. The action takes "other speed" as its last argument."""
    return Style(meta={"@click": action, OTHER: f"{action[:-1]}, True)"})


class Static(widgets.Static):
    auto_links = reactive(False)  # otherwise what can be clicked looks like any other text
    hovered: reactive[str] = reactive("")  # what a click would do

    def watch_hover_style(self, _: Style, style: Style) -> None:
        self.hovered = style.meta.get("@click", "")

    async def broker_event(self, event_name: str, event: Event) -> bool:
        if event_name == "click" and isinstance(event, MouseEvent) and event.ctrl:
            action = event.style.meta.get(OTHER)
            if action:
                event.stop()
                return await self.app.run_action(action, self)
        return await super().broker_event(event_name, event)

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
