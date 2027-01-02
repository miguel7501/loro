"""Textual app and command line entry point."""

import os
import sys
from collections.abc import Callable
from contextlib import nullcontext
from dataclasses import replace
from datetime import UTC, datetime
from threading import Lock
from typing import ClassVar

from textual import work
from textual.app import App
from textual.binding import Binding
from textual.timer import Timer

from loro.audio.io import Audio, AudioError
from loro.audio.recordings import Recordings, load_recordings
from loro.audio.tts import VOICE, Tts
from loro.config import (
    REPO_DATA,
    data_dir,
    interface_language,
    language_file,
    load_config,
    no_model,
    write_example,
)
from loro.core import language
from loro.core.ask import Asker, Call
from loro.core.content import Unit, Word, load_units, load_words
from loro.core.db import Database
from loro.core.explain import Explainer
from loro.core.grammar import load_grammar
from loro.core.language import tr
from loro.core.memory_aid import bare, find, suits
from loro.core.providers import askers, is_claude
from loro.core.study import Study
from loro.core.subjects import show_subjects
from loro.screens import theme
from loro.screens.home import Home
from loro.screens.keys import KeyList
from loro.screens.new_card import CardPreview
from loro.screens.past import Past, PastCard
from loro.screens.playback import PlaybackScreen
from loro.screens.review import Review
from loro.screens.sentences import AddSentence
from loro.services import Services

MOST_PAST = 100  # cards to go back to
AWAY_SECONDS = 30  # without focus, until the sound devices are released


RESTART = "restart"  # what the app returns to be shown in another language


class LoroApp(App[str]):
    TITLE = "Loro"
    CSS = theme.CSS
    ENABLE_COMMAND_PALETTE = False
    BINDINGS: ClassVar = [
        Binding("o,ctrl+o,ctrl+n", "add_sentence", "add", show=False),
        Binding("question_mark", "show_keys", "keys", key_display="?"),
    ]

    def __init__(self, services: Services, units: list[Unit], words: list[Word]) -> None:
        super().__init__()
        deck = {w.es for w in words}
        words = words + [
            w for w in services.db.own_words() + services.db.own_sentences() if w.es not in deck
        ]
        self.services = services
        verbs = {w.es: w.verb for w in words if w.verb}
        grammar = load_grammar(REPO_DATA, verbs)
        self.study = Study(
            services.db,
            units,
            words,
            services.config,
            grammar,
            recordings=services.recordings.listed,
        )
        self.study.on_card = self.word_on_card
        corrections = services.db.corrections()
        self.study.apply_corrections({(c.es, c.field): c.value for c in corrections})
        services.db.load_deck(words)
        self.study.sort_errors()
        self.register_theme(theme.THEME)
        self.theme = theme.THEME.name
        self.away: Timer | None = None
        self.escaped_at = 0.0  # when a screen was last left with Esc
        self.past: list[Past] = []  # cards that were finished since the start
        self.aids: dict[str, Call] = {}  # words that a memory aid is being looked for
        self.no_aids: set[str] = set()  # those for which there was none, since the start
        self.aid_turn = Lock()

    def word_on_card(self) -> set[str]:
        """Also while a window is open on top of it."""
        reviews = [s for s in self.screen_stack if isinstance(s, Review)]
        return {s.question.word.es for s in reviews if s.question}

    def on_mount(self) -> None:
        self.use_sound(self.services.audio.wake_output)
        self.push_screen(Home(self.services, self.study))

    # Terminals say when the focus changes, tmux if its option focus-events is on.

    def on_app_blur(self) -> None:
        if self.away is None:
            self.away = self.set_timer(AWAY_SECONDS, self.rest)

    def rest(self) -> None:
        if self.services.audio.recording:
            self.away = self.set_timer(AWAY_SECONDS, self.rest)
        else:
            self.services.audio.rest()

    def on_app_focus(self) -> None:
        if self.away is not None:
            self.away.stop()
            self.away = None
            self.use_sound(self.services.audio.resume)

    def use_sound(self, start: Callable[[], None]) -> None:
        try:
            start()
        except (AudioError, OSError) as error:
            self.notify(tr("No sound: {error}", error=error), severity="error")

    def keep(self, card: Past) -> None:
        self.past = [*self.past[1 - MOST_PAST :], card]

    def show_past(self, closed: Callable[[bool | None], None]) -> None:
        self.push_screen(PastCard(self.services, self.past), closed)

    # Memory aids. They belong to the word, so looking goes on when its card is gone.

    def want_aid(self, word: Word) -> None:
        """For a new or wrong word, unless it had one before or there was none. Never by Claude."""
        if not self.services.config.memory_aids or not suits(word) or word.es in self.aids:
            return
        local = next((a for a in self.services.askers if not is_claude(a)), None)
        if local and not self.services.db.memory_aids(word.es, language.current()):
            self.start_aid(word, local, asked=False)

    def another_aid(self, word: Word, *, claude: bool, wish: str = "") -> None:
        """The user asks for one."""
        asker = next((a for a in self.services.askers if is_claude(a) == claude), None)
        if asker is None:
            text = tr("Claude is not among the language models in the settings.")
            self.notify(text if claude else no_model(), severity="warning")
            return
        if before := self.aids.get(word.es):
            before.stop()
        self.start_aid(word, asker, asked=True, wish=wish)

    def start_aid(self, word: Word, asker: Asker, *, asked: bool, wish: str = "") -> None:
        call = self.aids[word.es] = Call()
        self.no_aids.discard(word.es)
        self.aid_changed(word.es)
        old = [text for text in self.services.db.memory_aids(word.es, language.current()) if text]
        spanish = {bare(w.es) for w in self.study.words if not w.own}
        self.find_aid(word, asker, old, spanish, call, asked, wish)

    @work(thread=True, group="aid")
    def find_aid(
        self,
        word: Word,
        asker: Asker,
        old: list[str],
        spanish: set[str],
        call: Call,
        asked: bool,
        wish: str,
    ) -> None:
        text = problem = ""
        try:
            with nullcontext() if asked else self.aid_turn:  # one at a time, others are waiting
                if not call.stopped:
                    pick = not is_claude(asker)
                    text = find(asker, word, old, spanish, call, pick=pick, wish=wish)
        except Exception as error:  # noqa: BLE001 - trouble here must not end the app
            problem = str(error) or type(error).__name__
        if not call.stopped:
            self.call_from_thread(self.got_aid, word, text, problem, call, asked)

    def got_aid(self, word: Word, text: str, problem: str, call: Call, asked: bool) -> None:
        if self.aids.get(word.es) is not call:
            return
        del self.aids[word.es]
        if text or not (problem or asked):  # it is not looked for again on its own
            now = datetime.now(UTC)
            self.services.db.add_memory_aid(word.es, language.current(), text, now)
        if not text and not problem:
            self.no_aids.add(word.es)
        if asked and not text:
            self.notify(problem or tr("Found no better memory aid."), severity="warning")
        self.aid_changed(word.es)

    def aid_changed(self, es: str) -> None:
        for screen in self.screen_stack:
            if isinstance(screen, PlaybackScreen):
                screen.aid_changed(es)

    def action_show_keys(self) -> None:
        self.push_screen(KeyList(self.screen))

    def check_action(self, action: str, parameters: tuple[object, ...]) -> bool | None:
        if action == "add_sentence":  # the same keys save the card there
            return not isinstance(self.screen, CardPreview)
        return super().check_action(action, parameters)

    def action_add_sentence(self) -> None:
        if not isinstance(self.screen, AddSentence):
            self.services.audio.claim()
            self.push_screen(AddSentence(self.services, self.study))

    def action_switch_language(self) -> None:
        """Lessons, words and cards are loaded in one language, so the app starts again."""
        others = [name for name in language.LANGUAGES if name != language.current()]
        file = language_file()
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(others[0], encoding="utf-8")
        self.exit(RESTART)

    def on_unmount(self) -> None:
        self.services.explainer.stop()
        for call in self.aids.values():
            call.stop()
        self.services.audio.close()


