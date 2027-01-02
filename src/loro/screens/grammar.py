"""Grammar: a rule on one card, then exercises that use it."""

import time
from typing import ClassVar

from rich.text import Text
from textual import on
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.widgets import Header, Input, OptionList

from loro.core.grading import Result
from loro.core.grammar import (
    MATCH,
    SETTLED,
    Exercise,
    GrammarSession,
    Lesson,
    Rule,
    closest,
    other_orders,
    reason,
)
from loro.core.language import tr
from loro.core.study import Study, Turn
from loro.core.verbs import PRESENT, Verb, tense_name
from loro.screens import theme
from loro.screens.answer import comparison, forms_table, phrase_text, subject_late, verdict
from loro.screens.ask import UNANSWERED, Card
from loro.screens.key_bar import KeyBar
from loro.screens.keys import TYPING_KEYS
from loro.screens.listen_repeat import ListenRepeat
from loro.screens.playback import PlaybackScreen
from loro.screens.speaking import spoken
from loro.screens.static import Static
from loro.services import Services


def rule_text(rule: Rule, verbs: dict[str, Verb]) -> Text:
    text = Text(f"{rule.text}\n", theme.TEXT)
    for name in rule.table:
        table = verbs[name].of(rule.tenses[0])
        assert table
        text.append(f"\n{name}\n", theme.HEADING).append_text(forms_table(table))
    text.append(tr("\nExamples\n"), theme.HEADING)
    for e in rule.examples:
        text.append_text(phrase_text(e))
    return text


