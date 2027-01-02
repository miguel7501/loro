"""Shared by the screens where the user types an answer."""

import re
from collections.abc import Collection, Mapping, Sequence
from textwrap import wrap

from rich.style import Style
from rich.text import Text

from loro.core.content import Phrase, Word
from loro.core.grading import Grade, Result, diff
from loro.core.language import later, tr
from loro.core.session import Question
from loro.core.subjects import subject
from loro.core.translate import Draft
from loro.core.verbs import PEOPLE, PRESENT, PRONOUNS, TENSES, Sentence, Verb, find_form
from loro.screens import theme
from loro.screens.columns import NARROW
from loro.screens.speaking import spoken
from loro.screens.static import SAID, says

VERDICTS = {
    Result.EXACT: later("Right!"),
    Result.ACCENT: later("Almost: check the accent."),
    Result.SPELLING: later("Spelling mistake."),
    Result.ARTICLE: later("Right word, wrong or missing article."),
    Result.WRONG_WORD: later("That is a different word."),
    Result.FORM: later("Not the right verb form."),
    Result.AGREEMENT: later("Right word, wrong ending."),
    Result.SMALL_WORD: later("Check the small words."),
    Result.SYNONYM: later("Almost: another verb is meant."),
}

TO_CHECK = {  # if there is more than one mistake
    Result.WRONG_WORD: later("the words"),
    Result.SMALL_WORD: later("the small words"),
    Result.FORM: later("the verb form"),
    Result.ARTICLE: later("the article"),
    Result.AGREEMENT: later("the endings"),
    Result.SPELLING: later("the spelling"),
    Result.ACCENT: later("the accents"),
    Result.SYNONYM: later("the verb"),
}
EXPLAINED_LINES = 3


def _marked(label: str, pieces: list[tuple[str, bool]], wrong: str) -> Text:
    text = Text().append(label, theme.MUTED)
    for piece, same in pieces:
        # A space in colour is invisible, so a missing or extra one gets a sign
        text.append(piece if same else piece.replace(" ", "␣"), theme.TEXT if same else wrong)
    return text


def comparison(expected: str, typed: str, result: Result) -> Text:
    """What was typed, unless it was right or empty, above the correct text."""
    if result is Result.EXACT or not typed.strip():
        right = Text().append(tr("Correct: "), theme.MUTED).append(expected, theme.RIGHT)
        return spoken(right, expected)
    want, got = diff(expected, typed)
    return (
        _marked(tr("You:     "), got, theme.WRONG)
        .append("\n")
        .append_text(spoken(_marked(tr("Correct: "), want, theme.RIGHT), expected))
    )


def explanation(text: str, room: int, style: str) -> Text:
    """Always as high, with a bar at the left. The lines are fixed, as the columns of a card would
    break them somewhere else. What does not fit is left out, by whole sentences if possible."""
    width = max(10, min(NARROW, room) - 2)
    while len(lines := wrap(text, width)) > EXPLAINED_LINES:
        shorter = re.match(r"(.*[.!?][\"”]?) ", text.rstrip())
        if shorter is None:
            lines = wrap(text, width, max_lines=EXPLAINED_LINES, placeholder=" …")
            break
        text = shorter[1]
    shown = Text()
    for line in [*lines, *[""] * (EXPLAINED_LINES - len(lines))]:
        shown.append("\n").append("│ ", theme.MUTED).append(line, style)
    return shown


def verdict(grade: Grade, typed: str) -> tuple[str, str]:
    """(text, tone)"""
    if not typed.strip():
        return tr("No problem, it will come back."), "bad"
    tone = "good" if grade.result is Result.EXACT else "" if grade.correct else "bad"
    if grade.also:
        *first, last = (tr(TO_CHECK[r]) for r in (grade.result, *grade.also))
        return tr("Not quite: check {first} and {last}.", first=", ".join(first), last=last), tone
    return tr(VERDICTS[grade.result]), tone


def subject_late(right: str) -> str:
    return tr("After a question word, the subject comes after the verb: {right}", right=right)


def too_early(question: Question, advice: str) -> str:
    """A second line for the status if there were too few words to space them out."""
    if question.others is None:
        return ""
    return tr(
        "\nToo few words to wait longer: only {others} others since. {advice}",
        others=question.others,
        advice=advice,
    )


PIECES = {"stem": theme.TEXT, "ending": theme.CYAN, "odd": f"bold {theme.ORANGE}"}


