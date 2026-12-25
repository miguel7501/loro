"""Shared by the screens where the user types an answer."""

from rich.text import Text
from textual.binding import Binding

from loro.core.content import Word
from loro.core.grading import Grade, Result, diff
from loro.core.session import Question
from loro.core.translate import Draft
from loro.core.verbs import PEOPLE, Verb, find_form
from loro.screens import theme

VERDICTS = {
    Result.EXACT: "Right!",
    Result.ACCENT: "Almost: check the accent.",
    Result.SPELLING: "Spelling mistake.",
    Result.ARTICLE: "Right word, wrong or missing article.",
    Result.WRONG_WORD: "That is a different word.",
    Result.FORM: "Not the right verb form.",
    Result.PRONOUN: "Check the pronoun.",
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


def too_early(question: Question, advice: str) -> str:
    """A second line for the status if there were too few words to space them out."""
    if question.others is None:
        return ""
    return f"\nToo few words to wait longer: only {question.others} others since. {advice}"


PIECES = {"stem": theme.TEXT, "ending": theme.CYAN, "odd": f"bold {theme.ORANGE}"}


def forms_table(verb: Verb, only: int | None = None) -> Text:
    """The six forms with their endings and irregular parts in colour. One can be marked."""
    text = Text()
    for person, (who, german) in enumerate(PEOPLE):
        mark = "▶ " if person == only else "  "
        text.append(f"{mark}{who:<17}", theme.SPANISH if person == only else theme.MUTED)
        for piece, kind in verb.pieces(person):
            text.append(piece, PIECES[kind])
        text.append(" " * (16 - len(verb.forms[person])) + german + "\n", theme.MUTED)
    return text


def conjugation(verb: Verb, shown: str = "") -> Text:
    """Shown is an example that is on the card already."""
    regular = " · regular" if verb.is_regular else ""
    text = Text().append(f"\n\nPresent tense of {verb.infinitive}{regular}\n", theme.HEADING)
    if len(verb.forms) == len(PEOPLE):
        text.append_text(forms_table(verb)).append("  ")
        text.append("ending", PIECES["ending"])
        if any(kind == "odd" for i in range(len(PEOPLE)) for _, kind in verb.pieces(i)):
            text.append(" · ", theme.MUTED).append("irregular", PIECES["odd"])
        text.append("\n")
    for title, paragraph in verb.explanation():
        text.append(f"\n{title}\n", theme.HEADING).append(f"{paragraph}\n", theme.TEXT)
    sentences = [s for s in verb.sentences if s.phrase.es != shown]
    if sentences:
        text.append("\nExamples\n", theme.HEADING)
    for sentence in sentences:
        found = find_form(sentence.phrase.es, [sentence.form])
        assert found
        _, start, end = found
        es = Text(f"{sentence.phrase.es}\n", theme.EXAMPLE)
        es.stylize(f"bold {theme.YELLOW}", start, end)
        text.append_text(es).append(f"{sentence.phrase.gloss}\n", theme.MUTED)
    return text


def details(word: Word, *, voices: bool = False, keys: bool = True) -> Text:
    """The explanation and the example, for a verb also how it is conjugated. The screen must
    bind x to play the example, or leave out the keys."""
    ex = word.example
    hint = "x plays it, X at another speed" + (", then v other voices" if voices else "")
    hint = f"   ({hint})" if keys else ""
    text = theme.lines(
        (f"\n{word.note}" if word.note else "", ""),
        ("" if word.own else f"\n{ex.es}{hint}", theme.EXAMPLE),
        ("" if word.own else f"{ex.de}\n{ex.en}", theme.MUTED),
    )
    return text.append_text(conjugation(word.verb, ex.es)) if word.verb else text


def sentence_text(es: str, de: str, en: str, note: str, also: tuple[str, ...]) -> Text:
    text = theme.lines((es, theme.SPANISH), (f"{de}\n{en}", theme.TEXT), (f"\n{note}", ""))
    if also:
        text.append("\n\nAlso right\n", theme.HEADING).append("\n".join(also), theme.MUTED)
    return text


def draft_text(d: Draft) -> Text:
    """A new card, before it is saved."""
    text = sentence_text(d.es, d.de, d.en, d.note, () if d.example else d.also)
    if d.example:
        for w in d.new:
            if w.forms:
                text.append(f"\n\n{', '.join(w.forms)}", theme.CYAN)
        text.append(f"\n\n{d.example.es}\n", theme.EXAMPLE).append(d.example.gloss, theme.MUTED)
    return text
