"""A card from an answer before it is saved. The user can have it changed."""

import time
from collections.abc import Callable, Sequence
from dataclasses import replace
from typing import TYPE_CHECKING, ClassVar

from rich.text import Text
from textual import on, work
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical
from textual.timer import Timer
from textual.widgets import Header, Input

from loro.core.ask import (
    MAX_QUESTION,
    Asker,
    AskError,
    Call,
    NewCard,
    card_to_correct,
    change_card,
    correct_card,
    deck_card,
    make_card,
    offered_card,
    was_discussed,
)
from loro.core.content import Phrase, Word
from loro.core.language import later, tr
from loro.core.providers import next_asker
from loro.core.study import found_word
from loro.core.translate import Draft, NewWord
from loro.screens import theme
from loro.screens.answer import details, draft_text, sentence_text
from loro.screens.key_bar import KeyBar, bar_lines
from loro.screens.keys import CLOSE_KEYS, TYPING_KEYS
from loro.screens.playback import PlaybackScreen
from loro.screens.speaking import spoken
from loro.screens.static import Static
from loro.services import Services

if TYPE_CHECKING:
    from loro.core.study import Study

BOX = 3  # lines of the box below the card
MAY_BE_WRONG = later("Ctrl+O saves it. It may contain mistakes.")


