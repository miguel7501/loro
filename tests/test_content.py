import random
import re
import subprocess

import pytest

from loro.config import REPO_DATA
from loro.core.content import load_units
from loro.core.quiz import PairQuiz

UNITS = load_units(REPO_DATA)
PAIRS = [p for u in UNITS for p in u.pairs]


def espeak(text: str) -> list[str]:
    out = subprocess.run(
        ["espeak-ng", "-v", "es", "-q", "--ipa", "--sep=_", "--", text],
        capture_output=True,
        check=True,
        text=True,
    ).stdout
    return re.split(r"[_\s]+", out.replace("ˈ", "").replace("ˌ", "").strip())


def test_units_are_complete() -> None:
    assert [u.id for u in UNITS] == ["vowels", "s-z", "tap", "trill"]
    for u in UNITS:
        assert 6 <= len(u.snippets) <= 10
        assert u.pairs
        assert all((u.explain, u.german, u.english, u.tip))
        assert all(s.es and s.de and s.en for s in u.snippets)


def test_every_pair_in_the_file_belongs_to_a_unit() -> None:
    lines = (REPO_DATA / "minimal_pairs.tsv").read_text(encoding="utf-8").splitlines()
    assert len(PAIRS) == len(lines) - 1


def test_sentences() -> None:
    for p in PAIRS:
        assert p.sentence.count("{}") == 1
        assert p.sentence_gloss.count("…") == 2 or p.a.es == "caro"  # the gloss gives both readings
        assert p.gapped.count("___") == 1
    (sample,) = [p for p in PAIRS if p.a.es == "habla"]
    assert sample.spoken(sample.b) == "Hable más despacio, por favor."


@pytest.mark.parametrize("pair", PAIRS, ids=lambda p: f"{p.a.es}-{p.b.es}")
def test_pair_differs_in_exactly_its_contrast(pair) -> None:
    a, b = espeak(pair.spoken(pair.a)), espeak(pair.spoken(pair.b))
    assert len(a) == len(b)
    x, y = pair.contrast.split("/")
    # A d between vowels is the soft ð.
    assert [(p, q) for p, q in zip(a, b, strict=True) if p != q] == [(x, y.replace("d", "ð"))]


def test_quiz_asks_every_pair_and_both_sides() -> None:
    quiz = PairQuiz(PAIRS, random.Random(1))
    seen, sides = [], set()
    for _ in PAIRS:
        seen.append(quiz.pair)
        sides.add(quiz.target)
        quiz.answer(quiz.target)
        quiz.next()
    assert len(set(seen)) == len(PAIRS)
    assert sides == {1, 2}
    assert (quiz.right, quiz.asked) == (len(PAIRS), len(PAIRS))


def test_only_the_first_answer_counts() -> None:
    quiz = PairQuiz(PAIRS, random.Random(1))
    quiz.answer(3 - quiz.target)
    with pytest.raises(RuntimeError):
        quiz.answer(quiz.target)
    assert (quiz.right, quiz.asked) == (0, 1)
