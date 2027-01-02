"""Earlier cards: to read, hear, practise or ask about again. Nothing is answered twice."""

from dataclasses import dataclass
from typing import ClassVar

from rich.text import Text
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical
from textual.widgets import Header

from loro.core.ask import Talk
from loro.core.content import Phrase, Word
from loro.core.language import tr
from loro.screens.ask import Card
from loro.screens.key_bar import KeyBar
from loro.screens.keys import CLOSE_KEYS
from loro.screens.listen_repeat import ListenRepeat
from loro.screens.playback import PlaybackScreen
from loro.screens.speaking import spoken
from loro.screens.static import Static
from loro.services import Services


@dataclass
class Past:
    title: str
    prompt: str
    text: Text
    word: Word | None  # whose details follow the text
    result: tuple[str, str]  # what the status said, and its tone
    says: tuple[str, ...]
    example: str
    practise: Phrase | None
    card: Card | None
    talk: Talk | None


class PastCard(PlaybackScreen):
    BINDINGS: ClassVar = [
        Binding("enter,n,l,right", "next", "forward"),
        Binding("p,space", "play", "play", key_display="p/P"),
        Binding("P", "play_other", "play, other speed", show=False),
        Binding("x", "example", "example", key_display="x/X"),
        Binding("X", "example_other", "example, other speed", show=False),
        Binding("s", "practise", "say it"),
        Binding("t", "next_tense(1)", "tense", key_display="t/T"),
        Binding("T", "next_tense(-1)", "previous tense", show=False),
        *CLOSE_KEYS,
    ]
    CSS = """
    PastCard { align: center middle; }
    #card { width: 84; }
    #prompt { text-style: bold; color: $foreground; margin-bottom: 1; }
    #reveal { min-height: 4; }
    #status { margin-top: 1; height: 2; }
    """

    def __init__(self, services: Services, cards: list[Past]) -> None:
        super().__init__(services)
        self.cards, self.index = cards, len(cards) - 1

    @property
    def past(self) -> Past:
        return self.cards[self.index]

    def compose(self) -> ComposeResult:
        yield Header()
        with Vertical(id="card"):
            yield Static(id="prompt", markup=False)
            yield Static(id="reveal", markup=False)
            yield Static(id="status", markup=False)
        yield KeyBar()

    def on_mount(self) -> None:
        self.show()

    def check_action(self, action: str, parameters: tuple[object, ...]) -> bool | None:
        return {
            "back": self.index > 0,
            "example": bool(self.past.example),
            "example_other": bool(self.past.example),
            "practise": self.past.practise is not None,
        }.get(action, super().check_action(action, parameters))

    def show(self) -> None:
        past, card = self.past, self.query_one("#card")
        self.talk = past.talk
        card.border_title = past.title
        ago = len(self.cards) - self.index
        card.border_subtitle = tr("{ago} cards back", ago=ago) if ago > 1 else tr("1 card back")
        prompt = self.query_one("#prompt", Static)
        es = past.says[0]
        asked = past.prompt.startswith(es)  # and not its translation
        prompt.update(spoken(Text(past.prompt), es) if asked else past.prompt)
        prompt.display = bool(past.prompt)
        text = past.text.copy()
        if past.word:
            text.append_text(self.details(past.word))
        self.reveal(text)
        words, tone = past.result
        self.status(tr("{words}\nl goes forward, q back to where you were.", words=words), tone)
        self.refresh_bindings()
        self.scroll_to_top()

    def go(self, step: int) -> None:
        self.past.talk = self.talk
        self.services.audio.claim()
        self.index += step
        self.show()

    def action_back(self) -> None:
        self.go(-1)

    def action_next(self) -> None:
        if self.index + 1 < len(self.cards):
            self.go(1)
        else:
            self.action_leave()

    def action_leave(self) -> None:
        self.past.talk = self.talk
        super().action_leave()

    def card(self) -> Card | None:
        return self.past.card

    def action_practise(self) -> None:
        assert self.past.practise
        items = self.services.db.items_for([self.past.practise])
        self.app.push_screen(ListenRepeat(self.services, items))

    def action_play(self) -> None:
        self.say_texts(*self.past.says)

    def action_play_other(self) -> None:
        self.say_texts(*self.past.says, other=True)

    def action_example(self) -> None:
        self.say_example(self.past.example)

    def action_example_other(self) -> None:
        self.say_example(self.past.example, other=True)
