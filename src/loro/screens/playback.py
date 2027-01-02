"""Base for screens that play sound without blocking the interface."""

from collections.abc import Collection, Mapping, Sequence
from dataclasses import astuple, replace
from functools import partial
from time import monotonic
from typing import Any, ClassVar

from rich.text import Text
from textual import work
from textual.binding import Binding
from textual.screen import Screen

from loro.config import no_model
from loro.core.ask import AskError, Call, Talk
from loro.core.content import Phrase, Word
from loro.core.explain import Mistake, explain, facts, worth_it
from loro.core.grading import Grade
from loro.core.language import current, tr
from loro.core.memory_aid import HELPED, suits
from loro.core.place import Place, save
from loro.core.providers import is_claude
from loro.core.study import Turn
from loro.core.verbs import PRESENT
from loro.screens import theme
from loro.screens.answer import details, examples, explanation
from loro.screens.ask import AskScreen, Card, without_keys
from loro.screens.columns import NORMAL, arrange
from loro.screens.key_bar import KeyBar, bar_lines
from loro.screens.keys import MODE_KEYS, TypingMode
from loro.screens.speaking import Speaking
from loro.screens.static import Static
from loro.services import Services


class PlaybackScreen(Speaking, TypingMode, Screen[bool]):
    """Subclasses must compose a Static with id "status". A widget with id "card" scrolls."""

    BINDINGS: ClassVar = [
        *MODE_KEYS,
        Binding("j,down", "scroll_card(3)", "down", show=False),
        Binding("k,up", "scroll_card(-3)", "up", show=False),
        Binding("ctrl+d", "scroll_half(1)", "half a page down", show=False),
        Binding("ctrl+u", "scroll_half(-1)", "half a page up", show=False),
        Binding("pagedown", "scroll_card(15)", "down", show=False),
        Binding("pageup", "scroll_card(-15)", "up", show=False),
        Binding("g", "g", "top", key_display="gg", show=False),
        Binding("G", "scroll_end", "bottom", show=False),
        Binding("h,left", "back", "previous card", show=False),
        Binding("v", "other_voice", "other voice", show=False),
        Binding("a", "ask", "ask"),
        Binding("ctrl+a", "ask", "ask", key_display="^a", priority=True),
        Binding("e", "memory_aid(False)", "memory aid", key_display="e/E"),
        Binding("E", "memory_aid(True)", "memory aid from Claude", show=False),
        Binding("q", "leave", "back"),
    ]
    KIND: ClassVar[str] = ""  # of exercise
    session: Any = None  # what asks the questions, if there is one
    origin: Place | None = None  # the exercise and card, if it was started on the start screen
    first: Any = None  # the question to begin with
    AUTO_FOCUS = ""  # coming back from another screen does not start typing

    def __init__(self, services: Services, turn: Turn | None = None) -> None:
        """Dismisses with True when finished and False when left early. With a turn, it is
        finished once the turn is over."""
        super().__init__()
        self.services, self.turn = services, turn
        self.started = 0.0  # when the question was asked
        self._revealed: Text | None = None
        self._word: Word | None = None  # whose details are at the end of that text
        self._details = Text()
        self._opened = {PRESENT}  # tenses of a verb
        self._example: tuple[str, bool] | None = None  # played last, and at the other speed?
        self.steps: list[str] = []  # what happened on this card so far, for questions about it
        self.judged = ("", "")  # the verdict and its tone
        self.talk: Talk | None = None
        self.room = 0  # lines that the box for questions takes
        self.card_lines = 0  # height of the card before that
        self.explaining: Call | None = None  # a mistake
        self.slot = Text()  # keeps its place meanwhile

    # Where the user is, to go on there later

    def came_from(self, tab: str, choice: str = "") -> None:
        """Call before it is shown, for an exercise that was started on the start screen."""
        self.origin = Place(tab, choice, self.KIND)

    def go_on_with(self, noted: Mapping) -> None:
        """Begin with this card, if it is still there."""
        self.first = self.session.again(noted) if self.session and noted else None

    def upcoming(self) -> Any:
        """The next question of the session."""
        assert self.session
        first, self.first = self.first, None
        return first or self.session.next()

    def note_place(self, label: str = "", card: Mapping | None = None) -> None:
        """Call with each new card, and without it once that was answered. The label is on the start
        screen, so it must not give the answer away."""
        if self.origin is None:
            return
        self.origin = replace(
            self.origin,
            label=" · ".join(filter(None, label.split("\n"))) or self.origin.label,
            card=dict(card or {}),
            todo=self.left(),
        )
        save(self.services.db, self.origin)

    def left(self) -> list:
        """What is left of a fixed list."""
        return [a if isinstance(a, int) else astuple(a) for a in getattr(self.session, "todo", ())]

    def nothing_left(self) -> None:
        if self.origin is not None:
            save(self.services.db, None)

    def check_action(self, action: str, parameters: tuple[object, ...]) -> bool | None:
        if action == "next_tense":
            return self.can_fold()
        if action == "memory_aid":
            return self.aid_word is not None
        if action == "back":
            return bool(self.app.past)  # type: ignore
        return super().check_action(action, parameters)

    def reveal(self, text: Text | str) -> None:
        """Show this in the Static with id "reveal". The card gets wider if it is too long."""
        self._revealed = Text(text) if isinstance(text, str) else text
        if self.explaining and self.slot.plain not in self._revealed.plain:
            self.stop_explaining()  # this is another card
        if not self._details.plain or not self._revealed.plain.endswith(self._details.plain):
            self._word, self._details = None, Text()
        self.query_one("#reveal", Static).update(self._revealed)
        self.call_later(self._fit)  # when the caller has changed the other parts too

    def on_resize(self) -> None:
        self._fit()

    def _fit(self) -> None:
        if not self.is_attached or self._revealed is None or not self.size:
            return
        card, reveal = self.query_one("#card"), self.query_one("#reveal", Static)
        status = self.query_one("#status")
        for part, rule in ((card, "padding"), (status, "margin"), (reveal, "margin")):
            part.styles.clear_rule(rule)  # back to the style sheet
        frame = card.gutter
        height = (
            self.app.size.height
            - 1
            - (self.room or bar_lines(self.app.size))
            - frame.height
            - reveal.styles.margin.height
        )
        room = self.size.width - frame.width
        for part in card.children:
            if part.display and part is not reveal:
                fixed = part.styles.height
                lines = (
                    int(fixed.value)
                    if fixed and fixed.is_cells
                    else part.get_content_height(self.size, self.size, min(room, NORMAL))
                )
                height -= lines + part.styles.margin.height + part.gutter.height
        found = arrange(self._revealed, room, height, self.app.console)
        if not found.fits:
            # Do without the empty lines around the text
            height += card.styles.padding.height
            height += status.styles.margin.height + reveal.styles.margin.height
            card.styles.padding = (0, card.styles.padding.right)
            status.styles.margin = reveal.styles.margin = 0
            found = arrange(self._revealed, room, height, self.app.console)
        reveal.update(found.text)
        card.styles.width = found.width + frame.width

    def action_scroll_card(self, lines: int) -> None:
        self.query_one("#card").scroll_relative(y=lines, animate=False)

    def action_scroll_half(self, direction: int) -> None:
        self.action_scroll_card(direction * max(1, self.query_one("#card").size.height // 2))

    def action_scroll_end(self) -> None:
        self.query_one("#card").scroll_end(animate=False)

    def go_to_top(self) -> None:
        self.scroll_to_top()

    def scroll_to_top(self) -> None:
        """Call when the content of the card has changed."""
        self.query_one("#card").scroll_home(animate=False)

    # Explained mistakes

    def on_mount(self) -> None:
        if self.services.explainer.on and self.services.askers:
            self.warm()

    def on_unmount(self) -> None:
        self.stop_explaining()

    @work(thread=True, group="warm")
    def warm(self) -> None:
        self.services.explainer.warm(self.services.askers[0])

    def explained(self, task: str, right: str, typed: str, grade: Grade) -> Text:
        """To be put into the text that is revealed. It keeps its height, so that nothing moves when
        the explanation comes. Empty if there is nothing to explain."""
        self.stop_explaining()
        study = self.app.study  # type: ignore
        lexicon = study.lexicon()
        on = self.services.explainer.on and self.services.askers
        if not on or not worth_it(grade, right, typed, lexicon):
            return Text()
        about = facts(right, typed, lexicon, study.tenses())
        call = self.explaining = Call()
        self.slot = self.in_slot(tr("explaining…"))
        self.explain(Mistake(task, right, typed.strip(), about), call)
        return self.slot.copy()

    def in_slot(self, text: str, style: str = theme.MUTED) -> Text:
        frame = self.query_one("#card").gutter.width
        return explanation(text, self.app.size.width - frame, style)

    @work(thread=True, group="explain")
    def explain(self, mistake: Mistake, call: Call) -> None:
        problem = text = ""
        try:
            text = explain(self.services.askers[0], mistake, call)
        except AskError as error:
            problem = tr("No explanation: {error}", error=error)
        except Exception as error:  # noqa: BLE001 - trouble here must not end the app
            problem = tr("No explanation: {error}", error=error)
        if not call.stopped:
            self.services.explainer.used()
            self.app.call_from_thread(self.got_explanation, call, text, problem)

    def got_explanation(self, call: Call, text: str, problem: str) -> None:
        if call is not self.explaining or self._revealed is None:
            return
        shown = self.in_slot(problem) if problem else self.in_slot(text, theme.CYAN)
        self.explaining = None
        self.fill_slot(shown)
        if text:
            self.steps.append(f"The app explained: {text}")
        self._fit()  # at once, so that the text is never seen without its columns
        self.set_timer(0.05, self.check_idle)  # as in give_room

    def fill_slot(self, shown: Text) -> None:
        assert self._revealed is not None
        self._revealed = self.without_slot(self._revealed, shown)

    def without_slot(self, text: Text, instead: Text | None = None) -> Text:
        at = text.plain.find(self.slot.plain) if self.slot.plain else -1
        if at < 0:
            return text
        rest = text[at + len(self.slot) :]
        return Text.assemble(text[:at], instead or "", rest)

    def stop_explaining(self) -> None:
        if self.explaining:
            self.explaining.stop()
            self.explaining = None

    # Earlier cards

    def keep(
        self,
        *says: str,
        result: tuple[str, str],
        prompt: str = "",
        text: Text | None = None,
        example: str = "",
        practise: Phrase | None = None,
    ) -> None:
        """Call when the card is finished, before the next one is shown. Without a text, it is the
        revealed one."""
        from loro.screens.past import Past  # it is a screen of this kind itself

        word = None
        if text is None:
            assert self._revealed is not None
            word = self._word
            text = self._revealed[: len(self._revealed) - len(self._details)]
        if self.explaining:  # too late for this card
            text = self.without_slot(text)
        title = str(self.query_one("#card").border_title)
        past = Past(
            title, prompt, text, word, result, says, example, practise, self.card(), self.talk
        )
        self.app.keep(past)  # type: ignore

    def action_back(self) -> None:
        since = monotonic()

        def closed(_: bool | None) -> None:
            self.asked(monotonic() - since)

        self.services.audio.claim()
        self.app.show_past(closed)  # type: ignore

    # Questions to a language model

    def card(self) -> Card | None:
        """What a language model has to know about this card. None if there is none."""
        return None

    def describe(self, *parts: str) -> str:
        """Puts the parts and the steps so far together."""
        steps = "\n".join(["What happened so far:", *(f"- {s}" for s in self.steps)])
        text = "\n\n".join(p for p in [*parts, steps if self.steps else ""] if p)
        return without_keys(text)

    def action_ask(self) -> None:
        card = self.card()
        if card is None or self.services.audio.recording:
            return
        if not self.services.askers:
            self.notify(no_model(), severity="warning")
            return
        if self.talk is None or self.talk.subject is not card.subject:
            self.talk = Talk(card.subject)
        self.card_lines = self.query_one("#card").outer_size.height
        self.app.push_screen(AskScreen(self, self.talk, card))

    def give_room(self, lines: int) -> None:
        """Move up for the box for questions. 0 ends that."""
        self.room = lines
        self.query_one(KeyBar).display = not lines
        self.styles.padding = (0, 0, lines, 0)
        self._fit()
        self._settle()

    def _settle(self, tries: int = 40) -> None:
        """This screen is in the background, where nothing else wakes it up. A change that comes
        while it is being laid out would wait for the next message, so look whether it arrived."""
        if not self.is_attached:
            return
        self.check_idle()
        fits = self.query_one("#card").region.bottom <= self.app.size.height - self.room
        if tries > 38 or (tries and not fits):  # its place is only known after the first ones
            self.set_timer(0.05, partial(self._settle, tries - 1))

    def asked(self, seconds: float) -> None:
        """The box or an earlier card was closed. Its time does not count for the answer."""
        self.started += seconds

    def turn_over(self, *, counts: bool = True) -> bool:
        """Call after each question. Ends the screen if its turn is over. The question counts for
        today, but not if this only practises the card of another exercise."""
        if not counts:
            return False
        if self.turn or self.origin:
            self.app.study.count_exercise(self.kind_of_exercise())  # type: ignore
        if self.turn is None or not self.turn.question_done():
            return False
        self.dismiss(True)
        return True

    def kind_of_exercise(self) -> str:
        """In the daily plan."""
        if self.origin and self.origin.tab == "today":
            return self.origin.choice
        if self.origin and self.origin.tab == "errors":
            plan = self.app.study.plan()  # type: ignore
            if any(p.step.name == "mistakes" and not p.state for p in plan):
                return "mistakes"
        return self.KIND

    def action_leave(self) -> None:
        self.dismiss(False)

    def action_escape(self) -> None:
        """For the windows on top of another screen. Exercises are only left with q."""
        self.app.escaped_at = monotonic()  # type: ignore
        self.action_leave()

    def status(self, text: str, tone: str = "") -> None:
        """Tone: "good", "bad" or neither."""
        line = self.query_one("#status", Static)
        line.set_classes(tone)
        line.update(text)

    def details(self, word: Word) -> Text:
        """Has to be the end of the text that is revealed."""
        self._word, self._opened, self._example = word, {PRESENT}, None
        self._details = self._details_now(self._opened)
        return self._details

    def _details_now(self, opened: Collection[str]) -> Text:
        assert self._word
        tenses = self.tenses()
        found = examples(self._word, tenses, opened)
        return details(
            self._word,
            voices=len(self.voices(*found)) > 1,
            tenses=tenses,
            opened=opened,
            aid=self.aid_text(self._word),
            upcoming=(self._upcoming(found, False), self._upcoming(found, True)) if found else None,
        )

    def _redo_details(self) -> None:
        assert self._revealed is not None
        before = self._revealed[: len(self._revealed) - len(self._details)]
        self._details = self._details_now(self._opened)
        self.reveal(before.append_text(self._details))

    # The examples of a word

    def _upcoming(self, found: Sequence[str], other: bool) -> str:
        """What x plays next, or X for the other speed. The same key again goes on to the next one,
        the other key repeats the last one at its speed."""
        if self._example is None or self._example[0] not in found:
            return found[0]
        es, was_other = self._example
        return found[(found.index(es) + (other == was_other)) % len(found)]

    def say_example(self, es: str, *, other: bool = False) -> None:
        """One after the other if the card shows several, and this one if it shows none."""
        found = examples(self._word, self.tenses(), self._opened) if self._word else []
        if len(found) > 1:
            es = self._upcoming(found, other)
            self._example = es, other
            self._redo_details()
        self.say_texts(es, other=other)

    # The memory aid of a word

    @property
    def aid_word(self) -> Word | None:
        """The one whose details are shown, if it can have a memory aid."""
        return self._word if self._word and suits(self._word) else None

    def aid_text(self, word: Word) -> Text:
        """Two lines while it is looked for, as it will take, so that little moves then."""
        app = self.app
        if not suits(word) or not self.services.askers:
            return Text()
        looking = word.es in app.aids  # type: ignore
        claude = tr(", E asks Claude") if any(map(is_claude, self.services.askers)) else ""
        saved = [*self.services.db.memory_aids(word.es, current()), ""]
        aid = saved[-2] if len(saved) > 1 else ""
        if aid:
            hint = tr("looking for another…") if looking else tr("e finds another") + claude
        elif looking:
            hint = tr("looking for one…") + "\n"
        elif word.es in app.no_aids:  # type: ignore
            hint = tr("found none. e tries again") + claude + "\n"
        else:
            return Text()
        text = Text().append(tr("Memory aid: "), theme.HEADING)
        if aid:
            return text.append(aid, theme.TEXT).append(f"   ({hint})", theme.MUTED)
        return text.append(hint, theme.MUTED)

    def aid_changed(self, es: str) -> None:
        if self._word and self._word.es == es:
            self._redo_details()
            self._fit()  # as in got_explanation
            self.set_timer(0.05, self.check_idle)

    def action_memory_aid(self, claude: bool) -> None:
        assert self.aid_word
        self.app.another_aid(self.aid_word, claude=claude)  # type: ignore

    def want_aids(self, saved: Sequence[int]) -> None:
        """For the words of these mistakes, if it can help against them."""
        study = self.app.study  # type: ignore
        for error in self.services.db.saved_errors(saved):
            if error.category in HELPED and (word := study.find(error.es)):
                self.app.want_aid(word)  # type: ignore

    # The tenses of a verb

    def tenses(self) -> list[str]:
        """Those that were taught."""
        return self.app.study.tenses()  # type: ignore

    def can_fold(self) -> bool:
        return bool(
            self._word
            and self._word.verb
            and any(self._word.verb.of(t) for t in self.tenses() if t != PRESENT)
        )

    def action_next_tense(self, step: int) -> None:
        """Only that one is open then. After the last one comes the present."""
        assert self._word
        assert self._word.verb
        tenses = [t for t in self.tenses() if self._word.verb.of(t)]
        opened = [i for i, t in enumerate(tenses) if t in self._opened]
        if opened:
            at = (max(opened) if step > 0 else min(opened)) + step
        else:
            at = 0 if step > 0 else -1
        self._open({tenses[at % len(tenses)]})

    def action_fold(self, tense: str) -> None:
        """For the mouse: opens or closes one, and leaves the others."""
        if self.can_fold():
            self._open(self._opened ^ {tense})

    def _open(self, tenses: set[str]) -> None:
        self._opened = tenses
        self._redo_details()

    def full_text(self) -> str:
        """The revealed text for a model, with every tense that was taught."""
        if self._revealed is None:
            return ""
        shown = self.without_slot(self._revealed) if self.explaining else self._revealed
        if self._word is None:
            return shown.plain
        before = shown.plain.removesuffix(self._details.plain)
        return before + self._details_now(self.tenses()).plain
