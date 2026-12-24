"""Textual app and command line entry point."""

import sys

from textual.app import App

from loro.audio.io import Audio, AudioError
from loro.audio.tts import VOICE, Tts
from loro.config import REPO_DATA, data_dir, load_config
from loro.core.content import Unit, Word, load_units, load_words
from loro.core.db import Database
from loro.core.session import ReviewSession
from loro.screens import theme
from loro.screens.home import Home
from loro.services import Services


class LoroApp(App[None]):
    TITLE = "Loro"
    CSS = theme.CSS
    ENABLE_COMMAND_PALETTE = False

    def __init__(self, services: Services, units: list[Unit], words: list[Word]) -> None:
        super().__init__()
        self.services, self.units, self.words = services, units, words
        services.db.load_deck(words)
        self.register_theme(theme.THEME)
        self.theme = theme.THEME.name

    def new_session(self) -> ReviewSession:
        config = self.services.config
        return ReviewSession(
            self.services.db,
            self.words,
            new_per_day=config.new_per_day,
            strict_accents=config.strict_accents,
        )

    def on_mount(self) -> None:
        try:
            self.services.audio.wake_output()
        except (AudioError, OSError) as error:
            self.notify(f"No sound output: {error}", severity="error")
        self.push_screen(Home(self.services, self.units, self.new_session))

    def on_unmount(self) -> None:
        self.services.audio.close()


def main() -> None:
    args = sys.argv[1:]
    if args == ["setup"]:
        from loro import setup

        setup.run()
        return
    if args:
        raise SystemExit("usage: loro [setup]")
    try:
        config = load_config()
    except ValueError as error:
        raise SystemExit(f"Bad configuration: {error}") from error
    data = data_dir()
    if not (data / "voices" / f"{VOICE}.onnx.json").exists():
        raise SystemExit("First run: uv run loro setup")
    db = Database(data / "loro.db")
    tts = Tts(data / "voices", data / "tts")
    services = Services(db, Audio(), tts, config, data / "takes")
    LoroApp(services, load_units(REPO_DATA), load_words(REPO_DATA)).run()
    db.close()


if __name__ == "__main__":
    main()
