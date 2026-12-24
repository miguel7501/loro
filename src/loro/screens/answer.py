"""Shared by the screens where the user types an answer."""

from rich.text import Text
from textual.binding import Binding

from loro.core.content import Word
from loro.core.grading import Grade, Result, diff
from loro.screens import theme

VERDICTS = {
    Result.EXACT: "Right!",
    Result.ACCENT: "Almost: check the accent.",
    Result.SPELLING: "Spelling mistake.",
    Result.ARTICLE: "Right word, wrong or missing article.",
    Result.WRONG_WORD: "That is a different word.",
}

# For screens with an action_type that inserts a letter
LETTER_KEYS: list[Binding] = [
    Binding("alt+n", "type('ñ')", "ñ", priority=True),
    Binding("alt+question_mark", "type('¿')", "¿", priority=True),
    Binding("alt+exclamation_mark", "type('¡')", "¡", priority=True),
]


def _marked(label: str, pieces: list[tuple[str, bool]], wrong: str) -> Text:
    text = Text().append(label, theme.MUTED)
    for piece, same in pieces:
        # A space in colour is invisible, so a missing or extra one gets a sign
        text.append(piece if same else piece.replace(" ", "␣"), theme.TEXT if same else wrong)
    return text


def comparison(expected: str, typed: str, result: Result) -> Text:
    """What was typed, unless it was right or empty, above the correct text."""
    if result is Result.EXACT or not typed.strip():
        return Text().append("Correct: ", theme.MUTED).append(expected, theme.RIGHT)
    want, got = diff(expected, typed)
    return (
        _marked("You:     ", got, theme.WRONG)
        .append("\n")
        .append_text(_marked("Correct: ", want, theme.RIGHT))
    )


def verdict(grade: Grade, typed: str) -> tuple[str, str]:
    """(text, tone)"""
    if not typed.strip():
        return "No problem, it will come back.", "bad"
    tone = "good" if grade.result is Result.EXACT else "" if grade.correct else "bad"
    return VERDICTS[grade.result], tone


def details(word: Word) -> Text:
    """The explanation and the example. The screen must bind x to play it."""
    ex = word.example
    return theme.lines(
        (f"\n{word.note}" if word.note else "", ""),
        (f"\n{ex.es}   (x plays it)", theme.EXAMPLE),
        (f"{ex.de}\n{ex.en}", theme.MUTED),
    )
