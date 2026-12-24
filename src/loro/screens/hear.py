"""Hear the difference: one word of a pair is played; press 1 or 2."""

from typing import ClassVar

from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical
from textual.widgets import Footer, Header, Static

from loro.core.content import Unit
from loro.core.quiz import PairQuiz
from loro.screens.playback import PlaybackScreen
from loro.services import Services


class HearDifference(PlaybackScreen):
    BINDINGS: ClassVar = [
        Binding("1", "choose(1)", "first word"),
        Binding("2", "choose(2)", "second word"),
        Binding("space", "replay", "play again"),
        Binding("s", "replay_normal", "normal speed"),
        Binding("n", "next", "next"),
        Binding("escape", "app.pop_screen", "back"),
    ]
    CSS = """
    HearDifference { align: center middle; }
    #card { width: 60; height: auto; border: round $primary; padding: 1 3; }
    #status { margin-top: 1; height: 2; }
    #score { color: $text-muted; }
    """

    def __init__(self, services: Services, unit: Unit, quiz: PairQuiz | None = None) -> None:
        super().__init__(services)
        self.quiz = quiz or PairQuiz(unit.pairs)

    def compose(self) -> ComposeResult:
        yield Header()
        with Vertical(id="card") as card:
            card.border_title = "Hear the difference"
            yield Static(id="first", markup=False)
            yield Static(id="second", markup=False)
            yield Static(id="status", markup=False)
            yield Static(id="score", markup=False)
        yield Footer()

    def on_mount(self) -> None:
        self.ask()

    def ask(self) -> None:
        for number, name in ((1, "#first"), (2, "#second")):
            word = self.quiz.word(number)
            self.query_one(name, Static).update(f"{number}  {word.es}   {word.gloss}")
        self.status("Which one do you hear?")
        self.show_score()
        self.action_replay()

    def show_score(self) -> None:
        contrast = self.quiz.pair.contrast
        right, total = self.services.db.pair_accuracy().get(contrast, (0, 0))
        overall = f" · {contrast} so far: {right}/{total}" if total else ""
        self.query_one("#score", Static).update(
            f"This round: {self.quiz.right}/{self.quiz.asked}{overall}"
        )

    def action_replay(self) -> None:
        self.play([self.voice(self.quiz.word(self.quiz.target).es)])

    def action_replay_normal(self) -> None:
        self.play([self.voice(self.quiz.word(self.quiz.target).es, slow=False)])

    def action_choose(self, number: int) -> None:
        if self.quiz.chosen is not None:  # answered: 1 and 2 now play the words to compare them
            self.play([self.voice(self.quiz.word(number).es)])
            return
        right = self.quiz.answer(number)
        target = self.quiz.word(self.quiz.target).es
        self.services.db.add_pair_answer(self.quiz.pair.contrast, target, self.quiz.word(number).es)
        verdict = "Right" if right else "Not quite"
        self.status(f"{verdict}: it was {target}.\n1 and 2 play both words, n goes on.")
        self.show_score()

    def action_next(self) -> None:
        self.quiz.next()
        self.ask()
