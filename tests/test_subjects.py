"""The subject pronouns that sentences leave out: shown in grey and said by the computer."""

import csv
from pathlib import Path

import pytest
from rich.text import Text
from test_screens import run, study, text

from loro.config import REPO_DATA
from loro.core import subjects
from loro.core.content import load_words
from loro.core.dictation import DICTATE
from loro.core.grading import grade
from loro.core.session import Question
from loro.core.subjects import both_ways, show_subjects, subject, with_subject
from loro.screens import theme
from loro.screens.answer import conjugation
from loro.screens.speaking import spoken

MARKED = f"bold {theme.YELLOW}"


@pytest.fixture(autouse=True)
def on(plain_sentences: None) -> None:
    show_subjects(True)


def test_the_pronoun_comes_where_it_belongs() -> None:
    assert with_subject("Tengo hambre.") == "Yo tengo hambre."
    assert with_subject("¿Tienes un minuto?") == "¿Tú tienes un minuto?"
    assert with_subject("¿Qué quieres beber?") == "¿Qué quieres beber tú?"
    assert with_subject("¿Qué comiste ayer?") == "¿Qué comiste tú ayer?"
    assert with_subject("¿El pan? Lo compro hoy.") == "¿El pan? Yo lo compro hoy."
    assert with_subject("El cielo es azul.") == "El cielo es azul."
    show_subjects(False)
    assert with_subject("Tengo hambre.") == "Tengo hambre."


def test_every_line_belongs_to_a_sentence() -> None:
    known = {w.example.es for w in load_words(REPO_DATA)}
    for path in REPO_DATA.glob("*_sentences.tsv"):
        with path.open(encoding="utf-8", newline="") as file:
            known |= {row["es"] for row in csv.DictReader(file, delimiter="\t")}
    rules = (REPO_DATA / "grammar.toml").read_text(encoding="utf-8")
    assert [es for es in subjects._load() if es not in known and f'"{es}"' not in rules] == []


def test_it_is_grey_and_part_of_what_is_said() -> None:
    shown = spoken(Text("Correct: Tengo hambre.", "red"), "Tengo hambre.")
    assert shown.plain == "Correct: Yo tengo hambre."
    assert [shown.plain[s.start : s.end] for s in shown.spans if s.style == theme.MUTED] == ["Yo "]


def test_the_computer_says_it(tmp_path: Path) -> None:
    async def script(pilot, _audio, _db) -> None:  # type: ignore[no-untyped-def]
        word = next(w for w in study(pilot).words if w.es == "el hombre")
        assert subject(word.example.es)
        await pilot.press("3", "enter", "enter", "x")
        await pilot.pause()
        assert pilot.app.services.tts.said[-1] == "Tú eres un buen hombre."
        assert "Tú eres un buen hombre." in text(pilot, "#reveal")

    run(tmp_path, script)


def test_it_is_right_with_and_without_it() -> None:
    assert both_ways("Tengo hambre.") == ["Tengo hambre.", "Yo tengo hambre."]
    assert both_ways("¿Tú vienes?") == ["¿Tú vienes?", "¿Vienes?"]  # written by a model
    assert both_ways("El cielo es azul.") == ["El cielo es azul."]
    word = next(w for w in load_words(REPO_DATA) if w.es == "el hombre")
    question = Question(word, 1, DICTATE, None, phrase=word.example)
    for typed in ("Tú eres un buen hombre", "Eres un buen hombre"):
        assert grade(question.nearest(typed), typed).correct


def test_the_right_form_is_marked_behind_it() -> None:
    wrong = []
    for word in (w for w in load_words(REPO_DATA) if w.verb):
        assert word.verb
        text = conjugation(word.verb)
        marked = [text.plain[s.start : s.end] for s in text.spans if s.style == MARKED]
        shown = [s for s in word.verb.sentences if not s.rule]
        for sentence, form in zip(shown, marked, strict=True):
            if form.lower() != sentence.form.lower():
                wrong.append((form, sentence.form))
    assert wrong == []
