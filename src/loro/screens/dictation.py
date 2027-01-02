"""Dictation: listen, type what you hear, see the difference."""

import time
from typing import ClassVar

from rich.text import Text
from textual import on
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical
from textual.widgets import Header, Input

from loro.core.content import Phrase
from loro.core.dictation import DictationSession
from loro.core.grading import Result
from loro.core.language import tr
from loro.core.session import Question
from loro.core.study import Turn
from loro.screens import theme
from loro.screens.answer import comparison, too_early, verdict
from loro.screens.ask import UNANSWERED, Card
from loro.screens.key_bar import KeyBar
from loro.screens.keys import TYPING_KEYS
from loro.screens.listen_repeat import ListenRepeat
from loro.screens.playback import PlaybackScreen
from loro.screens.speaking import spoken
from loro.screens.static import Static
from loro.services import Services


class Dictation(PlaybackScreen):
    """A sentence or word is heard and typed."""

    KIND = "dictation"

    BINDINGS: ClassVar = [
        Binding("enter,n,l,right", "next", "next"),
        *TYPING_KEYS,
        Binding("p,space", "play", "play", key_display="p/P"),
        Binding("P", "play_other", "play, other speed", show=False),
        Binding("ctrl+p,ctrl+@,ctrl+space", "play", "play", key_display="^p", priority=True),
        Binding("ctrl+s", "play_other", "other speed", key_display="^s", priority=True),
        Binding("x", "example", "example", key_display="x/X"),
        Binding("X", "example_other", "example, other speed", show=False),
        Binding("s", "practise", "say it"),
        Binding("t", "next_tense(1)", "tense", key_display="t/T"),
        Binding("T", "next_tense(-1)", "previous tense", show=False),
    ]
    CSS = """
    Dictation { align: center middle; }
    #card { width: 84; }
    #answer { margin: 1 0; }
    #reveal { min-height: 6; }
    #status { margin-top: 1; height: 2; }
    """

    def __init__(
        self, services: Services, session: DictationSession, turn: Turn | None = None
    ) -> None:
        super().__init__(services, turn)
        self.session = session
        self.question: Question | None = None
        self.phase = "ask"  # then "answered" or "done"
        self.gave_up = False
        self.done = 0

    def compose(self) -> ComposeResult:
        yield Header()
        with Vertical(id="card"):
            yield Static(id="prompt", markup=False)
            yield Input(id="answer", placeholder=tr("Type what you hear"))
            yield Static(id="reveal", markup=False)
            yield Static(id="status", markup=False)
        yield KeyBar()

    def on_mount(self) -> None:
        self.ask()

    def check_action(self, action: str, parameters: tuple[object, ...]) -> bool | None:
        if action == "example_other":
            action = "example"
        asking = self.phase == "ask"
        answered = self.phase == "answered"
        return {
            "play": asking or answered,
            "play_other": asking or answered,
            "practise": answered,
            "next": answered,
            "example": answered
            and self.question is not None
            and self.question.phrase is None
            and not self.question.word.own,
        }.get(action, super().check_action(action, parameters))

    def set_phase(self, phase: str) -> None:
        self.phase = phase
        self.refresh_bindings()

    def ask(self) -> None:
        self.question = self.upcoming()
        if self.question is None and self.turn and self.done:
            self.dismiss(True)
            return
        card, field = self.query_one("#card"), self.query_one(Input)
        prompt = self.query_one("#prompt", Static)
        prompt.display = True
        self.reveal("")
        card.border_subtitle = tr(
            "{done} done · {session}", done=self.done, session=self.session.progress()
        )
        field.value = ""
        field.display = self.question is not None
        field.disabled = self.question is None
        self.gave_up = False
        self.steps = []
        if self.question is None:
            card.border_title = tr("Dictation")
            self.set_focus(None)
            prompt.update(tr(self.session.empty))
            self.status(tr("q goes back."))
            self.set_phase("done")
            self.nothing_left()
            return
        if self.question.phrase:
            card.border_title = tr("Dictation · sentence")
            prompt.update(tr("Type the sentence you hear."))
        else:
            card.border_title = tr("Dictation · word")
            prompt.update(tr("Type the word you hear."))
        hidden = tr("a sentence to type") if self.question.phrase else tr("a word to type")
        self.note_place(hidden, self.session.noted(self.question))
        self.set_phase("ask")
        self.scroll_to_top()
        self.started = time.monotonic()
        field.focus()
        early = (
            "" if self.session.drilling else too_early(self.question, tr("Learn more in Review."))
        )
        self.status(
            tr("Ctrl+P plays it again, Ctrl+S at another speed. Enter checks.{early}", early=early)
        )
        self.say()

    @property
    def heard(self) -> Phrase:
        assert self.question
        word = self.question.word
        return self.question.phrase or Phrase(word.es, word.de, word.en)

    def say(self, *, other: bool = False) -> None:
        self.say_texts(self.heard.es, other=other)

    def action_play(self) -> None:
        self.say()

    def action_play_other(self) -> None:
        self.say(other=True)

    def action_example(self) -> None:
        assert self.question
        self.say_example(self.question.word.example.es)

    def action_example_other(self) -> None:
        assert self.question
        self.say_example(self.question.word.example.es, other=True)

    @on(Input.Submitted)
    def submit(self, event: Input.Submitted) -> None:
        event.stop()
        if self.phase != "ask" or self.question is None:
            return
        typed = event.value
        if not typed.strip() and not self.gave_up:
            self.gave_up = True
            self.status(tr("Nothing typed. Enter again shows the answer."))
            return
        ms = round((time.monotonic() - self.started) * 1000)
        grade = self.session.answer(self.question, typed, ms)
        self.note_place(self.heard.es)
        self.want_aids(self.session.saved)
        heard = self.heard
        right = self.question.nearest(typed)
        # The right spelling of a new word is worth seeing, though it was no mistake
        shown = Result.SPELLING if self.session.forgiven else grade.result
        text = Text().append_text(comparison(right, typed, shown))
        task = "Dictation: the learner heard this and typed it."
        text.append_text(self.explained(task, right, typed, grade))
        text.append(f"\n\n{heard.de}\n{heard.en}\n", f"bold {theme.TEXT}")
        if new := self.session.new_words(self.question):
            text.append(tr("\nNew in this sentence\n"), theme.HEADING)
            lines = [spoken(Text(f"{w.shown} = {w.de}, {w.en}", theme.TEXT), w.es) for w in new]
            text.append_text(Text("\n").join(lines))
        if not self.question.phrase:
            text.append_text(self.details(self.question.word))
        self.reveal(text)
        self.query_one("#prompt").display = False
        event.input.disabled = True
        event.input.display = False
        self.set_focus(None)
        words, tone = verdict(grade, typed)
        if self.session.forgiven:
            words = f"{words} {tr('New words do not count.')}"
        self.judged = words, tone
        self.steps.append(f"Typed {typed.strip()!r}. Verdict: {words}")
        voices = tr(", v plays other voices") if self.recorded(heard.es) else ""
        self.status(
            tr(
                "{words}\nEnter goes on, s practises saying it{voices}.", words=words, voices=voices
            ),
            tone,
        )
        self.set_phase("answered")
        self.scroll_to_top()
        self.say()

    def card(self) -> Card | None:
        if self.question is None:
            return None
        task = "Dictation: the learner hears Spanish and types it."
        if self.phase == "ask":
            hidden = (
                f"{UNANSWERED} You are not told the text either. Help with listening in general."
            )
            return Card(self.question, self.describe(task, hidden))
        shown = self.full_text()
        text = self.describe(task, f"The text: {self.heard.es}", shown)
        return Card(self.question, text, self.heard, self.session.saved)

    def action_practise(self) -> None:
        items = self.services.db.items_for([self.heard])
        self.app.push_screen(ListenRepeat(self.services, items), self.practised)

    def practised(self, finished: bool | None) -> None:
        if finished:
            self.action_next()

    def action_next(self) -> None:
        assert self.question
        word = None if self.question.phrase or self.question.word.own else self.question.word
        self.keep(
            self.heard.es,
            result=self.judged,
            example=word.example.es if word else "",
            practise=self.heard,
        )
        self.done += 1
        self.services.audio.claim()
        if not self.turn_over():
            self.ask()
