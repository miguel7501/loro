"""The translator, without a language model, and the cards made from its answers."""

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from loro.config import REPO_DATA, Config
from loro.core import ask, translate
from loro.core.ask import AskError, Call, Message, translate_german
from loro.core.content import load_units, load_words
from loro.core.db import Database
from loro.core.dictation import DICTATE
from loro.core.grammar import Exercise, Lesson, load_grammar
from loro.core.session import PRODUCE, RECOGNISE
from loro.core.study import Study
from loro.core.translate import Draft, TranslationError, to_draft
from loro.core.verbs import other_tenses

WORDS = load_words(REPO_DATA)
TABLE = next(w for w in WORDS if w.es == "la mesa")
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


class Scripted:
    """Answers in pieces of 9 characters."""

    name = "test"

    def __init__(self, *answers: str) -> None:
        self.answers = list(answers)
        self.asked: list[tuple[str, str]] = []

    def ask(self, system: str, messages: list[Message], _call: Call) -> list[str]:
        self.asked.append((system, messages[-1].text))
        answer = self.answers.pop(0)
        return [answer[i : i + 9] for i in range(0, len(answer), 9)]


def test_translates_and_shows_the_first_fields_early() -> None:
    asker, shown = Scripted(f"```json\n{json.dumps(GOOD)}\n```"), []
    german = "  ich habe\nkeine zeit "
    draft = translate_german(asker, german, [TABLE], Call(), shown.append)  # type: ignore
    assert draft == Draft(
        "No tengo tiempo.",
        "Ich habe keine Zeit.",
        "I don't have time.",
        'The "yo" form of tener.',
        ("Yo no tengo tiempo.",),
    )
    assert shown[0] == {"german": "Ich habe keine Zeit."}
    assert shown[-1]["spanish"] == "No tengo tiempo."
    ((system, text),) = asker.asked
    assert text == "ich habe keine zeit"
    assert "Known list" not in system


def test_a_forgotten_example_is_made() -> None:
    whisper = {"es": "susurrar", "pos": "verb", "gender": "", "de": "flüstern", "en": "to whisper"}
    forms = ["susurro", "susurras", "susurra", "susurramos", "susurráis", "susurran"]
    first = {"german": "flüstern", "spanish": "susurrar", "english": "to whisper", "new": [whisper]}
    example = {"sentence": "Ella susurra.", "sentence_de": "Sie flüstert.", "sentence_en": "She w."}
    second = {**whisper, "forms": forms, **example}
    asker = Scripted(json.dumps(first), json.dumps(second))
    draft = translate_german(asker, "flüstern", [], Call())  # type: ignore
    assert draft.example
    assert (draft.es, draft.example.es) == ("susurrar", "Ella susurra.")