class CardPreview(PlaybackScreen):
    """Dismisses with True if the card was saved."""

    BINDINGS: ClassVar = [
        # Enter must not save while a wish is waiting to be sent
        TYPING_KEYS[0],
        Binding("enter", "save", "save", show=False),
        *TYPING_KEYS[1:],
        Binding("o", "save", "save"),
        Binding("ctrl+o", "save", "save", key_display="^o", priority=True),
        Binding("p,space", "play", "play", key_display="p/P"),
        Binding("P", "play_other", "play, other speed", show=False),
        Binding("ctrl+p", "play", "play", key_display="^p", priority=True),
        Binding("ctrl+s", "play_other", "speed", key_display="^s", priority=True),
        Binding("x", "example", "example", key_display="x/X"),
        Binding("X", "example_other", "example, other speed", show=False),
        Binding("t", "next_tense(1)", "tense", key_display="t/T"),
        Binding("T", "next_tense(-1)", "previous tense", show=False),
        Binding("ctrl+t", "switch", "model", key_display="^t", priority=True),
        Binding("i,a", "insert", "change it", key_display="i"),
        Binding("q", "leave", "close"),
        *CLOSE_KEYS,
    ]
    CSS = f"""
    CardPreview, CardCorrection, WordOffer, DeckWordOffer {{ align: center middle; }}
    #card {{ width: 84; border: round {theme.LILAC}; border-title-color: {theme.LILAC}; }}
    #reveal {{ min-height: 4; }}
    #status {{ margin-top: 1; min-height: 1; }}
    #change {{
        width: 84; max-width: 100%; height: {BOX}; padding: 0 2;
        background: {theme.DARK}; border: round {theme.ORANGE};
        border-title-color: {theme.ORANGE}; border-title-style: bold;
        border-subtitle-color: {theme.MUTED};
    }}
    #wish, #wish:focus {{ height: 1; border: none; padding: 0 1; }}
    """

    def __init__(
        self,
        services: Services,
        study: "Study",
        offer: Word | str,
        made: NewCard | None = None,
        met_in: str = "",
    ) -> None:
        """Made is the card for this offer, if it was made before. Met in: a sentence with it."""
        super().__init__(services)
        self.met_in = met_in
        self.study, self.offer = study, offer
        self.made = made or (deck_card(offer) if isinstance(offer, Word) else None)
        self.word: Word | None = None  # if the deck has a card for it
        self.find_word()
        self.wish = ""  # what is being changed
        self.call: Call | None = None
        self.model = ""  # the one that answers
        self.sent_at = 0.0
        self.ticker: Timer | None = None

    @property
    def asker(self) -> Asker:
        return self.services.askers[0]

    @property
    def draft(self) -> Draft | None:
        return self.made.draft if self.made else None

    @property
    def aid_word(self) -> None:
        """Not before the card is saved."""
        return None

    def aid_text(self, word: Word) -> Text:
        return Text()

    def find_word(self) -> None:
        if self.draft:
            self.word = self.study.look_up(self.draft.es) if self.draft.example else None
        elif isinstance(self.offer, Word):
            self.word = self.offer

    def is_new(self) -> bool:
        if self.word:
            return not self.study.learning(self.word)
        return bool(self.draft and not self.study.find(self.draft.es))

    def compose(self) -> ComposeResult:
        yield Header()
        with Vertical(id="card"):
            yield Static(id="reveal", markup=False)
            yield Static(id="status", markup=False)
        with Vertical(id="change") as box:
            box.border_title = tr("Change this card")
            yield Input(
                id="wish",
                placeholder=tr("What should be different?"),
                max_length=MAX_QUESTION,
            )
        yield KeyBar()

    def on_mount(self) -> None:
        self.begin()  # Textual calls on_mount of every class, this only once

    def begin(self) -> None:
        self.query_one(Input).focus()
        if self.made:
            self.show_card()
        else:
            self.start()

    def _fit(self) -> None:
        if not self.is_attached:
            return
        self.room = BOX + bar_lines(self.app.size)
        card = self.query_one("#card")
        card.styles.max_height = max(BOX, self.app.size.height - 1 - self.room)
        super()._fit()
        self.query_one("#change").styles.width = card.styles.width

    def check_action(self, action: str, parameters: tuple[object, ...]) -> bool | None:
        there = self.made is not None
        return {
            "back": False,
            "ask": False,  # questions can be typed in the box, too
            "save": there and self.call is None and self.is_new(),
            "submit": not self.typing and (not there or bool(self.query_one(Input).value.strip())),
            "play": there,
            "play_other": there,
            "example": there and self.example() != "",
            "example_other": there and self.example() != "",
            "switch": self.call is None and len(self.services.askers) > 1,
        }.get(action, super().check_action(action, parameters))

    # The card

    def show_card(self) -> None:
        title, text = tr("New sentence"), Text()
        if self.word:
            w = self.word
            title = tr("New word")
            text = sentence_text(w.es, w.de, w.en, "", ()).append("\n")
            text.append_text(self.details(w))
            if w.verb and w.verb.is_irregular:
                title += f" · [{theme.WRONG}]{tr('irregular')}[/]"
        elif self.draft:
            title = tr("New word") if self.draft.example else title
            text = draft_text(self.draft)
        self.query_one("#card").border_title = title
        self.reveal(text)
        reply = self.made.reply if self.made else ""
        if self.word:
            hint = tr("Ctrl+O puts {es} next among your new words.", es=self.word.es)
            if not self.is_new():
                hint = tr("You are learning {es} already.", es=self.word.es)
            if self.draft:  # a change came back, but the deck has this word
                reply = tr(
                    "The card of this word belongs to the deck and stays as it is. You can ask for a card with a sentence instead."
                )
        elif not self.is_new():
            hint = tr("You have a card for this already.")
        else:
            hint = tr(MAY_BE_WRONG)
        self.status("\n".join(part for part in (reply, hint) if part))
        self.show_state()
        self.refresh_bindings()
        self.scroll_to_top()

    def example(self) -> str:
        if self.word:
            return self.word.example.es
        return self.draft.example.es if self.draft and self.draft.example else ""

    def says(self) -> str:
        if self.word:
            return self.word.es
        return self.draft.es if self.draft else ""

    def action_play(self) -> None:
        self.say_texts(self.says())

    def action_play_other(self) -> None:
        self.say_texts(self.says(), other=True)

    def action_example(self) -> None:
        self.say_example(self.example())

    def action_example_other(self) -> None:
        self.say_example(self.example(), other=True)

    def action_save(self) -> None:
        if self.word:
            self.study.want(self.word)
            done = tr("{es} comes next among your new words.", es=self.word.es)
        else:
            assert self.draft
            if self.draft.example is None:
                offers = self.study.to_offer(self.draft)
                self.study.add_sentence(self.draft, all_words=False)
                self.app.notify(tr("Added: {es}", es=self.draft.es), timeout=4)
                es = self.draft.es
                offer_words(self, self.study, es, offers, lambda _: self.dismiss(True))
                return
            done = self.study.add(self.draft)
        self.app.notify(done, timeout=4)
        self.dismiss(True)

    # Making and changing it

    @on(Input.Submitted)
    def submit(self, event: Input.Submitted) -> None:
        event.stop()
        wish = " ".join(event.value.split())
        if self.call:
            return
        if self.made is None:
            self.start()  # again
        elif wish:
            self.wish = wish
            event.input.value = ""
            self.start()

    def make(self, asker: Asker, made: NewCard | None, call: Call) -> NewCard:
        """In a worker thread."""
        if made:
            return change_card(asker, made, self.wish, call)
        return make_card(asker, str(self.offer), call, self.met_in)

    def start(self) -> None:
        call = self.call = Call(lambda model: self.app.call_from_thread(self.told, call, model))
        self.model, self.sent_at = "", time.monotonic()
        self.ticker = self.set_interval(1, self.show_state)
        if self.made:
            self.status(tr("Changing it: {wish}", wish=self.wish))
        else:
            assert isinstance(self.offer, str)
            self.query_one("#card").border_title = tr("New card")
            self.reveal(Text(self.offer, theme.SPANISH))
            self.status(tr("Making a card, a few seconds..."))
        self.show_state()
        self.refresh_bindings()
        self.work_on_it(self.asker, self.made, call)

    @work(thread=True, group="card")
    def work_on_it(self, asker: Asker, made: NewCard | None, call: Call) -> None:
        result: NewCard | str
        try:
            result = self.make(asker, made, call)
        except AskError as error:
            result = str(error)
        except Exception as error:  # noqa: BLE001 - trouble here must not end the app
            result = tr("Could not make the card: {error}", error=error)
        if not call.stopped:
            self.app.call_from_thread(self.finished, call, result)

    def told(self, call: Call, model: str) -> None:
        if call is self.call and model != self.model:
            self.model = model
            self.show_state()

    def finished(self, call: Call, result: NewCard | str) -> None:
        if call is not self.call:
            return
        self.end_call()
        if isinstance(result, str):
            field = self.query_one(Input)
            if self.made and not field.value:
                field.value = self.wish
                field.cursor_position = len(field.value)
            askers = self.services.askers
            other = askers[next_asker(askers)].name
            self.status(
                tr(
                    "{result}\nEnter tries again, Ctrl+T switches to {other}.",
                    result=result,
                    other=other,
                ),
                "bad",
            )
            self.show_state()
            self.refresh_bindings()
            return
        draft = result.draft
        if draft and draft.example is None:
            found = self.study.lexicon().words_in(draft.es)
            result = replace(result, draft=replace(draft, words=tuple(w.es for w in found)))
        self.made = result
        self.find_word()
        self.show_card()

    def end_call(self) -> None:
        self.call = None
        if self.ticker:
            self.ticker.stop()

    def show_state(self) -> None:
        state = self.model or self.asker.name
        if self.call:
            what = tr("changing it") if self.made else tr("making it")
            state += f" · {what}, {int(time.monotonic() - self.sent_at)} s"
        self.query_one("#change").border_subtitle = state

    def action_switch(self) -> None:
        """The choice holds until the app ends."""
        self.services.switch_asker()
        self.model = ""
        self.show_state()

    def on_unmount(self) -> None:
        if call := self.call:
            self.end_call()
            call.stop()


