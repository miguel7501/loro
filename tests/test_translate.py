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
from loro.core.grammar import Exercise, Lesson, load_grammar
from loro.core.session import PRODUCE, RECOGNISE
from loro.core.study import Study
from loro.core.translate import ClaudeCode, Draft, TranslationError, to_draft
from loro.core.verbs import other_tenses
from loro.core.verbs import other_tenses
from loro.core.verbs import other_tenses
from loro.core.verbs import other_tenses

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
    draft = ClaudeCode("sonnet").translate("  ich habe\nkeine zeit ", ["la mesa"])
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
    prompt = call["command"][call["command"].index("--system-prompt") + 1]
    assert prompt.endswith("Known list: la mesa")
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
        ClaudeCode().translate("Hallo", [])


def test_bad_input_and_answers(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = fake_claude(monkeypatch)
    for text in (" ", "x" * 201):
        with pytest.raises(TranslationError):
            ClaudeCode().translate(text, [])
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
    assert session.counts()[2] == 0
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
    assert saved == study.added()[0]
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
    study.remove(study.added()[0])
    assert study.added() == study.db.own_sentences() == []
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
    study.remove(study.added()[0])
    study.add_sentence(Draft("uno dos tres cuatro cinco seis siete ocho nueve", "x", "x", ""))
    assert study.dictation().next() is None


APLAZAR = {
    "es": "aplazar",
    "pos": "verb",
    "gender": "",
    "de": "verschieben",
    "en": "to postpone",
    "note": "For appointments and trips.",
    "forms": ["aplazo", "aplazas", "aplaza", "aplazamos", "aplazáis", "aplazan"],
    "participle": "aplazado",
    "past": ["aplacé", "aplazaste", "aplazó", "aplazamos", "aplazasteis", "aplazaron"],
    "future": "aplazaré",
    "participle": "aplazado",
    "past": ["aplacé", "aplazaste", "aplazó", "aplazamos", "aplazasteis", "aplazaron"],
    "future": "aplazaré",
    "participle": "aplazado",
    "past": ["aplacé", "aplazaste", "aplazó", "aplazamos", "aplazasteis", "aplazaron"],
    "future": "aplazaré",
    "participle": "aplazado",
    "past": ["aplacé", "aplazaste", "aplazó", "aplazamos", "aplazasteis", "aplazaron"],
    "future": "aplazaré",
}
CITA = {
    "german": "Der Arzt verschiebt den Termin.",
    "english": "The doctor postpones the appointment.",
    "spanish": "El médico aplaza la cita.",
    "also": [],
    "note": "",
    "words": ["el médico", "aplazar", "la cita"],
    "new": [
        APLAZAR,
        {
            "es": "la cita",
            "pos": "noun",
            "gender": "f",
            "de": "der Termin",
            "en": "the date",
            "note": "Also a romantic date.",
            "forms": [],
        },
        {"es": "cosa", "pos": "noun"},  # incomplete, so it is left out
    ],
    "problem": "",
}


def names(words: list) -> list[str]:
    return [w.es for w in words]


def test_words_of_a_sentence_join_the_vocabulary(study: Study) -> None:
    draft = to_draft(CITA)
    known, new = study.words_of(draft)
    assert (names(known), names(new)) == (["el médico"], ["aplazar", "la cita"])
    assert study.new_words() == ([], len(WORDS))
    study.add_sentence(draft)
    met, others = study.new_words()
    assert met == ["el médico", "aplazar", "la cita"]
    assert others == len(WORDS) - 1
    session = study.review()
    session.add_new_words(3)
    assert session.coming(4) == [*met, "el hombre"]
    seen = []
    while len(seen) < 3:
        q = session.next()
        assert q
        if q.card is None:
            seen.append(q.word)
            session.rate(q, 3, 0)
        else:
            session.answer(q, q.word.es, 0)
    assert names(seen) == met
    assert study.new_words()[0] == []
    verb = seen[1].verb
    assert verb
    assert verb.is_regular
    assert seen[1].example.es == "El médico aplaza la cita."
    # A second sentence finds the words again
    again = study.words_of(to_draft({**CITA, "spanish": "La cita.", "new": []}))
    assert names(again[0]) == met


def test_own_words_survive_a_restart_and_go_with_their_sentence(study: Study) -> None:
    study.add_sentence(to_draft(CITA))
    saved = study.db.own_words()
    assert saved == [w for w in study.words if w.es in ("aplazar", "la cita")]
    assert saved[0].verb
    assert [v.forms[0] for v in saved[0].verb.others.values()] == [
        *("he aplazado", "aplacé", "aplazaba", "aplazaré")
    ]
    assert [v.forms[0] for v in saved[0].verb.others.values()] == [
        *("he aplazado", "aplacé", "aplazaba", "aplazaré")
    ]
    assert [v.forms[0] for v in saved[0].verb.others.values()] == [
        *("he aplazado", "aplacé", "aplazaba", "aplazaré")
    ]
    assert [v.forms[0] for v in saved[0].verb.others.values()] == [
        *("he aplazado", "aplacé", "aplazaba", "aplazaré")
    ]
    study.db.load_deck(WORDS + saved + study.db.own_sentences())
    assert study.met_words() == ["el médico", "aplazar", "la cita"]
    session = study.review()
    session.add_new_words(2)
    q = session.next()
    while q and q.word.es != "aplazar":
        if q.kind == RECOGNISE:
            session.rate(q, 3, 0)
        else:
            session.answer(q, q.word.es, 0)
        q = session.next()
    assert q
    session.rate(q, 3, 0)
    study.remove(study.added()[0])
    assert names(study.db.own_words()) == ["aplazar"]  # started, so it stays
    assert study.met_words() == []
    assert "la cita" not in names(study.words)


def test_strange_verb_forms_do_no_harm(study: Study) -> None:
    study.add_sentence(to_draft({**CITA, "new": [{**APLAZAR, "forms": ["aplazo", "aplazas"]}]}))
    (word,) = study.db.own_words()
    assert word.verb is None


def test_words_of_grammar_exercises_are_next(study: Study) -> None:
    session = study.grammar(rule="persons")
    step = session.next()
    assert isinstance(step, Lesson)
    session.learned(step)
    exercise = session.next()
    assert isinstance(exercise, Exercise)
    session.answer(exercise, "x", 0)
    met, _ = study.new_words()
    assert met[0] == exercise.sentence.verb
    assert study.review().coming(1) == [exercise.sentence.verb]


def test_words_are_found_behind_their_forms(study: Study) -> None:
    lexicon = study.lexicon()
    found = GRAMMAR.words_in(lexicon)
    assert found["Mi madre cocina bien."] == ["cocinar", "mi", "la madre", "bien"]
    assert found["¿Me dejas el coche?"] == ["dejar", "el coche"]
    profesor = lexicon.match("la profesora", "noun", "f")
    assert profesor
    assert profesor.es == "el profesor"
    assert lexicon.match("la médico", "noun", "f") is None


FUMAR = {
    "german": "rauchen",
    "english": "to smoke",
    "spanish": "fumar",
    "also": [],
    "note": "-ar.",
    "words": ["fumar"],
    "problem": "",
    "example": "Mi padre fuma.",
    "example_de": "Mein Vater raucht.",
    "example_en": "My father smokes.",
    "new": [
        {
            "es": "fumar",
            "pos": "verb",
            "gender": "",
            "de": "rauchen",
            "en": "to smoke",
            "note": "-ar.",
            "forms": ["fumo", "fumas", "fuma", "fumamos", "fumáis", "fuman"],
        }
    ],
}


def test_a_single_word_becomes_a_word_card(study: Study) -> None:
    session = study.review()
    assert "comes next" in study.add(to_draft(FUMAR))
    assert session.coming(1) == ["fumar"]
    word = study.find("fumar")
    assert word
    assert not word.own  # asked like every word, first for the meaning
    assert word.verb
    assert word.example.es == "Mi padre fuma."
    assert study.db.own_sentences() == []
    assert study.added() == [word]
    assert study.db.own_words() == [word]  # after a restart
    study.remove(word)
    assert study.find("fumar") is None
    assert study.added() == study.db.own_words() == study.db.wanted_words() == []
    assert "Added" in study.add(to_draft(FUMAR))  # and back again


def test_a_deck_word_is_only_moved_to_the_front(study: Study) -> None:
    count = len(study.words)
    raw = {**FUMAR, "spanish": "la llave", "words": ["la llave"], "new": []}
    assert study.add(to_draft(raw)) == "la llave comes next among your new words."
    assert study.met_words() == ["la llave"]
    assert len(study.words) == count
    assert study.added() == []


def test_a_word_stays_while_a_sentence_needs_it(study: Study) -> None:
    study.add(to_draft(FUMAR))
    study.add(to_draft({**GOOD, "spanish": "No fumo.", "words": ["fumar"]}))
    sentence = study.find("No fumo.")
    word = study.find("fumar")
    assert sentence
    assert word
    study.remove(sentence)
    assert study.find("fumar")  # added by itself
    study.add(to_draft({**GOOD, "spanish": "No fumo.", "words": ["fumar"]}))
    study.remove(word)
    assert study.find("fumar")
    assert [w.es for w in study.added()] == ["No fumo."]


def test_tenses_that_look_wrong_are_left_out(study: Study) -> None:
    broken = {**APLAZAR, "past": ["aplacé"], "future": ""}
    study.add_sentence(to_draft({**CITA, "new": [broken]}))
    verb = study.db.own_words()[0].verb
    assert verb
    assert list(verb.others) == ["perfect", "imperfect"]


def test_reflexive_verbs_get_their_pronoun_in_every_tense() -> None:
    past = ["vestí", "vestiste", "vistió", "vestimos", "vestisteis", "vistieron"]
    tenses = other_tenses("vestirse", "vestido", past, "vestiré")
    assert [forms[2] for forms in tenses.values()] == [
        *("se ha vestido", "se vistió", "se vestía", "se vestirá")
    ]


def test_tenses_that_look_wrong_are_left_out(study: Study) -> None:
    broken = {**APLAZAR, "past": ["aplacé"], "future": ""}
    study.add_sentence(to_draft({**CITA, "new": [broken]}))
    verb = study.db.own_words()[0].verb
    assert verb
    assert list(verb.others) == ["perfect", "imperfect"]


def test_reflexive_verbs_get_their_pronoun_in_every_tense() -> None:
    past = ["vestí", "vestiste", "vistió", "vestimos", "vestisteis", "vistieron"]
    tenses = other_tenses("vestirse", "vestido", past, "vestiré")
    assert [forms[2] for forms in tenses.values()] == [
        *("se ha vestido", "se vistió", "se vestía", "se vestirá")
    ]


def test_tenses_that_look_wrong_are_left_out(study: Study) -> None:
    broken = {**APLAZAR, "past": ["aplacé"], "future": ""}
    study.add_sentence(to_draft({**CITA, "new": [broken]}))
    verb = study.db.own_words()[0].verb
    assert verb
    assert list(verb.others) == ["perfect", "imperfect"]


def test_reflexive_verbs_get_their_pronoun_in_every_tense() -> None:
    past = ["vestí", "vestiste", "vistió", "vestimos", "vestisteis", "vistieron"]
    tenses = other_tenses("vestirse", "vestido", past, "vestiré")
    assert [forms[2] for forms in tenses.values()] == [
        *("se ha vestido", "se vistió", "se vestía", "se vestirá")
    ]


def test_tenses_that_look_wrong_are_left_out(study: Study) -> None:
    broken = {**APLAZAR, "past": ["aplacé"], "future": ""}
    study.add_sentence(to_draft({**CITA, "new": [broken]}))
    verb = study.db.own_words()[0].verb
    assert verb
    assert list(verb.others) == ["perfect", "imperfect"]


def test_reflexive_verbs_get_their_pronoun_in_every_tense() -> None:
    past = ["vestí", "vestiste", "vistió", "vestimos", "vestisteis", "vistieron"]
    tenses = other_tenses("vestirse", "vestido", past, "vestiré")
    assert [forms[2] for forms in tenses.values()] == [
        *("se ha vestido", "se vistió", "se vestía", "se vestirá")
    ]
