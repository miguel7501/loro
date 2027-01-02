"""Hear the difference: a sentence that fits both words of a pair is played; press 1 or 2.

The computer voice speaks at normal speed here: slow single words made it too easy."""

from typing import ClassVar

from rich.text import Text
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical
from textual.widgets import Header

from loro.core.language import later, tr
from loro.core.quiz import PairQuiz
from loro.core.study import Turn
from loro.screens import theme
from loro.screens.answer import phrase_text
from loro.screens.ask import UNANSWERED, Card
from loro.screens.key_bar import KeyBar
from loro.screens.practice import PracticeScreen
from loro.screens.static import Static
from loro.services import Services


class HearDifference(PracticeScreen):
    KIND = "hear"
    COMPUTER_SLOW = False
    NO_ITEM = later("Answer first: press 1 or 2.")

    BINDINGS: ClassVar = [
        Binding("1", "choose(1)", "choose", key_display="1/2"),
        Binding("2", "choose(2)", "choose the second", show=False),
        Binding("enter,n,l,right", "next", "next"),
    ]
    CSS = """
    HearDifference { align: center middle; }
    #card { width: 72; }
    #sentence { text-style: bold; color: $accent; }
    #gloss { color: $text-muted; margin-bottom: 1; }
    #status { margin-top: 1; height: 2; }
    #takes { margin-top: 1; }
    #score { color: $text-muted; }
    """

    def __init__(self, services: Services, quiz: PairQuiz, turn: Turn | None = None) -> None:
        super().__init__(services, turn)
        self.quiz = quiz
        self.subject = object()  # a new one for every question
        self.spoken = self.quiz.target  # the version that p plays

    def compose(self) -> ComposeResult:
        yield Header()
        with Vertical(id="card") as card:
            card.border_title = tr("Hear the difference")
            yield Static(id="sentence", markup=False)
            yield Static(id="gloss", markup=False)
            yield Static(id="first", markup=False)
            yield Static(id="second", markup=False)
            yield Static(id="takes", markup=False)
            yield Static(id="status", markup=False)
            yield Static(id="score", markup=False)
        yield KeyBar()

    def on_mount(self) -> None:
        self.ask()

    def ask(self) -> None:
        self.item = None  # nothing to record before the question is answered
        self.steps = []
        self.subject = object()
        self.note_place(self.quiz.pair.gapped, self.quiz.noted())
        self.spoken = self.quiz.target
        self.query_one("#sentence", Static).update(self.quiz.pair.gapped)
        self.query_one("#gloss", Static).update(self.quiz.pair.sentence_gloss)
        for number, name in ((1, "#first"), (2, "#second")):
            word = self.quiz.word(number)
            self.query_one(name, Static).update(
                Text.assemble(
                    (f"{number}  ", theme.HEADING),
                    (word.es, theme.SPANISH),
                    (f"   {word.gloss}", theme.TEXT),
                )
            )
        self.status(tr("Which one do you hear?"))
        self.show_takes()
        self.show_score()
        self.say()

    def show_score(self) -> None:
        contrast = self.quiz.pair.contrast
        right, total = self.services.db.pair_accuracy().get(contrast, (0, 0))
        overall = (
            tr(" · {contrast} so far: {right}/{total}", contrast=contrast, right=right, total=total)
            if total
            else ""
        )
        self.query_one("#score", Static).update(
            tr(
                "This round: {right}/{asked}{overall}",
                right=self.quiz.right,
                asked=self.quiz.asked,
                overall=overall,
            )
        )

    def say(self, *, other: bool = False) -> None:
        if self.may_play():
            text = self.quiz.pair.spoken(self.quiz.word(self.spoken))
            self.say_texts(text, other=other)

    def action_play(self) -> None:
        self.say()

    def action_play_other(self) -> None:
        self.say(other=True)

    def action_choose(self, number: int) -> None:
        if self.quiz.chosen is None:
            right = self.quiz.answer(number)
            self.note_place()
            target = self.quiz.word(self.quiz.target).es
            self.services.db.add_pair_answer(
                self.quiz.pair.contrast, target, self.quiz.word(number).es
            )
            self.practise(self.quiz.target)
            verdict = tr("Right") if right else tr("Not quite")
            self.judged = (
                tr("{verdict}: it was {target}.", verdict=verdict, target=target),
                "good" if right else "bad",
            )
            chosen = self.quiz.word(number).es
            self.steps.append(f"Heard {target!r}, chose {chosen!r}. Verdict: {verdict}.")
            hint = tr(", r records you") if self.services.audio.use_mic else ""
            self.status(
                tr(
                    "{verdict}: it was {target}.\n1 and 2 switch versions{hint}.",
                    verdict=verdict,
                    target=target,
                    hint=hint,
                ),
                "good" if right else "bad",
            )
            self.show_score()
        elif self.may_play():
            self.practise(number)
            hint = tr(" Press r to record it.") if self.services.audio.use_mic else ""
            self.status(tr("Now {es}.{hint}", es=self.quiz.word(number).es, hint=hint))
            self.say()

    def practise(self, number: int) -> None:
        """Show one version of the sentence and make it the one to record."""
        self.spoken = number
        phrase = self.quiz.pair.phrase(self.quiz.word(number))
        (self.item,) = self.services.db.items_for([phrase])
        self.query_one("#sentence", Static).update(phrase.es)
        self.show_takes()

    def card(self) -> Card | None:
        pair = self.quiz.pair
        words = "\n".join(
            f"{n}: {self.quiz.word(n).es} = {self.quiz.word(n).gloss}" for n in (1, 2)
        )
        task = "Hearing a difference: a sentence is played with one of two words. Which one is it?"
        open_ = f"{UNANSWERED} You are not told which one was played." if not self.steps else ""
        text = self.describe(task, f"{pair.gapped}\n{pair.sentence_gloss}\n{words}", open_)
        return Card(self.subject, text)

    def action_next(self) -> None:
        self.finish_recording()  # a running recording is saved, never lost
        if self.quiz.chosen is not None:
            phrase = self.quiz.pair.phrase(self.quiz.word(self.quiz.target))
            words = [self.quiz.word(n) for n in (1, 2)]
            text = phrase_text(phrase).append("\n")
            for word in words:
                text.append(f"{word.es}", theme.SPANISH).append(f"   {word.gloss}\n", theme.TEXT)
            self.keep(phrase.es, result=self.judged, text=text, practise=phrase)
        if self.turn_over(counts=self.quiz.chosen is not None):
            return
        self.quiz.next()
        self.ask()