FIRST_WISH = later("Check this card and correct it if something is wrong or unclear.")
IF_ASKED = later("If I asked for a change above, make it.")
# Field -> (what it belongs to, its name there)
PLACES = {
    "de": ("es", "de"),
    "en": ("es", "en"),
    "note": ("es", "note"),
    "sentence_de": ("sentence", "de"),
    "sentence_en": ("sentence", "en"),
}


class CardCorrection(CardPreview):
    """A card that the user has already, with what the model would change."""

    def __init__(
        self, services: Services, study: "Study", about: Word | Phrase, card: NewCard
    ) -> None:
        super().__init__(services, study, about.es, card)
        self.before = card.raw
        self.checked = False  # by the model
        first = tr(FIRST_WISH)  # in the language of the answer
        self.wish = f"{first} {tr(IF_ASKED)}" if was_discussed(card) else first

    def begin(self) -> None:
        self.query_one("#change").border_title = tr("Say what is wrong")
        self.query_one(Input).focus()
        self.show_card()
        self.start()
        self.status(tr("Checking the card..."))

    def changes(self) -> dict[str, tuple[str, str]]:
        """Field -> (old text, new text)"""
        assert self.made
        now = self.made.raw
        return {
            f: (self.before[f], now[f]) for f in PLACES if f in now and now[f] != self.before[f]
        }

    def is_new(self) -> bool:
        return bool(self.changes())

    def make(self, asker: Asker, made: NewCard | None, call: Call) -> NewCard:
        assert made
        return correct_card(asker, made, self.wish, call, asked=self.wish != tr(FIRST_WISH))

    def finished(self, call: Call, result: NewCard | str) -> None:
        if call is self.call and not isinstance(result, str):
            self.checked = True
        super().finished(call, result)

    def show_card(self) -> None:
        assert self.made
        raw, changes, text = self.made.raw, self.changes(), Text()

        def line(name: str, style: str) -> None:
            if raw.get(name):
                text.append(f"{raw[name]}\n", theme.RIGHT if name in changes else style)
            if name in changes:
                text.append(tr("was: {old}\n", old=changes[name][0]), theme.MUTED)

        text.append_text(spoken(Text(raw["es"], theme.SPANISH), raw["es"])).append("\n")
        line("de", theme.TEXT)
        line("en", theme.TEXT)
        if raw.get("note"):
            text.append("\n")
            line("note", theme.TEXT)
        if es := raw.get("sentence"):
            text.append("\n").append_text(spoken(Text(es, theme.EXAMPLE), es)).append("\n")
            line("sentence_de", theme.MUTED)
            line("sentence_en", theme.MUTED)
        text.rstrip()
        self.query_one("#card").border_title = tr("Correction") if changes else tr("This card")
        self.reveal(text)
        hint = tr("Ctrl+O saves it.") if changes else tr("Nothing is changed. q goes back.")
        self.status(f"{self.made.reply}\n{hint}".strip() if self.checked else "")
        self.show_state()
        self.refresh_bindings()
        self.scroll_to_top()

    def example(self) -> str:
        return self.before.get("sentence", "")

    def says(self) -> str:
        return self.before["es"]

    def action_save(self) -> None:
        self.save_changes()
        self.app.notify(tr("Corrected. You see it when the card comes up again."), timeout=4)
        self.dismiss(True)

    def save_changes(self) -> None:
        self.study.correct(
            {
                (self.before[text], name): old_and_new
                for field, old_and_new in self.changes().items()
                for text, name in [PLACES[field]]
            }
        )