def forms_table(verb: Verb, only: int | None = None) -> Text:
    """The six forms with their endings and irregular parts in colour. One can be marked. A click on
    a line says it, with the first of its pronouns."""
    text = Text()
    longest = max(map(len, verb.forms))
    for person, (who, german) in enumerate(PEOPLE):
        mark = "▶ " if person == only else "  "
        pronoun, start = PRONOUNS[person][0], len(text)
        text.append(f"{mark}{who:<17}", theme.SPANISH if person == only else theme.MUTED)
        form = len(text)
        for piece, kind in verb.pieces(person):
            text.append(piece, PIECES[kind])
        said = Style(meta={SAID: True})
        text.stylize(said, start + len(mark), start + len(mark) + len(pronoun))
        text.stylize(said, form)
        if longest < 16:  # otherwise there is no room, and the present shows it
            text.append(" " * (longest + 2 - len(verb.forms[person])) + german, theme.MUTED)
        action = f"screen.say_text({f'{pronoun} {verb.forms[person]}'!r})"
        text.stylize(says(action), start)
        text.append("\n")
    return text


def phrase_text(phrase: Phrase, keys: str = "") -> Text:
    """An example with its translation below. Keys: those that play it next."""
    text = Text().append(phrase.es, theme.EXAMPLE)
    if keys:
        text.append(f"   ◀ {keys}", f"bold {theme.ORANGE}")
    text.append(f"\n{phrase.gloss}", theme.MUTED)
    return spoken(text, phrase.es).append("\n")


def _more_sentences(verb: Verb, shown: str) -> list[Sentence]:
    return [s for s in verb.sentences if s.phrase.es != shown and not s.rule]


def _tables(word: Word, tenses: Sequence[str], opened: Collection[str]) -> list[Verb]:
    """The tenses whose forms and sentences are shown."""
    if word.verb is None:
        return []
    if len(tenses) == 1 or not word.verb.others:
        return [word.verb]
    return [table for t in tenses if t in opened and (table := word.verb.of(t))]


def examples(
    word: Word, tenses: Sequence[str] = (PRESENT,), opened: Collection[str] = (PRESENT,)
) -> list[str]:
    """The Spanish of all examples that details() shows, in the same order."""
    own = word.example.es
    found = [] if word.own else [own]
    for table in _tables(word, tenses, opened):
        found += [s.phrase.es for s in _more_sentences(table, own)]
    return list(dict.fromkeys(found))


def conjugation(
    verb: Verb,
    shown: str = "",
    first: Text | None = None,
    hint: str = "",
    keys: Mapping[str, str] | None = None,
) -> Text:
    """Shown is the example of the word, and first how it is shown, if it belongs in here. The hint
    follows the heading of the examples, and keys has those that play a sentence next."""
    regular = tr(" · regular") if verb.is_regular else ""
    text = Text().append(
        tr(
            "\n\nPresent tense of {infinitive}{regular}\n",
            infinitive=verb.infinitive,
            regular=regular,
        ),
        theme.HEADING,
    )
    if len(verb.forms) == len(PEOPLE):
        text.append_text(forms_table(verb)).append("  ")
        text.append(tr("ending"), PIECES["ending"])
        if any(kind == "odd" for i in range(len(PEOPLE)) for _, kind in verb.pieces(i)):
            text.append(" · ", theme.MUTED).append(tr("irregular"), PIECES["odd"])
        text.append("\n")
    for title, paragraph in verb.explanation():
        text.append(f"\n{title}\n", theme.HEADING).append(f"{paragraph}\n", theme.TEXT)
    sentences = _more_sentences(verb, shown)
    if sentences or first:
        heading = tr("\nExamples\n")
        text.append(heading[:-1], theme.HEADING).append(f"{hint}\n", theme.MUTED)
    if first:
        text.append_text(first)
    for sentence in sentences:
        found = find_form(sentence.phrase.es, [sentence.form])
        assert found
        _, start, end = found
        line = phrase_text(sentence.phrase, (keys or {}).get(sentence.phrase.es, ""))
        if (left_out := subject(sentence.phrase.es)) and start >= left_out.at:
            start, end = start + len(left_out.text), end + len(left_out.text)
        line.stylize(f"bold {theme.YELLOW}", start, end)
        text.append_text(line)
    return text


