"""Pictures of Loro for the README: docs/*.png, with an empty profile and answers of a real model.

    uv run python tools/screenshots.py [NAME ...]

Needs chromium and the llama.cpp server of tools/compare_models.py. Nothing is played or recorded."""

import asyncio
import subprocess
import sys
import tempfile
from collections.abc import Awaitable, Callable
from pathlib import Path

from textual.pilot import Pilot

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT / "tests"))

from compare_models import GEMMA, LLAMA
from test_screens import FakeAudio, FakeTts, learn, press, study  # type: ignore

from loro.app import LoroApp
from loro.audio.recordings import Recordings
from loro.config import REPO_DATA, Config
from loro.core.content import load_units, load_words
from loro.core.db import Database
from loro.core.explain import Explainer
from loro.core.providers import LlamaCpp
from loro.core.subjects import show_subjects
from loro.screens.review import Review
from loro.services import Services

SIZE = (104, 36)


async def today(pilot: Pilot) -> None:
    await press(pilot, "1")


async def verb(pilot: Pilot) -> None:
    await _card(pilot, "tener", "tener")


async def mistake(pilot: Pilot) -> None:
    await _card(pilot, "pero", "perro")


async def ask(pilot: Pilot) -> None:
    await _card(pilot, "la carta", "la carta")
    await press(
        pilot,
        "a",
        *["space" if c == " " else c for c in "When do I use la tarjeta instead?"],
        "enter",
    )


async def _card(pilot: Pilot, es: str, typed: str) -> None:
    services = pilot.app.services  # type: ignore
    review = Review(services, study(pilot).drill([services.db.item_ids()[es]]))
    await pilot.app.push_screen(review)
    await pilot.pause()
    await press(pilot, *["space" if c == " " else c for c in typed], "enter")


SHOTS: dict[str, Callable[[Pilot], Awaitable[None]]] = {
    f.__name__: f for f in (today, verb, mistake, ask)
}


async def shoot(name: str, folder: Path) -> Path:
    db = Database(folder / f"{name}.db")
    services = Services(
        db,
        FakeAudio(),  # type: ignore
        FakeTts(),  # type: ignore
        Config(),
        folder / "takes",
        Recordings(()),
        [LlamaCpp(LLAMA, GEMMA)],
        Explainer(True),
    )
    app = LoroApp(services, load_units(REPO_DATA), load_words(REPO_DATA))
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause()
        learn(pilot, 8)
        await SHOTS[name](pilot)
        await pilot.app.workers.wait_for_complete()
        await pilot.pause(0.3)
        svg = folder / f"{name}.svg"
        svg.write_text(app.export_screenshot(title="Loro"), encoding="utf-8")
    db.close()
    return svg


def to_png(svg: Path, png: Path) -> None:
    """In a browser, as other programs lose spaces."""
    box = svg.read_text(encoding="utf-8").split('viewBox="0 0 ', 1)[1].split('"', 1)[0].split()
    width, height = (round(float(n)) for n in box)
    page = svg.with_suffix(".html")
    page.write_text(
        f'<body style="margin:0"><img src="{svg.name}" width="{width}" height="{height}">',
        encoding="utf-8",
    )
    command = ["chromium", "--headless", "--hide-scrollbars", f"--screenshot={png}"]
    command += [f"--window-size={width},{height}", "--default-background-color=00000000"]
    command += [f"--user-data-dir={svg.parent}/browser", page.as_uri()]
    subprocess.run(command, check=True, capture_output=True, timeout=60)


if __name__ == "__main__":
    show_subjects(True)
    (ROOT / "docs").mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory() as temporary:
        for shot in sys.argv[1:] or SHOTS:
            picture = asyncio.run(shoot(shot, Path(temporary)))
            to_png(picture, ROOT / "docs" / f"{shot}.png")
            print(f"docs/{shot}.png")
