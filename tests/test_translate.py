"""The translator, without ever calling Claude, and the cards made from its answers."""

import json
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from loro.config import REPO_DATA, Config
from loro.core import translate
from loro.core.content import load_units, load_words
from loro.core.db import Database
from loro.core.dictation import DICTATE
from loro.core.grammar import load_grammar
from loro.core.session import PRODUCE, RECOGNISE
from loro.core.study import Study
from loro.core.translate import ClaudeCode, Draft, TranslationError, to_draft

WORDS = load_words(REPO_DATA)
GRAMMAR = load_grammar(REPO_DATA, {w.es: w.verb for w in WORDS if w.verb})
GOOD = {
    "german": "Ich habe keine Zeit.",
    "english": "I don't have time.",
    "spanish": "No tengo tiempo.",
    "also": ["Yo no tengo tiempo.", "No tengo tiempo.", ""],
    "note": 'The \\"yo\\" form\n of tener.',
    "problem": "",
}
DRAFT = to_draft(GOOD)


class Clock:
    def __init__(self) -> None:
        self.now = datetime(2026, 12, 26, 12, tzinfo=UTC)

    def __call__(self) -> datetime:
        self.now += timedelta(seconds=5)
        return self.now


def fake_claude(
    monkeypatch: pytest.MonkeyPatch, stdout: str = "", code: int = 0, error: Exception | None = None
) -> list[dict]:
    calls = []

    def run(command: list[str], **options: object) -> subprocess.CompletedProcess:
        calls.append({"command": command, **options})
        if error:
            raise error
        return subprocess.CompletedProcess(command, code, stdout, "")

    monkeypatch.setattr(translate.subprocess, "run", run)
    return calls


def test_translates_with_claude_code(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = fake_claude(monkeypatch, json.dumps({"is_error": False, "structured_output": GOOD}))
    draft = ClaudeCode("sonnet").translate("  ich habe\nkeine zeit ")
    assert draft == Draft(
        "No tengo tiempo.",
        "Ich habe keine Zeit.",
        "I don't have time.",
        'The "yo" form of tener.',
        ("Yo no tengo tiempo.",),
    )
    (call,) = calls
    assert call["input"] == "ich habe keine zeit"  # not on the command line
    assert not any("zeit" in part for part in call["command"])
    tools = call["command"].index("--tools")
    assert call["command"][tools + 1] == ""


@pytest.mark.parametrize(
    ("stdout", "code", "error", "message"),
    [
        ("", 0, FileNotFoundError(), "not installed"),
        ("", 0, subprocess.TimeoutExpired("claude", 1), "too long"),
        ("", 1, None, "no answer"),
        ('{"is_error": true, "result": "Not logged in"}', 1, None, "Not logged in"),
        ('{"is_error": false, "result": "hi"}', 0, None, "unexpected form"),
        ("[]", 0, None, "no answer"),
    ],
)
def test_trouble_is_reported(
    monkeypatch: pytest.MonkeyPatch, stdout: str, code: int, error: Exception | None, message: str
) -> None:
    fake_claude(monkeypatch, stdout, code, error)
    with pytest.raises(TranslationError, match=message):
        ClaudeCode().translate("Hallo")


def test_bad_input_and_answers(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = fake_claude(monkeypatch)
    for text in (" ", "x" * 201):
        with pytest.raises(TranslationError):
            ClaudeCode().translate(text)
    assert calls == []
    with pytest.raises(TranslationError, match="Not German"):
        to_draft({**GOOD, "problem": "Not German."})
    with pytest.raises(TranslationError, match="incomplete"):
        to_draft({**GOOD, "spanish": ""})


@pytest.fixture
def study(tmp_path: Path) -> Study:
    db = Database(tmp_path / "loro.db")
    db.load_deck(WORDS)
    return Study(db, load_units(REPO_DATA), WORDS, Config(), GRAMMAR, Clock())


def test_a_sentence_becomes_a_typed_card_in_running_sessions(study: Study) -> None:
    session = study.review()
    first = session.next()
    assert first
    assert first.card is None  # a new word
    assert study.add_sentence(DRAFT)
    assert not study.add_sentence(DRAFT)
    q = session.next()
    assert q
    assert (q.word.es, q.kind, q.extra) == ("No tengo tiempo.", PRODUCE, False)
    assert session.answer(q, "yo no tengo tiempo", 0).rating == 3  # another right answer
    assert session.new_today() == 0  # not one of the new words
    result = session.answer(q, "yo no tener tiempo", 0)
    assert not result.correct
    (mistake,) = study.db.mistakes()
    assert mistake.expected == "Yo no tengo tiempo."  # the nearest one


def test_a_new_sentence_comes_before_waiting_words(study: Study) -> None:
    session = study.review()
    for _ in range(3):  # words whose typed question is still open
        q = session.next()
        assert q
        if q.kind == RECOGNISE:
            session.rate(q, 3, 0)
    study.add_sentence(DRAFT)
    q = session.next()
    assert q
    assert q.word.own


def test_sentences_survive_a_restart(study: Study) -> None:
    study.add_sentence(DRAFT)
    (saved,) = study.db.own_sentences()
    assert saved == study.sentences()[0]
    study.db.load_deck(WORDS + study.db.own_sentences())
    assert study.db.item_ids()[saved.es]
    kinds = [c.kind for c in study.db.cards((RECOGNISE, PRODUCE))]
    assert sorted(kinds) == [PRODUCE, RECOGNISE]
    assert study.db.example_of(study.db.item_ids()[saved.es]) is None


def test_deleted_sentences_are_not_asked(study: Study) -> None:
    study.add_sentence(DRAFT)
    session = study.review()
    q = session.next()
    assert q
    study.remove_sentence(study.sentences()[0])
    assert study.sentences() == study.db.own_sentences() == []
    q = session.next()
    assert q
    assert not q.word.own
    assert study.add_sentence(DRAFT)  # and back again
    q = session.next()
    assert q
    assert q.word.own


def test_long_sentences_are_not_dictated(study: Study) -> None:
    study.add_sentence(DRAFT)
    q = study.dictation().next()
    assert q
    assert (q.kind, q.expected) == (DICTATE, "No tengo tiempo.")
    study.remove_sentence(study.sentences()[0])
    study.add_sentence(Draft("uno dos tres cuatro cinco seis siete ocho nueve", "x", "x", ""))
    assert study.dictation().next() is None
