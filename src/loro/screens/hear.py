"""Hear the difference: a sentence that fits both words of a pair is played; press 1 or 2.

Plays at normal speed, unlike the other screens: slow single words made it too easy."""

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
        Binding("s", "replay_slow", "slowly"),
        Binding("n", "next", "next"),
        Binding("escape", "app.pop_screen", "back"),
    ]
    CSS = """
    HearDifference { align: center middle; }
    #card { width: 70; height: auto; border: round $primary; padding: 1 3; }
    #sentence { text-style: bold; }
    #gloss { color: $text-muted; margin-bottom: 1; }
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
            yield Static(id="sentence", markup=False)
            yield Static(id="gloss", markup=False)
            yield Static(id="first", markup=False)
            yield Static(id="second", markup=False)
            yield Static(id="status", markup=False)
            yield Static(id="score", markup=False)
        yield Footer()

    def on_mount(self) -> None:
        self.ask()

    def ask(self) -> None:
        self.query_one("#sentence", Static).update(self.quiz.pair.gapped)
        self.query_one("#gloss", Static).update(self.quiz.pair.sentence_gloss)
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

    def say(self, number: int, *, slow: bool = False) -> None:
        self.play([self.voice(self.quiz.pair.spoken(self.quiz.word(number)), slow=slow)])

    def action_replay(self) -> None:
        self.say(self.quiz.target)

    def action_replay_slow(self) -> None:
        self.say(self.quiz.target, slow=True)

    def action_choose(self, number: int) -> None:
        if self.quiz.chosen is not None:  # answered: 1 and 2 now play both versions
            self.say(number)
            return
        right = self.quiz.answer(number)
        target = self.quiz.word(self.quiz.target).es
        self.services.db.add_pair_answer(self.quiz.pair.contrast, target, self.quiz.word(number).es)
        verdict = "Right" if right else "Not quite"
        self.query_one("#sentence", Static).update(
            self.quiz.pair.spoken(self.quiz.word(self.quiz.target))
        )
        self.status(f"{verdict}: it was {target}.\n1 and 2 play both versions, n goes on.")
        self.show_score()

    def action_next(self) -> None:
        self.quiz.next()
        self.ask()
