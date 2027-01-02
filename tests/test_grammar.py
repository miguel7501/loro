"""Verb forms, rules and exercises."""

import random
import re
from collections import Counter
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from loro.config import REPO_DATA
from loro.core import srs
from loro.core.content import load_words
from loro.core.db import Database
from loro.core.grading import ARTICLES, Result
from loro.core.grammar import (
    FUTURE,
    GAP,
    MATCH,
    NEGATE,
    REPLACE,
    SWAP,
    TENSE,
    TRANSLATE,
    VERB,
    Exercise,
    GrammarSession,
    Lesson,
    Rule,
    check,
    closest,
    fits,
    load_grammar,
    make,
    other_orders,
    reason,
)
from loro.core.skills import Skill, skill_of
from loro.core.verbs import PAST, PRESENT, PRONOUNS, TENSES, Sentence, find_form
from loro.core.vocabulary import word_forms
from loro.screens.answer import conjugation, details

WORDS = load_words(REPO_DATA)
VERBS = {w.es: w.verb for w in WORDS if w.verb}
GRAMMAR = load_grammar(REPO_DATA, VERBS)
RULES = {r.id: r for r in GRAMMAR.rules}


class Clock:
    def __init__(self) -> None:
        self.now = datetime(2026, 12, 26, 12, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.now


def session(tmp_path: Path, clock: Clock, **options: object) -> GrammarSession:
    db = Database(tmp_path / "loro.db")
    db.load_deck(WORDS)
    return GrammarSession(
        db,
        GRAMMAR,
        WORDS,
        clock=clock,
        rng=random.Random(1),
        **options,  # type: ignore
    )


def exercise(rule: str, kind: str, es: str, seed: int = 0) -> Exercise:
    sentence = next(s for s in GRAMMAR.pool(RULES[rule]) if s.phrase.es == es)
    return build(RULES[rule], kind, sentence, seed)


def build(rule: Rule, kind: str, sentence: Sentence, seed: int = 0) -> Exercise:
    verb, present = GRAMMAR.verb(sentence), VERBS.get(sentence.verb)
    return make(rule, kind, sentence, verb, random.Random(seed), (), present)


def grade(ex: Exercise, typed: str) -> Result:
    return check(ex, typed, VERBS, strict=False).result


def test_every_verb_is_explained() -> None:
    assert len(VERBS) == 267
    for verb in VERBS.values():
        assert len(verb.sentences) >= 2
        assert bool(verb.explanation()) != verb.is_regular or verb.reflexive, verb.infinitive
        for person, form in enumerate(verb.forms):
            assert "".join(text for text, _ in verb.pieces(person)) == form


def test_explanations_name_what_is_irregular() -> None:
    def titles(verb: str) -> str:
        return " / ".join(title for title, _ in VERBS[verb].explanation())

    assert "vowel" not in titles("hablar")
    assert "special" not in titles("hablar")
    assert "e → ie" in titles("tener")
    assert "yo is special" in titles("tener")
    assert "o → ue" in titles("acostarse")
    assert "me, te, se" in titles("acostarse")
    assert "e → i" in titles("pedir")
    assert "yo is special" in titles("conocer")
    assert "accent" in titles("enviar")
    # Whatever differs from the rule has a section of its own
    for verb in VERBS.values():
        if len(verb.forms) == 6 and verb.bare != verb.regular:
            assert any(title != "Conjugated the same way" for title, _ in verb.explanation())


def test_verb_cards_do_not_repeat_each_other_or_themselves() -> None:
    general: Counter[str] = Counter()
    for word in load_words(REPO_DATA):
        if word.verb:
            card = details(word).plain
            general.update({line for line in card.split("\n") if len(line) > 80})
            for sentence in word.verb.sentences:
                times = 0 if sentence.rule else 1
                assert card.count(f"\n{sentence.phrase.es}") == times
            assert word.verb.is_regular == ("· regular" in card)
    assert max(general.values()) == 1


def test_every_exercise_accepts_its_own_answer() -> None:
    count = Counter()
    for rule in GRAMMAR.rules:
        for kind in set(rule.kinds):
            sentences = [s for s in GRAMMAR.pool(rule) if fits(rule, kind, s)]
            assert sentences, (rule.id, kind)
            for s in sentences:
                for seed in range(3):
                    ex = build(rule, kind, s, seed)
                    for answer in (ex.expected, ex.expected.lower().strip("¿?."), *ex.accepted):
                        assert grade(ex, answer) is Result.EXACT, (ex, answer)
                    assert not check(ex, "xyz", VERBS, strict=False).correct
                    count[kind] += 1
    assert min(count.values()) > 20


def test_exercise_kinds() -> None:
    gap = exercise("tener", GAP, "¿Tienes tiempo?")
    assert gap.shown.startswith("¿___ tiempo?   (tener)")
    assert gap.expected == "tienes"
    assert grade(gap, "¿Tienes tiempo?") is Result.EXACT
    assert exercise("ser-estar", GAP, "Estoy en casa.").shown.startswith(
        "___ en casa.   (ser or estar?)"
    )
    swap = exercise("tener", SWAP, "Tenemos hambre.")
    assert swap.person != 3
    assert swap.expected == f"{VERBS['tener'].forms[swap.person].capitalize()} hambre."
    assert exercise("no", NEGATE, "¿Tienes tiempo?").expected == "¿No tienes tiempo?"
    assert exercise("ir-a", FUTURE, "Como mucha fruta.").expected == "Voy a comer mucha fruta."


def test_pronouns_are_optional_but_must_fit() -> None:
    ex = exercise("ar", TRANSLATE, "Hablo un poco de español.")
    assert grade(ex, "yo hablo un poco de español") is Result.EXACT
    assert not check(ex, "tú hablo un poco de español", VERBS, strict=False).correct


@pytest.mark.parametrize(
    ("rule", "kind", "es", "typed", "why"),
    [
        ("tener", GAP, "¿Tienes tiempo?", "tiene", "tiene goes with él, ella, usted"),
        ("tener", GAP, "¿Tienes tiempo?", "tener", "basic form"),
        ("tener", GAP, "Tenemos hambre.", "tienemos", "does not become ie"),
        ("stem", GAP, "Quiero un café.", "quero", "irregular: quiero"),
        ("ser-estar", GAP, "Estoy en casa.", "soy", "takes estar: estoy"),
        ("ser", GAP, "¿Cuál es su nombre?", "está", "takes ser: es"),
        ("no", NEGATE, "Hablamos por teléfono.", "hablamos no por teléfono", "directly before"),
        ("ir-a", FUTURE, "Como mucha fruta.", "voy comer mucha fruta", "then a"),
        ("ir-a", FUTURE, "Como mucha fruta.", "voy a como mucha fruta", "stays comer"),
        ("ir-a", FUTURE, "Como mucha fruta.", "vas a comer mucha fruta", "For yo it is voy"),
    ],
)
def test_mistakes_are_explained(rule: str, kind: str, es: str, typed: str, why: str) -> None:
    ex = exercise(rule, kind, es)
    result = check(ex, typed, VERBS, strict=False)
    assert not result.correct
    text = reason(ex, typed, VERBS)
    assert why in text
    assert result.result is Result.FORM


def test_words_outside_the_deck_have_a_hint(tmp_path: Path) -> None:
    s = session(tmp_path, Clock())
    plain = {"la", "el", "un", "las", "los", "una", "ana", "nos", "se", "alemania", "berlín"}
    plain |= {"madrid", "magos", "japón", "toledo"}
    for verb in VERBS.values():
        tables = (verb, *verb.others.values())
        for sentence in (s for table in tables for s in table.sentences):
            text = sentence.phrase.es.lower()
            text = re.sub(rf"\b{sentence.form}\b", " ", text, count=1)
            for token in re.findall(r"[^\W\d_]+", text):
                found = s._lexicon.words_in(token)
                assert found or token in GRAMMAR.words or token in plain, token


def answer(s: GrammarSession, *, right: bool = True) -> Lesson | Exercise:
    step = s.next()
    assert step
    if isinstance(step, Lesson):
        s.learned(step)
    else:
        s.answer(step, step.expected if right else "xyz", 100)
    return step


def test_a_rule_a_day_and_only_when_the_last_one_is_settled(tmp_path: Path) -> None:
    clock = Clock()
    s = session(tmp_path, clock)
    steps = [answer(s) for _ in range(40)]
    assert [x.rule.id for x in steps if isinstance(x, Lesson)] == ["persons"]
    assert isinstance(steps[0], Lesson)
    kinds = [x.kind for x in steps if isinstance(x, Exercise)]
    assert kinds[:4] == [GAP] * 4  # easy ones first
    assert TRANSLATE not in kinds[:6]
    assert TRANSLATE in kinds
    sentences = [x.sentence.phrase.es for x in steps if isinstance(x, Exercise)]
    assert all(len(set(sentences[i : i + 6])) == 6 for i in range(30))
    clock.now += timedelta(days=1)
    assert isinstance(answer(s), Lesson)
    for _ in range(12):
        answer(s, right=False)
    clock.now += timedelta(days=1)
    assert not isinstance(s.next(), Lesson)  # not yet: the second rule goes badly
    assert s.more_rules()  # but always on demand
    assert isinstance(s.next(), Lesson)


def test_all_rules_come_and_old_ones_return(tmp_path: Path) -> None:
    clock = Clock()
    s = session(tmp_path, clock)
    seen: Counter[str] = Counter()
    for _ in range(30):
        for _ in range(15):
            step = answer(s)
            seen[step.rule.id] += 1
        clock.now += timedelta(days=1)
    assert set(seen) == set(RULES)
    assert min(seen.values()) >= 8


def test_mistakes_reach_the_errors_and_can_be_fixed(tmp_path: Path) -> None:
    clock = Clock()
    s = session(tmp_path, clock, rule="tener")
    lesson = s.next()
    assert isinstance(lesson, Lesson)
    s.learned(lesson)
    ex = s.next()
    assert isinstance(ex, Exercise)
    s.answer(ex, "tener", 100)
    (mistake,) = s._db.mistakes()
    assert (mistake.source, mistake.category, mistake.fixed) == ("grammar", "form", False)
    clock.now += timedelta(minutes=1)
    only = GrammarSession(s._db, GRAMMAR, WORDS, only=[mistake.item_id], clock=clock)
    for _ in range(2):
        ex = only.next()
        assert isinstance(ex, Exercise)
        assert ex.sentence.verb == "tener"
        only.answer(ex, ex.expected, 100)
    assert s._db.mistakes()[0].fixed
    assert s._db.answers_since(clock.now - timedelta(hours=1)) == (3, 2)


@pytest.mark.parametrize(
    ("rule", "kind", "es", "typed", "result", "right", "why"),
    [
        # Answers of the user on 2026-12-25
        (
            *("persons", TRANSLATE, "Escucho música.", "Yo escucho la música"),
            *(Result.ARTICLE, "Yo escucho música.", "Too much: la."),
        ),
        (
            *("persons", GAP, "Mi madre habla despacio.", "Mi madre hbla despacio."),
            *(Result.SPELLING, "Mi madre habla despacio.", ""),
        ),
        (
            *("no", TRANSLATE, "Hoy no trabajamos.", "nosotros no trabajamos"),
            *(Result.WRONG_WORD, "Nosotros hoy no trabajamos.", "Missing: hoy."),
        ),
        (
            *("persons", TRANSLATE, "Busco un hotel.", "busco una hotel"),
            *(Result.ARTICLE, "Busco un hotel.", "should be un, not una"),
        ),
        (
            *("persons", GAP, "¿Por qué trabajas aquí?", "trabjas"),
            *(Result.SPELLING, "trabajas", ""),
        ),
    ],
)
def test_feedback_names_the_real_problem(
    rule: str, kind: str, es: str, typed: str, result: Result, right: str, why: str
) -> None:
    ex = exercise(rule, kind, es)
    found = grade(ex, typed)
    assert (
        found.value in (result.value, "spelling")
        if result is Result.WRONG_WORD
        else found is result
    )
    assert closest(ex, typed) == right
    text = reason(ex, typed, VERBS)
    assert why in text if why else text == ""


def test_a_fitting_pronoun_is_never_marked() -> None:
    marked = 0
    for rule in GRAMMAR.rules:
        for kind in set(rule.kinds) - {GAP}:
            for s in (s for s in GRAMMAR.pool(rule) if fits(rule, kind, s)):
                if s.pronoun:
                    continue
                ex = build(rule, kind, s, 1)
                pronoun = PRONOUNS[ex.person][0]
                shown = closest(ex, f"{pronoun} xyz")
                assert grade(ex, shown) is Result.EXACT, shown
                if pronoun in word_forms(shown):
                    marked += 1
                else:  # the sentence names someone else, or is only a verb
                    assert ex.person in (2, 5), shown
    assert marked > 300


def test_no_pronoun_next_to_another_subject() -> None:
    ex = exercise("estar", TRANSLATE, "Él no está casado.")
    assert not check(ex, "él ella no está casado", VERBS, strict=False).correct
    ex = exercise("ir-a", TRANSLATE, "¿Cómo vas al colegio?")
    assert grade(ex, "¿cómo vas tú al colegio?") is Result.EXACT
    assert closest(ex, "como vas tú a colegio") == "¿Cómo vas tú al colegio?"


def test_mistakes_in_exercises_count_in_review(tmp_path: Path) -> None:
    s = session(tmp_path, Clock())
    ids = s._db.item_ids()
    names = {i: es for es, i in ids.items()}

    def blamed(ex: Exercise, typed: str) -> set[str]:
        before = s._db.recent_mistakes(8)
        s.answer(ex, typed, 0)
        after = s._db.recent_mistakes(8)
        return {names[i] for i, n in after.items() if n > before.get(i, 0)}

    ex = exercise("persons", GAP, "Mi madre habla despacio.")
    assert blamed(ex, "Mi madre hbla despacio.") == {"hablar"}  # like the user's answer
    assert blamed(ex, "habla") == set()
    ex = exercise("persons", TRANSLATE, "Escucho música.")
    assert blamed(ex, "Yo escucho la música") == {"la música"}
    assert blamed(ex, "Escucha música") == set()  # the verb was known, only not its form
    assert {m.es for m in s._db.mistakes()} == {"escuchar", "hablar"}  # la música was not started


# Object pronouns


def test_pronouns_match_their_nouns() -> None:
    article = {"el": "lo", "la": "la", "los": "los", "las": "las"}
    for rule in GRAMMAR.pronouns.values():
        for s in rule:
            first = s.noun.split()[0] if s.noun else ""
            if first in article:
                assert s.pronoun.split()[-1] == article[first], s
            assert bool(s.source) == bool(s.noun), s


def test_pronoun_exercises() -> None:
    gap = exercise("object", GAP, "La busco.")
    assert gap.shown.startswith("___ busco.   (la llave)")
    assert gap.expected == "la"
    assert grade(gap, "la busco") is Result.EXACT
    replace = exercise("object", REPLACE, "No lo escuchas.")
    assert replace.shown.startswith("No escuchas al profesor.\n\nNow with a pronoun")
    for answer in ("no lo escuchas", "no le escuchas", "tú no lo escuchas"):
        assert grade(replace, answer) is Result.EXACT, answer
    assert grade(exercise("object", GAP, "No lo escuchas."), "le") is Result.EXACT
    both = exercise("position", REPLACE, "Lo voy a comprar.")
    assert grade(both, "voy a comprarlo") is Result.EXACT
    assert exercise("double", GAP, "Se lo doy.").expected == "se lo"
    verb = exercise("gustar", VERB, "Me gustan los gatos.")
    assert verb.shown.startswith("Me ___ los gatos.   (gusta)")
    assert grade(exercise("object", TRANSLATE, "Las busca."), "ella las busca") is Result.EXACT


@pytest.mark.parametrize(
    ("rule", "kind", "es", "typed", "why"),
    [
        ("object", GAP, "La busco.", "lo", "la is right for la llave (feminine, one thing)"),
        ("object", REPLACE, "Lo compro.", "compro lo", "before the verb: lo compro"),
        ("object", REPLACE, "Lo compro.", "compro el pan", "takes the place of el pan"),
        ("object", REPLACE, "La compro.", "le compro", "For la leche it is la"),
        ("object", TRANSLATE, "Lo necesito.", "necesito", "missing: lo"),
        ("object-me", GAP, "¿Me ayudas?", "te", "It is me, which means mich and mir. Te means"),
        ("indirect", GAP, "Le digo la verdad.", "la", "so it is le, not la"),
        ("indirect", GAP, "Les envío una foto.", "le", "ihnen (several people)"),
        ("gustar", VERB, "Me gustan los gatos.", "gusta", "several things, gustan"),
        ("gustar", TRANSLATE, "Me gusta el café.", "me gustan el café", "one thing"),
        ("position", REPLACE, "Quiero verla.", "quiero la ver", "between the two verbs"),
        ("position", REPLACE, "Quiero verla.", "quiero verlo", "la is right for la película"),
        ("double", GAP, "Se lo doy.", "le lo", "le and les become se"),
        ("double", GAP, "¿Me lo das?", "lo me", "person comes first"),
        ("double", TRANSLATE, "Te lo doy.", "te doy", "Two pronouns"),
    ],
)
def test_pronoun_mistakes_are_explained(
    rule: str, kind: str, es: str, typed: str, why: str
) -> None:
    ex = exercise(rule, kind, es)
    result = grade(ex, typed)
    assert result is (Result.FORM if "gustan" in (typed + ex.expected) else Result.SMALL_WORD)
    assert why in reason(ex, typed, VERBS)


def test_a_wrong_pronoun_is_not_the_fault_of_the_verb(tmp_path: Path) -> None:
    s = session(tmp_path, Clock(), rule="object")
    s.learned(Lesson(RULES["object"]))
    s.answer(exercise("object", GAP, "La busco."), "lo", 0)
    db = s._db
    assert [m.category for m in db.mistakes()] == ["small_word"]
    assert db.conn.execute("SELECT correct FROM word_result").fetchall() == [(1,)]


def test_pronouns_come_right_after_the_first_rule(tmp_path: Path) -> None:
    assert [r.id for r in GRAMMAR.rules[:4]] == ["persons", "object", "object-me", "personal-a"]
    s = session(tmp_path, Clock())
    for expected in ("persons", "object", "object-me"):
        assert s.more_rules()
        lesson = s.next()
        assert isinstance(lesson, Lesson)
        assert lesson.rule.id == expected
        s.learned(lesson)


TENSE_RULES = GRAMMAR.rules[[r.id for r in GRAMMAR.rules].index("perfect") :]


def test_the_tenses_come_last_and_every_irregular_verb_is_practised() -> None:
    assert [r.id for r in TENSE_RULES] == [
        *("perfect", "participles", "past", "past-irregular", "imperfect", "pasts", "future")
    ]
    irregular = {
        (tense, name)
        for name, v in VERBS.items()
        for tense, t in v.others.items()
        if t.is_irregular and name != "haber"  # hubo comido and habré comido are not taught
    }
    practised = {(s.tense, s.verb) for r in TENSE_RULES for s in GRAMMAR.pool(r)}
    assert irregular <= practised


@pytest.mark.parametrize("rule", TENSE_RULES, ids=lambda r: r.id)
def test_every_tense_exercise_accepts_its_answer(rule: Rule) -> None:
    for sentence in GRAMMAR.pool(rule):
        assert sentence.tense in rule.tenses
        assert find_form(sentence.phrase.es, [sentence.form])
        for kind in rule.kinds:
            if fits(rule, kind, sentence):
                ex = build(rule, kind, sentence, 3)
                assert grade(ex, ex.expected) is Result.EXACT, ex.shown
                if kind == TENSE:
                    assert ex.expected not in ex.shown


@pytest.mark.parametrize(
    ("rule", "es", "typed", "why"),
    [
        ("perfect", "Hoy he hablado con Ana.", "has hablado", "goes with tú"),
        ("participles", "¿Qué has hecho hoy?", "has hacido", "After has comes the participle"),
        ("past", "Ayer hablé con Ana.", "hablo", "hablo is the present"),
        ("past", "Ayer hablé con Ana.", "habló", "goes with él"),
        ("past-irregular", "¿Qué hiciste ayer?", "haciste", "this one is irregular"),
        ("pasts", "Hacía frío cuando salí de casa.", "hizo", "hizo is the simple past"),
        ("future", "Mañana tendré tiempo.", "teneré", "this one is irregular"),
    ],
)
def test_mistakes_with_tenses_are_explained(rule: str, es: str, typed: str, why: str) -> None:
    ex = exercise(rule, GAP, es)
    assert grade(ex, typed) is Result.FORM
    assert why in reason(ex, typed, VERBS)


def test_sentences_with_both_pasts_are_only_for_the_comparison() -> None:
    assert {s.rule for s in GRAMMAR.pool(RULES["pasts"])} == {"pasts"}
    others = [r for r in GRAMMAR.rules if r.id not in ("pasts", "personal-a", "agreement")]
    assert not any(s.rule for r in others for s in GRAMMAR.pool(r))


def test_only_spelling_is_not_irregular() -> None:
    then = {name: v.others[PAST] for name, v in VERBS.items() if PAST in v.others}
    assert not then["buscar"].is_regular
    assert not then["buscar"].is_irregular
    assert not then["leer"].is_irregular
    assert then["hacer"].is_irregular


def test_a_card_folds_all_tenses_but_the_open_ones() -> None:
    word = next(w for w in WORDS if w.es == "hacer")
    assert "Perfect" not in details(word).plain
    card = details(word, tenses=list(TENSES), opened={PAST}).plain
    assert "▸ Present · hago · irregular" in card
    assert "▾ Simple past · irregular" in card
    assert "hicieron" in card
    assert "hacemos" not in card


def test_yo_and_el_are_told_apart_in_the_imperfect() -> None:
    who = {s.phrase.es: s.person for r in ("imperfect", "pasts") for s in GRAMMAR.pool(RULES[r])}
    assert who["Mi abuelo era médico."] == 2
    assert who["Hacía frío cuando salí de casa."] == 2
    assert who["Cuando llamaste, yo dormía."] == 0
    assert who["Antes vivía en un pueblo."] == 0


def test_german_pronouns_follow_the_german_noun() -> None:
    """La carta is feminine, but der Brief is ihn."""
    fits = {"der": ("ihn", "ihm"), "die": ("sie", "ihr"), "das": ("es",)}
    count = 0
    for sentences in GRAMMAR.pronouns.values():
        for s in sentences:
            text, _, noun = s.phrase.de.rstrip(")").partition(" (")
            assert bool(noun) == bool(s.noun and s.noun != "Ana"), text
            if noun and (article := noun.split()[0]) in fits:
                count += 1
                assert set(fits[article]) & {w.strip(".?") for w in text.split()}, s.phrase
    assert count > 40


@pytest.mark.parametrize(
    ("es", "typed", "why"),
    [
        ("Busco a Ana.", "busco a ana", ""),
        ("Busco a Ana.", "Yo busco a Ana", ""),
        ("Busco a Ana.", "Busco Ana", "certain person or a pet, so a comes before it."),
        ("Buscamos al profesor.", "Buscamos el profesor", "a + el is al"),
        ("Buscamos al profesor.", "Buscamos a el profesor", "always become al"),
        ("Busco un médico.", "Busco a un médico", "nobody in particular"),
        ("Tengo dos hermanos.", "Tengo a dos hermanos", "Tener takes no a"),
        ("Busco a Ana.", "Buscas a Ana", "buscas goes with tú"),
    ],
)
def test_the_a_before_people(es: str, typed: str, why: str) -> None:
    verbs = {w.es: w.verb for w in load_words(REPO_DATA) if w.verb}
    grammar = load_grammar(REPO_DATA, verbs)
    rule = next(r for r in grammar.rules if r.id == "personal-a")
    sentence = next(s for s in grammar.pool(rule) if s.phrase.es == es)
    verb = grammar.verb(sentence)
    exercise = make(rule, "personal", sentence, verb, random.Random(1), [])
    assert " ___ " in exercise.shown
    assert check(exercise, typed, verbs, strict=False).correct is not bool(why)
    assert why in reason(exercise, typed, verbs)
    # They are only for this lesson: neither on the card of the verb nor in other lessons
    assert verb
    assert es not in conjugation(verb).plain
    assert all(sentence not in grammar.pool(r) for r in grammar.rules if r is not rule)


def test_the_example_of_a_verb_is_among_the_others() -> None:
    word = next(w for w in load_words(REPO_DATA) if w.es == "buscar")
    text = details(word).plain
    assert text.count("¡Busca a la mujer!") == 1
    assert (
        "\nExamples   (x plays the next, X at another speed)\n"
        "¡Busca a la mujer!   ◀ x\nSuch die Frau! · " in text
    )
    assert "¡Busca a la mujer!" in details(word, tenses=(PRESENT, "past"), opened=("past",)).plain
    assert "¡Busca a la mujer!" in details(word, tenses=(PRESENT, "past"), opened=()).plain


@pytest.mark.parametrize(
    ("verb", "es", "typed", "other"),
    [
        ("estudiar", "Estudio español.", "Yo aprendo español", "aprender"),
        ("estudiar", "Estudio español.", "aprendo español", "aprender"),
        ("estudiar", "Estudio español.", "Yo aprende español", ""),  # not the form
        ("estudiar", "Estudio español.", "aprendo inglés", ""),
        ("estudiar", "¿Qué estudias?", "¿Qué aprendes?", ""),  # Was studierst du?
        ("estudiar", "Estudiamos por la noche.", "Por la noche aprendemos", "aprender"),
        ("aprender", "Hoy hemos aprendido mucho.", "Hoy hemos estudiado mucho", "estudiar"),
        ("coger", "Cojo el tren.", "Tomo el tren", "tomar"),
        ("beber", "¿Bebéis vino?", "¿Tomáis vino?", "tomar"),
        ("beber", "¿Bebéis vino?", "¿Cogéis vino?", ""),
        ("recibir", "Recibo muchas cartas.", "Consigo muchas cartas", ""),
    ],
)
def test_a_verb_that_is_the_same_in_german_is_found(
    verb: str, es: str, typed: str, other: str
) -> None:
    tables = (VERBS[verb], *VERBS[verb].others.values())  # type: ignore
    sentence = next(s for t in tables for s in t.sentences if s.phrase.es == es)
    ex = build(RULES["persons"], TRANSLATE, sentence)
    assert GRAMMAR.same_in_german(ex, typed, strict=False) == other


def test_it_is_a_small_mistake(tmp_path: Path) -> None:
    started = session(tmp_path, Clock())
    db = started._db
    sentence = next(s for s in VERBS["estudiar"].sentences if s.phrase.es == "Estudio español.")  # type: ignore
    ex = build(RULES["persons"], TRANSLATE, sentence)
    db.add_rule(
        "persons", datetime(2026, 12, 26, tzinfo=UTC), srs.new_card(started._clock()).state_json
    )
    grade = started.answer(ex, "Yo aprendo español", 0)
    assert (grade.result, grade.correct, started.instead) == (Result.SYNONYM, True, "aprender")
    assert db.rule_results("persons", 5) == [True]
    (mistake,) = db.mistakes()
    assert (mistake.es, mistake.category) == ("estudiar", "synonym")
    assert skill_of(mistake.source, mistake.category) is Skill.MEANING
    assert started.answer(ex, "Yo estudio español", 0).result is Result.EXACT
    assert started.instead == ""


def test_the_pairs_are_verbs_of_the_deck() -> None:
    for verbs, german in GRAMMAR.same:
        assert set(verbs) <= set(VERBS)
        tables = [t for v in verbs for t in (VERBS[v], *VERBS[v].others.values())]  # type: ignore
        texts = [s.phrase.de for t in tables for s in t.sentences]
        assert any(re.search(german, de, re.IGNORECASE) for de in texts)


def translation(es: str) -> Exercise:
    found = (s for v in VERBS.values() for t in (v, *v.others.values()) for s in t.sentences)
    return build(RULES["persons"], TRANSLATE, next(s for s in found if s.phrase.es == es))


@pytest.mark.parametrize(
    ("es", "typed", "rating"),
    [
        ("¿Por qué trabajas aquí?", "Por qué tú trabajas aquí?", 2),
        ("¿Por qué trabajas aquí?", "¿Por qué trabajas aquí?", 3),
        ("¿Por qué trabajas aquí?", "¿Por qué trabajas tú aquí?", 3),
        ("¿Por qué trabajas aquí?", "¿Tú por qué trabajas aquí?", 3),
        ("¿Por qué no contestas?", "¿Por qué no tú contestas?", 2),
        ("¿Qué estudias?", "¿Qué tú estudias?", 1),
        ("¿Qué has dicho?", "¿Qué tú has dicho?", 1),
        ("¿Cómo te llamas?", "¿Cómo tú te llamas?", 1),
        ("¿En qué casa vives?", "¿En qué casa tú vives?", 1),
        ("¿Qué quieres beber?", "¿Qué quieres tú beber?", 3),
    ],
)
def test_the_subject_of_a_question_comes_after_the_verb(es: str, typed: str, rating: int) -> None:
    grade = check(translation(es), typed, VERBS, strict=False)
    assert grade.rating == rating
    assert (grade.result is Result.SMALL_WORD) is (rating < 3)


def test_right_answers_stay_right_with_and_without_the_pronoun() -> None:
    wrong = []
    for verb in VERBS.values():
        for s in (s for t in (verb, *verb.others.values()) for s in t.sentences):
            ex = build(RULES["persons"], TRANSLATE, s)
            for es in (ex.expected, *ex.accepted):
                own = closest(ex, f"{PRONOUNS[ex.person][0]} {es}")
                wrong += [
                    t
                    for t in (es, own)
                    if check(ex, t, VERBS, strict=True).result is not Result.EXACT
                ]
    assert wrong == []


def test_the_order_is_told_and_says_nothing_against_the_verb(tmp_path: Path) -> None:
    started = session(tmp_path, Clock())
    db = started._db
    db.add_rule(
        "persons", datetime(2026, 12, 26, tzinfo=UTC), srs.new_card(started._clock()).state_json
    )
    grade = started.answer(translation("¿Qué estudias?"), "Qué tú estudias", 0)
    assert (grade.result, grade.correct, grade.also) == (Result.SMALL_WORD, False, ())
    assert started.late_subject == "¿Qué estudias tú?"
    (mistake,) = db.mistakes()
    assert (mistake.es, mistake.category) == ("estudiar", "small_word")
    why = translation("¿Por qué trabajas aquí?")
    assert started.answer(why, "Por qué tú trabajas aquí", 0).correct
    assert started.late_subject == "¿Por qué trabajas tú aquí?"
    assert started.answer(why, "Por qué trabajas aquí", 0).rating == 3
    assert started.late_subject == ""


MATCHING = [s for s in GRAMMAR.pool(RULES["agreement"]) if s.match]


def test_lessons_after_ser() -> None:
    ids = [r.id for r in GRAMMAR.rules]
    assert ids[ids.index("ser") :][:4] == ["ser", "ar", "agreement", "estar"]


@pytest.mark.parametrize("sentence", MATCHING, ids=lambda s: s.phrase.es)
def test_every_sentence_for_matching_words(sentence: Sentence) -> None:
    es = sentence.phrase.es
    asked = exercise("agreement", MATCH, es)
    assert asked.shown.count("___") == 1
    gapped = asked.shown.split("   (")[0]
    assert gapped.lower().replace("___", sentence.match) == es.lower()
    for typed in (sentence.match, es):
        assert check(asked, typed, VERBS, strict=False).result is Result.EXACT
    assert sentence.noun.split()[0] in ("el", "la", "los", "las")
    if sentence.match not in ARTICLES and sentence.shown != sentence.match:
        assert check(asked, sentence.shown, VERBS, strict=False).result is Result.AGREEMENT
        assert reason(asked, sentence.shown, VERBS).endswith(f"{sentence.match}.")


def test_a_word_that_does_not_match_is_explained_and_saved(tmp_path: Path) -> None:
    asked = exercise("agreement", MATCH, "Las manzanas son buenas.")
    assert asked.shown.startswith("Las manzanas son ___.   (bueno)\n")
    told = "Las manzanas: feminine, several, so here it is buenas."
    assert reason(asked, "Las manzanas son buenos", VERBS) == told
    s = session(tmp_path, Clock())
    learn = srs.new_card(datetime(2027, 1, 1, tzinfo=UTC))
    ids = s._db.item_ids()
    s._db.add_card(ids["bueno"], "recognise", learn.state_json, learn.due)
    s._db.add_rule("agreement", datetime(2027, 1, 1, tzinfo=UTC), learn.state_json)
    assert s.answer(asked, "bueno", 0).result is Result.AGREEMENT
    (mistake,) = s._db.saved_errors(s.saved)
    assert (mistake.es, mistake.category) == ("bueno", "agreement")
    article = exercise("agreement", MATCH, "La mano es pequeña.")
    assert s.answer(article, "el", 0).result is Result.ARTICLE
    assert reason(article, "el", VERBS) == "La mano: feminine, one thing, so here it is la."
    assert s.answer(article, "la", 0).correct


def test_hints_do_not_tell_the_article(tmp_path: Path) -> None:
    s = session(tmp_path, Clock())
    mano = exercise("agreement", MATCH, "La mano es pequeña.").sentence
    hints = s._hints(mano, {"ser"})
    assert "mano = die Hand" in hints
    assert not any(h.startswith("la") for h in hints)
    word = exercise("agreement", MATCH, "Esta palabra es nueva.").sentence
    assert any(h.startswith("este") for h in s._hints(word, set()))


@pytest.mark.parametrize(
    ("typed", "right"),
    [
        ("Son ellos de aquí?", "¿Son ellos de aquí?"),
        ("Ellos son de aquí?", "¿Ellos son de aquí?"),
        ("Son de aquí ellos?", "¿Son de aquí ellos?"),
        ("Son de ellos aquí?", ""),
    ],
)
def test_the_subject_may_stand_on_either_side_of_the_verb(typed: str, right: str) -> None:
    sentence = next(s for s in GRAMMAR.pool(RULES["ser"]) if s.phrase.es == "¿Eres de aquí?")
    verb = GRAMMAR.verb(sentence)
    asked = make(RULES["ser"], SWAP, sentence, verb, random.Random(0), (), VERBS["ser"], to=5)
    result = check(asked, typed, VERBS, strict=False)
    if right:
        assert (result.result, closest(asked, typed)) == (Result.EXACT, right)
    else:
        assert (result.result, result.rating) == (Result.SMALL_WORD, 1)
        assert reason(asked, typed, VERBS).startswith("The subject goes right before or after")


def test_the_subject_of_the_future_may_follow_the_infinitive() -> None:
    sentence = next(s for s in GRAMMAR.pool(RULES["persons"]) if s.phrase.es == "Viajo mucho.")
    asked = build(RULES["ir-a"], FUTURE, sentence)
    for typed in ("Yo voy a viajar mucho", "Voy a viajar yo mucho", "Voy a viajar mucho yo"):
        assert check(asked, typed, VERBS, strict=False).result is Result.EXACT
    assert not check(asked, "Voy a yo viajar mucho", VERBS, strict=False).correct


def test_the_other_order_of_a_question_is_shown() -> None:
    def others(rule: str, kind: str, es: str, typed: str) -> list[str]:
        return [es for es, _ in other_orders(exercise(rule, kind, es), typed)]

    sentence = next(s for s in GRAMMAR.pool(RULES["ser"]) if s.phrase.es == "¿Eres de aquí?")
    verb = GRAMMAR.verb(sentence)
    asked = make(RULES["ser"], SWAP, sentence, verb, random.Random(0), (), VERBS["ser"], to=5)
    ((before, surprised),) = other_orders(asked, "son ellos de aquí")
    ((behind, usual),) = other_orders(asked, "ellas son de aquí")
    assert (before, behind) == ("¿Ellos son de aquí?", "¿Son ellas de aquí?")
    assert "surprised" in surprised and "usual" in usual
    both = [es for es, _ in other_orders(asked, "son de aquí")]
    assert both == ["¿Son ellos de aquí?", "¿Ellos son de aquí?"]
    for shown in both:
        assert check(asked, shown, VERBS, strict=False).result is Result.EXACT
    assert other_orders(asked, "son de ellos aquí") == []
    both = ["¿Eres tú de aquí?", "¿Tú eres de aquí?"]
    for kind, typed in ((GAP, "eres"), (GAP, "eres de aquí"), (TRANSLATE, "eres de aquí")):
        assert others("ser", kind, "¿Eres de aquí?", typed) == both
    assert others("ser", TRANSLATE, "Soy de Alemania.", "soy de Alemania") == []  # no question
    assert others("ir-a", TRANSLATE, "¿Cómo vas al colegio?", "cómo vas al colegio") == []


def test_both_orders_are_right_wherever_they_are_shown() -> None:
    shown = 0
    for rule in GRAMMAR.rules:
        for kind in set(rule.kinds):
            for s in (s for s in GRAMMAR.pool(rule) if fits(rule, kind, s)):
                asked = build(rule, kind, s, 1)
                for es, _ in other_orders(asked, asked.expected):
                    shown += 1
                    assert check(asked, es, VERBS, strict=False).result is Result.EXACT, es
    assert shown > 50
