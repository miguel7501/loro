"""Today tab: the daily plan, all kinds of exercises mixed in short turns."""

from contextlib import suppress
from typing import ClassVar

from rich.text import Text
from textual.binding import Binding
from textual.widgets import Static

from loro.audio.io import AudioError
from loro.core.db import Item
from loro.core.dictation import DictationSession
from loro.core.grammar import GrammarSession
from loro.core.quiz import PairQuiz
from loro.core.session import DrillSession, ReviewSession
from loro.core.study import Progress, Step, Stopwatch, Study
from loro.screens import theme
from loro.screens.dictation import Dictation
from loro.screens.grammar import GrammarScreen
from loro.screens.hear import HearDifference
from loro.screens.listen_repeat import ListenRepeat
from loro.screens.playback import PlaybackScreen
from loro.screens.review import Review
from loro.services import Services


class Today(Static, can_focus=True):
    BINDINGS: ClassVar = [
        Binding("enter", "go", "start / continue"),
        Binding("s", "skip", "skip marked"),
    ]
    DEFAULT_CSS = "Today { padding: 1 2; height: 1fr; }"

    def __init__(self, services: Services, study: Study) -> None:
        super().__init__(markup=False)
        self.services, self.study = services, study
        self.next: Progress | None = None
        self.forget()

    def forget(self) -> None:
        """Start afresh. Otherwise the turns of one kind continue where the last one stopped."""
        self.review: ReviewSession | None = None
        self.dictation: DictationSession | None = None
        self.drill: DrillSession | None = None
        self.quiz: PairQuiz | None = None
        self.grammar: GrammarSession | None = None
        self.items: list[Item] = []
        self.day = self.study.day()

    def show(self) -> None:
        if self.day != self.study.day():
            self.forget()
        plan = self.study.plan()
        # Keep what was next, for example after leaving it early, unless it is closed now
        name = self.next.step.name if self.next else ""
        usable = [p for p in plan if self.usable(p)]
        self.next = (
            next((p for p in usable if p.step.name == name and not p.state), None) or self.pick()
        )
        minutes = sum(p.step.minutes for p in usable)
        text = Text().append(f"Today, about {minutes} minutes\n\n", theme.HEADING)
        for p in plan:
            if p.state:
                mark, style = ("✓", theme.EXAMPLE) if p.state == "done" else ("–", theme.MUTED)
            else:
                mark, style = ("▶", theme.SPANISH) if p == self.next else ("○", "")
            text.append(f"  {mark}  {p.step.title:<22}", style)
            left = f"{max(1, round(p.left / 60))} min left"
            note = p.state or (left if p.seconds else f"{p.step.minutes} min")
            if not p.state and not self.usable(p):
                note = "needs the microphone"
            text.append(note, theme.MUTED)
            text.append("\n")
        if self.next is None:
            message = "Done for today. Enter starts another round."
            if any(not p.state for p in plan):
                message = "Done, except for what needs the microphone. Enter starts another round."
        elif any(p.seconds or p.state for p in plan):
            message = f"Press Enter to go on, with: {self.next.step.title}."
        else:
            message = "Press Enter to start."
        text.append(f"\n{message}\n\n", theme.CYAN)
        answers, right, new = self.study.summary()
        if answers:
            text.append(
                f"Today so far: {answers} answers, {right} right, {new} new words.\n\n", theme.TEXT
            )
        met, others = self.study.new_words()
        text.append(
            f"New words waiting: {len(met)} from sentences, {others} others. "
            "+ in Review brings 5.\n\n",
            theme.TEXT,
        )
        text.append(
            "The exercises come mixed, a few questions of each kind at a time. Esc stops at any "
            "point, and Enter continues later. s leaves out the marked kind for today. Every "
            "answer is saved at once.",
            theme.MUTED,
        )
        self.update(text)

    def usable(self, progress: Progress) -> bool:
        return self.services.audio.use_mic or not progress.step.needs_mic

    def pick(self, last: str = "") -> Progress | None:
        return self.study.pick(last, use_mic=self.services.audio.use_mic)

    def action_go(self) -> None:
        if self.next is None:
            self.study.restart()
            self.forget()
            self.next = self.pick()
        with suppress(AudioError, OSError):  # the exercises report a missing microphone
            self.services.audio.keep_mic(True)
        self.start_turn()

    def action_skip(self) -> None:
        if self.next:
            self.study.save_step(self.next.step, self.next.seconds, "skipped")
            self.next = None
            self.show()

    def start_turn(self) -> None:
        turn = self.next
        if turn is None:
            self.pause()
            return
        step, day = turn.step, self.study.day()  # it may end after midnight
        watch = Stopwatch(turn.left, step.questions)

        def finished(done: bool | None) -> None:
            watch.tick()
            state = "done" if watch.left <= 0 else ""
            self.study.save_step(step, turn.seconds + watch.spent, state, day)
            if step.name == "listen":
                self.items = self.items[watch.answered :]
            if done:
                self.next = self.pick(step.name)
                self.start_turn()
            else:
                self.pause()

        screen = self.screen_for(step, watch)
        left = sum(p.left for p in self.study.plan() if not p.state and self.usable(p))
        screen.sub_title = f"Today, {max(1, round(left / 60))} min left"
        self.app.push_screen(screen, finished)

    def pause(self) -> None:
        self.services.audio.keep_mic(False)
        self.show()

    def screen_for(self, step: Step, watch: Stopwatch) -> PlaybackScreen:
        services, study = self.services, self.study
        if step.name == "listen":
            self.items = self.items or study.to_repeat()
            return ListenRepeat(services, self.items, watch)
        if step.name == "review":
            self.review = self.review or study.review()
            return Review(services, self.review, watch)
        if step.name == "mistakes":
            if self.drill is None or not self.drill.todo:
                # Twice each, since that is what settles a mistake
                self.drill = study.drill(study.repeated_mistakes() * 2)
            return Review(services, self.drill, watch)
        if step.name == "hear":
            if self.quiz is None:
                self.quiz = PairQuiz(study.weakest_unit().pairs)
            elif self.quiz.chosen is not None:
                self.quiz.next()
            return HearDifference(services, self.quiz, watch)
        if step.name == "grammar":
            self.grammar = self.grammar or study.grammar()
            return GrammarScreen(services, self.grammar, watch)
        self.dictation = self.dictation or study.dictation()
        return Dictation(services, self.dictation, watch)
