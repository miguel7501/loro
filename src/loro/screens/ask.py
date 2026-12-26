"""The box below a card for questions to a language model. The card stays visible above it."""

import re
import time
from collections.abc import Sequence
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, ClassVar

from rich.style import Style
from rich.text import Text
from textual import on, work
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical, VerticalScroll
from textual.events import MouseEvent, MouseScrollDown, MouseScrollUp
from textual.screen import ModalScreen
from textual.timer import Timer
from textual.widgets import Input, Static

from loro.core.ask import (
    MAX_QUESTION,
    Asker,
    AskError,
    Call,
    Message,
    Talk,
    example,
    make_card,
    quoted,
    split_answer,
    system_prompt,
)
from loro.core.content import Word
from loro.core.translate import Draft
from loro.core.verbs import PRESENT
from loro.screens import theme
from loro.screens.answer import details, draft_text
from loro.screens.key_bar import KeyBar, bar_lines
from loro.screens.keys import MODE_KEYS, TYPING_KEYS, TypingMode

if TYPE_CHECKING:
    from loro.core.study import Study
    from loro.screens.playback import PlaybackScreen

CLOSED, LEAST, MOST = 3, 8, 18  # lines of the box: without an answer, and with one
UNANSWERED = "NOT ANSWERED YET."
MOST_FACTS = 3  # words
PATIENCE = 5  # seconds until it says why it may take longer


def without_keys(text: str) -> str:
    """The keys to press mean nothing to a language model."""
    return re.sub(r" +\(e plays[^)]*\)", "", text)


def word_facts(word: Word, tenses: Sequence[str] = (PRESENT,)) -> str:
    text = details(word, keys=False, tenses=tenses, opened=tenses).plain.strip()
    return f"{word.shown} = {word.de} / {word.en}\n{text}"


def answer_text(answer: str, picked: int, place: int) -> Text:
    """Examples in colour, the picked one with a mark. A click on one plays it. Place: of the
    answer in the talk."""
    text, number = Text(), 0
    for line in split_answer(answer)[0].split("\n"):
        if found := example(line):
            start = len(text)
            text.append("▶ " if number == picked else "• ", theme.ORANGE)
            text.append(found[0], theme.SPANISH if number == picked else theme.EXAMPLE)
            text.append(f"  {found[1]}", theme.MUTED)
            click = f"screen.play_example({place}, {number})"
            text.stylize(Style(meta={"@click": click}), start)
            text.append("\n")
            number += 1
        else:
            bullet = line.startswith("· ")
            text.append(f"• {line[2:]}\n" if bullet else f"{line}\n", theme.TEXT)
    text.rstrip()
    return text


@dataclass(frozen=True)
class Card:
    subject: object  # the same object for as long as the card is the same
    text: str


