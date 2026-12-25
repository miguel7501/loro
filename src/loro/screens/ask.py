"""The box below a card for questions to a language model. The card stays visible above it."""

import re
import time
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, ClassVar

from rich.text import Text
from textual import on, work
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical, VerticalScroll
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
    make_card,
    quoted,
    split_answer,
    system_prompt,
)
from loro.core.content import Word
from loro.core.translate import Draft
from loro.screens import theme
from loro.screens.answer import details
from loro.screens.key_bar import KeyBar, bar_lines

if TYPE_CHECKING:
    from loro.core.study import Study
    from loro.screens.playback import PlaybackScreen

LEAST, MOST = 8, 18  # lines of the box
UNANSWERED = "NOT ANSWERED YET."
MOST_FACTS = 3  # words
PATIENCE = 5  # seconds until it says why it may take longer


def without_keys(text: str) -> str:
    """The keys to press mean nothing to a language model."""
    return re.sub(r" +\(x plays[^)]*\)", "", text)


def word_facts(word: Word) -> str:
    return f"{word.shown} = {word.de} / {word.en}\n{without_keys(details(word).plain).strip()}"


@dataclass(frozen=True)
class Card:
    subject: object  # the same object for as long as the card is the same
    text: str


class AskScreen(ModalScreen[None]):
    BINDINGS: ClassVar = [
        Binding("enter", "send", "send"),
        Binding("ctrl+t", "switch", "other model", key_display="^t", priority=True),
        Binding("ctrl+n", "add_word", "add word", key_display="^n", priority=True),
        Binding("pageup", "scroll_talk(-5)", "answer", key_display="PgUp/Dn", priority=True),
        Binding("pagedown", "scroll_talk(5)", "answer", show=False, priority=True),
        Binding("up", "scroll_card(-3)", "card", key_display="↑↓", priority=True),
        Binding("down", "scroll_card(3)", "card", show=False, priority=True),
        Binding("escape", "close", "close", priority=True),
    ]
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
            yield Input(id="question", placeholder="Type a question", max_length=MAX_QUESTION)
        yield KeyBar()

    def on_mount(self) -> None:
        self.query_one(Input).focus()
        self.find_offer()
        self.place()
        self.show_talk()
        self.show_state()

    def on_resize(self) -> None:
        self.place()
        self.call_after_refresh(self.show_talk)

    def place(self) -> None:
        """As high as there is space below the card, within limits. The card gets the rest."""
        bar = bar_lines(self.app.size)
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
        for exchange in self.talk.exchanges:
            before = len(text)
            text.append(f"{exchange.question}\n", f"bold {theme.CYAN}")
            text.append(f"{split_answer(exchange.answer)[0]}\n\n", theme.TEXT)
        if not self.note and not self.call:
            text.append_text(self.offer_text())
        if self.note:
            text.append(self.note, theme.PINK)
        elif not self.talk.exchanges:
            text.append("Answers can be wrong, so do not trust them blindly.", theme.MUTED)
        text.rstrip()
        self.query_one("#answers", Static).update(text)
        talk = self.query_one("#talk")
        if self.note:
            self.call_after_refresh(talk.scroll_end, animate=False)
        elif self.following:  # the latest question at the top, so that reading starts there
            above = text[:before]
            above.rstrip()
            width = max(10, talk.scrollable_content_region.width)
            line = len(above.wrap(self.app.console, width)) + 1 if before else 0
            self.call_after_refresh(talk.scroll_to, y=line, animate=False)

    # A word to learn

    def find_offer(self) -> None:
        """What the latest answer suggests. If nothing, a word that was quoted in the question,
        because small models forget to suggest it."""
        self.offer, self.draft = "", None
        if self.talk.exchanges:
            last = self.talk.exchanges[-1]
            es = split_answer(last.answer)[1]
            words: list[Word | str] = [self.study.look_up(es) or es] if es else []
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
        return "\n\n".join(word_facts(w) for w in found)

    def is_new(self, word: Word | str) -> bool:
        """The user does not have it, and it is not the solution that they are looking for."""
        es = word if isinstance(word, str) else word.es
        solution = self.card.text.partition(f"{UNANSWERED} Solution: ")[2].partition("\n")[0]
        mine = {*self.services.db.started_words(), *self.study.met_words()}
        return es not in mine and es != solution

    def offer_text(self) -> Text:
        if self.draft:
            d = self.draft
            text = theme.lines(("New card", theme.HEADING), (d.es, theme.SPANISH))
            text.append(f"\n{d.de}\n{d.en}\n", theme.TEXT)
            for w in d.new:
                forms = f" ({', '.join(w.forms)})" if w.forms else ""
                text.append(f"{w.es}{forms} = {w.de}, {w.en}\n", theme.EXAMPLE)
            return text.append("Ctrl+N saves it. It may contain mistakes.", theme.ORANGE)
        if isinstance(self.offer, str):
            words = f"Ctrl+N makes a card for {self.offer}." if self.offer else ""
        else:
            words = f"Ctrl+N adds {self.offer.es} = {self.offer.de} to your new words."
        return Text(words, theme.ORANGE)

    def action_add_word(self) -> None:
        offer = self.offer
        if self.draft:
            added = self.study.add_sentence(self.draft)
            done = f"Added: {self.draft.es}" if added else "You have a card for this already."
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
            self.note = f"{result}\nCtrl+N tries again."
        else:
            others = [w.es for w in self.study.lexicon().words_in(result.es)]
            self.draft = replace(result, words=(*result.words, *others))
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

    def action_send(self) -> None:
        """Only shows the key: the field sends."""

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
        self.offer, self.draft = "", None
        messages = self.talk.begin(question, self.card.text, self.facts(question))
        call = self.start_call()
        self.answer(self.asker, system_prompt(words), messages, call)

    def start_call(self, making: str = "") -> Call:
        call = self.call = Call(lambda state: self.app.call_from_thread(self.told, call, state))
        self.making, self.note = making, ""
        self.sent_at = time.monotonic()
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
        if action in ("send", "switch"):
            return self.call is None
        if action == "add_word":
            return self.call is None and bool(self.offer)
        return True

    def action_switch(self) -> None:
        """The choice holds until the app ends."""
        askers = self.services.askers
        askers.append(askers.pop(0))
        self.state = self.note = ""
        self.show_talk()
        self.show_state()

    def action_scroll_talk(self, lines: int) -> None:
        self.following = False
        self.query_one("#talk").scroll_relative(y=lines, animate=False)

    def action_scroll_card(self, lines: int) -> None:
        self.owner.action_scroll_card(lines)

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
