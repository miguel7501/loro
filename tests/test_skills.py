"""What a mistake is about, and what is practised because of it."""

import random
from pathlib import Path

import pytest

from loro.config import REPO_DATA, Config
from loro.core import language
from loro.core.ask import changed_kinds, split_answer, system_prompt
from loro.core.content import Phrase, load_units, load_words
from loro.core.db import Database, SavedError
from loro.core.dictation import DICTATE, DictationSession
from loro.core.grading import Result, classify
from loro.core.grammar import (
    TRANSLATE,
    Aim,
    Exercise,
    GrammarSession,
    check,
    load_grammar,
    make,
    reason,
)
from loro.core.session import PRODUCE, DrillSession, Question
from loro.core.skills import Skill, skill_of
from loro.core.study import Study
from loro.core.translate import Draft, NewWord
from loro.core.vocabulary import judge_words
from loro.screens.answer import verdict

VIAJAMOS = Draft("Nosotros viajamos a Japón.", "Wir reisen nach Japan.", "We travel.", "")


@pytest.fixture
def study(tmp_path: Path) -> Study:
    words = load_words(REPO_DATA)
    grammar = load_grammar(REPO_DATA, {w.es: w.verb for w in words if w.verb})
    db = Database(tmp_path / "loro.db")
    db.load_deck(words)
    return Study(db, load_units(REPO_DATA), words, Config(), grammar, rng=random.Random(1))


def ask(study: Study, es: str, sentence: str = "", kind: str = PRODUCE) -> Question:
    word = study.find(es)
    assert word
    phrase = Phrase(sentence, "", "") if sentence else None
    return Question(word, study.db.item_ids()[es], kind, None, phrase=phrase)


@pytest.mark.parametrize(
    ("right", "typed", "word", "result"),
    [
        ("Nosotros viajamos a Japón.", "Nosotros viajáis a Japón", "viajar", Result.FORM),
        ("Nosotros viajamos a Japón.", "Nosotros viajar a Japón", "viajar", Result.FORM),
        ("Nosotros viajamos a Japón.", "Nosotros viajemos a Japón", "viajar", Result.FORM),
        ("Nosotros viajamos a Japón.", "Nosotros vaijamos a Japón", "viajar", Result.SPELLING),
        ("Nosotros viajamos a Japón.", "Nosotros vivimos a Japón", "viajar", Result.WRONG_WORD),
        ("Nosotros viajamos a Japón.", "Nosotros viajamos de Japón", "a", Result.SMALL_WORD),
        ("Yo bailo en casa.", "Yo bailos en casa", "bailar", Result.FORM),  # no such form
        ("Yo bailo en casa.", "Yo bailoo en casa", "bailar", Result.SPELLING),
        ("Nosotros viajamos a Japón.", "Nosotros viajams a Japón", "viajar", Result.SPELLING),
        ("Tengo tiempo.", "Teno tiempo", "tener", Result.FORM),  # as if it were regular
        ("Busco a Ana.", "Busco Ana", "a", Result.SMALL_WORD),
        ("Busco un hotel.", "Busco a un hotel", "a", Result.SMALL_WORD),
        ("Las casas son bonitas.", "Las casas son bonita", "bonito", Result.AGREEMENT),
        ("Las casas son bonitas.", "Las casa son bonitas", "la casa", Result.AGREEMENT),
        ("El problema es grande.", "La problema es grande", "el problema", Result.ARTICLE),
        ("Él está en casa.", "Él esta en casa", "estar", Result.ACCENT),
    ],
)
def test_what_went_wrong(study: Study, right: str, typed: str, word: str, result: Result) -> None:
    wrong = {es: r for es, r in judge_words(right, typed, study.lexicon(), {}).items() if es}
    assert {es: r for es, r in wrong.items() if r is not Result.EXACT} == {word: result}


def test_a_small_word_and_a_typo_are_two_mistakes(study: Study) -> None:
    """The user typed el for le, and the misspelled verb hid it."""
    session = study.grammar(aims=[Aim("escuchar", rule="object")])
    rule = next(r for r in study.grammar_data.rules if r.id == "object")
    pool = study.grammar_data.pool(rule)
    ours = next(s for s in pool if s.phrase.es == "No lo escuchas.")
    verb = study.grammar_data.verbs["escuchar"]
    exercise = make(rule, TRANSLATE, ours, verb, random.Random(1), ())
    session.next()
    grade = session.answer(exercise, "Tú no el esuchas", 0)
    assert (grade.result, grade.also) == (Result.SMALL_WORD, (Result.SPELLING,))
    assert verdict(grade, "x y")[0] == "Not quite: check the small words and the spelling."
    assert {m.category for m in study.db.mistakes()} == {"small_word", "spelling"}
    verbs = study.grammar_data.verbs
    assert "El means the" in reason(exercise, "Tú no el esuchas", verbs)
    for typed, result in (
        ("No lo esuchas", Result.SPELLING),
        ("No el escuchas", Result.SMALL_WORD),
        ("No el escuchan", Result.FORM),  # another form of the verb is no typo
    ):
        assert check(exercise, typed, verbs, strict=False).result is result, typed


