from pathlib import Path

import pytest
from test_screens import run
from textual.pilot import Pilot
from textual.widgets._footer import FooterKey

from loro.config import REPO_DATA
from loro.core import language
from loro.screens.key_bar import KeyBar, fitting


def test_keys_that_do_not_fit_are_left_out_but_never_the_last_ones() -> None:
    assert fitting([5, 5, 5, 5], 20, 1, 2) == [[0, 1, 2, 3]]
    assert fitting([5, 5, 5, 5], 15, 1, 3) == [[0, 1, 3]]
    assert fitting([5, 5, 5, 5], 10, 2, 3) == [[0, 1], [2, 3]]
    assert fitting([5, 5, 5, 5], 5, 2, 3) == [[0], [3]]
    assert fitting([], 5, 1, 0) == [[]]


@pytest.mark.parametrize("interface", language.LANGUAGES)
@pytest.mark.parametrize("size", [(80, 24), (60, 50), (120, 40)])
def test_help_and_quit_are_always_visible(
    tmp_path: Path, interface: str, size: tuple[int, int]
) -> None:
    language.use(interface, REPO_DATA)

    async def steps(pilot: Pilot, *_: object) -> None:
        for tab in "1234567":
            await pilot.press(tab)
            await pilot.pause()
            keys = {k.key: k for k in pilot.app.screen.query_one(KeyBar).query(FooterKey)}
            assert {"enter", "question_mark", "q"} <= set(keys), tab
            assert all(k.region.right <= size[0] for k in keys.values()), tab

    run(tmp_path, steps, tab="1", size=size)