class WordOffer(CardPreview):
    """A word that came with an own sentence. Dismisses with True for yes, False for no, and None if
    the user does not want to be asked about the others either."""

    AUTO_FOCUS = ""  # y and n work at once
    BINDINGS: ClassVar = [
        Binding("y", "yes", "yes"),
        Binding("n", "refuse", "no"),
        Binding("q", "leave", "none of the others"),
    ]

    def __init__(
        self, services: Services, study: "Study", sentence: str, card: NewCard, place: str
    ) -> None:
        super().__init__(services, study, card.raw["es"], card)
        self.sentence, self.place = sentence, place

    def find_word(self) -> None:
        self.word = None
        if self.draft and self.draft.es != self.offer:  # changed into another word
            super().find_word()

    def make(self, asker: Asker, made: NewCard | None, call: Call) -> NewCard:
        card = super().make(asker, made, call)
        before, now = made and made.draft, card.draft
        if before and now and now.new and before.new and now.new[0].es == before.new[0].es:
            old, new = before.new[0], now.new[0]  # the tenses are not among what can be changed
            kept = replace(new, forms=new.forms or old.forms, others=new.others or old.others)
            card = replace(card, draft=replace(now, new=(kept,)))
        return card

    def begin(self) -> None:
        self.show_card()

    def check_action(self, action: str, parameters: tuple[object, ...]) -> bool | None:
        if action == "save":  # y does it, and only y and n are listed
            return self.call is None and self.typing
        if action in ("yes", "refuse"):
            return self.call is None and not self.typing
        if action == "submit" and not self.typing:
            return self.call is None
        return super().check_action(action, parameters)

    def show_card(self) -> None:
        super().show_card()
        self.query_one("#card").border_title = f"{self.place} · {self.says()}"
        assert self.made
        self.status(f"{self.made.reply}\n{self.question()}".strip())

    def question(self) -> str:
        return tr("Do you want a card for this word? y yes, n no, i changes it.")

    def action_save(self) -> None:
        assert self.draft
        if self.draft.example is None:  # changed into a sentence
            self.study.add_sentence(self.draft, all_words=False)
        elif self.word:  # changed into a word that Loro has
            self.study.take(self.sentence, self.word)
        else:
            self.study.take(self.sentence, found_word(self.draft.new[0], self.draft.example))
        self.dismiss(True)

    def action_yes(self) -> None:
        self.action_save()

    async def action_submit(self) -> None:
        """Enter. A wish that is typed already is sent first."""
        if self.query_one(Input).value.strip():
            await super().action_submit()
        else:
            self.action_save()

    def action_refuse(self) -> None:
        self.dismiss(False)

    def action_leave(self) -> None:
        self.dismiss(None)


