"""Base for screens that play sound without blocking the interface."""

from collections.abc import Callable, Collection
from itertools import chain
from typing import ClassVar

from rich.text import Text
from textual import work
from textual.binding import Binding
from textual.screen import Screen
from textual.widgets import Static
from textual.worker import get_current_worker

from loro.audio.io import Clip, match_loudness, read_wav
from loro.core.ask import Talk
from loro.core.content import Word
from loro.core.study import Turn
from loro.core.verbs import PRESENT
from loro.screens.answer import details
from loro.screens.ask import AskScreen, Card, without_keys
from loro.screens.columns import NORMAL, arrange
from loro.screens.key_bar import KeyBar, bar_lines
from loro.screens.keys import MODE_KEYS, TypingMode
from loro.services import Services

Source = Callable[[], Clip]
MAN, WOMAN, COMPUTER = VOICES = ("Studio man", "Studio woman", "Computer")  # the best first


class PlaybackScreen(TypingMode, Screen[bool]):
    """Subclasses must compose a Static with id "status". A widget with id "card" scrolls."""

    BINDINGS: ClassVar = [
        *MODE_KEYS,
        Binding("j,down", "scroll_card(3)", "down", show=False),
        Binding("k,up", "scroll_card(-3)", "up", show=False),
        Binding("ctrl+d", "scroll_half(1)", "half a page down", show=False),
        Binding("ctrl+u", "scroll_half(-1)", "half a page up", show=False),
        Binding("pagedown", "scroll_card(15)", "down", show=False),
        Binding("pageup", "scroll_card(-15)", "up", show=False),
        Binding("g", "g", "top", key_display="gg", show=False),
        Binding("G", "scroll_end", "bottom", show=False),
        Binding("v", "other_voice", "other voice", show=False),
        Binding("a", "ask", "ask"),
        Binding("ctrl+a", "ask", "ask", key_display="^a", priority=True),
        Binding("q", "leave", "back"),
    ]
    AUTO_FOCUS = ""  # coming back from another screen does not start typing

    COMPUTER_SLOW: ClassVar[bool] = True  # at first; P plays the other speed

    def __init__(self, services: Services, turn: Turn | None = None) -> None:
        """Dismisses with True when finished and False when left early. With a turn, it is
        finished once the turn is over."""
        super().__init__()
        self.services, self.turn = services, turn
        self.ticket = 0
        self.started = 0.0  # when the question was asked
        self._revealed: Text | None = None
        self._word: Word | None = None  # whose details are at the end of that text
        self._details = Text()
        self._opened = {PRESENT}  # tenses of a verb
        self.steps: list[str] = []  # what happened on this card so far, for questions about it
        self.talk: Talk | None = None
        self.room = 0  # lines that the box for questions takes
        self.card_lines = 0  # height of the card before that
        self._said: tuple[str, ...] = ()  # what was played last
        self._who = MAN  # and by whom, if they say it

    def on_mount(self) -> None:
        for part in self.query(Static):
            part.auto_links = False  # what can be clicked looks like any other text

    def check_action(self, action: str, parameters: tuple[object, ...]) -> bool | None:
        if action == "next_tense":
            return self.can_fold()
        return super().check_action(action, parameters)

    def reveal(self, text: Text | str) -> None:
        """Show this in the Static with id "reveal". The card gets wider if it is too long."""
        self._revealed = Text(text) if isinstance(text, str) else text
        if not self._details.plain or not self._revealed.plain.endswith(self._details.plain):
            self._word, self._details = None, Text()
        self.query_one("#reveal", Static).update(self._revealed)
        self.call_later(self._fit)  # when the caller has changed the other parts too

    def on_resize(self) -> None:
        self._fit()

    def _fit(self) -> None:
        if not self.is_attached or self._revealed is None or not self.size:
            return
        card, reveal = self.query_one("#card"), self.query_one("#reveal", Static)
        status = self.query_one("#status")
        for part, rule in ((card, "padding"), (status, "margin"), (reveal, "margin")):
            part.styles.clear_rule(rule)  # back to the style sheet
        frame = card.gutter
        height = (
            self.app.size.height
            - 1
            - (self.room or bar_lines(self.app.size))
            - frame.height
            - reveal.styles.margin.height
        )
        room = self.size.width - frame.width
        for part in card.children:
            if part.display and part is not reveal:
                fixed = part.styles.height
                lines = (
                    int(fixed.value)
                    if fixed and fixed.is_cells
                    else part.get_content_height(self.size, self.size, min(room, NORMAL))
                )
                height -= lines + part.styles.margin.height + part.gutter.height
        found = arrange(self._revealed, room, height, self.app.console)
        if not found.fits:
            # Do without the empty lines around the text
            height += card.styles.padding.height
            height += status.styles.margin.height + reveal.styles.margin.height
            card.styles.padding = (0, card.styles.padding.right)
            status.styles.margin = reveal.styles.margin = 0
            found = arrange(self._revealed, room, height, self.app.console)
        reveal.update(found.text)
        card.styles.width = found.width + frame.width

    def action_scroll_card(self, lines: int) -> None:
        self.query_one("#card").scroll_relative(y=lines, animate=False)

    def action_scroll_half(self, direction: int) -> None:
        self.action_scroll_card(direction * max(1, self.query_one("#card").size.height // 2))

    def action_scroll_end(self) -> None:
        self.query_one("#card").scroll_end(animate=False)

    def go_to_top(self) -> None:
        self.scroll_to_top()

    def scroll_to_top(self) -> None:
        """Call when the content of the card has changed."""
        self.query_one("#card").scroll_home(animate=False)

    # Questions to a language model

    def card(self) -> Card | None:
        """What a language model has to know about this card. None if there is none."""
        return None

    def describe(self, *parts: str) -> str:
        """Puts the parts and the steps so far together."""
        steps = "\n".join(["What happened so far:", *(f"- {s}" for s in self.steps)])
        text = "\n\n".join(p for p in [*parts, steps if self.steps else ""] if p)
        return without_keys(text)

    def action_ask(self) -> None:
        card = self.card()
        if card is None or not self.services.askers or self.services.audio.recording:
            return
        if self.talk is None or self.talk.subject is not card.subject:
            self.talk = Talk(card.subject)
        self.card_lines = self.query_one("#card").outer_size.height
        self.app.push_screen(AskScreen(self, self.talk, card))

    def give_room(self, lines: int) -> None:
        """Move up for the box for questions. 0 ends that."""
        self.room = lines
        self.query_one(KeyBar).display = not lines
        self.styles.padding = (0, 0, lines, 0)
        self._fit()

    def asked(self, seconds: float) -> None:
        """The box was closed. Its time does not count for the answer."""
        self.started += seconds

    def turn_over(self) -> bool:
        """Call after each question. Ends the screen if its turn in the daily plan is over."""
        if self.turn is None or not self.turn.question_done():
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

    def details(self, word: Word) -> Text:
        """Has to be the end of the text that is revealed."""
        self._word, self._opened = word, {PRESENT}
        self._details = self._details_now(self._opened)
        return self._details

    def _details_now(self, opened: Collection[str]) -> Text:
        assert self._word
        voices = len(self.voices(self._word.example.es)) > 1
        return details(self._word, voices=voices, tenses=self.tenses(), opened=opened)

    # The tenses of a verb

    def tenses(self) -> list[str]:
        """Those that were taught."""
        return self.app.study.tenses()  # type: ignore

    def can_fold(self) -> bool:
        return bool(
            self._word
            and self._word.verb
            and any(self._word.verb.of(t) for t in self.tenses() if t != PRESENT)
        )

    def action_next_tense(self, step: int) -> None:
        """Only that one is open then. After the last one comes the present."""
        assert self._word
        assert self._word.verb
        tenses = [t for t in self.tenses() if self._word.verb.of(t)]
        opened = [i for i, t in enumerate(tenses) if t in self._opened]
        if opened:
            at = (max(opened) if step > 0 else min(opened)) + step
        else:
            at = 0 if step > 0 else -1
        self._open({tenses[at % len(tenses)]})

    def action_fold(self, tense: str) -> None:
        """For the mouse: opens or closes one, and leaves the others."""
        if self.can_fold():
            self._open(self._opened ^ {tense})

    def _open(self, tenses: set[str]) -> None:
        assert self._revealed is not None
        before = self._revealed[: len(self._revealed) - len(self._details)]
        self._opened = tenses
        self._details = self._details_now(tenses)
        self.reveal(before.append_text(self._details))

    def full_text(self) -> str:
        """The revealed text for a model, with every tense that was taught."""
        if self._revealed is None:
            return ""
        if self._word is None:
            return self._revealed.plain
        before = self._revealed.plain.removesuffix(self._details.plain)
        return before + self._details_now(self.tenses()).plain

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
            self.notify(self._who, timeout=2)
            self.play([self.voice(text, who=self._who) for text in self._said])

    def may_play(self) -> bool:
        return True

    def computer(self, text: str, *, slow: bool) -> Source:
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
