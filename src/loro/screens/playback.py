"""Base for screens that play sound without blocking the interface."""

from collections.abc import Callable
from itertools import chain

from textual import work
from textual.screen import Screen
from textual.widgets import Static
from textual.worker import get_current_worker

from loro.audio.io import Clip
from loro.core.study import Stopwatch
from loro.services import Services

Source = Callable[[], Clip]


class PlaybackScreen(Screen[bool]):
    """Subclasses must compose a Static with id "status"."""

    def __init__(self, services: Services, watch: Stopwatch | None = None) -> None:
        """Dismisses with True when finished and False when left early. With a stopwatch, it is
        finished once the time is up."""
        super().__init__()
        self.services, self.stopwatch = services, watch
        self.ticket = 0

    def time_up(self) -> bool:
        """Call between two questions. Ends the screen if its time is over."""
        if self.stopwatch is None:
            return False
        self.stopwatch.tick()
        if self.stopwatch.left > 0:
            return False
        self.dismiss(True)
        return True

    def action_leave(self) -> None:
        self.dismiss(False)

    def status(self, text: str, tone: str = "") -> None:
        """Tone: "good", "bad" or neither."""
        line = self.query_one("#status", Static)
        line.set_classes(tone)
        line.update(text)

    def voice(self, text: str, *, slow: bool = True) -> Source:
        config = self.services.config
        scale = config.slow_scale if slow else config.normal_scale
        return lambda: self.services.tts.get(text, scale)

    def play(self, sources: list[Source]) -> None:
        self.ticket = self.services.audio.claim()
        self.play_worker(sources, self.ticket)

    @work(thread=True, exclusive=True, group="playback")
    def play_worker(self, sources: list[Source], ticket: int) -> None:
        worker = get_current_worker()
        try:
            first = sources[0]()  # may take a while, so before the output is taken
            rest = (source() for source in sources[1:])
            self.services.audio.play(chain([first], rest), ticket)
        except Exception as error:  # noqa: BLE001 - voice or device trouble must not end the app
            if not worker.is_cancelled:
                self.app.call_from_thread(self.status, f"Could not play: {error}", "bad")

    def on_unmount(self) -> None:
        self.services.audio.cancel(self.ticket)  # the next screen may be playing already