class AskScreen(TypingMode, ModalScreen[None]):
    BINDINGS: ClassVar = [
        *MODE_KEYS,
        *TYPING_KEYS,
        Binding("p", "play_next", "play"),
        Binding("ctrl+p", "play_next", "play", key_display="^p", priority=True),
        Binding("P", "play_other", "speed"),
        Binding("ctrl+s", "play_other", "speed", key_display="^s", priority=True),
        Binding("o", "add_card", "add"),
        Binding("ctrl+o", "add_card", "add", key_display="^o", priority=True),
        Binding("t", "switch", "model"),
        Binding("ctrl+t", "switch", "model", key_display="^t", priority=True),
        Binding("j", "scroll_card(3)", "card", key_display="j/k"),
        Binding("k", "scroll_card(-3)", "card up", show=False),
        Binding("down", "scroll_card(3)", "card", show=False, priority=True),
        Binding("up", "scroll_card(-3)", "card", key_display="↑↓", priority=True),
        Binding("ctrl+d", "scroll_half(1)", "answer down", show=False),
        Binding("ctrl+u", "scroll_half(-1)", "answer up", show=False),
        Binding("pagedown", "scroll_talk(5)", "answer down", show=False, priority=True),
        Binding("pageup", "scroll_talk(-5)", "answer", key_display="PgUp/Dn", priority=True),
        Binding("g", "g", "card: top", key_display="gg", show=False),
        Binding("G", "scroll_end", "card: bottom", show=False),
        Binding("question_mark", "app.show_keys", "keys", key_display="?"),
        Binding("q", "close", "close"),
    ]
    AUTO_FOCUS = ""  # coming back from another screen does not start typing
    CSS = f"""
    AskScreen {{ align: center bottom; background: transparent; }}
    #ask {{
        width: 100; max-width: 100%; padding: 0 2;
        background: {theme.DARK}; border: round {theme.ORANGE};
        border-title-color: {theme.ORANGE}; border-title-style: bold;
        border-subtitle-color: {theme.MUTED};
    }}
    #talk {{ height: 1fr; scrollbar-size-vertical: 1; }}
    #question {{ height: 1; border: none; padding: 0 1; }}
    #question:focus {{ border: none; }}
    """

    def __init__(self, owner: "PlaybackScreen", talk: Talk, card: Card) -> None:
        super().__init__()
        self.owner, self.talk, self.card = owner, talk, card
        self.services = owner.services
        self.call: Call | None = None  # the question that is being answered
        self.note = ""  # an error, below the talk
        self.state = ""
        self.making = ""  # what is made, if this is not an answer
        self.sent_at = 0.0
        self.following = True  # until the user scrolls
        self.ticker: Timer | None = None
        self.opened = time.monotonic()
        self.source = -1  # the answer whose examples are played: the latest, or one clicked at
        self.picked = -1  # the example that was played last
        self.other_speed = False
        self.offer: Word | str = ""  # from the vocabulary, or one that has no card yet
        self.draft: Draft | None = None  # a card for the latter

    @property
    def study(self) -> "Study":
        return self.app.study  # type: ignore

    @property
    def asker(self) -> Asker:
        return self.services.askers[0]

    def compose(self) -> ComposeResult:
        with Vertical(id="ask") as box:
            box.border_title = "Ask about this card"
            with VerticalScroll(id="talk", can_focus=False):
                yield Static(id="answers", markup=False)
            yield Input(
                id="question",
                placeholder="Type a question. Answers can be wrong.",
                max_length=MAX_QUESTION,
            )
        yield KeyBar()

    def on_mount(self) -> None:
        self.query_one(Input).focus()
        self.query_one("#answers").auto_links = False  # examples look like any other text
        self.find_offer()
        self.place()
        self.show_talk()
        self.show_state()

    def on_resize(self) -> None:
        self.place()
        self.call_after_refresh(self.show_talk)

    def place(self) -> None:
        """Only the question line at first. Later as high as there is space below the card, within
        limits. The card gets the rest."""
        bar = bar_lines(self.app.size)
        talking = bool(self.talk.exchanges or self.note)
        self.query_one("#talk").display = talking
        if not talking:
            self.query_one("#ask").styles.height = CLOSED
            self.owner.give_room(CLOSED + bar)
            return
        free = self.app.size.height - 1 - bar
        least = min(LEAST, free // 2)
        lines = max(least, min(MOST, free - self.owner.card_lines, free))
        lines = max(lines, min(free * 9 // 20, MOST))
        box = self.query_one("#ask")
        box.styles.height = lines
        self.owner.give_room(lines + bar)

    # The talk

    def show_talk(self) -> None:
        text, before = Text(), 0
        for place, exchange in enumerate(self.talk.exchanges):
            before = len(text)
            text.append(f"{exchange.question}\n", f"bold {theme.CYAN}")
            picked = self.picked if exchange is self.talk.exchanges[self.source] else -1
            text.append_text(answer_text(exchange.answer, picked, place)).append("\n\n")
        if not self.note and not self.call:
            text.append_text(self.offer_text())
        if self.note:
            text.append(self.note, theme.PINK)
        text.rstrip()
        self.query_one("#answers", Static).update(text)
        talk = self.query_one("#talk")
        if self.note:
            self.call_after_refresh(talk.scroll_end, animate=False)
        elif self.following:  # the latest question at the top, so that reading starts there
            above = text[:before]
            above.rstrip()
            line = self.lines_of(above) + 1 if before else 0
            self.call_after_refresh(talk.scroll_to, y=line, animate=False)
        elif self.picked >= 0 and not self.draft:
            line = self.lines_of(text[: text.plain.find("▶")])
            top, height = round(talk.scroll_y), talk.size.height
            if not top < line < top + height:
                self.call_after_refresh(talk.scroll_to, y=line - height // 2, animate=False)

    def lines_of(self, text: Text) -> int:
        width = max(10, self.query_one("#talk").scrollable_content_region.width)
        return len(text.wrap(self.app.console, width))

    # The examples in an answer

    def examples(self) -> list[tuple[str, str]]:
        if not self.talk.exchanges:
            return []
        lines = split_answer(self.talk.exchanges[self.source].answer)[0].split("\n")
        return [found for line in lines if (found := example(line))]

    def action_play_next(self) -> None:
        """One after the other, then from the start. The one played can be made a card."""
        self.play_number((self.picked + 1) % len(self.examples()))

    def action_play_example(self, place: int, number: int) -> None:
        """For the mouse. Ctrl+P goes on from there."""
        self.source = place - len(self.talk.exchanges)
        self.play_number(number)

    def play_number(self, number: int) -> None:
        self.picked = number
        self.other_speed, self.following, self.note = False, False, ""
        if self.call is None:
            self.find_offer()
        self.show_talk()
        self.play_picked()

    def action_play_other(self) -> None:
        """The same one again. Every time at the other speed."""
        if self.picked < 0:
            self.action_play_next()
            return
        self.other_speed = not self.other_speed
        self.play_picked()

    def play_picked(self) -> None:
        self.owner.say_texts(self.examples()[self.picked][0], other=self.other_speed)

    # A word or sentence to learn

    def find_offer(self) -> None:
        """The example that was played, or else what the latest answer suggests. If nothing, a word
        that was quoted in the question, because small models forget to suggest it."""
        self.offer, self.draft = "", None
        if self.talk.exchanges:
            last = self.talk.exchanges[-1]
            examples = self.examples()
            played = 0 <= self.picked < len(examples)
            es = examples[self.picked][0] if played else split_answer(last.answer)[1]
            words: list[Word | str] = [self.study.look_up(es.rstrip(".")) or es] if es else []
            if not words:
                found = self.quoted_words(last.question)
                words += sorted(found, key=lambda w: w.pos != "verb")
            self.offer = next(filter(self.is_new, words), "")
        self.refresh_bindings()

    def quoted_words(self, question: str) -> list[Word]:
        return self.study.lexicon().words_in(quoted(question)[0])

    def facts(self, question: str) -> str:
        """What the vocabulary says about quoted words, so that the model need not guess."""
        found = [w for w in self.quoted_words(question) if not w.own][:MOST_FACTS]
        tenses = self.study.tenses()
        return "\n\n".join(word_facts(w, tenses) for w in found)

    def is_new(self, word: Word | str) -> bool:
        """The user does not have it, and it is not the solution that they are looking for."""
        es = word if isinstance(word, str) else word.es
        solution = self.card.text.partition(f"{UNANSWERED} Solution: ")[2].partition("\n")[0]
        mine = {*self.services.db.started_words(), *self.study.met_words()}
        if isinstance(word, str) and self.study.find(es):
            return False
        return es not in mine and es != solution

    def offer_text(self) -> Text:
        if self.draft:
            kind = "New word" if self.draft.example else "New sentence"
            text = Text(f"{kind}\n", theme.HEADING).append_text(draft_text(self.draft))
            return text.append("\n\nCtrl+O saves it. It may contain mistakes.", theme.ORANGE)
        if isinstance(self.offer, str):
            words = f"Ctrl+O makes a card for {self.offer.rstrip('.')}." if self.offer else ""
        else:
            words = f"Ctrl+O adds {self.offer.es} = {self.offer.de} to your new words."
        return Text(words, theme.ORANGE)

    def action_add_card(self) -> None:
        offer = self.offer
        if self.draft:
            done = self.study.add(self.draft)
        elif isinstance(offer, str):
            self.start_call(f"a card for {offer}")
            assert self.call
            self.write_card(self.asker, offer, self.call)
            return
        else:
            self.study.want(offer)
            done = f"{offer.es} comes next among your new words."
        self.offer, self.draft = "", None
        self.refresh_bindings()
        self.show_talk()
        self.notify(done, timeout=4)

    @work(thread=True, group="ask")
    def write_card(self, asker: Asker, es: str, call: Call) -> None:
        result: Draft | str
        try:
            result = make_card(asker, es, call)
        except AskError as error:
            result = str(error)
        except Exception as error:  # noqa: BLE001 - trouble here must not end the app
            result = f"Could not make a card: {error}"
        if not call.stopped:
            self.app.call_from_thread(self.card_made, call, result)

    def card_made(self, call: Call, result: Draft | str) -> None:
        if call is not self.call:
            return
        self.end_call()
        if isinstance(result, str):
            self.note = f"{result}\nCtrl+O tries again."
        else:
            if result.example is None:
                found = self.study.lexicon().words_in(result.es)
                result = replace(result, words=tuple(w.es for w in found))
            self.draft = result
        self.following = False
        self.show_talk()
        self.show_state()
        self.call_after_refresh(self.query_one("#talk").scroll_end, animate=False)

    def show_state(self) -> None:
        state = self.state or self.asker.name
        if self.call:
            seconds = int(time.monotonic() - self.sent_at)
            waiting = bool(self.making) or not self.talk.exchanges[-1].answer
            making = f"making {self.making}, " if self.making else "waiting "
            state += f" · {making}{seconds} s" if waiting else " · answering"
            if waiting and seconds >= (PATIENCE if not self.making else 4 * PATIENCE):
                state += ", it may be busy"
        self.query_one("#ask").border_subtitle = state

    # Asking

    @on(Input.Submitted)
    def submit(self, event: Input.Submitted) -> None:
        event.stop()
        question = " ".join(event.value.split())
        if not question or self.call:
            return
        event.input.value = ""
        self.note = self.state = ""
        self.following = True
        words = self.services.db.started_words()
        self.offer, self.draft, self.source, self.picked = "", None, -1, -1
        messages = self.talk.begin(question, self.card.text, self.facts(question))
        call = self.start_call()
        self.answer(self.asker, system_prompt(words), messages, call)

    def start_call(self, making: str = "") -> Call:
        call = self.call = Call(lambda state: self.app.call_from_thread(self.told, call, state))
        self.making, self.note = making, ""
        self.sent_at = time.monotonic()
        self.place()
        self.ticker = self.set_interval(1, self.show_state)
        self.show_talk()
        self.show_state()
        self.refresh_bindings()
        return call

    @work(thread=True, group="ask")
    def answer(self, asker: Asker, system: str, messages: list[Message], call: Call) -> None:
        problem = ""
        try:
            for piece in asker.ask(system, messages, call):
                if call.stopped:
                    return
                self.app.call_from_thread(self.got, call, piece)
        except AskError as error:
            problem = str(error)
        except Exception as error:  # noqa: BLE001 - trouble here must not end the app
            problem = f"Could not ask: {error}"
        if not call.stopped:
            self.app.call_from_thread(self.finished, call, problem)

    def told(self, call: Call, state: str) -> None:
        if call is self.call and state != self.state:
            self.state = state
            self.show_state()

    def got(self, call: Call, piece: str) -> None:
        if call is self.call:
            self.talk.exchanges[-1].answer += piece
            self.show_talk()
            self.show_state()

    def finished(self, call: Call, problem: str) -> None:
        if call is not self.call:
            return
        last = self.talk.exchanges[-1]
        if not problem and not last.answer.strip():
            problem = "No answer came back. Try again."
        self.end_call()
        self.find_offer()
        if problem:
            other = self.services.askers[-1].name
            self.note = f"{problem}\nEnter tries again, Ctrl+T switches to {other}."
            field = self.query_one(Input)
            if not field.value:
                field.value = last.question
                field.cursor_position = len(field.value)
        self.place()
        self.show_talk()
        self.show_state()

    def end_call(self) -> None:
        self.call = None
        if self.ticker:
            self.ticker.stop()
        self.talk.end()
        self.refresh_bindings()

    # Keys

    def check_action(self, action: str, parameters: tuple[object, ...]) -> bool | None:
        if action in ("submit", "switch"):
            return self.call is None and super().check_action(action, parameters)
        if action in ("play_next", "play_other"):
            return bool(self.examples())
        if action == "add_card":
            return self.call is None and bool(self.offer)
        return super().check_action(action, parameters)

    def action_switch(self) -> None:
        """The choice holds until the app ends."""
        askers = self.services.askers
        askers.append(askers.pop(0))
        self.state = self.note = ""
        self.place()
        self.show_talk()
        self.show_state()

    def on_mouse_scroll_down(self, event: MouseScrollDown) -> None:
        self.scroll_below(event, 3)

    def on_mouse_scroll_up(self, event: MouseScrollUp) -> None:
        self.scroll_below(event, -3)

    def scroll_below(self, event: MouseEvent, lines: int) -> None:
        """This screen covers the card, so the wheel does not reach it."""
        if not self.query_one("#ask").region.contains(event.screen_x, event.screen_y):
            self.action_scroll_card(lines)

    def action_scroll_talk(self, lines: int) -> None:
        """The card, as long as there is no talk."""
        if not self.query_one("#talk").display:
            self.action_scroll_card(lines * 3)
            return
        self.following = False
        self.query_one("#talk").scroll_relative(y=lines, animate=False)

    def action_scroll_card(self, lines: int) -> None:
        self.owner.action_scroll_card(lines)

    def action_say_text(self, es: str) -> None:
        self.owner.action_say_text(es)

    def action_scroll_half(self, direction: int) -> None:
        self.action_scroll_talk(direction * max(1, self.query_one("#talk").size.height // 2))

    def action_scroll_end(self) -> None:
        self.owner.action_scroll_end()

    def go_to_top(self) -> None:
        self.owner.scroll_to_top()

    def action_close(self) -> None:
        if call := self.call:
            self.end_call()
            call.stop()
        self.owner.give_room(0)
        self.owner.asked(time.monotonic() - self.opened)
        self.dismiss()

    def on_unmount(self) -> None:
        if self.call:  # the app ends
            self.call.stop()
