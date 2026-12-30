"""Memory aids (Eselsbrücken), found without being asked for and changed on request."""

from collections.abc import Iterator, Sequence
from pathlib import Path

import pytest
from test_screens import FakeAsker, press, run, study, text
from textual.widgets import Input

from loro.config import REPO_DATA, Config
from loro.core.ask import Call, Message, split_answer
from loro.core.content import load_words
from loro.core.memory_aid import NEW, PICK, find, fits, new_aid, suits
from loro.screens.review import Review

WORDS = {w.es: w for w in load_words(REPO_DATA)}
DECK = {w.es.split()[-1] for w in WORDS.values()}
BUSKER = '"Buscar" sounds like "busker": the busker is looking for coins.'
BUSCH = '"Buscar" sounds like "Busch": looking for a cat in the bush.'
BUS = '"Buscar" sounds like "bus": looking for the bus.'


class Ideas(FakeAsker):
    """Gives the next answer each time. The pick is the first idea, unless told otherwise."""

    def __init__(self, *answers: str, pick: str = "1", name: str = "llama.cpp") -> None:
        super().__init__(name)
        self.answers, self.pick = list(answers), pick

    def ask(self, system: str, messages: Sequence[Message], call: Call) -> Iterator[str]:
        self.reply = (
            self.pick if system.startswith(PICK) else self.answers.pop(0) if self.answers else ""
        )
        return super().ask(system, messages, call)


@pytest.mark.parametrize(
    ("es", "idea", "good"),
    [
        ("buscar", BUSKER, True),
        ("la mujer", '"Mujer" sounds like "Mutter": a mother is a woman.', True),
        ("el queso", "„Queso“ klingt wie „Küss es“: Küss den Käse.", True),
        ("la calle", '"Calle" sounds like "Kalle": Kalle walks down the street.', True),
        ("caro", '"Caro" sounds like "car": a car is expensive.', True),
        ("aprender", '"Aprender" sounds like "learn": you learn.', False),
        ("trabajar", 'A "trabajador" has to "trabajar" all day.', False),
        ("la silla", '"Silla" sounds like "Silla": she sits on a chair.', False),
        ("buscar", "You look for coins.", False),
        ("buscar", BUSKER + " And so on." * 30, False),
    ],
)
def test_only_words_that_sound_alike_help(es: str, idea: str, good: bool) -> None:
    assert bool(fits(es, idea, DECK)) is good


def test_it_tries_twice_and_then_stops() -> None:
    word = WORDS["buscar"]
    assert (
        find(Ideas(f"1. {BUS}\nbuscar (to look for): {BUSKER}", pick="2"), word, [], DECK, Call())
        == BUSKER
    )
    again = Ideas("No idea.", BUSKER)
    assert find(again, word, [BUS], DECK, Call()) == BUSKER
    assert BUS in again.asked[0][1][0].text  # not the old one again
    assert "No idea." in again.asked[1][1][0].text
    wished = Ideas('"Buscar" is like "Picard": he looks for lights.')
    assert "Picard" in find(wished, word, [], DECK, Call(), wish="one with Picard, please")
    assert "one with Picard, please" in wished.asked[0][1][0].text
    assert "one with Picard, please" in wished.asked[1][0]  # the pick knows it, too
    never = Ideas(BUS, BUSKER, "more", pick="0")
    assert find(never, word, [], DECK, Call()) == ""
    assert len(never.asked) == 4  # two times ideas, two times the pick
    assert not suits(WORDS["de"])
    assert not suits(WORDS["no entiendo"])


def test_the_line_for_the_app() -> None:
    said = "Gern.\nAID: Buscar sounds like busker."
    assert new_aid(said) == "Buscar sounds like busker."
    assert split_answer(said)[0] == split_answer("Gern.\nAI")[0] == "Gern."
    assert new_aid("AID: none") == ""
    assert new_aid("Gern.") is None
    assert new_aid("AID: new") == NEW


