"""For screens that play sound without blocking the interface."""

import re
from collections.abc import Callable
from itertools import chain
from typing import TYPE_CHECKING, ClassVar

from rich.style import Style
from rich.text import Text
from textual import work
from textual.screen import Screen
from textual.worker import get_current_worker

from loro.audio.io import Clip, match_loudness, read_wav
from loro.core.language import later, tr
from loro.core.subjects import subject, with_subject
from loro.screens import theme
from loro.screens.static import SAID, says
from loro.services import Services

Source = Callable[[], Clip]
MAN, WOMAN, COMPUTER = VOICES = (
    later("Studio man"),
    later("Studio woman"),
    later("Computer"),
)  # the best first

if TYPE_CHECKING:
    _Base = Screen
else:
    _Base = object


def spoken(text: Text, es: str, action: str = "") -> Text:
    """A click anywhere on this text says the Spanish in it, see static.py for how it looks. A
    subject that was left out is shown in grey."""
    # A whole word, as "o" is also in "Correct: o". Dictation shows a missing space as a sign.
    if found := re.search(rf"(?<!\w){re.escape(es)}(?!\w)", text.plain.replace("␣", " ")):
        start, end = found.span()
        if left_out := subject(es):
            before, after = text[: start + left_out.at], text[start + left_out.at :]
            if left_out.first:
                after.plain = after.plain[0].lower() + after.plain[1:]
            text = Text.assemble(before, (left_out.text, theme.MUTED), after)
            end += len(left_out.text)
        text.stylize(Style(meta={SAID: True}), start, end)
    text.stylize(says(action or f"screen.say_text({es!r})"))
    return text


class Speaking(_Base):
    services: Services
    COMPUTER_SLOW: ClassVar[bool] = True  # at first; P plays the other speed

    ticket = 0
    _said: tuple[str, ...] = ()  # what was played last
    _who = MAN  # and by whom, if they say it

    def action_say_text(self, es: str, other: bool = False) -> None:
        """For the mouse, see spoken()."""
        if self.may_play():
            self.say_texts(es, other=other)

    def status(self, text: str, tone: str = "") -> None:
        self.notify(text, severity="error" if tone == "bad" else "information")

    def recorded(self, text: str) -> bool:
        return bool(self.services.recordings.find(text))

    def voices(self, *texts: str) -> list[str]:
        """Who says at least one of these texts, the best first."""
        found = {WOMAN if r.woman else MAN for t in texts for r in self.services.recordings.find(t)}
        return [voice for voice in VOICES if voice in found or voice == COMPUTER]

    def voice(self, text: str, *, other: bool = False, who: str = MAN) -> Source:
        """The best voice there is, if this one does not say it. People speak at their normal speed
        first, and the computer slowly. Other: the other speed."""
        voices = self.voices(text)
        if who not in voices:
            who = voices[0]
        if who == COMPUTER:
            return self.computer(text, slow=self.COMPUTER_SLOW != other)
        recordings = self.services.recordings.find(text)
        path = next(r for r in recordings if r.woman == (who == WOMAN)).path(slow=other)
        return lambda: match_loudness(read_wav(path))

    def say_texts(self, *texts: str, other: bool = False) -> None:
        """The other speed of the same texts is said by the voice that was chosen for them."""
        if not (other and texts == self._said):
            self.remember(*texts)
        self.play([self.voice(text, other=other, who=self._who) for text in texts])

    def remember(self, *texts: str) -> None:
        self._said, self._who = texts, self.voices(*texts)[0]

    def action_other_voice(self) -> None:
        """What was played last, by the next voice."""
        voices = self.voices(*self._said)
        if len(voices) > 1 and self.may_play():
            self._who = voices[(voices.index(self._who) + 1) % len(voices)]
            self.app.clear_notifications()
            self.notify(tr(self._who), timeout=2)
            self.play([self.voice(text, who=self._who) for text in self._said])

    def may_play(self) -> bool:
        return True

    def computer(self, text: str, *, slow: bool) -> Source:
        config = self.services.config
        scale = config.slow_scale if slow else config.normal_scale
        return lambda: self.services.tts.get(with_subject(text), scale)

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
                self.app.call_from_thread(
                    self.status, tr("Could not play: {error}", error=error), "bad"
                )

    def on_unmount(self) -> None:
        self.services.audio.cancel(self.ticket)  # the next screen may be playing already
