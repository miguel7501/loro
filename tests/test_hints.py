"""Hints for open vocabulary cards. They must not give the word away."""

import random
from dataclasses import replace

import pytest

from loro.config import REPO_DATA
from loro.core.ask import HINT_ONLY, Talk
from loro.core.content import Phrase, load_words
from loro.core.dictation import Sentences
from loro.core.grammar import load_grammar
from loro.core.hints import Hint, Hints, next_hint
from loro.core.vocabulary import Lexicon, all_forms, word_forms

WORDS = load_words(REPO_DATA)
DECK = {w.es: w for w in WORDS}
GRAMMAR = load_grammar(REPO_DATA, {w.es: w.verb for w in WORDS if w.verb})
LEXICON = Lexicon(WORDS, GRAMMAR.forms)
ALL = [
    *(w.example for w in WORDS),
    *(s.phrase for v in GRAMMAR.verbs.values() for s in v.sentences),
]
SENTENCES = Sentences(ALL, WORDS, LEXICON, GRAMMAR.words)
HINTS = Hints(WORDS, SENTENCES.phrases())
OPEN = "NOT ANSWERED YET. Solution: "


def ladder(es: str, *, recognising: bool = False, met: tuple[str, ...] = ()) -> tuple[Hint, ...]:
    unknown = SENTENCES.unknown_counts({w.es for w in WORDS[:100]})
    return HINTS.for_word(
        DECK[es], recognising=recognising, unknown=unknown, met=met, rng=random.Random(1)
    )


@pytest.mark.parametrize(
    ("es", "sentence", "gapped"),
    [
        ("enviar", "Te envío un mensaje.", "Te … un mensaje."),
        ("la cocina", "Él está en la cocina.", "Él está en …"),
        ("la cocina", "Mi madre cocina bien.", ""),  # the verb
        ("la maleta", "¿Dónde está la maleta azul?", "¿Dónde está … azul?"),
        ("viajar", "El viajero viaja mucho.", ""),  # a relative
        ("buenos días", "Buenos días a todos.", "… a todos."),
        ("el hermano", "Mi hermano y mi hermana viajan.", ""),
        ("trabajar", "Trabajo.", ""),  # nothing left to guess from
    ],
)
def test_the_gap(es: str, sentence: str, gapped: str) -> None:
    assert HINTS.gapped(DECK[es], sentence) == gapped


def test_no_hint_contains_the_word() -> None:
    for word in WORDS:
        base = [f for f in word_forms(word.es) if f not in ("el", "la", "los", "las")]
        for hint in ladder(word.es)[:-1]:  # the last has the first letter
            for gap in hint.marks[:1] if "…" in hint.marks[0] else ():
                said = word_forms(gap)
                assert " ".join(base) not in " ".join(said).split("  ")
                assert len(base) > 1 or not all_forms(word) & set(said), (word.es, gap)


def test_they_get_stronger_and_the_last_one_stays() -> None:
    first, second, third = hints = ladder("enviar")
    assert "…" in first.english
    assert next_hint(hints, []) == first
    assert next_hint(hints, [first.german, "Ja, ein Verb."]) == second
    assert next_hint(hints, [first.english, second.english]) == third
    assert third.english == 'It begins with "e" and has 6 letters.'
    assert next_hint(hints, [first.english, second.german, third.german]) == third


def test_a_sentence_that_the_user_had_comes_first() -> None:
    unknown = dict.fromkeys(SENTENCES.unknown_counts(set(DECK)), 0)
    first = {
        HINTS.for_word(
            DECK["viajar"],
            recognising=True,
            unknown=unknown,
            met={"¿Viajas en avión?"},
            rng=random.Random(seed),
        )[0].marks[0]
        for seed in range(20)
    }
    assert first <= {"¿Viajas en avión?", DECK["viajar"].example.es}


def test_the_meaning_is_not_told() -> None:
    hints = ladder("enviar", recognising=True)
    assert hints[-1].german == 'Das deutsche Wort beginnt mit "s" und hat 8 Buchstaben.'
    assert not any(w in h.german for h in hints for w in ("schick", "send"))


def test_a_whole_sentence() -> None:
    own = Phrase("Mi jefe vive aquí.", "", "")
    word = replace(DECK["el jefe"], es=own.es, tags="own", example=own)
    hints = HINTS.for_word(word, recognising=False, unknown={}, met=(), rng=random.Random(1))
    assert [h.english for h in hints] == [
        'It has 4 words, and the first one is "Mi".',
        'The words begin like this: "M… j… v… a…"',
    ]


@pytest.mark.parametrize(
    "question",
    [
        *(
            "hint",
            "Can you give me a hint?",
            "another one please",
            "I forgot this one",
            "more help",
        ),
        *("Hast du einen Tipp?", "noch einer", "nächster Tipp", "Hilfe!", "ich weiß es nicht"),
    ],
)
def test_loro_gives_a_hint_by_itself(question: str) -> None:
    talk, hints = Talk(object()), ladder("enviar")
    assert talk.give_hint(question, f"{OPEN}enviar", hints)
    assert talk.exchanges[-1].answer in (hints[0].english, hints[0].german)
    assert not Talk(object()).give_hint(question, "enviar = schicken", hints)


@pytest.mark.parametrize(
    "question",
    [
        *("is it masculine?", "ist das oír?", "I give up", "sag's mir", "Lösung", "no"),
        *("what's the answer?", "another word for it in English?", "does the hint mean mandar?"),
    ],
)
def test_other_questions_are_for_the_model(question: str) -> None:
    talk, hints = Talk(object()), ladder("enviar")
    assert not talk.give_hint(question, f"{OPEN}enviar", hints)
    sent = talk.begin(question, f"{OPEN}enviar", hints=hints)[-1].text
    assert (hints[0].english in sent) == ("hint" in question)
    assert "Spanish = translation" not in sent


def test_it_goes_along_if_the_question_says_more() -> None:
    talk, hints = Talk(object()), ladder("enviar")
    first = talk.begin(
        "Hast du einen Tipp, der nicht zu leicht ist?", f"{OPEN}enviar", hints=hints
    )[-1].text
    assert hints[0].german in first
    assert hints[1].german not in first
    assert "Spanish = translation" not in first  # a hint is not to be translated
    talk.exchanges[-1].answer = hints[0].german
    second = talk.begin("Another hint without the answer?", f"{OPEN}enviar", hints=hints)[-1].text
    assert hints[1].english in second


def test_other_cards_get_no_ready_one() -> None:
    assert HINT_ONLY in Talk(object()).begin("Tipp?", f"{OPEN}Él viaja.")[-1].text
    talk = Talk(object()).begin("Tipp?", "enviar = schicken", hints=ladder("enviar"))
    assert "still open" not in talk[-1].text