def use_exact_colours() -> None:
    """ssh does not pass on that the terminal has 24-bit colour, which nearly all have. With 256
    colours, cards and background would be the same blue. TEXTUAL_COLOR_SYSTEM=256 still works."""
    if os.environ.get("TERM", "") not in ("", "dumb", "linux"):
        os.environ.setdefault("COLORTERM", "truecolor")


def main() -> None:
    use_exact_colours()
    args = sys.argv[1:]
    try:
        config = load_config()
    except ValueError as error:
        raise SystemExit(f"Bad configuration: {error}") from error
    language.use(interface_language(config), REPO_DATA)
    write_example()
    if args == ["setup"]:
        from loro import setup

        setup.run()
        return
    if args not in ([], ["--no-mic"]):
        raise SystemExit("usage: loro [setup | --no-mic]")
    show_subjects(config.subject_pronouns)
    data = data_dir()
    if not (data / "voices" / f"{VOICE}.onnx.json").exists():
        raise SystemExit(tr("First run: uv run loro setup"))
    db = Database(data / "loro.db")
    services = Services(
        db,
        Audio(use_mic=not args),
        Tts(data / "voices", data / "tts"),
        config,
        data / "takes",
        Recordings(load_recordings(REPO_DATA, data / "recordings")),
        askers(config.providers),
        Explainer(config.explain_mistakes),
    )
    while LoroApp(services, load_units(REPO_DATA), load_words(REPO_DATA)).run() == RESTART:
        language.use(interface_language(config), REPO_DATA)
        services = replace(
            services,
            audio=Audio(use_mic=services.audio.use_mic),  # the app has closed the old one
            explainer=Explainer(services.explainer.on),
        )
    db.close()


if __name__ == "__main__":
    main()