def test_new_words_get_one_and_e_and_ask_change_it(tmp_path: Path) -> None:
    local, claude = Ideas(), Ideas(name="Claude")

    async def script(pilot, _audio, db) -> None:  # type: ignore[no-untyped-def]
        async def wait() -> None:
            await pilot.app.workers.wait_for_complete()
            await pilot.pause()

        await pilot.app.push_screen(
            Review(pilot.app.services, study(pilot).drill([db.item_ids()["buscar"]]))
        )
        await wait()
        assert local.asked == []  # neither new nor wrong
        local.answers = [BUS]
        local.go.clear()
        pilot.app.screen.query_one(Input).value = "zzz"
        await pilot.press("enter")
        await pilot.pause()
        assert "Memory aid: looking for one…" in text(pilot, "#reveal")
        lines = text(pilot, "#reveal").count("\n")
        local.go.set()
        await wait()
        assert f"Memory aid: {BUS}   (e finds" in text(pilot, "#reveal")
        assert text(pilot, "#reveal").count("\n") == lines - 1  # takes the second one itself
        assert db.memory_aids("buscar", "en") == [BUS]

        local.answers = [BUS, BUS]  # nothing new, so the old one stays
        await press(pilot, "e")
        await wait()
        assert BUS in text(pilot, "#reveal")
        assert db.memory_aids("buscar", "en") == [BUS]
        assert claude.asked == []
        claude.answers = [BUSKER]
        await press(pilot, "E")
        await wait()
        assert BUSKER in text(pilot, "#reveal")
        assert len(claude.asked) == 1

        async def ask(question: str, *answers: str) -> None:
            local.answers = list(answers)
            pilot.app.screen.query_one(Input).value = question
            await press(pilot, "enter")
            await wait()

        await press(pilot, "a")
        await ask("Mine is the bus", f"Done.\nAID: {BUS}")
        assert f'The one for "buscar" now: {BUSKER}' in local.asked[-1][0]
        assert f"New memory aid: {BUS}" in text(pilot, "#answers")
        assert "AID:" not in text(pilot, "#answers")
        await ask("Too boring!", "Wait.\nAID: new", BUSCH)
        assert "will be on the card" in text(pilot, "#answers")
        assert "Too boring!" in local.asked[-2][1][0].text
        assert db.memory_aids("buscar", "en")[-1] == BUSCH
        await ask("None, please", "Gone.\nAID: none")
        assert "The memory aid is gone." in text(pilot, "#answers")
        await press(pilot, "escape", "escape")
        assert "Memory aid" not in text(pilot, "#reveal")

    run(tmp_path, script, askers=[local, claude], config=Config(explain_mistakes=False))


def test_none_found_is_not_looked_for_again(tmp_path: Path) -> None:
    local = Ideas()

    async def script(pilot, _audio, db) -> None:  # type: ignore[no-untyped-def]
        app, word = pilot.app, WORDS["buscar"]
        for _ in range(2):
            app.want_aid(word)
            await app.workers.wait_for_complete()
            await pilot.pause()
        assert len(local.asked) == 2  # one search with its second try
        assert db.memory_aids("buscar", "en") == [""]

    run(tmp_path, script, askers=[local], config=Config())


def test_trouble_is_no_reason_to_give_up(tmp_path: Path) -> None:
    broken, claude = FakeAsker("llama.cpp", "broken"), FakeAsker("Claude")

    async def script(pilot, _audio, db) -> None:  # type: ignore[no-untyped-def]
        pilot.app.want_aid(WORDS["buscar"])
        await pilot.app.workers.wait_for_complete()
        await pilot.pause()
        assert broken.asked
        assert db.memory_aids("buscar", "en") == []
        assert not pilot.app._notifications
        pilot.app.services.askers[:] = [claude]
        pilot.app.want_aid(WORDS["buscar"])
        await pilot.app.workers.wait_for_complete()
        assert claude.asked == []  # never without being asked

    run(tmp_path, script, askers=[broken], config=Config())


def test_a_new_word_has_it_with_the_answer(tmp_path: Path) -> None:
    async def script(pilot, _audio, db) -> None:  # type: ignore[no-untyped-def]
        await press(pilot, "enter")
        await pilot.app.workers.wait_for_complete()
        await pilot.pause()
        screen = pilot.app.screen
        assert screen.is_new
        assert len(local.asked) >= 2  # also for the next one
        assert "Memory aid" not in text(pilot, "#reveal")
        await press(pilot, "enter")
        assert "Memory aid: found none." in text(pilot, "#reveal") or not suits(
            screen.question.word
        )

    local = Ideas()
    run(tmp_path, script, tab="3", askers=[local], config=Config())