@pytest.mark.parametrize(
    ("typed", "result", "also"),
    [
        ("Vivimos de Madrid", Result.SMALL_WORD, ()),
        ("Vivmos de Madrid", Result.SMALL_WORD, (Result.SPELLING,)),
        ("Vivmos en Madrid", Result.SPELLING, ()),
        ("Vivo de Madrid", Result.SMALL_WORD, (Result.FORM,)),
    ],
)
def test_a_sentence_is_named_after_its_words(
    study: Study, typed: str, result: Result, also: tuple[Result, ...]
) -> None:
    study.add_sentence(Draft("Vivimos en Madrid.", "Wir wohnen in Madrid.", "We live there.", ""))
    session = study.drill([study.db.item_ids()["Vivimos en Madrid."]])
    question = session.next()
    assert question
    grade = session.answer(question, typed, 0)
    assert (grade.result, grade.also, grade.rating) == (result, also, 1)


def test_swapped_letters_are_a_spelling_mistake() -> None:
    assert classify("viajar", "vaijar") is classify("viajar", "vajiar") is Result.SPELLING
    assert classify("poco", "copo") is classify("sol", "los") is Result.WRONG_WORD


def test_another_word_in_dictation_was_misheard() -> None:
    assert skill_of(DICTATE, "wrong_word") is skill_of(DICTATE, "small_word") is Skill.HEARING
    assert skill_of(DICTATE, "form") is Skill.CONJUGATION
    assert skill_of(PRODUCE, "wrong_word") is Skill.MEANING


def test_a_wrong_form_is_practised_as_a_form(study: Study) -> None:
    study.add_sentence(VIAJAMOS)
    es = VIAJAMOS.es
    session = study.drill([study.db.item_ids()[es]])
    question = session.next()
    assert question
    grade = session.answer(question, "Nosotros viajáis a Japón", 0)
    assert (grade.result, grade.rating) == (Result.FORM, 1)
    (mistake,) = study.db.mistakes()
    assert (mistake.es, mistake.details) == ("viajar", (("present", 3, ""),))
    assert study.db.item_ids()["viajar"] not in study.db.recent_mistakes(8)

    practice = study.fix([mistake])
    assert isinstance(practice, GrammarSession)
    for typed in ("Viajo", None):  # the first answer is wrong, so it comes again
        exercise = practice.next()
        assert isinstance(exercise, Exercise)
        assert (exercise.sentence.verb, exercise.person) == ("viajar", 3)
        assert "viajamos" in exercise.expected.lower()
        assert practice.progress() == "1 to go"
        practice.answer(exercise, typed or exercise.expected, 0)
    assert practice.next() is None
    study.db.conn.execute("DELETE FROM error WHERE source = 'grammar'")
    assert not study.db.mistakes()[0].fixed
    again = study.fix(study.db.mistakes())
    exercise = again.next()
    assert isinstance(again, GrammarSession)
    assert isinstance(exercise, Exercise)
    again.answer(exercise, exercise.expected, 0)
    assert study.db.mistakes()[0].fixed


def test_every_form_of_every_verb_can_be_asked(study: Study) -> None:
    details = NewWord("fumar", "verb", "", "rauchen", "to smoke", "", forms=(
        "fumo", "fumas", "fuma", "fumamos", "fumáis", "fuman"))  # fmt: skip
    study.add(
        Draft("fumar", "rauchen", "to smoke", "", new=(details,), example=Phrase("Fumo.", "", ""))
    )
    for word in study.words:
        if not word.verb:
            continue
        for tense in ("present", *word.verb.others):
            table = word.verb.of(tense)
            assert table
            person = random.Random(word.es + tense).randrange(len(table.forms))
            practice = study.grammar(aims=[Aim(word.es, tense, person)])
            exercise = practice.next()
            assert isinstance(exercise, Exercise)
            assert table.forms[person] in exercise.phrase.es.lower(), (word.es, tense)
            assert practice.answer(exercise, exercise.expected, 0).correct


def test_other_skills_have_their_own_practice(study: Study) -> None:
    ids, now = study.db.item_ids(), study._clock()

    def practice(source: str, result: Result, es: str, detail: dict | None = None) -> object:
        study.db.conn.execute("DELETE FROM error")
        study.db.add_error(now, source, result, ids[es], es, "x", detail)
        return study.fix(study.db.mistakes())

    assert isinstance(practice(PRODUCE, Result.WRONG_WORD, "bueno"), DrillSession)
    assert isinstance(practice(DICTATE, Result.SPELLING, "bueno"), DrillSession)
    assert isinstance(practice(DICTATE, Result.WRONG_WORD, "bueno"), DictationSession)
    assert isinstance(practice(PRODUCE, Result.AGREEMENT, "bueno"), DictationSession)
    assert isinstance(practice(PRODUCE, Result.SMALL_WORD, "en"), DictationSession)
    rule = practice("grammar", Result.SMALL_WORD, "buscar", {"rule": "personal-a"})
    assert isinstance(rule, GrammarSession)
    exercise = rule.next()
    assert isinstance(exercise, Exercise)
    assert (exercise.rule.id, exercise.sentence.verb) == ("personal-a", "buscar")


