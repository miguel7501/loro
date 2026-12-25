"""Verb forms, rules and exercises."""

import random
import re
from collections import Counter
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from loro.config import REPO_DATA
from loro.core.content import load_words
from loro.core.db import Database
from loro.core.grading import Result
from loro.core.grammar import (
    FUTURE,
    GAP,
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
    reason,
)
from loro.core.verbs import PAST, PRONOUNS, TENSES, Sentence, find_form
from loro.core.vocabulary import word_forms
from loro.screens.answer import details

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
    assert len(VERBS) == 97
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
                assert card.count(f"\n{sentence.phrase.es}") == 1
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
    plain |= {"madrid", "magos", "japón"}
    for verb in VERBS.values():
        for sentence in verb.sentences:
            text = sentence.phrase.es.lower().replace(sentence.form, " ", 1)
            for token in re.findall(r"[^\W\d_]+", text):
                assert s._lexicon.get(token) or token in GRAMMAR.words or token in plain, token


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
    assert blamed(ex, "Escucha música") == {"escuchar"}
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
    assert result is (Result.FORM if "gustan" in (typed + ex.expected) else Result.PRONOUN)
    assert why in reason(ex, typed, VERBS)


def test_a_wrong_pronoun_is_not_the_fault_of_the_verb(tmp_path: Path) -> None:
    s = session(tmp_path, Clock(), rule="object")
    s.learned(Lesson(RULES["object"]))
    s.answer(exercise("object", GAP, "La busco."), "lo", 0)
    db = s._db
    assert [m.category for m in db.mistakes()] == ["pronoun"]
    assert db.conn.execute("SELECT correct FROM word_result").fetchall() == [(1,)]


def test_pronouns_come_right_after_the_first_rule(tmp_path: Path) -> None:
    assert [r.id for r in GRAMMAR.rules[:4]] == ["persons", "object", "object-me", "ser"]
    s = session(tmp_path, Clock())
    for expected in ("persons", "object", "object-me"):
        assert s.more_rules()
        lesson = s.next()
        assert isinstance(lesson, Lesson)
        assert lesson.rule.id == expected
        s.learned(lesson)


TENSE_RULES = GRAMMAR.rules[17:]


def test_the_tenses_come_last_and_every_irregular_verb_is_practised() -> None:
    assert [r.id for r in TENSE_RULES] == [
        *("perfect", "participles", "past", "past-irregular", "imperfect", "pasts", "future")
    ]
    irregular = {
        (tense, name)
        for name, v in VERBS.items()
        for tense, t in v.others.items()
        if t.is_irregular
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
    assert not any(s.rule for r in GRAMMAR.rules if r.id != "pasts" for s in GRAMMAR.pool(r))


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


TENSE_RULES = GRAMMAR.rules[17:]


def test_the_tenses_come_last_and_every_irregular_verb_is_practised() -> None:
    assert [r.id for r in TENSE_RULES] == [
        *("perfect", "participles", "past", "past-irregular", "imperfect", "pasts", "future")
    ]
    irregular = {
        (tense, name) for name, v in VERBS.items() for tense, t in v.others.items() if t.is_irregular
    }
    practised = {(s.tense, s.verb) for r in TENSE_RULES for s in GRAMMAR.pool(r)}
    assert irregular <= practised


@pytest.mark.parametrize("rule", TENSE_RULES, ids=lambda r: r.id)
def test_every_tense_exercise_accepts_its_answer(rule: Rule) -> None:
    for sentence in GRAMMAR.pool(rule):
        assert sentence.tense in rule.tenses
        assert find_form(sentence.phrase.es, sentence.form)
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
    assert not any(s.rule for r in GRAMMAR.rules if r.id != "pasts" for s in GRAMMAR.pool(r))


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


TENSE_RULES = GRAMMAR.rules[17:]


def test_the_tenses_come_last_and_every_irregular_verb_is_practised() -> None:
    assert [r.id for r in TENSE_RULES] == [
        *("perfect", "participles", "past", "past-irregular", "imperfect", "pasts", "future")
    ]
    irregular = {
        (tense, name) for name, v in VERBS.items() for tense, t in v.others.items() if t.is_irregular
    }
    practised = {(s.tense, s.verb) for r in TENSE_RULES for s in GRAMMAR.pool(r)}
    assert irregular <= practised


@pytest.mark.parametrize("rule", TENSE_RULES, ids=lambda r: r.id)
def test_every_tense_exercise_accepts_its_answer(rule: Rule) -> None:
    for sentence in GRAMMAR.pool(rule):
        assert sentence.tense in rule.tenses
        assert find_form(sentence.phrase.es, sentence.form)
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
    assert not any(s.rule for r in GRAMMAR.rules if r.id != "pasts" for s in GRAMMAR.pool(r))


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


TENSE_RULES = GRAMMAR.rules[17:]


def test_the_tenses_come_last_and_every_irregular_verb_is_practised() -> None:
    assert [r.id for r in TENSE_RULES] == [
        *("perfect", "participles", "past", "past-irregular", "imperfect", "pasts", "future")
    ]
    irregular = {
        (tense, name) for name, v in VERBS.items() for tense, t in v.others.items() if t.is_irregular
    }
    practised = {(s.tense, s.verb) for r in TENSE_RULES for s in GRAMMAR.pool(r)}
    assert irregular <= practised


@pytest.mark.parametrize("rule", TENSE_RULES, ids=lambda r: r.id)
def test_every_tense_exercise_accepts_its_answer(rule: Rule) -> None:
    for sentence in GRAMMAR.pool(rule):
        assert sentence.tense in rule.tenses
        assert find_form(sentence.phrase.es, sentence.form)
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
    assert not any(s.rule for r in GRAMMAR.rules if r.id != "pasts" for s in GRAMMAR.pool(r))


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
