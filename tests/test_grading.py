import unicodedata

import pytest

from loro.core.grading import Result, classify, diff, grade, normalise

CASES = [
    # The table in SPEC.md, section 9
    ("está", "está", Result.EXACT),
    ("está", "esta", Result.ACCENT),
    ("el año", "el ano", Result.SPELLING),
    ("la mesa", "el mesa", Result.ARTICLE),
    ("la mesa", "mesa", Result.ARTICLE),
    ("el mercado", "el mercdo", Result.SPELLING),
    ("la mesa", "la casa", Result.WRONG_WORD),
    # Accents
    ("esta", "está", Result.ACCENT),
    ("el móvil", "el movíl", Result.ACCENT),
    ("la vergüenza", "la verguenza", Result.ACCENT),
    ("el año", "año", Result.ARTICLE),
    ("el móvil", "la movil", Result.ARTICLE),
    ("mañana", "manana", Result.SPELLING),
    # Ignored: case, outer spaces, ¿¡ and final punctuation
    ("¿cómo estás?", "Cómo estás", Result.EXACT),
    ("¿cómo estás?", "como estas?", Result.ACCENT),
    ("hola", "  ¡HOLA!  ", Result.EXACT),
    ("la cuenta, por favor", "la cuenta,  por favor.", Result.EXACT),
    # Neither article nor small distance
    ("rojo", "el rojo", Result.ARTICLE),
    ("sol", "sal", Result.WRONG_WORD),
    ("hola", "", Result.WRONG_WORD),
    ("el", "la", Result.WRONG_WORD),
]


@pytest.mark.parametrize(("expected", "typed", "result"), CASES)
def test_classify(expected: str, typed: str, result: Result) -> None:
    for form_a in ("NFC", "NFD"):
        for form_b in ("NFC", "NFD"):
            a, b = unicodedata.normalize(form_a, expected), unicodedata.normalize(form_b, typed)
            assert classify(a, b) is result


def test_ratings() -> None:
    assert grade("está", "está").rating == 3
    assert grade("está", "esta").rating == 2
    assert grade("está", "esta").correct
    strict = grade("está", "esta", strict_accents=True)
    assert (strict.result, strict.rating, strict.correct) == (Result.ACCENT, 1, False)
    assert grade("la mesa", "el mesa").rating == 1


def test_normalise_keeps_accents() -> None:
    assert normalise(" ¿Qué? ") == "qué"


def test_diff_shows_both_texts_exactly() -> None:
    want, got = diff("el Año", "el  ano")
    assert "".join(p for p, _ in want) == "el Año"
    assert "".join(p for p, _ in got) == "el  ano"
    assert ("ñ", False) not in got
    assert any("ñ" in p and not same for p, same in want)
