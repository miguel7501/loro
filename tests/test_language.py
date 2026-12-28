import ast
import re
import tomllib
from collections.abc import Iterator
from pathlib import Path

import pytest
from test_screens import run
from textual.pilot import Pilot

from loro.app import RESTART
from loro.config import REPO_DATA, Config, interface_language, language_file
from loro.core import ask, explain, language, tips, translate
from loro.core.content import load_units, load_words
from loro.core.grammar import load_grammar
from loro.core.in_german import INSTEAD, note_language, told
from loro.core.language import tr
from loro.core.study import STEPS
from loro.core.verbs import load_verbs
from loro.screens.home import Home

SOURCE = Path(__file__).parent.parent / "src/loro"
NAMES = re.compile(r"\{[^}]*\}")


@pytest.fixture
def german() -> Iterator[None]:
    language.use(language.GERMAN, REPO_DATA)
    yield


def in_the_code() -> set[str]:
    """Every text that is given to tr() or later(), and the names of the keys."""
    found: set[str] = set()
    for file in SOURCE.rglob("*.py"):
        for node in ast.walk(ast.parse(file.read_text(encoding="utf-8"))):
            if not isinstance(node, ast.Call):
                continue
            name = node.func.id if isinstance(node.func, ast.Name) else ""
            place = {"tr": 0, "later": 0, "Binding": 2}.get(name)
            if place is not None and len(node.args) > place:
                argument = node.args[place]
                if isinstance(argument, ast.Constant) and isinstance(argument.value, str):
                    found.add(argument.value)
    return found


def test_every_text_is_translated_and_none_is_left_over() -> None:
    german = tomllib.loads((REPO_DATA / "de/interface.toml").read_text(encoding="utf-8"))["texts"]
    needed = in_the_code() - {""}
    others = {name.capitalize() for name in Home.TABS} | {"done", "skipped"}
    assert needed | others == set(german)
    for english, translation in german.items():
        assert set(NAMES.findall(english)) == set(NAMES.findall(translation)), english
        ends = re.compile(r"^\s*|\s*$")
        assert ends.findall(english)[0] == ends.findall(translation)[0], english
        assert english[-1].isspace() == translation[-1].isspace(), english


def test_lessons_and_notes_are_translated(german: None) -> None:
    verbs = load_verbs(REPO_DATA)
    words, units = load_words(REPO_DATA), load_units(REPO_DATA)
    rules = load_grammar(REPO_DATA, verbs)
    language.use(language.ENGLISH, REPO_DATA)
    for new, old in zip(words, load_words(REPO_DATA), strict=True):
        assert new.note and new.note != old.note, new.es
        assert (new.de, new.en) == (old.de, old.en)
    for new, old in zip(rules.rules, load_grammar(REPO_DATA, verbs).rules, strict=True):
        assert new.title and new.text != old.text, new.id
    for new, old in zip(units, load_units(REPO_DATA), strict=True):
        assert new.explain != old.explain and new.tip != old.tip, new.id


def test_titles_fit_into_the_plan_for_today(german: None) -> None:
    assert max(len(tr(step.title)) for step in STEPS) <= 21


def test_models_are_told_to_write_german(german: None) -> None:
    small = "gemma"
    prompts = [
        translate.PROMPT, ask.NEW_CARD, ask.SENTENCE_CARD, ask.CHANGE_CARD, ask.CORRECT_CARD,
        explain.PROMPT, *(tips.tips(small, job) for job in tips._SMALL),
    ]  # fmt: skip
    language.use(language.ENGLISH, REPO_DATA)
    everything = "\n".join(
        [*prompts[: -len(tips._SMALL)], *(tips.tips(small, job) for job in tips._SMALL)]
    )
    assert [old for old in INSTEAD if old not in everything] == []
    assert told(everything) == everything
    language.use(language.GERMAN, REPO_DATA)
    changed = told(everything)
    assert not re.search(r"note[^.\n]{0,20} in English|short English sentence", changed)


def test_the_language_is_chosen_in_the_app_the_settings_or_the_system(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    for name in ("LC_ALL", "LC_MESSAGES"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("LANG", "de_DE.UTF-8")
    assert interface_language(Config()) == "de"
    assert interface_language(Config(language="en")) == "en"
    monkeypatch.setenv("LANG", "en_US.UTF-8")
    assert interface_language(Config()) == "en"

    async def steps(pilot: Pilot, *_: object) -> None:
        await pilot.press("L")
        assert pilot.app.return_value == RESTART

    run(tmp_path, steps, tab="1")
    assert language_file().read_text(encoding="utf-8") == "de"
    assert interface_language(Config(language="en")) == "de"


def test_german_notes_get_a_reminder_after_the_spanish_words(german: None) -> None:
    assert "auf Deutsch" in note_language()
    language.use(language.ENGLISH, REPO_DATA)
    assert note_language() == ""


def test_the_start_screen_in_german(tmp_path: Path, german: None) -> None:
    async def steps(pilot: Pilot, *_: object) -> None:
        assert isinstance(pilot.app.screen, Home)
        shown = " ".join(str(w.render()) for w in pilot.app.screen.query("Static"))
        assert "Drück Enter zum Starten." in shown
        assert "Press" not in shown

    run(tmp_path, steps, tab="1")


def test_line_breaks_and_length_fit_the_english() -> None:
    """Translations that moved to a neighbouring line had other line breaks and lengths."""
    texts = tomllib.loads((REPO_DATA / "de/interface.toml").read_text(encoding="utf-8"))["texts"]
    for en, de in texts.items():
        assert en.count("\n") == de.count("\n"), en
        assert len(en) < 60 or 0.5 < len(de) / len(en) < 2, en
