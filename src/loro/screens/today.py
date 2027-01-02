"""Today tab: the daily plan, all kinds of exercises mixed in short turns."""

from collections.abc import Callable, Mapping
from contextlib import suppress
from typing import ClassVar

from rich.style import Style
from rich.text import Text
from textual.binding import Binding

from loro.audio.io import AudioError
from loro.core.db import Item
from loro.core.dictation import DictationSession
from loro.core.grammar import GrammarSession
from loro.core.language import tr
from loro.core.listening import ListeningSession
from loro.core.place import Place, save
from loro.core.quiz import PairQuiz
from loro.core.session import ReviewSession
from loro.core.study import STEPS, Progress, Step, Study, Turn
from loro.screens import theme
from loro.screens.dictation import Dictation
from loro.screens.grammar import GrammarScreen
from loro.screens.hear import HearDifference
from loro.screens.listen_repeat import ListenRepeat
from loro.screens.playback import PlaybackScreen
from loro.screens.resume import drill_left, items_left, quiz_left
from loro.screens.review import Review
from loro.screens.static import Static
from loro.screens.voices import RealVoices
from loro.services import Services


class Today(Static, can_focus=True):
    BINDINGS: ClassVar = [
        Binding("enter,n", "go", "start / continue"),
        Binding("s", "skip", "skip marked"),
        Binding("down,j", "move(1)", "down", show=False),
        Binding("up,k", "move(-1)", "up", show=False),
    ]
    DEFAULT_CSS = "Today { padding: 1 2; height: 1fr; }"

    def __init__(self, services: Services, study: Study) -> None:
        super().__init__(markup=False)
        self.services, self.study = services, study
        self.next: Progress | None = None
        self.chosen = ""  # the name of the kind that the user marked, if any
        self.forget()

    def forget(self) -> None:
        """Start afresh. Otherwise the turns of one kind continue where the last one stopped."""
        self.review: ReviewSession | None = None
        self.dictation: DictationSession | None = None
        self.drill: ReviewSession | GrammarSession | None = None
        self.quiz: PairQuiz | None = None
        self.grammar: GrammarSession | None = None
        self.listening: ListeningSession | None = None
        self.items: list[Item] = []
        self.chosen = ""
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
        marked = self.marked(plan)
        exercises = sum(p.step.exercises for p in usable)
        text = Text().append(
            tr("Today, {exercises} exercises\n\n", exercises=exercises), theme.HEADING
        )
        for p in plan:
            if p == marked:
                mark, style = "▶", theme.SPANISH
            elif p.state:
                mark, style = ("✓", theme.EXAMPLE) if p.state == "done" else ("–", theme.MUTED)
            else:
                mark, style = "○", ""
            start = len(text)
            text.append(f"  {mark}  {tr(p.step.title):<22}", style)
            count = (
                tr("{done} of {all}", done=p.answered, all=p.step.exercises)
                if p.answered
                else f"{p.step.exercises}"
            )
            note = tr({"done": "done", "skipped": "skipped"}.get(p.state, "")) or count
            if not p.state and not self.usable(p):
                note = tr("needs the microphone")
            text.append(note, theme.MUTED)
            text.stylize(Style(meta={"@click": f"choose({p.step.name!r})"}), start)
            text.append("\n")
        if marked and marked.state == "skipped":
            message = tr(
                "Press Enter to take this back and go on with: {title}.",
                title=tr(marked.step.title),
            )
        elif marked and marked.state:
            message = tr("Press Enter for extra exercises: {title}.", title=tr(marked.step.title))
        elif marked is None:
            message = tr("Done for today. Enter goes on, mixed, for as long as you like.")
            if any(not p.state for p in plan):
                message = tr(
                    "Done, except for what needs the microphone. Enter goes on, mixed, for as long as you like."
                )
        elif any(p.answered or p.state for p in plan):
            message = tr("Press Enter to go on, with: {title}.", title=tr(marked.step.title))
        else:
            message = tr("Press Enter to start.")
        text.append(f"\n{message}\n\n", theme.CYAN)
        answers, right, new = self.study.summary()
        if answers:
            text.append(
                tr(
                    "Today so far: {answers} answers, {right} right, {new} new words.\n\n",
                    answers=answers,
                    right=right,
                    new=new,
                ),
                theme.TEXT,
            )
        if extra := self.study.extra():
            text.append(tr("Extra exercises today: {extra}\n\n", extra=extra), theme.TEXT)
        met, others = self.study.new_words()
        text.append(
            tr(
                "New words waiting: {met} from sentences, {others} others. + in Review brings 5.\n\n",
                met=len(met),
                others=others,
            ),
            theme.TEXT,
        )
        text.append(
            tr(
                "The exercises come mixed, a few questions of each kind at a time. q stops at any point, and Enter continues later. Choose what to start with by ↑ ↓ or a click. s leaves out the marked kind for today, and a click on it takes that back. Every answer is saved at once."
            ),
            theme.MUTED,
        )
        self.update(text)

    def usable(self, progress: Progress) -> bool:
        return self.services.audio.use_mic or not progress.step.needs_mic

    def startable(self, progress: Progress) -> bool:
        return self.usable(progress) and self.study.can_ask(progress.step)

    def marked(self, plan: list[Progress]) -> Progress | None:
        """What Enter starts and s skips: the kind that the user chose, otherwise the next one."""
        chosen = (p for p in plan if p.step.name == self.chosen and self.startable(p))
        return next(chosen, None) or self.next

    def pick(self, last: str = "") -> Progress | None:
        return self.study.pick(last, use_mic=self.services.audio.use_mic)

    def pick_extra(self, last: str = "") -> Step:
        return self.study.pick_extra(last, use_mic=self.services.audio.use_mic)

    def action_go(self) -> None:
        """A chosen kind comes first, and then the plan goes on. If the kind is done already, its
        turn is an extra one."""
        marked = self.marked(self.study.plan())
        self.chosen = ""
        if marked and marked.state == "skipped":
            marked = self.take_back(marked)
        if marked is None or marked.state:
            self.begin(extra=True, step=marked.step if marked else None)
        else:
            self.next = marked
            self.begin()

    def action_move(self, by: int) -> None:
        """Mark the next or previous kind that can be started. After the last comes the first."""
        plan = self.study.plan()
        names = [p.step.name for p in plan if self.startable(p)]
        if not names:
            return
        marked = self.marked(plan)
        if marked and marked.step.name in names:
            self.chosen = names[(names.index(marked.step.name) + by) % len(names)]
        else:
            self.chosen = names[0 if by > 0 else -1]
        self.show()

    def action_choose(self, name: str) -> None:
        """A click marks a kind. One that was skipped is open again."""
        for progress in self.study.plan():
            if progress.step.name == name:
                if progress.state == "skipped":
                    self.take_back(progress)
                if self.startable(progress):
                    self.chosen = name
        self.show()

    def take_back(self, skipped: Progress) -> Progress | None:
        """Open again, with what was done before. Other tabs may have filled it meanwhile."""
        self.study.save_step(skipped.step, skipped.answered)
        return next((p for p in self.study.plan() if p.step == skipped.step), None)

    def resume(self, place: Place) -> None:
        """Go on with that kind and card, or with another kind if that one is closed by now."""
        self.chosen = ""
        self.show()  # it may be another day
        extra = self.next is None  # the plan is done
        if extra:
            mic = self.services.audio.use_mic
            steps = [s for s in STEPS if s.name == place.choice and (mic or not s.needs_mic)]
            if place.choice == "mistakes" and not self.study.repeated_mistakes():
                steps = []  # fixed by now
        else:
            plan = [p for p in self.study.plan() if p.step.name == place.choice]
            there = [p for p in plan if not p.state and self.usable(p)]
            self.next = there[0] if there else self.next
            if not there and place.card:  # it was an extra one of a kind that is done
                there = [p for p in plan if p.state == "done" and self.startable(p)]
                extra = bool(there)
            steps = [p.step for p in there]
        if not steps:
            self.action_go()
            return
        if place.choice == "listen":
            self.items = items_left(self.services, place) or self.items
        elif place.choice == "hear":
            self.quiz = quiz_left(self.study, place) or self.quiz
        elif place.choice == "mistakes":
            self.drill = drill_left(self.services, self.study, place)
        self.begin(place.card, extra=extra, step=steps[0])

    def begin(
        self, card: Mapping | None = None, *, extra: bool = False, step: Step | None = None
    ) -> None:
        """Extra: a turn beyond the plan, with that step if there is one."""
        with suppress(AudioError, OSError):  # the exercises report a missing microphone
            self.services.audio.keep_mic(True)
        if extra:
            self.start_extra(step or self.pick_extra(), card)
        else:
            self.start_turn(card)

    def action_skip(self) -> None:
        """Leave out the marked kind. If it is skipped already, take that back."""
        marked = self.marked(self.study.plan())
        if marked is None or marked.state == "done":
            return
        if marked.state:
            self.take_back(marked)
        else:
            self.study.save_step(marked.step, marked.answered, "skipped")
            self.chosen = ""
        self.show()

    def start_turn(self, card: Mapping | None = None) -> None:
        """With the card to begin with."""
        progress = self.next
        if progress is None:
            save(self.services.db, None)  # done for today
            self.pause()
            return
        step = progress.step
        turn = Turn(min(step.in_a_row, progress.left))
        left = sum(p.left for p in self.study.plan() if not p.state and self.usable(p))

        def finished(done: bool | None) -> None:
            if done:
                self.next = self.pick(step.name)
                self.start_turn()
            else:
                self.pause()

        self.open(
            step,
            turn,
            card,
            lambda: tr("Today, {left} left", left=left - turn.answered),
            finished,
        )

    def start_extra(self, step: Step, card: Mapping | None = None) -> None:
        """After the plan is done, until the user leaves or the next day begins. If the plan is
        still open, it goes on after this turn."""
        turn, day = Turn(step.extra_in_a_row), self.study.day()

        def finished(done: bool | None) -> None:
            if not done:
                self.pause()
            elif day != self.study.day():
                self.forget()
                self.next = self.pick(step.name)
                self.start_turn()
            elif self.next:
                self.next = self.pick(step.name)
                self.start_turn()
            else:
                self.start_extra(self.pick_extra(step.name))

        self.open(
            step,
            turn,
            card,
            lambda: tr("Today, {extra} extra", extra=self.study.extra()),
            finished,
        )

    def open(
        self,
        step: Step,
        turn: Turn,
        card: Mapping | None,
        title: Callable[[], str],
        finished: Callable[[bool | None], None],
    ) -> None:
        screen = self.screen_for(step, turn)
        screen.came_from("today", step.name)
        screen.go_on_with(card or {})

        def count() -> None:
            screen.sub_title = title()

        def closed(done: bool | None) -> None:
            if step.name == "listen":
                self.items = self.items[turn.answered :]
            finished(done)

        turn.changed = count
        count()
        self.app.push_screen(screen, closed)

    def pause(self) -> None:
        self.services.audio.keep_mic(False)
        self.show()

    def screen_for(self, step: Step, turn: Turn) -> PlaybackScreen:
        services, study = self.services, self.study
        if step.name == "listen":
            self.items = self.items or study.to_repeat()
            return ListenRepeat(services, self.items, turn)
        if step.name == "review":
            self.review = self.review or study.review()
            return Review(services, self.review, turn)
        if step.name == "mistakes":
            if self.drill is None or not self.drill.todo:
                self.drill = study.fix_repeated()
            if isinstance(self.drill, GrammarSession):
                return GrammarScreen(services, self.drill, turn)
            if isinstance(self.drill, DictationSession):
                return Dictation(services, self.drill, turn)
            return Review(services, self.drill, turn)
        if step.name == "hear":
            # After as many as in a day, another unit may be the weakest
            if self.quiz is None or self.quiz.asked >= step.exercises:
                self.quiz = PairQuiz(study.weakest_unit().pairs)
            elif self.quiz.chosen is not None:
                self.quiz.next()
            return HearDifference(services, self.quiz, turn)
        if step.name == "voices":
            self.listening = self.listening or study.listening()
            return RealVoices(services, self.listening, turn)
        if step.name == "grammar":
            self.grammar = self.grammar or study.grammar()
            return GrammarScreen(services, self.grammar, turn)
        self.dictation = self.dictation or study.dictation()
        return Dictation(services, self.dictation, turn)
