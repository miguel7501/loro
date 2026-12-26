"""Mistakes that the language model explains without being asked."""

from pathlib import Path

import pytest
from test_screens import FakeAsker, learn, press, run, study, text
from textual.widgets import Input

from loro.config import REPO_DATA
from loro.core.content import load_words
from loro.core.explain import facts, worth_it
from loro.core.grading import grade
from loro.core.vocabulary import Lexicon
from loro.screens.answer import explanation
from loro.screens.ask import AskScreen
from loro.screens.dictation import Dictation
from loro.screens.grammar import GrammarScreen
from loro.screens.review import Review

WHY = '"Hambre" means hunger.'


@pytest.mark.parametrize(
    ("typed", "explained"),
    [
        ("el hombre", False),
        ("la hombre", True),
        ("el hombra", False),
        ("el hambre", True),
        ("el queso", True),
    ],
)
def test_only_real_mistakes_are_explained(typed: str, explained: bool) -> None:
    lexicon = Lexicon(load_words(REPO_DATA), {})
    right = "el hombre"
    assert worth_it(grade(right, typed), right, typed, lexicon) is explained
    assert not worth_it(grade(right, ""), right, "", lexicon)
    assert not worth_it(grade("el árbol", "el arbol"), "el árbol", "el arbol", lexicon)


def test_the_facts_are_about_what_differs() -> None:
    lexicon = Lexicon(load_words(REPO_DATA), {})
    told = facts("Tengo un perro.", "Tengo un gato.", lexicon)
    assert "el perro = der Hund" in told
    assert "Masculine." in told
    assert "tener" not in told
    assert "yo tengo" in facts("Tengo hambre.", "Tienes hambre.", lexicon)


@pytest.mark.parametrize("words", [0, 5, 20, 60])
def test_it_always_has_three_lines(words: int) -> None:
    lines = explanation("palabra. " * words, 80, "red").plain.split("\n")[1:]
    assert len(lines) == 3
    assert all(line.startswith("│") and len(line) <= 52 for line in lines)


@pytest.mark.parametrize("kind", ["review", "dictation", "grammar"])
def test_the_explanation_comes_without_moving_anything(tmp_path: Path, kind: str) -> None:
    asker = FakeAsker("llama.cpp", WHY)

    async def script(pilot, _audio, db) -> None:  # type: ignore[no-untyped-def]
        def lines() -> list[str]:
            return text(pilot, "#reveal").split("\n")

        async def answer_wrong() -> None:
            screen.query_one(Input).value = "zzzz"
            await pilot.press("enter")
            await pilot.pause()

        await press(pilot, "x")
        assert "mistakes explained" in pilot.app.screen.sub_title
        learn(pilot, 4)
        services, own = pilot.app.services, study(pilot)
        ids = [db.item_ids()[es] for es in ("hacer", "el hombre")]
        screen = {
            "review": lambda: Review(services, own.drill(ids)),
            "dictation": lambda: Dictation(services, own.dictation()),
            "grammar": lambda: GrammarScreen(services, own.grammar()),
        }[kind]()
        await pilot.app.push_screen(screen)
        await pilot.app.workers.wait_for_complete()
        await pilot.pause()
        assert len(asker.asked) == 1  # so that the model is loaded
        if kind == "grammar":
            await press(pilot, "enter")
        asker.go.clear()
        await answer_wrong()
        before = lines()
        assert "│ explaining…" in before
        size = screen.query_one("#card").outer_size
        asker.go.set()
        await pilot.app.workers.wait_for_complete()
        await pilot.pause(0.1)
        after = lines()
        assert f"│ {WHY}" in after
        assert len(after) == len(before)
        assert screen.query_one("#card").outer_size == size
        await press(pilot, "a")
        assert isinstance(pilot.app.screen, AskScreen)
        assert WHY in pilot.app.screen.card.text  # questions can be about it
        await press(pilot, "escape", "q", "n")

        asker.go.clear()
        await answer_wrong()
        call = asker.calls[-1]
        await pilot.press("n")  # without waiting for it
        await pilot.pause()
        assert call.stopped
        await press(pilot, "escape", "h")
        assert "│" not in text(pilot, "#reveal")
        assert "Correct: " in text(pilot, "#reveal")
        await press(pilot, "h")
        assert WHY in text(pilot, "#reveal")

    run(tmp_path, script, askers=[asker])


def test_trouble_is_told_in_the_same_place(tmp_path: Path) -> None:
    async def script(pilot, _audio, db) -> None:  # type: ignore[no-untyped-def]
        pilot.app.services.explainer.on = True
        review = Review(pilot.app.services, study(pilot).drill([db.item_ids()["hacer"]]))
        await pilot.app.push_screen(review)
        await pilot.pause()
        await press(pilot, *"zzzz", "enter")
        assert "│ No explanation: It is broken." in text(pilot, "#reveal")

    run(tmp_path, script, askers=[FakeAsker("llama.cpp", "broken")])
