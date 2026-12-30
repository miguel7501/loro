"""The user's own sentences: type German, check the translation, get a card."""

import time
from typing import ClassVar

from rich.text import Text
from textual import on, work
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.timer import Timer
from textual.widgets import Header, Input, OptionList

from loro.config import no_model
from loro.core.ask import Asker, AskError, Call, read_translation, translate_german
from loro.core.content import Word
from loro.core.language import tr
from loro.core.providers import next_asker
from loro.core.study import Study
from loro.core.translate import MAX_CHARS, Draft
from loro.screens import theme
from loro.screens.answer import details, draft_text, sentence_text
from loro.screens.ask import Card
from loro.screens.key_bar import KeyBar
from loro.screens.keys import CLOSE_KEYS, TYPING_KEYS
from loro.screens.new_card import offer_words
from loro.screens.playback import PlaybackScreen
from loro.screens.review import Review
from loro.screens.static import Static
from loro.services import Services


def card_text(w: Word) -> Text:
    if w.own:
        return sentence_text(w.es, w.de, w.en, w.note, w.also)
    text = sentence_text(w.es, w.de, w.en, "", ())
    return text.append("\n").append_text(details(w, keys=False))


class AddSentence(PlaybackScreen):
    """Opens on top of any screen with o. Nothing is saved before the user has seen it."""

    BINDINGS: ClassVar = [
        Binding("enter", "save", "add card"),
        *TYPING_KEYS,
        Binding("p,space", "play", "play", key_display="p/P"),
        Binding("P", "play_other", "play, other speed", show=False),
        Binding("d", "discard", "discard", key_display="dd"),
        Binding("ctrl+t", "switch", "model", key_display="^t", priority=True),
        *CLOSE_KEYS,
    ]
    CSS = """
    AddSentence { align: center middle; }
    #card { width: 84; }
    #answer { margin-bottom: 1; }
    #reveal { min-height: 4; }
    #status { margin-top: 1; height: 2; }
    """

    def __init__(self, services: Services, study: Study) -> None:
        super().__init__(services)
        self.study = study
        self.draft: Draft | None = None
        self.phase = "type"  # then "working" or "check"
        self.added = 0
        self.discarding = False  # d was pressed once
        self.call: Call | None = None
        self.reading = Call()  # the model reads its instructions while the user types
        self.model = ""  # the one that answers
        self.sent_at = 0.0
        self.ticker: Timer | None = None

    def compose(self) -> ComposeResult:
        yield Header()
        with Vertical(id="card") as card:
            card.border_title = tr("New card")
            yield Input(
                id="answer",
                placeholder=tr("Type a word or sentence in German"),
                max_length=MAX_CHARS,
            )
            yield Static(id="reveal", markup=False)
            yield Static(id="status", markup=False)
        yield KeyBar()

    def on_mount(self) -> None:
        self.start(self.how())
        if self.services.askers:
            self.read_ahead(self.services.askers[0])

    @work(thread=True, group="read")
    def read_ahead(self, asker: Asker) -> None:
        read_translation(asker, [w for w in self.study.words if not w.own], self.reading)

    def how(self) -> str:
        askers = self.services.askers
        if not askers:
            return no_model()
        return (
            tr("Enter translates it with {name}.\nCtrl+T switches.", name=askers[0].name)
            if len(askers) > 1
            else (tr("Enter translates it with {name}.", name=askers[0].name))
        )

    def action_switch(self) -> None:
        """The choice holds until the app ends, for questions about cards too."""
        self.services.switch_asker()
        self.status(self.how())

    def check_action(self, action: str, parameters: tuple[object, ...]) -> bool | None:
        if action in ("save", "discard", "play", "play_other"):
            return self.phase == "check"
        if action == "switch":
            return self.phase == "type" and len(self.services.askers) > 1
        if action == "back":
            return False
        return super().check_action(action, parameters)

    def set_phase(self, phase: str) -> None:
        self.phase = phase
        field = self.query_one(Input)
        field.disabled = phase != "type"
        if phase == "type":
            field.focus()
        else:
            self.set_focus(None)
        self.refresh_bindings()
        self.scroll_to_top()

    def start(self, message: str, tone: str = "") -> None:
        self.draft = None
        self.reveal("")
        self.set_phase("type")
        self.status(message, tone)

    def card(self) -> Card | None:
        if self.phase != "check" or self.draft is None:
            return None
        d = self.draft
        text = draft_text(d).plain
        return Card(d, self.describe("The learner's own text, translated by a model.", text))

    @on(Input.Submitted)
    def submit(self, event: Input.Submitted) -> None:
        event.stop()
        if self.phase != "type" or not event.value.strip():
            return
        if not self.services.askers:
            self.status(self.how(), "bad")
            return
        self.set_phase("working")
        self.model, self.sent_at = "", time.monotonic()
        call = self.call = Call(lambda model: self.app.call_from_thread(self.told, call, model))
        self.ticker = self.set_interval(1, self.show_state)
        self.show_state()
        known = [w for w in self.study.words if not w.own]
        self.translate(self.services.askers[0], event.value, known, call)

    def show_state(self) -> None:
        what = tr("Looking up its words") if self._revealed else tr("Translating")
        seconds = int(time.monotonic() - self.sent_at)
        self.status(f"{what}, {seconds} s\n{self.model or self.services.askers[0].name}")

    def told(self, call: Call, model: str) -> None:
        if call is self.call:
            self.model = model
            self.show_state()

    @work(thread=True, exclusive=True, group="translate")
    def translate(self, asker: Asker, german: str, known: list[Word], call: Call) -> None:
        def show(found: dict[str, str]) -> None:
            self.app.call_from_thread(self.show_first, call, found)

        try:
            result: Draft | str = translate_german(asker, german, known, call, show)
        except AskError as error:
            result = str(error)
        except Exception as error:  # noqa: BLE001 - trouble here must not end the app
            result = tr("Could not translate: {error}", error=error)
        if not call.stopped:
            self.app.call_from_thread(self.translated, call, result)

    def show_first(self, call: Call, found: dict[str, str]) -> None:
        """The translation, while the rest is on its way."""
        if call is self.call and found.get("spanish"):
            es, de, en = (found.get(k, "") for k in ("spanish", "german", "english"))
            self.reveal(sentence_text(es, de, en, found.get("note", ""), ()))
            self.show_state()

    def end_call(self) -> None:
        self.call = None
        if self.ticker:
            self.ticker.stop()

    def on_unmount(self) -> None:
        self.reading.stop()
        if call := self.call:
            self.end_call()
            call.stop()

    def translated(self, call: Call, result: Draft | str) -> None:
        if call is not self.call:  # left in the meantime
            return
        self.end_call()
        if isinstance(result, str):
            askers = self.services.askers
            other = askers[next_asker(askers)].name
            switch = tr("\nCtrl+T switches to {other}.", other=other) if len(askers) > 1 else ""
            self.start(result + switch, "bad")  # the text stays, to be corrected
            return
        self.draft = d = result
        self.discarding = False
        text = draft_text(d)
        if d.example is None and (offers := self.study.to_offer(d)):
            text.append(tr("\n\nNew words. You are asked about each one next\n"), theme.HEADING)
            text.append("\n".join(f"{w.es} = {w.de}" for w, _ in offers), theme.TEXT)
        self.reveal(text)
        self.set_phase("check")
        known_word = self.study.look_up(d.es) if d.example else None
        if known_word and not self.study.learning(known_word):
            self.status(tr("This word is in the deck. Enter puts it next, dd goes back."))
        elif known_word or self.study.find(d.es):
            self.status(tr("You have a card for this already. dd goes back."))
        else:
            self.status(tr("Enter makes a card, dd discards it. It may contain mistakes."))
        self.say()

    def say(self, *, other: bool = False) -> None:
        if self.draft:
            self.say_texts(self.draft.es, other=other)

    def action_play(self) -> None:
        self.say()

    def action_play_other(self) -> None:
        self.say(other=True)

    def action_save(self) -> None:
        assert self.draft
        before = len(self.study.words)
        if self.draft.example is None and not self.study.find(self.draft.es):
            self.save_sentence(self.draft)
            return
        message = self.study.add(self.draft)
        if len(self.study.words) > before:
            message = self.count(message)
        self.query_one(Input).value = ""
        self.start(message, "good")

    def count(self, message: str) -> str:
        self.added += 1
        self.query_one("#card").border_subtitle = tr("{added} added", added=self.added)
        return tr("{message} Type another, or Esc twice.", message=message)

    def save_sentence(self, draft: Draft) -> None:
        offers = self.study.to_offer(draft)
        self.study.add_sentence(draft, all_words=False)
        self.query_one(Input).value = ""
        self.start(self.count(tr("Added: {es}\nIt comes up next in Review.", es=draft.es)), "good")

        def done(taken: list[str]) -> None:
            words = (
                tr("New words: {taken}.", taken=", ".join(taken)) if taken else tr("No new words.")
            )
            self.status(
                tr("Added: {es}\n{words} Type another, or Esc twice.", es=draft.es, words=words),
                "good",
            )

        if offers:
            offer_words(self, self.study, draft.es, offers, done)

    def action_discard(self) -> None:
        """The second d does it."""
        if not self.discarding:
            self.discarding = True
            self.status(tr("Press d again to discard it."))
            return
        self.start(tr("Discarded. Change the German, or type another."))


