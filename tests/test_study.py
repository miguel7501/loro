import random
from collections import Counter
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from itertools import pairwise
from pathlib import Path

import pytest

from loro.config import REPO_DATA, Config
from loro.core import srs
from loro.core.content import Phrase, load_units, load_words
from loro.core.db import Database
from loro.core.dictation import DICTATE, MAX_WORDS, UNCLEAR_ALONE, DictationSession, tokens
from loro.core.grading import Result, diff
from loro.core.grammar import Aim, Exercise, Lesson, load_grammar
from loro.core.session import PRODUCE, RECOGNISE, Question, ReviewSession
from loro.core.study import STEPS, Study, Turn
from loro.core.translate import Draft, NewWord
from loro.core.vocabulary import judge_words

UNITS, WORDS = load_units(REPO_DATA), load_words(REPO_DATA)
GRAMMAR = load_grammar(REPO_DATA, {w.es: w.verb for w in WORDS if w.verb})


class Clock:
    def __init__(self) -> None:
        self.now = datetime(2026, 12, 25, 11, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        self.now += timedelta(seconds=5)
        return self.now


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def study(tmp_path: Path, clock: Clock) -> Study:
    random.seed(1)
    db = Database(tmp_path / "loro.db")
    db.load_deck(WORDS)
    return Study(db, UNITS, WORDS, Config(), GRAMMAR, clock)


def go(session: ReviewSession, wrong: str = "") -> str:
    """Answer one question; returns what was asked for."""
    q = session.next()
    assert q
    if q.kind == RECOGNISE:
        session.rate(q, 3, 0)
    else:
        session.answer(q, wrong or q.expected, 0)
    return q.expected


def learn(study: Study, questions: int = 16) -> None:
    session = study.review()
    for _ in range(questions):
        go(session)


# Dictation


def test_nothing_to_dictate_before_a_word_is_learned(study: Study) -> None:
    assert study.dictation().next() is None


def test_words_first_then_short_familiar_sentences(study: Study, clock: Clock) -> None:
    learn(study, 48)
    session = study.dictation()
    learned = study.db.never_dictated()
    first = {}
    for _ in range(30):
        q = session.next()
        assert q
        assert q.item_id in learned
        first.setdefault(q.item_id, q)
        if q.phrase:
            assert len(tokens(q.expected)) <= MAX_WORDS
        else:
            assert q.word.es not in UNCLEAR_ALONE
        session.answer(q, q.expected, 0)
    alone = [q for q in first.values() if q.word.es not in UNCLEAR_ALONE]
    assert alone
    assert all(q.phrase is None for q in alone)
    clock.now += timedelta(days=30)
    assert any(len(go(session).split()) > 2 for _ in range(20))


def cards(study: Study):
    return study.db.cards((DICTATE,))


def test_a_sentence_goes_back_to_the_word_after_a_mistake(study: Study) -> None:
    learn(study)
    item = study.db.item_ids()["el hombre"]
    session = DictationSession(study.db, WORDS, only=[item] * 3)
    asked = [go(session), go(session, wrong="nada"), go(session)]
    assert asked[0] == asked[2] == "el hombre"
    assert "hombre" in asked[1]
    assert len(asked[1].split()) > 2


@pytest.mark.parametrize("typed", ["hola viejo amigo", "Hola,viejo amigo!"])
def test_punctuation_that_cannot_be_heard_is_ignored(study: Study, typed: str) -> None:
    learn(study, 4)
    item = study.db.item_ids()["hola"]
    word = next(w for w in WORDS if w.es == "hola")
    session = DictationSession(study.db, WORDS, only=[item, item])
    q = Question(word, item, DICTATE, None, True, word.example)
    assert "," in q.expected
    assert session.answer(q, typed, 0).result is Result.EXACT


@pytest.mark.parametrize("typed", ["Holaviejo amigo", "hola viejoamigo"])
def test_a_missing_space_is_a_mistake(study: Study, typed: str) -> None:
    learn(study, 4)
    for es in {"viejo", "el amigo"} - study.db.started_words():
        start_words(study, es)
    word = next(w for w in WORDS if w.es == "hola")
    item = study.db.item_ids()["hola"]
    q = Question(word, item, DICTATE, None, True, word.example)
    result = DictationSession(study.db, WORDS, only=[item]).answer(q, typed, 0)
    assert (result.result, result.rating) == (Result.SPELLING, 1)


@pytest.mark.parametrize(
    ("typed", "result", "forgiven"),
    [
        ("hola viejo amigo", Result.EXACT, False),
        ("hola biejo amigo", Result.EXACT, True),
        ("hola vie jo amigo", Result.EXACT, True),
        ("hola amigo", Result.EXACT, True),
        ("holaviejo amigo", Result.EXACT, True),
        ("hola biejoamigo", Result.EXACT, True),
        ("ola viejo amigo", Result.SPELLING, False),
        ("ola biejo amigo", Result.SPELLING, True),
        ("", Result.WRONG_WORD, False),
    ],
)
def test_new_words_in_a_dictated_sentence_are_no_mistakes(
    study: Study, typed: str, result: Result, forgiven: bool
) -> None:
    learn(study, 4)
    ids = study.db.item_ids()
    word = next(w for w in WORDS if w.es == "hola")
    card = srs.new_card(study._clock())
    study.db.add_card(ids["el amigo"], RECOGNISE, card.state_json, card.due)
    assert "viejo" not in study.db.started_words()
    session = DictationSession(study.db, WORDS, only=[ids["hola"]])
    q = Question(word, ids["hola"], DICTATE, None, True, word.example)
    answer = session.answer(q, typed, 0)
    assert (answer.result, session.forgiven) == (result, forgiven)
    assert answer.correct == (result is Result.EXACT)
    assert {m.es for m in study.db.mistakes()} == ({"hola"} if "ola" in typed.split() else set())
    saved = "SELECT count(*) FROM word_result WHERE item_id = ?"
    (count,) = study.db.conn.execute(saved, (ids["viejo"],)).fetchone()
    assert count == ("viejo" in typed.split())


def test_dictation_does_not_change_the_review_schedule(study: Study) -> None:
    learn(study)
    before = study.db.cards((RECOGNISE, PRODUCE))
    session = study.dictation()
    for _ in range(10):
        go(session)
    assert study.db.cards((RECOGNISE, PRODUCE)) == before


def test_sentences_vary_and_have_at_most_one_unknown_word(study: Study) -> None:
    learn(study, 60)
    known = study.db.started_words()
    suitable = study.dictation_sentences().suitable(known)
    session = study.dictation()
    heard = []
    for _ in range(60):
        q = session.next()
        assert q
        if q.phrase:
            fits = [p.es for p, _ in suitable[q.word.es]] if q.word.es in suitable else []
            assert q.expected in [*fits, q.word.example.es]
            assert len(session.new_words(q)) <= 1 or q.expected == q.word.example.es
        heard.append(q.expected)
        session.answer(q, q.expected, 0)
    assert len(set(heard)) >= 50
    assert study.db.dictated().keys() == set(heard)


def test_unknown_words_of_a_sentence_are_found(study: Study) -> None:
    sentences = study.dictation_sentences()
    known = {"tener", "por favor", "el café"}
    assert sentences.unknown_words("¿Tienes tiempo?", known) == ["el tiempo"]
    assert sentences.unknown_words("Un café, por favor.", known) == []
    assert "Un café, por favor." in [
        p.es for p, n in sentences.suitable(known)["por favor"] if not n
    ]


def dictate(study: Study, es: str, sentence: str, typed: str) -> dict[str, int]:
    """Dictates a sentence for a word. Returns word -> new mistakes."""
    ids = study.db.item_ids()
    names = {i: w for w, i in ids.items()}
    before = study.db.recent_mistakes(8)
    word = next(w for w in WORDS if w.es == es)
    q = Question(word, ids[es], DICTATE, None, True, replace(word.example, es=sentence))
    study.dictation().answer(q, typed, 0)
    after = study.db.recent_mistakes(8)
    return {names[i]: n - before.get(i, 0) for i, n in after.items() if n > before.get(i, 0)}


def test_any_answer_can_be_compared(study: Study) -> None:
    rng, lexicon = random.Random(1), study.lexicon()
    texts = [w.example.es for w in WORDS]
    pool = [form for text in texts for form in text.split()] + ["", "x", "xyz", "la", "el"]
    for text in texts:
        assert set(judge_words(text, text, lexicon, {}).values()) <= {Result.EXACT}
        for length in (1, 3, 9):
            typed = " ".join(rng.choices(pool, k=length))
            assert "" not in typed.split()
            judge_words(text, typed, lexicon, {})
        half = text.split()[::2]
        judge_words(text, " ".join(half), lexicon, {})


def start_words(study: Study, *words: str) -> None:
    for es in words:
        item = study.db.item_ids()[es]
        card = srs.new_card(datetime(2026, 12, 25, tzinfo=UTC))
        study.db.add_card(item, RECOGNISE, card.state_json, card.due)


@pytest.mark.parametrize(
    ("es", "sentence", "typed", "blamed"),
    [
        # Answers of the user
        ("por favor", "Un café, por favor.", "Un cafe, por favor", {"el café"}),
        ("la mujer", "Esa mujer es mi jefa.", "Esa mujer es mi jeffa", set()),
        ("la mujer", "Esa mujer es mi jefa.", "Esa muher es mi jefa", {"la mujer"}),
        ("el vino", "El vino es bueno.", "La vino es bueno", {"el vino"}),
        ("tener", "Tengo un perro.", "Tengo perro", {"el perro"}),
        ("tener", "Tengo un perro.", "Tengo un perro", set()),
        ("bueno", "El vino es bueno.", "El vino esbueno", {"ser", "bueno"}),
        ("bueno", "El vino es bueno.", "El vino es muy bueno", {"bueno"}),  # nobody else to blame
        ("bueno", "El vino es bueno.", "", {"bueno"}),
    ],
)
def test_a_mistake_counts_for_the_word_it_was_made_with(
    study: Study, es: str, sentence: str, typed: str, blamed: set[str]
) -> None:
    start_words(study, *{es, *blamed})
    found = dictate(study, es, sentence, typed)
    assert found == dict.fromkeys(blamed, 1)
    errors = {m.es for m in study.db.mistakes()}
    assert errors == (blamed if typed else set())


def test_a_right_word_in_a_wrong_sentence_is_not_set_back(study: Study) -> None:
    start_words(study, "por favor", "el café")
    assert dictate(study, "por favor", "Un café, por favor.", "Un cama, por favor") == {
        "el café": 1
    }
    ((rating, correct),) = study.db.conn.execute("SELECT rating, correct FROM review")
    assert (rating, correct) == (3, 0)
    assert [m.es for m in study.db.mistakes()] == ["el café"]


def test_diff_does_not_mark_capitals() -> None:
    want, got = diff("El hombre", "el hombre")
    assert want == [("El hombre", True)]
    assert got == [("el hombre", True)]


# Mistakes


def test_two_right_answers_fix_a_mistake(study: Study) -> None:
    learn(study)
    item = study.db.item_ids()["el hombre"]
    go(study.drill([item]), wrong="la hombre")
    (mistake,) = study.db.mistakes()
    assert (mistake.category, mistake.count, mistake.fixed) == ("article", 1, False)
    session = study.fix([mistake])
    assert isinstance(session, ReviewSession)
    go(session)
    assert session.next() is None
    assert not study.db.mistakes()[0].fixed
    session = study.fix(study.db.mistakes())
    assert isinstance(session, ReviewSession)
    go(session)
    assert study.db.mistakes()[0].fixed
    go(study.drill([item]), wrong="la hombre")
    assert not study.db.mistakes()[0].fixed


def test_drill_repeats_what_went_wrong(study: Study) -> None:
    learn(study)
    ids = study.db.item_ids()
    session = study.drill([ids["el hombre"], ids["hola"]])
    assert go(session, wrong="x") == "el hombre"
    assert go(session) == "hola"
    assert go(session) == "el hombre"
    assert session.next() is None


def test_repeated_mistakes_get_an_extra_step(study: Study) -> None:
    learn(study)
    item = study.db.item_ids()["el hombre"]
    go(study.drill([item]), wrong="la hombre")
    assert "mistakes" not in [p.step.name for p in study.plan()]
    go(study.drill([item]), wrong="la hombre")
    assert study.repeated_mistakes() == [item]
    assert "mistakes" in [p.step.name for p in study.plan()]
    session = study.drill(study.repeated_mistakes() * 2)
    go(session)
    go(session)
    assert study.repeated_mistakes() == []


# The plan


def test_the_plan_is_saved_per_day(study: Study, clock: Clock) -> None:
    study.save_step(STEPS[0], 4, "done")
    study.save_step(STEPS[1], 7)
    again = Study(study.db, UNITS, WORDS, Config(), GRAMMAR, clock).plan()
    assert [(p.answered, p.state) for p in again[:2]] == [(4, "done"), (7, "")]
    assert again[1].left == STEPS[1].exercises - 7
    clock.now += timedelta(days=1)
    assert all((p.answered, p.state) == (0, "") for p in study.plan())


def test_kinds_are_shuffled_and_all_last_until_near_the_end(study: Study) -> None:
    learn(study)
    study._rng = random.Random(1)
    turns: list[str] = []
    while (turn := study.pick(turns[-1] if turns else "")) is not None:
        turns.append(turn.step.name)
        answered = turn.answered + min(turn.step.in_a_row, turn.left)
        study.save_step(turn.step, answered, "done" if answered >= turn.step.exercises else "")
    counts = {s.name: turns.count(s.name) * s.in_a_row for s in STEPS if turns.count(s.name)}
    assert counts == {s.name: s.exercises for s in STEPS if s.name not in ("mistakes", "voices")}
    assert len(set(turns[:12])) >= 4
    assert all(a != b for a, b in pairwise(turns[: len(turns) * 2 // 3]))


def test_after_the_plan_the_split_stays_but_is_mixed_more_finely(study: Study) -> None:
    learn(study, 60)
    study._rng = random.Random(1)
    for step in STEPS:
        if step.name != "mistakes":
            study.save_step(step, step.exercises)
    done: Counter[str] = Counter()
    kinds: list[str] = []
    for _ in range(400):
        step = study.pick_extra(kinds[-1] if kinds else "")
        kinds.append(step.name)
        for _ in range(step.extra_in_a_row):
            study.count_exercise(step.name)
            done[step.name] += 1
    assert study.extra() == done.total()
    assert all(a != b for a, b in pairwise(kinds))
    planned = {s.name: s.exercises for s in STEPS if s.name not in ("mistakes", "voices")}
    assert set(done) == set(planned)
    for name, exercises in planned.items():
        share = exercises / sum(planned.values())
        assert done[name] / done.total() == pytest.approx(share, abs=0.03)


def test_extra_exercises_leave_out_what_was_skipped_or_needs_the_microphone(study: Study) -> None:
    study.save_step(next(s for s in STEPS if s.name == "hear"), 0, "skipped")
    kinds = {study.pick_extra(use_mic=False).name for _ in range(200)}
    assert kinds == {"review", "grammar"}


def test_new_repeated_mistakes_do_not_open_a_finished_plan(
    study: Study, clock: Clock, monkeypatch: pytest.MonkeyPatch
) -> None:
    learn(study)
    for step in STEPS:
        if step.name != "mistakes":
            study.save_step(step, step.exercises, "done")
    assert study.pick() is None
    item = study.db.item_ids()["el hombre"]
    for _ in range(2):
        go(study.drill([item]), wrong="la hombre")
    assert study.repeated_mistakes()
    assert study.pick() is None
    assert "mistakes" not in [p.step.name for p in study.plan()]
    monkeypatch.setattr(study.db, "recent_items", lambda _count: [])  # not asked just now
    assert "mistakes" in {study.pick_extra().name for _ in range(300)}
    clock.now += timedelta(days=1)
    assert "mistakes" in [p.step.name for p in study.plan()]


def test_exercises_fill_the_plan_first_and_the_rest_is_extra(study: Study, clock: Clock) -> None:
    def hear() -> tuple[int, int, str]:
        return next((p.answered, p.left, p.state) for p in study.plan() if p.step.name == "hear")

    for _ in range(3):
        study.count_exercise("hear")
    assert (hear(), study.extra()) == ((3, 1, ""), 0)
    for _ in range(3):
        study.count_exercise("hear")
    assert (hear(), study.extra()) == ((6, 0, "done"), 2)
    assert study.pick() is not None  # the other kinds are still open
    clock.now += timedelta(days=1)
    assert (hear(), study.extra()) == ((0, 4, ""), 0)


def test_after_many_of_one_kind_it_still_comes_up(study: Study) -> None:
    learn(study, 60)
    for _ in range(300):
        study.count_exercise("review")
    kinds = [study.pick_extra().name for _ in range(100)]
    assert 5 < kinds.count("review") < 50


def test_dictation_waits_for_the_first_words(study: Study) -> None:
    assert all((p := study.pick()) and p.step.name != "dictation" for _ in range(50))


def test_new_words_do_not_pile_up_on_days_off(study: Study, clock: Clock) -> None:
    learn(study, 20)
    assert study.review().counts()[1] == 0
    clock.now += timedelta(days=7)
    assert study.review().counts()[1] == Config().new_per_day


def test_a_turn_ends_after_its_exercises() -> None:
    turn = Turn(3)
    assert [turn.question_done() for _ in range(3)] == [False, False, True]


def test_listen_and_repeat_starts_with_the_least_recorded(study: Study, tmp_path: Path) -> None:
    assert [i.es for i in study.to_repeat()] == [p.es for p in study.weakest_unit().snippets]
    learn(study)
    first = study.to_repeat()[0]
    study.db.add_take(first.id, tmp_path / "x.wav")
    items = study.to_repeat()
    assert items[0].id != first.id
    assert len({i.id for i in items}) == len(items)


def test_weakest_unit(study: Study) -> None:
    for unit in UNITS:
        for pair in unit.pairs:
            wrong = unit is UNITS[2]
            study.db.add_pair_answer(pair.contrast, pair.a.es, (pair.b if wrong else pair.a).es)
    assert study.weakest_unit() is UNITS[2]


def test_a_hard_pair_of_sounds_comes_more_often(study: Study) -> None:
    unit = next(u for u in UNITS if len({p.contrast for p in u.pairs}) > 2)
    hard = unit.pairs[0].contrast
    for pair in [p for u in UNITS for p in u.pairs] * 4:
        wrong = pair.contrast == hard
        study.db.add_pair_answer(pair.contrast, pair.a.es, (pair.b if wrong else pair.a).es)
    quiz = study.quiz()
    asked = []
    for _ in range(200):
        quiz.next()
        asked.append(quiz.pair)
    counts = Counter(p.contrast for p in asked)
    assert counts[hard] > 100
    assert len(counts) > 1
    mine = {p.a.es for p in unit.pairs if p.contrast == hard}
    assert {p.a.es for p in asked if p.contrast == hard} == mine


def test_verbs_of_the_current_rule_are_learned_first(study: Study) -> None:
    learn(study)
    assert study.wanted_verbs() == []
    study.db.add_rule("persons", study._clock(), "{}")
    wanted = study.wanted_verbs()
    assert "hablar" in wanted
    session = study.review()
    session.add_new_words(3)
    new = []
    while len(new) < 3:
        q = session.next()
        assert q
        if q.card is None:
            new.append(q.word.es)
            session.rate(q, 3, 0)
        elif q.kind == RECOGNISE:
            session.rate(q, 3, 0)
        else:
            session.answer(q, q.word.es, 0)
    assert set(new) <= set(wanted)


def today(study: Study, turns: int) -> list[tuple[str, int, int | None]]:
    """Plays review, dictation and grammar turns as Today mixes them, and never finishes a step:
    (kind, word, others in between if too few) for each question."""
    asked, last = [], ""
    for _ in range(turns):
        progress = study.pick(last, use_mic=False)
        assert progress
        last = progress.step.name
        if last == "grammar":
            grammar = study.grammar()
            for _ in range(progress.step.in_a_row):
                step = grammar.next()
                if isinstance(step, Lesson):
                    grammar.learned(step)
                    step = grammar.next()
                assert isinstance(step, Exercise)
                grammar.answer(step, step.expected, 0)
                asked.append((last, study.db.item_ids()[step.sentence.verb], None))
        elif last in ("review", "dictation"):
            session = study.review() if last == "review" else study.dictation()
            for _ in range(progress.step.in_a_row):
                q = session.next()
                assert q
                asked.append((q.kind, q.item_id, q.others))
                if q.kind == RECOGNISE:
                    session.rate(q, 3, 0)
                else:
                    session.answer(q, q.expected, 0)
    return asked


def test_words_are_spaced_out_across_all_kinds_of_exercises(study: Study) -> None:
    learn(study, 60)
    before = study.db.recent_items(10)[::-1]
    asked = today(study, 150)
    assert {kind for kind, _, _ in asked} == {RECOGNISE, PRODUCE, DICTATE, "grammar"}
    items = [*before, *(item for _, item, _ in asked)]
    for n, (kind, item, others) in enumerate(asked):
        assert others is None
        # A grammar rule has only so many verbs
        assert kind == "grammar" or item not in items[n : n + 10]


def test_steps_wait_if_they_could_only_repeat_what_was_just_asked(study: Study) -> None:
    learn(study, 3)
    assert study.dictation().next()
    assert all((p := study.pick()) and p.step.name != "dictation" for _ in range(50))
    learn(study, 57)
    assert any((p := study.pick()) and p.step.name == "dictation" for _ in range(100))


def test_the_sister_of_a_person_is_known_but_not_that_of_a_thing(study: Study) -> None:
    found = study.lexicon()
    assert [w.es for w in found.words_in("mi vecina")][-1] == "el vecino"
    for other in ("plata", "punta", "pasada"):  # silver, tip, last
        assert found.get(other) is None


def test_own_sentences_are_no_new_words(study: Study, clock: Clock) -> None:
    study.add_sentence(Draft("Yo leo mucho.", "Ich lese viel.", "I read a lot.", ""))
    clock.now += timedelta(days=2)
    card = next(c for c in study.db.cards((RECOGNISE,)))
    word = study.find("Yo leo mucho.")
    assert word
    study.review().rate(Question(word, card.item_id, RECOGNISE, card), 3, 0)
    assert study.db.last_answers(1) and study.summary()[2] == 0


def test_a_deleted_word_is_forgotten_although_another_one_comes(study: Study) -> None:
    def add(es: str) -> None:
        new = NewWord(es, "noun", "m", "das Ding", "the thing", "")
        example = Phrase(f"Es {es}.", "x", "x")
        study.add(Draft(es, "das Ding", "the thing", "", new=(new,), example=example))

    add("el broche")
    assert study.lexicon().get("broche")
    word = study.find("el broche")
    assert word
    study.remove(word)
    add("el buzo")
    assert study.lexicon().get("broche") is None
    assert study.lexicon().get("buzo")


def test_a_mistake_whose_rule_lacks_the_verb_still_gets_an_exercise(study: Study) -> None:
    session = study.grammar(aims=[Aim("poder", rule="gustar")])
    assert isinstance(session.next(), Exercise)
