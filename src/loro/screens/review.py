"""Review: recognise (self-graded) and produce (typed) questions."""

import time
from typing import ClassVar

from rich.text import Text
from textual import on
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical
from textual.widgets import Footer, Header, Input, Static

from loro.core.grading import Grade, Result, diff
from loro.core.session import RECOGNISE, Question, ReviewSession
from loro.screens import theme
from loro.screens.listen_repeat import ListenRepeat
from loro.screens.playback import PlaybackScreen
from loro.services import Services

MORE_WORDS = 5

VERDICTS = {
    Result.EXACT: "Right!",
    Result.ACCENT: "Almost: check the accent.",
    Result.SPELLING: "Spelling mistake.",
    Result.ARTICLE: "Right word, wrong or missing article.",
    Result.WRONG_WORD: "That is a different word.",
}


def marked(label: str, pieces: list[tuple[str, bool]], wrong: str) -> Text:
    text = Text().append(label, theme.MUTED)
    for piece, same in pieces:
        text.append(piece, theme.TEXT if same else wrong)
    return text


class Review(PlaybackScreen):
    BINDINGS: ClassVar = [
        Binding("enter", "reveal", "answer"),
        Binding("enter", "practise", "practise"),
        Binding("1", "rate(1)", "rate", key_display="1-4"),
        Binding("2", "rate(2)", "hard", show=False),
        Binding("3", "rate(3)", "good", show=False),
        Binding("4", "rate(4)", "easy", show=False),
        Binding("n", "next", "next"),
        Binding("plus", "more", "more", key_display="+", priority=True),
        Binding("space", "play", "play"),
        Binding("s", "play_normal", "normal"),
        Binding("x", "example", "example"),
        Binding("escape", "app.pop_screen", "back", priority=True),
        Binding("q", "app.pop_screen", "back", show=False),
        Binding("alt+n", "type('ñ')", "ñ", priority=True),
        Binding("alt+question_mark", "type('¿')", "¿", priority=True),
        Binding("alt+exclamation_mark", "type('¡')", "¡", priority=True),
    ]
    CSS = """
    Review { align: center middle; }
    #card { width: 84; }
    #prompt { text-style: bold; color: $foreground; }
    #prompt.spanish { color: $accent; }
    #answer { margin: 1 0; }
    #reveal { min-height: 6; margin-top: 1; }
    #status { margin-top: 1; height: 2; }
    """

    def __init__(self, services: Services, session: ReviewSession) -> None:
        super().__init__(services)
        self.session = session
        self.question: Question | None = None
        self.phase = "ask"  # then "grade" (recognise), "answered" (produce) or "done"
        self.gave_up = False
        self.done = 0

    def compose(self) -> ComposeResult:
        yield Header()
        with Vertical(id="card"):
            yield Static(id="prompt", markup=False)
            yield Input(id="answer", placeholder="Type the Spanish, with article")
            yield Static(id="reveal", markup=False)
            yield Static(id="status", markup=False)
        yield Footer()

    def on_mount(self) -> None:
        self.ask()

    def check_action(self, action: str, parameters: tuple[object, ...]) -> bool | None:
        """Only offer the keys that do something right now."""
        typing = self.phase == "ask" and not self.recognising
        return {
            "reveal": self.phase == "ask" and not typing,
            "practise": self.phase in ("grade", "answered"),
            "rate": self.phase == "grade",
            "next": self.phase in ("grade", "answered"),
            "play": self.phase in ("grade", "answered") or (self.phase == "ask" and not typing),
            "play_normal": self.phase in ("grade", "answered")
            or (self.phase == "ask" and not typing),
            "example": self.phase in ("grade", "answered"),
            "type": typing,
        }.get(action, True)

    @property
    def recognising(self) -> bool:
        return self.question is not None and self.question.kind == RECOGNISE

    def set_phase(self, phase: str) -> None:
        self.phase = phase
        self.refresh_bindings()

    def ask(self) -> None:
        self.question = self.session.next()
        due, new, _known = self.session.counts()
        card = self.query_one("#card")
        field = self.query_one(Input)
        self.query_one("#reveal", Static).update("")
        field.value = ""
        self.gave_up = False
        card.border_subtitle = f"{self.done} done · {due} due · {new} new left today"
        if self.question is None:
            card.border_title = "Review"
            field.display = False
            self.set_focus(None)
            self.query_one("#prompt", Static).update("No words to practise yet.")
            self.status("Esc goes back.")
            self.set_phase("done")
            return
        word = self.question.word
        kind = "What does it mean?" if self.recognising else "How do you say it?"
        label = "" if self.question.card else "New word · "
        card.border_title = ("Extra practice · " if self.question.extra else label) + kind
        field.display = not self.recognising
        field.disabled = self.recognising
        self.query_one("#prompt").set_class(self.recognising, "spanish")
        self.set_phase("ask")
        self.started = time.monotonic()
        if self.recognising:
            self.set_focus(None)
            self.query_one("#prompt", Static).update(word.shown)
            self.status("Think of the meaning, then press Enter.")
            self.play([self.voice(word.es)])
        else:
            field.focus()
            self.query_one("#prompt", Static).update(f"{word.de}\n{word.en}")
            self.status("Enter checks. Alt+n types ñ.")

    def elapsed_ms(self) -> int:
        return round((time.monotonic() - self.started) * 1000)

    def details(self) -> Text:
        """The explanation and the example."""
        assert self.question
        word, ex = self.question.word, self.question.word.example
        return theme.lines(
            (f"\n{word.note}" if word.note else "", ""),
            (f"\n{ex.es}", theme.EXAMPLE),
            (f"{ex.de}\n{ex.en}", theme.MUTED),
        )

    # Recognise

    def action_reveal(self) -> None:
        assert self.question
        word = self.question.word
        self.answered_ms = self.elapsed_ms()
        self.query_one("#reveal", Static).update(
            theme.lines((f"{word.de}\n{word.en}", f"bold {theme.TEXT}"))
            .append("\n")
            .append_text(self.details())
        )
        self.status("How well did you know it? 1 not at all, 2 hard, 3 or n good, 4 easy")
        self.set_phase("grade")

    def action_practise(self) -> None:
        assert self.question
        item = self.services.db.item(self.question.item_id)
        self.app.push_screen(ListenRepeat(self.services, [item]), self.practised)

    def practised(self, finished: bool | None) -> None:
        """Back from listen and repeat. n there means next, so do not ask for it twice."""
        if finished and self.phase == "answered":
            self.next_question()

    def action_more(self) -> None:
        left = self.session.add_new_words(MORE_WORDS)
        if self.phase == "done":
            self.ask()
        elif left:
            self.status(f"{left} new words waiting. The next question is a new one.")
        else:
            self.status("You have started every word in the deck.")

    def action_rate(self, rating: int) -> None:
        assert self.question
        self.session.rate(self.question, rating, self.answered_ms)
        self.next_question()

    def action_next(self) -> None:
        if self.phase == "grade":
            self.action_rate(3)
        else:
            self.next_question()

    def next_question(self) -> None:
        self.done += 1
        self.services.audio.claim()
        self.ask()

    # Produce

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
        if self.session.also_correct(self.question, typed):
            self.status(f"{typed.strip()} is also correct, but I'm looking for another word.")
            event.input.value = ""
            return
        grade = self.session.answer(self.question, typed, self.elapsed_ms())
        self.show_grade(grade, typed)

    def show_grade(self, grade: Grade, typed: str) -> None:
        assert self.question
        word = self.question.word
        want, got = diff(word.es, typed)
        text = Text()
        if typed.strip() and grade.result is not Result.EXACT:
            text.append_text(marked("You:     ", got, theme.WRONG)).append("\n")
        text.append_text(marked("Correct: ", want, theme.RIGHT))
        text.append(word.shown[len(word.es) :] + "\n").append_text(self.details())
        self.query_one("#reveal", Static).update(text)
        field = self.query_one(Input)
        field.disabled = True
        field.display = False
        self.set_focus(None)
        tone = "good" if grade.result is Result.EXACT else "" if grade.correct else "bad"
        verdict = VERDICTS[grade.result] if typed.strip() else "No problem, it will come back."
        self.status(f"{verdict}\nn goes on, Enter practises saying it.", tone)
        self.set_phase("answered")
        self.play([self.voice(word.es)])

    # Sound

    def action_play(self) -> None:
        assert self.question
        self.play([self.voice(self.question.word.es)])

    def action_play_normal(self) -> None:
        assert self.question
        self.play([self.voice(self.question.word.es, slow=False)])

    def action_example(self) -> None:
        assert self.question
        self.play([self.voice(self.question.word.example.es)])