def test_old_mistakes_are_sorted_once(study: Study) -> None:
    study.add_sentence(VIAJAMOS)
    es, ids = VIAJAMOS.es, study.db.item_ids()
    for word, category, right, typed in (
        (es, "spelling", es, "Nosotros viajáis a Japón"),
        ("viajar", "wrong_word", "viajar", "vaijar"),
        ("bueno", "wrong_word", "bueno", "bien"),
    ):
        study.db.add_error(study._clock(), PRODUCE, category, ids[word], right, typed)
    study.db.conn.execute("UPDATE error SET detail_json = NULL")
    study.sort_errors()
    assert {(m.es, m.category) for m in study.db.mistakes()} == {
        ("viajar", "form"),
        ("viajar", "spelling"),
        ("bueno", "wrong_word"),
    }
    assert study.db.unsorted_errors() == []


def test_the_learner_can_say_what_a_mistake_is_about(study: Study) -> None:
    study.add_sentence(VIAJAMOS)
    ids, now, es = study.db.item_ids(), study._clock(), VIAJAMOS.es
    number = study.db.add_error(now, PRODUCE, "spelling", ids[es], es, "Nosotros vijmoas a Japón")
    assert study.change_kind(number, Skill.HEARING) == ""  # nothing was heard
    assert study.change_kind(number, Skill.CONJUGATION) == "viajar"  # it moves to the verb
    (mistake,) = study.db.mistakes()
    assert (mistake.es, mistake.details) == ("viajar", (("present", 3, ""),))
    assert isinstance(study.fix([mistake]), GrammarSession)

    number = study.db.add_error(now, "grammar", "spelling", ids["ser"], "Yo soy", "Yo soi")
    study.db.add_word_results(now, {ids["ser"]: False, ids["bueno"]: False})
    assert study.change_kind(number, Skill.CONJUGATION) == "ser"
    assert ids["ser"] not in study.db.recent_mistakes(8)  # it was known after all
    assert ids["bueno"] in study.db.recent_mistakes(8)
    assert study.change_kind(number, Skill.SMALL_WORDS) == "ser"
    assert study.db.saved_errors([number])[0].source == PRODUCE  # its practice has no rule
    number = study.db.add_error(now, PRODUCE, "spelling", ids["bueno"], "bueno", "buno")
    assert study.change_kind(number, Skill.CONJUGATION) == ""  # there is no verb
    assert study.db.saved_errors([number])[0].category == "spelling"


def test_a_model_names_the_new_kind() -> None:
    def saved(number: int, category: str) -> SavedError:
        return SavedError(number, PRODUCE, category, "bailar", "Yo bailo", "Yo bailos", {})

    mistakes = [saved(7, "small_word"), saved(9, "spelling")]

    def changed(answer: str) -> list[tuple[int, Skill]]:
        return [(m.number, s) for m, s in changed_kinds(answer, mistakes)]

    assert changed("Ja.\nKIND 2: Spelling -> Conjugation") == [(9, Skill.CONJUGATION)]
    assert changed("KIND 1: Spelling → Conjugation.") == [(9, Skill.CONJUGATION)]  # the kind wins
    assert changed("KIND 2: Accents -> Conjugation") == [(9, Skill.CONJUGATION)]
    assert changed("Ja.\nKIND 2: Conjugation") == [(9, Skill.CONJUGATION)]
    assert changed("**KIND 1: gender and articles.**") == [(7, Skill.ARTICLES)]
    assert changed("KIND 2: Spelling\nKIND 3: Meaning\nKIND 1: Nonsense") == []
    assert split_answer("Ja.\nKIND 2: Conjugation\nADD: bailar") == ("Ja.", "bailar")
    assert split_answer("Ja.\nKIND 2")[0] == "Ja."  # still on its way
    assert system_prompt(["ser"]) + "\n" in system_prompt(["ser"], mistakes)
    assert '2. Spelling (bailar: typed "bailos" for "bailo")' in system_prompt([], mistakes)
    both = [
        SavedError(n, PRODUCE, c, "escuchar", "Tú no le escuchas.", "Tú no el esuchas", {})
        for n, c in enumerate(("small_word", "spelling"))
    ]
    assert '1. Small words (escuchar: typed "el" for "le")' in system_prompt([], both)
    assert '2. Spelling (escuchar: typed "esuchas" for "escuchas")' in system_prompt([], both)
    assert "Hearing" not in system_prompt([], mistakes)


def test_the_german_name_of_a_kind_is_understood() -> None:
    language.use(language.GERMAN, REPO_DATA)
    mistake = SavedError(1, "grammar", "spelling", "bailar", "Yo bailo.", "Yo bailos.", {})
    for line in ("KIND 1: Spelling -> Konjugation", "KIND 1: Rechtschreibung -> Conjugation"):
        found = changed_kinds(f"Ich habe es geändert.\n{line}", [mistake])
        assert found == [(mistake, Skill.CONJUGATION)]