class SentencesTab(Horizontal):
    BINDINGS: ClassVar = [
        Binding("enter", "practise", "practise all", priority=True),
        Binding("d", "delete", "delete", key_display="dd"),
    ]
    DEFAULT_CSS = """
    #sentences { width: 40; max-width: 45%; height: 1fr; border: round $primary; }
    #sentence { padding: 1 2; }
    """

    def __init__(self, services: Services, study: Study) -> None:
        super().__init__()
        self.services, self.study = services, study
        self.shown: list[Word] = []
        self.deleting: Word | None = None  # d was pressed once

    def compose(self) -> ComposeResult:
        yield OptionList(id="sentences")
        with VerticalScroll(can_focus=False):
            yield Static(id="sentence", markup=False)

    def show(self) -> None:
        self.shown = self.study.added()[::-1]
        options = self.query_one("#sentences", OptionList)
        before = options.highlighted or 0
        options.clear_options()
        options.add_options([Text(w.es) for w in self.shown])
        options.highlighted = min(before, len(self.shown) - 1) if self.shown else None
        self.preview()

    def on_option_list_option_highlighted(self) -> None:
        self.preview()

    @property
    def word(self) -> Word | None:
        index = self.query_one("#sentences", OptionList).highlighted
        return self.shown[index] if index is not None and index < len(self.shown) else None

    def preview(self) -> None:
        self.deleting = None
        if w := self.word:
            text = card_text(w)
        else:
            text = Text(
                tr(
                    "Press o on any screen (Ctrl+O while typing) and type a German word or sentence. It is translated, and you get a card. It is then part of Review, Dictation and Listen and repeat, like every word."
                ),
                theme.MUTED,
            )
        self.query_one("#sentence", Static).update(text)

    def action_practise(self) -> None:
        ids = self.services.db.item_ids()
        if self.shown:
            session = self.study.drill([ids[w.es] for w in self.shown])
            screen = Review(self.services, session)
            screen.came_from("mine")
            self.app.push_screen(screen)

    def action_delete(self) -> None:
        word = self.word
        if word is None:
            return
        if self.deleting != word:
            self.preview()
            self.deleting = word
            text = Text().append(tr("Press d again to delete this card.\n\n"), theme.WRONG)
            text.append_text(card_text(word))
            self.query_one("#sentence", Static).update(text)
            return
        self.study.remove(word)
        self.show()