def test_bad_input_and_answers() -> None:
    asker = Scripted("Sorry.")
    for text in (" ", "x" * 201):
        with pytest.raises(AskError):
            translate_german(asker, text, [], Call())  # type: ignore
    assert asker.asked == []
    with pytest.raises(AskError):
        translate_german(asker, "Hallo", [], Call())  # type: ignore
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
}
CITA = {
    "german": "Der Arzt verschiebt den Termin.",
    "english": "The doctor postpones the appointment.",
    "spanish": "El médico aplaza la consulta.",
    "also": [],
    "note": "",
    "words": ["el médico", "aplazar", "la consulta"],
    "new": [
        APLAZAR,
        {
            "es": "la consulta",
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
    assert (names(known), names(new)) == (["el médico"], ["aplazar", "la consulta"])
    assert study.new_words() == ([], len(WORDS))
    study.add_sentence(draft)
    met, others = study.new_words()
    assert met == ["el médico", "aplazar", "la consulta"]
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
    assert seen[1].example.es == "El médico aplaza la consulta."
    # A second sentence finds the words again
    again = study.words_of(to_draft({**CITA, "spanish": "La consulta.", "new": []}))
    assert names(again[0]) == met


def test_own_words_survive_a_restart_and_go_with_their_sentence(study: Study) -> None:
    study.add_sentence(to_draft(CITA))
    saved = study.db.own_words()
    assert saved == [w for w in study.words if w.es in ("aplazar", "la consulta")]
    assert saved[0].verb
    assert [v.forms[0] for v in saved[0].verb.others.values()] == [
        *("he aplazado", "aplacé", "aplazaba", "aplazaré")
    ]
    study.db.load_deck(WORDS + saved + study.db.own_sentences())
    assert study.met_words() == ["el médico", "aplazar", "la consulta"]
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
    assert "la consulta" not in names(study.words)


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
    "spanish": "roncar",
    "also": [],
    "note": "-ar.",
    "words": ["roncar"],
    "problem": "",
    "example": "Mi padre ronca.",
    "example_de": "Mein Vater raucht.",
    "example_en": "My father smokes.",
    "new": [
        {
            "es": "roncar",
            "pos": "verb",
            "gender": "",
            "de": "rauchen",
            "en": "to smoke",
            "note": "-ar.",
            "forms": ["ronco", "roncas", "ronca", "roncamos", "roncáis", "roncan"],
        }
    ],
}


def test_a_single_word_becomes_a_word_card(study: Study) -> None:
    session = study.review()
    assert "comes next" in study.add(to_draft(FUMAR))
    assert session.coming(1) == ["roncar"]
    word = study.find("roncar")
    assert word
    assert not word.own  # asked like every word, first for the meaning
    assert word.verb
    assert word.example.es == "Mi padre ronca."
    assert study.db.own_sentences() == []
    assert study.added() == [word]
    assert study.db.own_words() == [word]  # after a restart
    study.remove(word)
    assert study.find("roncar") is None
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
    study.add(to_draft({**GOOD, "spanish": "No ronco.", "words": ["roncar"]}))
    sentence = study.find("No ronco.")
    word = study.find("roncar")
    assert sentence
    assert word
    study.remove(sentence)
    assert study.find("roncar")  # added by itself
    study.add(to_draft({**GOOD, "spanish": "No ronco.", "words": ["roncar"]}))
    study.remove(word)
    assert study.find("roncar")
    assert [w.es for w in study.added()] == ["No ronco."]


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


def test_a_form_does_not_become_a_word(study: Study) -> None:
    form = {"es": "podéis", "pos": "verb", "gender": "", "de": "könnt", "en": "can"}
    raw = {"german": "Könnt ihr?", "spanish": "¿Podéis?", "english": "Can you?"}
    draft = to_draft({**raw, "words": ["podéis"], "new": [form]})
    known, new = study.words_of(draft)
    assert ([w.es for w in known], new) == (["poder"], [])


def test_answers_that_say_less_are_not_accepted() -> None:
    def kept(es: str, *also: str) -> tuple[str, ...]:
        return translate.without_losses(translate.Draft(es, "", "", "", also)).also

    assert kept("Mi hermana ronca mucho.", "Ella ronca mucho.", "Mi hermana ronca.") == ()
    assert kept("Tengo que irme.", "Tengo que ir.", "Me tengo que ir.") == ("Me tengo que ir.",)
    assert kept("No me gustan los gatos.", "No me gustan las gatas.") == ()
    assert kept("Yo tengo hambre.", "Tengo hambre.") == ("Tengo hambre.",)
    assert kept("¿Me podéis ayudar?", "¿Podéis ayudarme?") == ("¿Podéis ayudarme?",)


def test_a_question_stays_one_and_ihr_is_not_ustedes() -> None:
    draft = translate.Draft("Tenéis hambre.", "", "", "", ("¿Tienen ustedes hambre?",))
    asked = translate.fitting(draft, "habt ihr hunger?")
    assert (asked.es, asked.also) == ("¿Tenéis hambre?", ())
    assert translate.fitting(draft, "Haben Sie Hunger?").also == ("¿Tienen ustedes hambre?",)


@pytest.mark.parametrize(
    ("es", "shown"),
    [
        ("¿Tenéis vosotros hambre?", "¿Vosotros tenéis hambre?"),
        ("¿Podéis ayudarme vosotros por favor?", "¿Vosotros podéis ayudarme por favor?"),
        ("¿Qué quieres tú?", "¿Qué quieres tú?"),
        ("¿A qué hora vienes tú?", "¿A qué hora vienes tú?"),
        ("¿Ella viene con nosotros?", "¿Ella viene con nosotros?"),
        ("¿Tenéis hambre?", "¿Tenéis hambre?"),
    ],
)
def test_the_subject_comes_first_in_a_yes_no_question(es: str, shown: str) -> None:
    assert translate.subject_first(es) == shown


def test_that_does_not_need_a_question_mark_in_german() -> None:
    draft = translate.Draft("¿Podéis ayudarme vosotros?", "", "", "", ("¿Podéis ayudarme?",))
    assert translate.fitting(draft, "könntet ihr mir helfen").es == "¿Vosotros podéis ayudarme?"


def test_only_words_that_may_be_needed_are_sent() -> None:
    def sent(german: str) -> list[str]:
        return translate.known_list(WORDS, german).split("Known list: ")[1].split("; ")

    basic = sent("")
    assert {"yo", "ser", "para"} <= set(basic)
    assert "el perro" not in basic
    for german, es in (
        ("Hast du zwei Hunde?", "el perro"),
        ("Sie spricht gut.", "hablar"),
        ("Wo ist mein Schlüssel?", "la llave"),
        ("Er hat Wein getrunken.", "beber"),
    ):
        words = sent(german)
        assert words[: len(basic)] == basic  # a server has read these already
        assert es in words
        assert len(words) <= len(basic) + translate.MAX_FITTING


def test_spanish_sentences_are_left_out_of_a_note() -> None:
    right = "Venís ist die vosotros-Form von venir."
    assert ask.without_spanish(f"{right} El verbo es venir con.") == right
    assert ask.without_spanish("No es una negación de 'no tener'.") == ""
    for note in (right, "Means the verb 'usar': él usa el tren.", "Oft in el tren. Weiblich."):
        assert ask.without_spanish(note) == note