class GrammarScreen(PlaybackScreen):
    KIND = "grammar"
    BINDINGS: ClassVar = [
        Binding("enter", "begin", "start exercises"),
        Binding("enter,n,l,right", "next", "next"),
        *TYPING_KEYS,
        Binding("p,space", "play", "play", key_display="p/P"),
        Binding("P", "play_other", "play, other speed", show=False),
        Binding("s", "practise", "say it"),
        Binding("K", "rule", "rule"),
        Binding("ctrl+k", "rule", "rule", key_display="^k", priority=True),
        Binding("plus", "more", "new rule", key_display="+", priority=True),
    ]
    CSS = """
    GrammarScreen { align: center middle; }
    #card { width: 84; }
    #prompt { text-style: bold; color: $foreground; }
    #hints { color: $primary; }
    #answer { margin: 1 0; }
    #reveal { min-height: 4; margin-top: 1; }
    #status { margin-top: 1; height: 2; }
    """

    def __init__(
        self, services: Services, session: GrammarSession, turn: Turn | None = None
    ) -> None:
        super().__init__(services, turn)
        self.session = session
        self.verbs = dict(session.grammar.verbs)
        self.lesson: Lesson | None = None
        self.exercise: Exercise | None = None
        self.phase = "ask"  # or "lesson" or "answered"
        self.gave_up = self.rule_shown = False
        self.result = Text()
        self.done = 0

    def compose(self) -> ComposeResult:
        yield Header()
        with Vertical(id="card"):
            yield Static(id="prompt", markup=False)
            yield Static(id="hints", markup=False)
            yield Input(id="answer", placeholder=tr("Type your answer"))
            yield Static(id="reveal", markup=False)
            yield Static(id="status", markup=False)
        yield KeyBar()

    def on_mount(self) -> None:
        self.ask()

    def check_action(self, action: str, parameters: tuple[object, ...]) -> bool | None:
        answered, lesson = self.phase == "answered", self.phase == "lesson"
        return {
            "begin": lesson,
            "next": answered,
            "practise": answered,
            "rule": not lesson and self.phase != "done",
            "play": answered or lesson,
            "play_other": answered or lesson,
            "more": not lesson and not self.session.todo and self.phase != "done",
        }.get(action, super().check_action(action, parameters))

    def set_phase(self, phase: str) -> None:
        self.phase = phase
        self.refresh_bindings()
        self.scroll_to_top()

    def ask(self) -> None:
        step = self.upcoming()
        if step is None and self.turn and self.done:
            self.dismiss(True)
            return
        card, field = self.query_one("#card"), self.query_one(Input)
        prompt, hints = self.query_one("#prompt", Static), self.query_one("#hints", Static)
        card.border_subtitle = tr(
            "{done} done · {session}", done=self.done, session=self.session.progress()
        )
        field.value, self.gave_up, self.rule_shown = "", False, False
        self.lesson = self.exercise = None
        self.steps = []
        exercise = isinstance(step, Exercise)
        field.display, field.disabled = exercise, not exercise
        hints.display = False
        self.result = Text()
        if isinstance(step, Lesson):
            self.lesson = step
            self.note_place(step.rule.title, self.session.noted(step))
            card.border_title = tr("New rule")
            prompt.update(step.rule.title)
            self.reveal(rule_text(step.rule, self.verbs))
            self.set_focus(None)
            self.status(tr("p plays the examples. Enter starts the exercises."))
            self.set_phase("lesson")
            return
        if step is None:
            card.border_title = tr("Grammar")
            prompt.update(tr(self.session.empty))
            self.reveal("")
            self.set_focus(None)
            self.status(tr("q goes back."))
            self.set_phase("done")
            self.nothing_left()
            return
        self.exercise = step
        self.note_place(step.shown.split("\n")[0], self.session.noted(step))
        card.border_title = f"{step.rule.title} · {step.task}"
        prompt.update(step.shown)
        if step.hints:
            hints.display = True
            hints.update(tr("\nWords: ") + " · ".join(step.hints))
        self.reveal("")
        self.set_phase("ask")
        field.focus()
        self.started = time.monotonic()
        self.status(tr("Enter checks. Ctrl+K shows the rule. Alt+n types ñ."))

    def action_begin(self) -> None:
        assert self.lesson
        rule = self.lesson.rule
        self.keep(*(e.es for e in rule.examples), result=(tr("A rule."), ""), prompt=rule.title)
        self.services.audio.claim()
        self.session.learned(self.lesson)
        self.ask()

    @on(Input.Submitted)
    def submit(self, event: Input.Submitted) -> None:
        event.stop()
        exercise, typed = self.exercise, event.value
        if self.phase != "ask" or exercise is None:
            return
        if not typed.strip() and not self.gave_up:
            self.gave_up = True
            self.status(tr("Nothing typed. Enter again shows the answer."))
            return
        ms = round((time.monotonic() - self.started) * 1000)
        grade = self.session.answer(exercise, typed, ms)
        self.note_place()
        self.want_aids(self.session.saved)
        text = comparison(closest(exercise, typed), typed, grade.result)
        small = grade.result in (Result.EXACT, Result.SYNONYM)
        why = "" if small else reason(exercise, typed, self.verbs)
        if why:
            text.append(f"\n\n{why}", theme.CYAN)
        elif not self.session.late_subject:  # the line below says it
            task = f"{exercise.task}: {exercise.shown} ({exercise.phrase.de})."
            text.append_text(self.explained(task, closest(exercise, typed), typed, grade))
        orders = other_orders(exercise, typed) if grade.correct else []
        if orders:
            left_out = len(orders) > 1  # the most natural way, so nothing was missing
            heading = tr("Also right, to stress who:") if left_out else tr("Also right:")
            text.append(f"\n\n{heading}", theme.MUTED)
        for other, sound in orders:
            text.append("\n").append_text(spoken(Text(other, theme.EXAMPLE), other))
            text.append(f"\n{sound}", theme.MUTED)
        es = exercise.phrase.es
        text.append("\n\n").append_text(spoken(Text(es, theme.EXAMPLE), es)).append("\n")
        if new := self.session.new_words(exercise):
            text.append(tr("\nNew words, they come next in Review\n"), theme.HEADING)
            for word in new:
                line = Text(f"{word.es} = {word.de}\n", theme.TEXT)
                text.append_text(spoken(line, word.es))
        verb = self.session.grammar.verb(exercise.sentence)
        about_verb = not exercise.sentence.pronoun and exercise.kind != MATCH
        if verb and len(verb.forms) == 6 and about_verb:
            shown = self.verbs["ir"] if exercise.kind == "future" else verb
            tense = "" if shown.tense == PRESENT else f" · {tense_name(shown.tense)}"
            text.append(f"\n{shown.infinitive}{tense}\n", theme.HEADING)
            text.append_text(forms_table(shown, exercise.person))
        self.result = text
        self.reveal(text)
        event.input.disabled = True
        event.input.display = False
        self.set_focus(None)
        words, tone = verdict(grade, typed)
        if grade.result is Result.SYNONYM:
            words = tr(
                "Almost: {typed} is the same in German, but here it is {verb}.",
                typed=self.session.instead,
                verb=exercise.sentence.verb,
            )
        elif self.session.late_subject:
            words = subject_late(self.session.late_subject)
        elif " " in typed.strip() and not grade.also:  # the usual texts are about a single word
            if grade.result is Result.WRONG_WORD:
                words = tr("Not quite.")
            elif grade.result is Result.ARTICLE:
                words = tr("Almost: only the article is wrong.")
        self.judged = words, tone
        self.steps.append(f"Typed {typed.strip()!r}. Verdict: {words}")
        voices = tr(", v plays other voices") if self.recorded(exercise.phrase.es) else ""
        self.status(
            tr(
                "{words}\nEnter goes on, s practises saying it{voices}.", words=words, voices=voices
            ),
            tone,
        )
        self.set_phase("answered")
        self.say()

    def say(self, *, other: bool = False) -> None:
        if self.lesson:
            self.say_texts(*(e.es for e in self.lesson.rule.examples), other=other)
        elif self.exercise:
            self.say_texts(self.exercise.phrase.es, other=other)

    def action_play(self) -> None:
        self.say()

    def action_play_other(self) -> None:
        self.say(other=True)

    def card(self) -> Card | None:
        step = self.lesson or self.exercise
        if step is None:
            return None
        rule = f"The rule: {step.rule.title}\n{rule_text(step.rule, self.verbs).plain}"
        if self.exercise is None:
            return Card(step, self.describe("Grammar: a new rule, explained to the learner.", rule))
        task = f"Grammar exercise, {self.exercise.task}:\n{self.exercise.shown}"
        if self.exercise.hints:
            task += "\nWords: " + " · ".join(self.exercise.hints)
        if self.phase == "ask":
            answer = f"{UNANSWERED} Solution: {self.exercise.phrase.es}"
        else:
            answer = (self.without_slot(self.result) if self.explaining else self.result).plain
        saved = () if self.phase == "ask" else self.session.saved
        return Card(step, self.describe(task, answer, rule), self.exercise.sentence.phrase, saved)

    def fill_slot(self, shown: Text) -> None:
        super().fill_slot(shown)
        self.result = self.without_slot(self.result, shown)

    def action_rule(self) -> None:
        """Show or hide the rule below the exercise."""
        assert self.exercise
        self.rule_shown = not self.rule_shown
        text = self.result.copy()
        if self.rule_shown:
            rule = self.exercise.rule
            text.append(f"\n{rule.title}\n\n", theme.HEADING)
            text.append_text(rule_text(rule, self.verbs))
        self.reveal(text)

    def action_more(self) -> None:
        if not self.session.more_rules():
            self.status(tr("You have started every rule."))
        elif self.phase == "answered":
            self.action_next()
        else:
            self.status(tr("The next rule comes after this exercise."))

    def action_practise(self) -> None:
        assert self.exercise
        items = self.services.db.items_for([self.exercise.phrase])
        self.app.push_screen(ListenRepeat(self.services, items), self.practised)

    def practised(self, finished: bool | None) -> None:
        if finished:
            self.action_next()

    def action_next(self) -> None:
        assert self.exercise
        phrase = self.exercise.phrase
        self.keep(
            phrase.es,
            result=self.judged,
            prompt=self.exercise.shown,
            text=self.result,
            practise=phrase,
        )
        self.done += 1
        self.services.audio.claim()
        if not self.turn_over():
            self.ask()


