import socket
from collections.abc import Iterator

import pytest
from textual import _wait

from loro.config import REPO_DATA
from loro.core import language
from loro.core.subjects import show_subjects


@pytest.fixture(autouse=True)
def no_network(monkeypatch: pytest.MonkeyPatch) -> None:
    """The whole suite must pass offline: any attempt to connect fails the test."""

    def blocked(*args: object) -> None:
        raise AssertionError(f"network access blocked: {args[1:]}")

    monkeypatch.setattr(socket.socket, "connect", blocked)
    monkeypatch.setattr(socket.socket, "connect_ex", blocked)
    monkeypatch.setattr(socket, "getaddrinfo", blocked)


@pytest.fixture(autouse=True)
def short_waits(monkeypatch: pytest.MonkeyPatch) -> None:
    """Textual looks every 20 ms whether the app is idle, several times for each key."""
    monkeypatch.setattr(_wait, "SLEEP_GRANULARITY", 1 / 200)
    monkeypatch.setattr(_wait, "SLEEP_IDLE", 1 / 1000)


@pytest.fixture(autouse=True)
def plain_sentences() -> None:
    """As in the data. test_subjects.py turns the pronouns in grey on."""
    show_subjects(False)


@pytest.fixture(autouse=True)
def english_interface() -> Iterator[None]:
    language.use(language.ENGLISH, REPO_DATA)
    yield
    language.use(language.ENGLISH, REPO_DATA)
