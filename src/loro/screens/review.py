"""Review: recognise (self-graded) and produce (typed) questions."""

import time
from typing import ClassVar

from rich.text import Text
from textual import on
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical
from textual.widgets import Header, Input

from loro.core.content import Phrase, Word
from loro.core.grading import Grade
from loro.core.hints import Hint
from loro.core.language import later, tr
from loro.core.listening import ListeningSession
from loro.core.memory_aid import HELPED
from loro.core.session import RECOGNISE, Question, ReviewSession
from loro.core.study import Study, Turn
from loro.screens import theme
from loro.screens.answer import comparison, subject_late, too_early, verdict
from loro.screens.ask import UNANSWERED, Card
from loro.screens.key_bar import KeyBar
from loro.screens.keys import TYPING_KEYS
from loro.screens.listen_repeat import ListenRepeat
from loro.screens.playback import PlaybackScreen
from loro.screens.speaking import spoken
from loro.screens.static import Static
from loro.screens.voices import RealVoices
from loro.services import Services

MORE_WORDS = 5
RATINGS = (later("not at all"), later("hard"), later("good"), later("easily"))
LISTEN_EVERY = 4  # words between two sentences to listen to


class Review(PlaybackScreen):
    KIND = "review"
    BINDINGS: ClassVar = [
        Binding("enter", "reveal", "answer"),
        Binding("enter,n,l,right", "next", "next"),
        *TYPING_KEYS,
        Binding("1", "rate(1)", "rate", key_display="1-4"),
        Binding("2", "rate(2)", "rate: hard", show=False),
        Binding("3", "rate(3)", "rate: good", show=False),
        Binding("4", "rate(4)", "rate: easy", show=False),
        Binding("p,space", "play", "play", key_display="p/P"),
        Binding("P", "play_other", "play, other speed", show=False),
        Binding("x", "example", "example", key_display="x/X"),
        Binding("X", "example_other", "example, other speed", show=False),
        Binding("s", "say", "say it"),
        Binding("t", "next_tense(1)", "tense", key_display="t/T"),
        Binding("T", "next_tense(-1)", "previous tense", show=False),
        Binding("plus", "more", "more words", key_display="+", priority=True),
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

    def __init__(
        self,
        services: Services,
        session: ReviewSession,
        turn: Turn | None = None,
        listening: ListeningSession | None = None,
    ) -> None:
        """With a listening session, its sentences are mixed in."""
        super().__init__(services, turn)
        self.listening = listening
        self.session = session
        self.question: Question | None = None
        self.hints: tuple[Hint, ...] | None = None  # made when the user asks something
        self.phase = "ask"  # then "grade" (recognise), "answered" (produce) or "done"
        self.gave_up = False
        self.done = 0

    def compose(self) -> ComposeResult:
        yield Header()
        with Vertical(id="card"):
            yield Static(id="prompt", markup=False)
            yield Input(id="answer", placeholder=tr("Type the Spanish, with article"))
            yield Static(id="reveal", markup=False)
            yield Static(id="status", markup=False)
        yield KeyBar()

    def on_mount(self) -> None:
        self.ask()

    def check_action(self, action: str, parameters: tuple[object, ...]) -> bool | None:
        """Only offer the keys that do something right now."""
        if action == "example_other":
            action = "example"
        typing = self.phase == "ask" and not self.recognising
        return {
            "reveal": self.phase == "ask" and not typing,
            "say": self.phase in ("grade", "answered") or (self.phase == "ask" and self.is_new),
            "rate": self.phase == "grade",
            "next": self.phase in ("grade", "answered"),
            "play": self.phase in ("grade", "answered") or (self.phase == "ask" and not typing),
            "play_other": self.phase in ("grade", "answered")
            or (self.phase == "ask" and not typing),
            "example": self.phase in ("grade", "answered")
            and self.question is not None
            and not self.question.word.own,
            "more": self.session.more_words,
        }.get(action, super().check_action(action, parameters))

    @property
    def recognising(self) -> bool:
        return self.question is not None and self.question.kind == RECOGNISE

    @property
    def is_new(self) -> bool:
        return self.recognising and self.question is not None and self.question.card is None

    def set_phase(self, phase: str) -> None:
        self.phase = phase
        self.refresh_bindings()

    def ask(self) -> None:
        self.question = self.upcoming()
        if self.question is None and self.turn and self.done:
            self.dismiss(True)
            return
        card = self.query_one("#card")
        field = self.query_one(Input)
        self.reveal("")
        field.value = ""
        self.gave_up, self.hints = False, None
        self.steps = []
        card.border_subtitle = tr(
            "{done} done · {session}", done=self.done, session=self.session.progress()
        )
        if self.question is None:
            card.border_title = tr("Review")
            field.display = False
            self.set_focus(None)
            self.query_one("#prompt", Static).update(tr(self.session.empty))
            self.status(tr("q goes back."))
            self.set_phase("done")
            self.nothing_left()
            return
        word = self.question.word
        self.look_for_aids(word)
        prompt = word.shown if self.recognising else f"{word.de} / {word.en}"
        self.note_place(prompt, self.session.noted(self.question))
        kind = tr("What does it mean?") if self.recognising else tr("How do you say it?")
        label = "" if self.question.card else tr("New word · ")
        if word.own:
            kind = tr("My sentence · ") + kind
        if word.verb and not word.verb.is_regular:
            kind += f" · [{theme.WRONG}]{tr('irregular')}[/]"
        card.border_title = (tr("Extra practice · ") if self.question.extra else label) + kind
        field.display = not self.recognising
        field.disabled = self.recognising
        self.query_one("#prompt").set_class(self.recognising, "spanish")
        self.set_phase("ask")
        self.scroll_to_top()
        self.started = time.monotonic()
        early = (
            too_early(self.question, tr("Press + for new ones.")) if self.session.more_words else ""
        )
        if self.recognising:
            self.set_focus(None)
            self.query_one("#prompt", Static).update(spoken(Text(word.shown), word.es))
            hint = tr("\ns practises saying it.") if self.is_new else ""
            self.status(
                tr("Think of the meaning, then press Enter.{hint}{early}", hint=hint, early=early)
            )
            self.say_texts(word.es)
        else:
            field.focus()
            self.query_one("#prompt", Static).update(f"{word.de}\n{word.en}")
            self.status(tr("Enter checks. Alt+n types ñ.{early}", early=early))

    def look_for_aids(self, word: Word) -> None:
        """While the user thinks, so that it is there with the answer. Also for the next new word."""
        app, wrong = self.app, self.services.db.mistakes()
        if self.is_new or any(
            m.es == word.es and not m.fixed and m.category in HELPED for m in wrong
        ):
            app.want_aid(word)  # type: ignore
        if self.is_new:
            for es in self.session.coming(2):
                if coming := app.study.find(es):  # type: ignore
                    app.want_aid(coming)  # type: ignore

    def elapsed_ms(self) -> int:
        return round((time.monotonic() - self.started) * 1000)

    # Recognise

    def action_reveal(self) -> None:
        assert self.question
        word = self.question.word
        self.answered_ms = self.elapsed_ms()
        self.reveal(
            theme.lines((f"{word.de}\n{word.en}", f"bold {theme.TEXT}"))
            .append("\n")
            .append_text(self.details(word))
        )
        self.status(
            tr(
                "How well did you know it? 1 not at all, 2 hard, 3 or Enter good, 4 easy\ns practises saying it."
            )
        )
        self.set_phase("grade")
        self.scroll_to_top()

    def action_say(self) -> None:
        """Practise at any time. This shows the meaning, so a new word is revealed first."""
        if self.phase == "ask":
            self.action_reveal()
        self.action_practise()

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
            names = ", ".join(self.session.coming(min(left, MORE_WORDS)))
            self.status(tr("{left} more new words today. Next: {names}", left=left, names=names))
        else:
            self.status(tr("You have started every word in the deck."))

    def action_rate(self, rating: int) -> None:
        assert self.question
        self.session.rate(self.question, rating, self.answered_ms)
        self.note_place()
        if rating == 1:
            self.app.want_aid(self.question.word)  # type: ignore
        self.judged = tr("You knew it: {rating}.", rating=tr(RATINGS[rating - 1])), ""
        self.next_question()

    def action_next(self) -> None:
        if self.phase == "grade":
            self.action_rate(3)
        else:
            self.next_question()

    def next_question(self) -> None:
        assert self.question
        word = self.question.word
        self.keep(
            word.es,
            result=self.judged,
            prompt=word.shown if self.recognising else f"{word.de}\n{word.en}",
            example="" if word.own else word.example.es,
            practise=Phrase(word.es, word.de, word.en),
        )
        self.done += 1
        self.services.audio.claim()
        if self.turn_over():
            return
        if self.listening and self.done % LISTEN_EVERY == 0 and self.listening.next():
            screen = RealVoices(self.services, self.listening, Turn(1))
            self.app.push_screen(screen, self.listened)
        else:
            self.ask()

    def listened(self, finished: bool | None) -> None:
        if finished:
            self.ask()
        else:  # left there, so leave here too
            self.dismiss(False)

    # Produce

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
        if self.session.also_correct(self.question, typed):
            self.status(
                tr(
                    "{typed} is also correct, but I'm looking for another word.",
                    typed=typed.strip(),
                )
            )
            self.steps.append(f"Typed {typed.strip()!r}: also right, but another word is wanted.")
            event.input.value = ""
            return
        grade = self.session.answer(self.question, typed, self.elapsed_ms())
        self.note_place()
        self.show_grade(grade, typed)

    def show_grade(self, grade: Grade, typed: str) -> None:
        assert self.question
        word = self.question.word
        right = self.question.nearest(typed)
        if grade.result in HELPED:
            self.app.want_aid(word)  # type: ignore
        self.want_aids(self.session.saved)
        text = comparison(right, typed, grade.result)
        text.append(word.shown[len(word.es) :])
        task = f"Translate: {word.de} / {word.en}."
        if not self.session.late_subject:  # the line below says it
            text.append_text(self.explained(task, right, typed, grade))
        text.append("\n").append_text(self.details(word))
        self.reveal(text)
        field = self.query_one(Input)
        field.disabled = True
        field.display = False
        self.set_focus(None)
        words, tone = verdict(grade, typed)
        if self.session.late_subject:
            words = subject_late(self.session.late_subject)
        self.judged = words, tone
        self.steps.append(f"Typed {typed.strip()!r}. Verdict: {words}")
        self.status(tr("{words}\nEnter goes on, s practises saying it.", words=words), tone)
        self.set_phase("answered")
        self.scroll_to_top()
        self.action_play()

    def card(self) -> Card | None:
        if self.question is None:
            return None
        word = self.question.word
        meaning = f"{word.de} / {word.en}"
        if self.recognising:
            task = f"Vocabulary: the learner sees {word.shown!r} and recalls the meaning."
        else:
            task = f"Vocabulary: the learner sees {meaning!r} and types the Spanish."
        if self.phase == "ask":
            solution = meaning if self.recognising else word.es
            hints = self.hints  # the same ones for as long as the card is open
            if hints is None:
                study: Study = self.app.study  # type: ignore
                hints = self.hints = study.hints(word, recognising=self.recognising)
            text = self.describe(task, f"{UNANSWERED} Solution: {solution}")
            return Card(self.question, text, hints=hints)
        shown = self.full_text()
        saved = () if self.recognising else self.session.saved
        text = self.describe(task, f"{word.shown} = {meaning}", shown)
        return Card(self.question, text, word, mistakes=saved)

    # Sound

    def action_play(self) -> None:
        assert self.question
        self.say_texts(self.question.word.es)

    def action_play_other(self) -> None:
        assert self.question
        self.say_texts(self.question.word.es, other=True)

    def action_example(self) -> None:
        assert self.question
        self.say_example(self.question.word.example.es)

    def action_example_other(self) -> None:
        assert self.question
        self.say_example(self.question.word.example.es, other=True)
