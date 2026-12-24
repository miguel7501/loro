"""Today tab: the daily plan, step by step."""

from typing import ClassVar

from rich.text import Text
from textual.binding import Binding
from textual.widgets import Static

from loro.core.study import Step, Stopwatch, Study
from loro.screens import theme
from loro.screens.dictation import Dictation
from loro.screens.hear import HearDifference
from loro.screens.listen_repeat import ListenRepeat
from loro.screens.playback import PlaybackScreen
from loro.screens.review import Review
from loro.services import Services


class Today(Static, can_focus=True):
    BINDINGS: ClassVar = [
        Binding("enter", "go", "start / continue"),
        Binding("s", "skip", "skip step"),
    ]
    DEFAULT_CSS = "Today { padding: 1 2; height: 1fr; }"

    def __init__(self, services: Services, study: Study) -> None:
        super().__init__(markup=False)
        self.services, self.study = services, study

    def show(self) -> None:
        plan, current = self.study.plan(), self.study.current()
        minutes = sum(p.step.minutes for p in plan)
        text = Text().append(f"Today, about {minutes} minutes\n\n", theme.HEADING)
        for p in plan:
            if p.state:
                mark, style = ("✓", theme.EXAMPLE) if p.state == "done" else ("–", theme.MUTED)
            else:
                mark, style = ("▶", theme.SPANISH) if p == current else ("○", "")
            text.append(f"  {mark}  {p.step.title:<22}", style)
            left = max(1, round(p.step.minutes - p.seconds / 60))
            note = p.state or (f"{left} min left" if p.seconds else f"{p.step.minutes} min")
            text.append(f"{note}\n", theme.MUTED)
        if current is None:
            message = "Done for today. Enter starts another round."
        elif any(p.seconds or p.state for p in plan):
            message = f"Press Enter to go on with: {current.step.title}."
        else:
            message = "Press Enter to start."
        text.append(f"\n{message}\n\n", theme.CYAN)
        answers, right, new = self.study.summary()
        if answers:
            text.append(
                f"Today so far: {answers} answers, {right} right, {new} new words.\n\n", theme.TEXT
            )
        text.append(
            "The steps follow each other by themselves. Esc stops at any point, and Enter "
            "continues later. Every answer is saved at once.",
            theme.MUTED,
        )
        self.update(text)

    def action_go(self) -> None:
        if self.study.current() is None:
            self.study.restart()
        self.start_step()

    def action_skip(self) -> None:
        if current := self.study.current():
            self.study.save_step(current.step, current.seconds, "skipped")
            self.show()

    def start_step(self) -> None:
        current = self.study.current()
        if current is None:
            self.show()
            return
        step, day = current.step, self.study.day()  # it may end after midnight
        watch = Stopwatch(step.minutes * 60 - current.seconds)

        def finished(done: bool | None) -> None:
            watch.tick()
            self.study.save_step(step, current.seconds + watch.spent, "done" if done else "", day)
            if done:
                self.start_step()
            else:
                self.show()

        screen = self.screen_for(step, watch)
        screen.sub_title = step.title
        self.app.push_screen(screen, finished)

    def screen_for(self, step: Step, watch: Stopwatch) -> PlaybackScreen:
        services, study = self.services, self.study
        if step.name == "listen":
            return ListenRepeat(services, study.to_repeat(), watch)
        if step.name == "review":
            return Review(services, study.review(), watch)
        if step.name == "mistakes":
            # Twice each, since that is what settles a mistake
            return Review(services, study.drill(study.repeated_mistakes() * 2), watch)
        if step.name == "hear":
            return HearDifference(services, study.weakest_unit(), watch)
        return Dictation(services, study.dictation(), watch)
