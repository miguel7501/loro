"""Dictation: listen, type what you hear, see the difference."""

import time
from typing import ClassVar

from rich.text import Text
from textual import on
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical
from textual.widgets import Header, Input, Static

from loro.core.content import Phrase
from loro.core.dictation import DictationSession
from loro.core.session import Question
from loro.core.study import Turn
from loro.screens import theme
from loro.screens.answer import LETTER_KEYS, comparison, too_early, verdict
from loro.screens.ask import UNANSWERED, Card
from loro.screens.key_bar import KeyBar
from loro.screens.listen_repeat import ListenRepeat
from loro.screens.playback import PlaybackScreen
from loro.services import Services


class Dictation(PlaybackScreen):
    """The Ctrl keys work while typing, the single letters after the answer."""

    BINDINGS: ClassVar = [
        Binding("ctrl+@,ctrl+space", "play", "play", key_display="^space", priority=True),
        Binding("ctrl+s", "play_other", "speed", key_display="^s", priority=True),
        Binding("p", "practise", "practise"),
        Binding("enter", "practise", "practise", show=False),
        Binding("n", "next", "next"),
        Binding("space", "play_again", "play"),
        Binding("s", "play_again_other", "speed"),
        Binding("x", "example", "example"),
        Binding("X", "example_other", "example, other speed", show=False),
        Binding("t", "next_tense", "tense"),
        Binding("escape", "leave", "back", priority=True),
        Binding("q", "leave", "back", show=False),
        *LETTER_KEYS,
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
            yield Input(id="answer", placeholder="Type what you hear")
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
            "next_tense": self.can_fold(),
            "play": asking,
            "play_other": asking,
            "type": asking,
            "practise": answered,
            "next": answered,
            "play_again": answered,
            "play_again_other": answered,
            "example": answered
            and self.question is not None
            and self.question.phrase is None
            and not self.question.word.own,
        }.get(action, True)

    def set_phase(self, phase: str) -> None:
        self.phase = phase
        self.refresh_bindings()

    def ask(self) -> None:
        self.question = self.session.next()
        if self.question is None and self.turn and self.done:
            self.dismiss(True)
            return
        card, field = self.query_one("#card"), self.query_one(Input)
        prompt = self.query_one("#prompt", Static)
        prompt.display = True
        self.reveal("")
        card.border_subtitle = f"{self.done} done · {self.session.progress()}"
        field.value = ""
        field.display = self.question is not None
        field.disabled = self.question is None
        self.gave_up = False
        self.steps = []
        if self.question is None:
            card.border_title = "Dictation"
            self.set_focus(None)
            prompt.update(self.session.empty)
            self.status("Esc goes back.")
            self.set_phase("done")
            return
        what = "sentence" if self.question.phrase else "word"
        card.border_title = f"Dictation · {what}"
        prompt.update(f"Type the {what} you hear.")
        self.set_phase("ask")
        self.scroll_to_top()
        self.started = time.monotonic()
        field.focus()
        early = "" if self.session.drilling else too_early(self.question, "Learn more in Review.")
        self.status(f"Ctrl+Space plays it again, Ctrl+S at another speed. Enter checks.{early}")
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

    def action_play_again(self) -> None:
        self.say()

    def action_play_again_other(self) -> None:
        self.say(other=True)

    def action_example(self) -> None:
        assert self.question
        self.say_texts(self.question.word.example.es)

    def action_example_other(self) -> None:
        assert self.question
        self.say_texts(self.question.word.example.es, other=True)

    def action_type(self, letter: str) -> None:
        self.query_one(Input).insert_text_at_cursor(letter)

    @on(Input.Submitted)
    def submit(self, event: Input.Submitted) -> None:
        event.stop()
        if self.phase != "ask" or self.question is None:
            return
        typed = event.value
        if not typed.strip() and not self.gave_up:
            self.gave_up = True
            self.status("Nothing typed. Enter again shows the answer.")
            return
        ms = round((time.monotonic() - self.started) * 1000)
        grade = self.session.answer(self.question, typed, ms)
        heard = self.heard
        text = Text().append_text(comparison(heard.es, typed, grade.result))
        text.append(f"\n\n{heard.de}\n{heard.en}\n", f"bold {theme.TEXT}")
        if new := self.session.new_words(self.question):
            text.append("\nNew in this sentence\n", theme.HEADING)
            text.append("\n".join(f"{w.shown} = {w.de}, {w.en}" for w in new), theme.TEXT)
        if not self.question.phrase:
            text.append_text(self.details(self.question.word))
        self.reveal(text)
        self.query_one("#prompt").display = False
        event.input.disabled = True
        event.input.display = False
        self.set_focus(None)
        words, tone = verdict(grade, typed)
        self.steps.append(f"Typed {typed.strip()!r}. Verdict: {words}")
        voices = ", v plays other voices" if self.recorded(heard.es) else ""
        self.status(f"{words}\nn goes on, p practises saying it{voices}.", tone)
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
        return Card(self.question, self.describe(task, f"The text: {self.heard.es}", shown))

    def action_practise(self) -> None:
        items = self.services.db.items_for([self.heard])
        self.app.push_screen(ListenRepeat(self.services, items), self.practised)

    def practised(self, finished: bool | None) -> None:
        if finished:
            self.action_next()

    def action_next(self) -> None:
        self.done += 1
        self.services.audio.claim()
        if not self.turn_over():
            self.ask()
