import pytest
from rich.console import Console
from rich.text import Text

from loro.config import REPO_DATA
from loro.core.content import load_words
from loro.screens import theme
from loro.screens.answer import details
from loro.screens.columns import arrange

WORDS = {w.es: w for w in load_words(REPO_DATA)}
CONSOLE = Console()


def letters(text: Text) -> list[str]:
    return sorted(text.plain.split())


def test_short_text_is_left_alone() -> None:
    text = Text("one\n\ntwo")
    found = arrange(text, 200, 20, CONSOLE)
    assert (found.text, found.width, found.fits) == (text, 76, True)


@pytest.mark.parametrize("es", ["tener", "aprender", "acostarse", "ser"])
@pytest.mark.parametrize(
    ("room", "height"),
    [(127, 28), (112, 23), (182, 38), (90, 30), (72, 17), (52, 40), (42, 38), (25, 10)],
)
def test_nothing_is_lost_or_too_wide(es: str, room: int, height: int) -> None:
    text = details(WORDS[es])
    found = arrange(text, room, height, CONSOLE)
    assert letters(found.text) == letters(text)
    assert found.width <= room
    lines = found.text.split("\n")
    if found.width > 76 and room > 105:  # in columns
        assert max(line.cell_len for line in lines) <= found.width
        assert found.fits == (len(lines) <= height)


def test_a_column_does_not_end_with_a_heading() -> None:
    text = Text()
    for n in range(6):
        text.append(f"Title{n}\n", theme.HEADING).append("word " * 60 + "\n\n")
    found = arrange(text, 120, 8, CONSOLE)
    assert not found.fits
    assert "Title" not in found.text.plain.split("\n")[-1]
    first = [line[:58].strip() for line in found.text.plain.split("\n")]
    assert not [line for line in first if line][-1].startswith("Title")
