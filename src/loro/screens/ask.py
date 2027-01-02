"""The box below a card for questions to a language model. The card stays visible above it."""

import re
import time
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, ClassVar

from rich.text import Text
from textual import on, work
from textual.actions import parse
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical, VerticalScroll
from textual.events import Key, MouseEvent, MouseScrollDown, MouseScrollUp
from textual.screen import ModalScreen, Screen
from textual.timer import Timer
from textual.widgets import Input

from loro.core.ask import (
    ENGLISH,
    GERMAN,
    MAX_QUESTION,
    MAX_WORDS,
    PROMPT,
    Asker,
    AskError,
    Call,
    Message,
    Talk,
    about_learner,
    card_to_correct,
    changed_kinds,
    example,
    quoted,
    read_ahead,
    split_answer,
)
from loro.core.content import Phrase, Word
from loro.core.hints import Hint
from loro.core.language import current, tr
from loro.core.memory_aid import NEW, feedback, new_aid
from loro.core.providers import is_claude, next_asker
from loro.core.skills import ABOUT
from loro.core.verbs import PRESENT
from loro.core.vocabulary import Lexicon, word_forms
from loro.screens import theme
from loro.screens.answer import details
from loro.screens.key_bar import KeyBar, bar_lines
from loro.screens.keys import MODE_KEYS, TYPING_KEYS, TypingMode
from loro.screens.speaking import spoken
from loro.screens.static import Static

if TYPE_CHECKING:
    from loro.core.study import Study
    from loro.screens.playback import PlaybackScreen

CLOSED, LEAST = 3, 8  # lines of the box: without an answer, and with one
BOX_WIDTH, FRAME = 100, 7  # its width, and what border, padding and scroll bar take of that
UNANSWERED = "NOT ANSWERED YET."
MOST_FACTS = 3  # words
# Keys of the card that leave it as it is, so the box stays open. The others close it first.
STAYING = (
    *("play", "play_other", "example", "example_other", "other_voice", "next_tense"),
    *("record", "compare", "compare_other", "play_take", "memory_aid"),
)
NOT_BELOW = ("ask", "insert", "submit", "stop_typing", "type")  # they are about typing
PATIENCE = 5  # seconds until it says why it may take longer


def without_keys(text: str) -> str:
    """The keys to press mean nothing to a language model."""
    return re.sub(r" {3}(\([^)]*\)|◀ [xX/]+)", "", text)


def word_facts(word: Word, tenses: Sequence[str] = (PRESENT,)) -> str:
    text = details(word, keys=False, tenses=tenses, opened=tenses).plain.strip()
    return f"Spanish {word.shown} = German {word.de} = English {word.en}\n{text}"


def words_asked(question: str, lexicon: Lexicon) -> list[Word]:
    """Quoted ones first."""
    quotation, rest = quoted(question)
    found = [*lexicon.words_in(quotation), *lexicon.asked_about(rest.strip(), GERMAN | ENGLISH)]
    return list({w.es: w for w in found}.values())