class DeckWordOffer(WordOffer, CardCorrection):
    """Loro has a card for it, so only its texts can be changed."""

    def __init__(
        self, services: Services, study: "Study", sentence: str, word: Word, place: str
    ) -> None:
        card = card_to_correct(word, details(word, keys=False).plain, (), "", {})
        CardPreview.__init__(self, services, study, word.es, card)
        self.sentence, self.place = sentence, place
        self.deck_word, self.before, self.checked = word, card.raw, True

    def question(self) -> str:
        return tr(
            "This word is one of Loro's. Do you want its card next?\ny yes, n never, i changes it."
        )

    def action_save(self) -> None:
        self.save_changes()
        self.study.take(self.sentence, self.deck_word)
        self.dismiss(True)

    def action_refuse(self) -> None:
        self.study.refuse(self.deck_word)
        self.dismiss(False)


def offer_words(
    screen: PlaybackScreen,
    study: "Study",
    sentence: str,
    offers: Sequence[tuple[Word, NewWord | None]],
    done: Callable[[list[str]], object],
) -> None:
    """Ask about each word of a sentence that was just saved. Done gets those that were taken."""
    taken: list[str] = []

    def ask(number: int) -> None:
        if number == len(offers):
            done(taken)
            return
        word, new = offers[number]
        place = tr("New word {number} of {offers}", number=number + 1, offers=len(offers))

        def closed(answer: bool | None) -> None:
            if answer:
                taken.append(word.es)
            ask(len(offers) if answer is None else number + 1)

        if new:
            offer = WordOffer(screen.services, study, sentence, offered_card(word, new), place)
        else:
            offer = DeckWordOffer(screen.services, study, sentence, word, place)
        screen.app.push_screen(offer, closed)

    ask(0)