def _fold(verb: Verb, opened: bool) -> Text:
    """The line that opens and closes a tense with the mouse."""
    text = Text("▾ " if opened else "▸ ", theme.ORANGE)
    text.append(tr(TENSES[verb.tense]), theme.HEADING)
    if not opened:
        text.append(f" · {verb.forms[0]}", theme.TEXT)
    if verb.is_irregular:
        text.append(" · ", theme.MUTED).append(tr("irregular"), theme.WRONG)
    elif verb.is_regular:
        text.append(tr(" · regular"), theme.MUTED)
    text.stylize(Style(meta={"@click": f"screen.fold({verb.tense!r})"}))
    return text


def tense_tables(
    verb: Verb,
    shown: str,
    first: Text | None,
    tenses: Sequence[str],
    opened: Collection[str],
    hint: str = "",
    keys: Mapping[str, str] | None = None,
) -> Text:
    """Each tense can be folded. The example of the word is in the first one that is open, and so is
    the hint."""
    text = Text("\n")
    for tense in tenses:
        table = verb.of(tense)
        if table is None:
            continue
        text.append("\n").append_text(_fold(table, tense in opened))
        if tense in opened:
            body = conjugation(table, shown, first, hint, keys)
            first, hint = None, ""
            body = body[body.plain.index("\n", 2) :]  # without its heading
            body.rstrip()
            text.append_text(body).append("\n")
    return text


def details(
    word: Word,
    *,
    voices: bool = False,
    keys: bool = True,
    tenses: Sequence[str] = (PRESENT,),
    opened: Collection[str] = (PRESENT,),
    aid: Text | None = None,
    upcoming: tuple[str, str] | None = None,
) -> Text:
    """The explanation, the memory aid and the example, for a verb also how it is conjugated. The
    screen must bind x and X to play the examples, or leave out the keys. Upcoming: what each of
    them plays next if there are several, at first the first one."""
    ex = word.example
    several = examples(word, tenses, opened)
    marks: dict[str, str] = {}
    if len(several) > 1:
        hint = tr("x plays the next, X at another speed")
        if keys:
            for key, es in zip("xX", upcoming or (several[0], several[0]), strict=True):
                marks[es] = f"{marks[es]}/{key}" if es in marks else key
    else:
        hint = tr("x plays it, X at another speed")
    hint += tr(", then v other voices") if voices else ""
    hint = f"   ({hint})" if keys else ""
    text = Text(f"\n{word.note}" if word.note else "")
    if aid:
        text.append("\n\n" if word.note else "\n").append_text(aid)
    tabled = word.verb is not None and any(word.verb.of(t) for t in tenses if t in opened)
    first = None
    if tabled and not word.own:  # among the others, which saves space
        if len(several) > 1:
            first = phrase_text(ex, marks.get(ex.es, ""))
        else:
            line = Text(f"{ex.es}{hint}", theme.EXAMPLE).append(f"\n{ex.gloss}", theme.MUTED)
            first = spoken(line, ex.es).append("\n")
            hint = ""
    elif not word.own:
        shown = theme.lines((f"{ex.es}{hint}", theme.EXAMPLE), (f"{ex.de}\n{ex.en}", theme.MUTED))
        text.append("\n\n" if text else "\n").append_text(spoken(shown, ex.es))
    if word.verb is None:
        return text
    if len(tenses) == 1 or not word.verb.others:
        return text.append_text(conjugation(word.verb, ex.es, first, hint, marks))
    return text.append_text(tense_tables(word.verb, ex.es, first, tenses, opened, hint, marks))


def sentence_text(es: str, de: str, en: str, note: str, also: tuple[str, ...]) -> Text:
    text = spoken(theme.lines((es, theme.SPANISH), (f"{de}\n{en}", theme.TEXT)), es)
    if note:
        text.append(f"\n\n{note}")
    if also:
        text.append(tr("\n\nAlso right\n"), theme.HEADING)
        text.append_text(Text("\n").join(spoken(Text(a, theme.MUTED), a) for a in also))
    return text


def draft_text(d: Draft) -> Text:
    """A new card, before it is saved."""
    text = sentence_text(d.es, d.de, d.en, d.note, () if d.example else d.also)
    if d.example:
        for w in d.new:
            if w.forms:
                text.append(f"\n\n{', '.join(w.forms)}", theme.CYAN)
        text.append("\n\n").append_text(phrase_text(d.example))
        text.rstrip()
    return text