def answer_text(answer: str, picked: int, place: int) -> Text:
    """Examples in colour, the picked one with a mark. A click on one plays it. Place: of the
    answer in the talk."""
    text, number = Text(), 0
    for line in split_answer(answer)[0].split("\n"):
        if found := example(line):
            shown = Text().append("▶ " if number == picked else "• ", theme.ORANGE)
            shown.append(found[0], theme.SPANISH if number == picked else theme.EXAMPLE)
            shown.append(f"  {found[1]}", theme.MUTED)
            click = f"screen.play_example({place}, {number})"
            text.append_text(spoken(shown, found[0], click)).append("\n")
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
    about: Word | Phrase | None = None  # whose translation can be corrected
    hints: tuple[Hint, ...] = ()  # while it is open
    mistakes: tuple[int, ...] = ()  # saved about the answer, whose kind can be changed

    @property
    def told(self) -> str:
        """For the model, which mixes up the languages without labels."""
        if self.about is None or UNANSWERED in self.text:
            return self.text
        a = self.about
        return f"{self.text}\n\nIn short:\nSpanish: {a.es}\nGerman: {a.de}\nEnglish: {a.en}"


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
        Binding("o", "own_card", "own card", show=False),  # if nothing was suggested
        Binding("ctrl+o", "own_card", "own card", show=False, priority=True),
        Binding("ctrl+n", "own_card", "own card", key_display="^n", priority=True),
        Binding("e", "correct", "correct"),
        Binding("ctrl+e", "correct", "correct", key_display="^e", priority=True),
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
        Binding("escape", "close", "close", show=False),  # once it has ended typing
    ]
    AUTO_FOCUS = ""  # coming back from another screen does not start typing
    CSS = f"""
    AskScreen {{ align: center bottom; background: transparent; }}
    #ask {{
        width: {BOX_WIDTH}; max-width: 100%; padding: 0 2;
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
        self.sent_at = 0.0
        self.following = True  # until the user scrolls
        self.ticker: Timer | None = None
        self.opened = time.monotonic()
        self.shown = Text()  # the talk
        self.source = -1  # the answer whose examples are played: the latest, or one clicked at
        self.picked = -1  # the example that was played last
        self.other_speed = False
        self.reading = Call()  # the model reads the card while the user types
        self.unsaved = talk.unsaved  # an offer, and the card for it
        self.offer: Word | str = ""  # from the vocabulary, or one that has no card yet

    @property
    def study(self) -> "Study":
        return self.app.study  # type: ignore

    @property
    def asker(self) -> Asker:
        return self.services.askers[0]

    def compose(self) -> ComposeResult:
        with Vertical(id="ask"):
            with VerticalScroll(id="talk", can_focus=False):
                yield Static(id="answers", markup=False)
            yield Input(
                id="question",
                placeholder=tr("Type a question. Answers can be wrong."),
                max_length=MAX_QUESTION,
            )
        yield KeyBar()

    def on_mount(self) -> None:
        field = self.query_one(Input)
        field.value = self.talk.draft
        field.cursor_position = len(field.value)
        field.focus()
        self.find_offer()
        self.place()
        self.show_talk()
        self.show_state()
        self.read_ahead()

    def show_title(self) -> None:
        """With a button at the right end of the border, for the mouse."""
        title = tr("Ask about this card")
        line = "─" * (min(BOX_WIDTH, self.app.size.width) - len(title) - 11)
        self.query_one(
            "#ask"
        ).border_title = f"{title} [not bold]{line}[/] [@click=screen.close] ✕ [/]"

    def on_resize(self) -> None:
        self.show_title()
        self.place_again()
        self.call_after_refresh(self.place_again)  # the card below learns its new size later

    def place_again(self) -> None:
        self.query_one("#ask").styles.height = None  # so that the card is fitted, too
        self.show_talk()

    def place(self) -> None:
        """Only the question line at first. Later as high as the talk, until the space that the card
        leaves is full. A long card gives up some of its own."""
        bar = bar_lines(self.app.size)
        talking = bool(self.talk.exchanges or self.note)
        self.query_one("#talk").display = talking
        if not talking:
            self.query_one("#ask").styles.height = CLOSED
            self.owner.give_room(CLOSED + bar)
            return
        free = self.app.size.height - 1 - bar
        least = min(LEAST, free // 2)
        space = max(least, free - self.owner.card_lines, free * 9 // 20)
        lines = max(least, min(space, self.lines_of(self.shown) + CLOSED))
        box = self.query_one("#ask")
        if box.styles.height is None or box.styles.height.value != lines:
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
            if exchange.changed:
                text.append(f"{exchange.changed}\n\n", theme.ORANGE)
        if not self.note and not self.call:
            text.append_text(self.offer_text())
        if self.note:
            text.append(self.note, theme.PINK)
        text.rstrip()
        self.shown = text
        self.query_one("#answers", Static).update(text)
        self.place()
        talk = self.query_one("#talk")
        if self.note:
            self.call_after_refresh(talk.scroll_end, animate=False)
        elif self.following:  # the latest question at the top, so that reading starts there
            above = text[:before]
            above.rstrip()
            line = self.lines_of(above) + 1 if before else 0
            self.call_after_refresh(talk.scroll_to, y=line, animate=False)
        elif self.picked >= 0:
            line = self.lines_of(text[: text.plain.find("▶")])
            top, height = round(talk.scroll_y), talk.size.height
            if not top < line < top + height:
                self.call_after_refresh(talk.scroll_to, y=line - height // 2, animate=False)

    def lines_of(self, text: Text) -> int:
        # As if there were a scroll bar, which comes and goes
        width = max(10, min(BOX_WIDTH, self.app.size.width) - FRAME)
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

    def action_play_example(self, place: int, number: int, other: bool = False) -> None:
        """For the mouse. Ctrl+P goes on from there."""
        self.source = place - len(self.talk.exchanges)
        self.play_number(number, other=other)

    def play_number(self, number: int, *, other: bool = False) -> None:
        self.picked = number
        self.other_speed, self.following, self.note = other, False, ""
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
        self.offer = ""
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
        """What the vocabulary says about Spanish words in it, so that the model need not guess."""
        found = [w for w in words_asked(question, self.study.lexicon()) if not w.own][:MOST_FACTS]
        tenses = self.study.tenses()
        facts = [word_facts(w, tenses) for w in found]
        return "\n\n".join([*facts, self.meanings()]).strip()

    def meanings(self) -> str:
        """Of the words on the card, once it is answered."""
        if self.card.about is None or UNANSWERED in self.card.text:
            return ""
        words = self.study.lexicon().words_in(self.card.about.es)
        return "\n".join(
            f"Spanish {w.shown} = German {w.de} = English {w.en}" for w in words if not w.own
        )

    def is_new(self, word: Word | str) -> bool:
        """The user does not have it, and it is not the solution that they are looking for."""
        es = word if isinstance(word, str) else word.es
        solution = self.card.text.partition(f"{UNANSWERED} Solution: ")[2].partition("\n")[0]
        mine = {*self.services.db.started_words(), *self.study.met_words(), *self.study.on_card()}
        if isinstance(word, str) and self.study.find(es):
            return False
        return es not in mine and es != solution

    def offer_text(self) -> Text:
        if isinstance(self.offer, str):
            words = (
                tr("Ctrl+O makes a card for {offer}.", offer=self.offer.rstrip("."))
                if self.offer
                else ""
            )
        else:
            words = tr(
                "Ctrl+O adds {es} = {de} to your new words.", es=self.offer.es, de=self.offer.de
            )
        return Text(words, theme.ORANGE)

    def met_in(self, word: str) -> str:
        """The sentence on the card or in the answer that has this word."""
        about = self.card.about
        here = [about.es] if about and UNANSWERED not in self.card.text else []
        asked = word_forms(word)
        for text in (*here, *(es for es, _ in self.examples())):
            forms = word_forms(text)
            if len(forms) > len(asked) and asked and asked[-1] in forms:
                return text
        return ""

    def action_add_card(self) -> None:
        """Shows it first. An unsaved one is still there when it is opened again."""
        from loro.screens.new_card import CardPreview  # it is a screen with this one itself

        offer = self.offer
        made = self.unsaved[1] if self.unsaved and self.unsaved[0] == offer else None
        met_in = self.met_in(offer) if isinstance(offer, str) else ""
        preview = CardPreview(self.services, self.study, offer, made, met_in)

        def closed(saved: bool | None) -> None:
            self.unsaved = (offer, preview.made) if preview.made and not saved else None
            if saved:
                self.find_offer()
                self.show_talk()

        self.services.audio.claim()
        self.app.push_screen(preview, closed)

    def action_own_card(self) -> None:
        """For an idea that came up here. The talk is still there afterwards."""
        from loro.screens.sentences import AddSentence  # it is a screen with this one itself

        def closed(_: bool | None) -> None:
            if not self.call:
                self.find_offer()  # it may have been added
            self.show_talk()

        self.services.audio.claim()
        self.app.push_screen(AddSentence(self.services, self.study), closed)

    def action_correct(self) -> None:
        """Has the card checked, with what was said about it."""
        from loro.screens.new_card import CardCorrection

        about = self.card.about
        assert about
        about = self.study.find(about.es) or about  # a word has more to correct
        originals = {
            c.field: c.original for c in self.services.db.corrections() if c.es == about.es
        }
        card = card_to_correct(
            about, self.card.told, self.talk.exchanges, self.meanings(), originals
        )
        self.services.audio.claim()
        self.app.push_screen(CardCorrection(self.services, self.study, about, card))

    def show_state(self) -> None:
        state = self.state or self.asker.name
        if self.call:
            seconds = int(time.monotonic() - self.sent_at)
            waiting = not self.talk.exchanges[-1].answer
            state += (
                tr(" · waiting {seconds} s", seconds=seconds) if waiting else tr(" · answering")
            )
            if waiting and seconds >= PATIENCE:
                state += tr(", it may be busy")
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
        self.offer, self.source, self.picked = "", -1, -1
        if self.talk.give_hint(question, self.card.told, self.card.hints):
            self.place()
            self.show_talk()
            self.show_state()
            return
        messages = self.talk.begin(question, self.card.told, self.facts(question), self.card.hints)
        call = self.start_call()
        call.last = self.about_learner()
        self.answer(self.asker, PROMPT, messages, call)

    def about_learner(self) -> str:
        db = self.services.db
        told = about_learner(db.newest_words(MAX_WORDS), db.saved_errors(self.card.mistakes))
        if word := self.owner.aid_word:
            aids = db.memory_aids(word.es, current())
            told += feedback(word, aids[-1] if aids else "")
        return told

    def read_ahead(self) -> None:
        """While the user types."""
        if shown := self.talk.shown(self.card.told):
            self.reading.last = self.about_learner()
            self.read(self.asker, [*self.talk.before(), Message("user", shown)], self.reading)

    @work(thread=True, group="read")
    def read(self, asker: Asker, messages: list[Message], call: Call) -> None:
        read_ahead(asker, PROMPT, messages, call)

    def start_call(self) -> Call:
        call = self.call = Call(lambda state: self.app.call_from_thread(self.told, call, state))
        self.note = ""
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
            problem = tr("Could not ask: {error}", error=error)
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
            problem = tr("No answer came back. Try again.")
        if not problem:
            changed = (self.change_kinds(last.answer), self.change_aid(last.answer))
            last.changed = "\n".join(filter(None, changed))
        self.end_call()
        self.find_offer()
        if problem:
            askers = self.services.askers
            other = askers[next_asker(askers)].name
            self.note = tr(
                "{problem}\nEnter tries again, Ctrl+T switches to {other}.",
                problem=problem,
                other=other,
            )
            field = self.query_one(Input)
            if not field.value:
                field.value = last.question
                field.cursor_position = len(field.value)
        self.place()
        self.show_talk()
        self.show_state()

    def change_kinds(self, answer: str) -> str:
        """Does what the answer says about the saved mistakes, and tells it."""
        told = []
        for mistake, skill in changed_kinds(
            answer, self.services.db.saved_errors(self.card.mistakes)
        ):
            es = self.study.change_kind(mistake.number, skill)
            told.append(
                tr(
                    "Saved as {skill}: {es}. {practice}",
                    skill=tr(skill),
                    es=es,
                    practice=tr(ABOUT[skill]).split(". ")[-1],
                )
                if es
                else tr("{es} can not be saved as {skill}.", es=mistake.es, skill=tr(skill))
            )
        return "\n".join(told)

    def change_aid(self, answer: str) -> str:
        """Saves the memory aid that the learner asked for, and tells it."""
        word, aid = self.owner.aid_word, new_aid(answer)
        if word is None or aid is None:
            return ""
        if aid == NEW:
            claude, wish = is_claude(self.asker), self.talk.exchanges[-1].question
            self.app.another_aid(word, claude=claude, wish=wish)  # type: ignore
            return tr("The new memory aid will be on the card.")
        now = datetime.now(UTC)
        self.services.db.add_memory_aid(word.es, current(), aid, now)
        self.owner.aid_changed(word.es)
        self.card = self.owner.card() or self.card
        return tr("New memory aid: {aid}", aid=aid) if aid else tr("The memory aid is gone.")

    def end_call(self) -> None:
        self.call = None
        if self.ticker:
            self.ticker.stop()
        self.talk.end()
        self.refresh_bindings()

    # Keys

    def check_action(self, action: str, parameters: tuple[object, ...]) -> bool | None:
        if action == "submit" and not self.query_one(Input).value.strip():
            return False  # Enter is for the card then
        if action in ("submit", "switch"):
            return self.call is None and super().check_action(action, parameters)
        if action in ("play_next", "play_other"):
            return bool(self.examples())
        if action == "correct":
            answered = UNANSWERED not in self.card.text  # it would show the solution
            return self.call is None and self.card.about is not None and answered
        if action == "add_card":
            return self.call is None and bool(self.offer)
        if action == "own_card":
            from loro.screens.sentences import AddSentence

            return not isinstance(self.owner, AddSentence)
        return super().check_action(action, parameters)

    async def on_key(self, event: Key) -> None:
        """Without typing, the keys that mean nothing here are those of the card."""
        if self.typing or self.works(self, event.key):
            return
        action = self.works(self.owner, event.key)
        name = parse(action)[1] if action else ""
        if not action or name in NOT_BELOW:
            return
        event.stop()
        if name not in STAYING:
            self.action_close()
            self.owner.call_later(self.owner.run_action, action)
            return
        await self.owner.run_action(action)
        self.card = self.owner.card() or self.card  # it may show the example instead of the word

    @staticmethod
    def works(screen: Screen, key: str) -> str:
        """What the key does on that screen now, if anything."""
        for binding in screen._bindings.key_to_bindings.get(key, []):
            _, name, parameters = parse(binding.action)
            if screen.check_action(name, parameters):
                return binding.action
        return ""

    def action_switch(self) -> None:
        """The choice holds until the app ends."""
        self.services.switch_asker()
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

    def action_say_text(self, es: str, other: bool = False) -> None:
        self.owner.action_say_text(es, other)

    def action_scroll_half(self, direction: int) -> None:
        self.action_scroll_talk(direction * max(1, self.query_one("#talk").size.height // 2))

    def action_scroll_end(self) -> None:
        self.owner.action_scroll_end()

    def go_to_top(self) -> None:
        self.owner.scroll_to_top()

    def action_close(self) -> None:
        self.talk.draft = self.query_one(Input).value
        self.talk.unsaved = self.unsaved
        if call := self.call:
            self.talk.draft = self.talk.draft or self.talk.exchanges[-1].question
            self.end_call()
            call.stop()
        self.owner.give_room(0)
        self.owner.asked(time.monotonic() - self.opened)
        self.dismiss()

    def on_unmount(self) -> None:
        self.reading.stop()
        if self.call:  # the app ends
            self.call.stop()
