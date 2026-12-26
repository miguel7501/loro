import os

import pytest

from loro.app import use_exact_colours


@pytest.mark.parametrize(
    ("term", "before", "after"),
    [
        ("xterm-256color", None, "truecolor"),  # over ssh
        ("tmux-256color", "24bit", "24bit"),
        ("linux", None, None),  # the text console has 16
    ],
)
def test_colours_do_not_depend_on_the_connection(
    monkeypatch: pytest.MonkeyPatch, term: str, before: str | None, after: str | None
) -> None:
    monkeypatch.setenv("TERM", term)
    monkeypatch.setenv("COLORTERM", "x")  # so that it is restored
    if before is None:
        monkeypatch.delenv("COLORTERM")
    else:
        monkeypatch.setenv("COLORTERM", before)
    use_exact_colours()
    assert os.environ.get("COLORTERM") == after