class GrammarTab(Horizontal):
    """All rules, with a preview. Enter practises everything mixed, or a single rule."""

    BINDINGS: ClassVar = [Binding("enter", "start", "start", priority=True)]
    DEFAULT_CSS = """
    #rules { width: 44; max-width: 45%; height: 1fr; border: round $primary; }
    #preview { padding: 1 2; }
    """

    def __init__(self, services: Services, study: Study) -> None:
        super().__init__()
        self.services, self.study = services, study

    def compose(self) -> ComposeResult:
        yield OptionList(id="rules")
        with VerticalScroll(can_focus=False):
            yield Static(id="preview", markup=False)

    def show(self) -> None:
        db, options = self.services.db, self.query_one("#rules", OptionList)
        started = db.rules()
        before = options.highlighted or 0
        options.clear_options()
        options.add_option(Text(tr("Everything, mixed"), theme.SPANISH))
        for number, rule in enumerate(self.study.grammar_data.rules, 1):
            line = Text(f"{number:>2} {rule.title}", "" if rule.id in started else theme.MUTED)
            results = db.rule_results(rule.id, SETTLED)
            if results:
                line.append(f"  {sum(results)}/{len(results)}", theme.HEADING)
            options.add_option(line)
        options.highlighted = before
        self.preview()

    def on_option_list_option_highlighted(self) -> None:
        self.preview()

    @property
    def rule(self) -> Rule | None:
        index = self.query_one("#rules", OptionList).highlighted or 0
        return self.study.grammar_data.rules[index - 1] if index else None

    def preview(self) -> None:
        rule = self.rule
        if rule:
            text = Text().append(f"{rule.title}\n\n", theme.HEADING)
            text.append_text(rule_text(rule, dict(self.study.grammar_data.verbs)))
        else:
            text = (
                Text()
                .append(tr("Grammar"), theme.HEADING)
                .append(
                    "\n\n"
                    + tr(
                        "Read a short rule, then use it in sentences. A new rule comes once a day, when the latest one goes well. Press + in the exercises for the next one at once.\n\nRules you get wrong come up more often. The numbers are your latest answers.\n\nChoose a rule on the left to read it, or to practise only that one."
                    ),
                    theme.TEXT,
                )
            )
        self.query_one("#preview", Static).update(text)

    def action_start(self) -> None:
        rule = self.rule
        session = self.study.grammar(rule=rule.id if rule else "")
        screen = GrammarScreen(self.services, session)
        screen.came_from("grammar", rule.id if rule else "")
        self.app.push_screen(screen)
