"""Textual app and command line entry point."""

import sys

from textual.app import App

from loro.audio.io import Audio, AudioError
from loro.audio.tts import VOICE, Tts
from loro.config import REPO_DATA, data_dir, load_config
from loro.core.content import Unit, load_units
from loro.core.db import Database
from loro.screens.sounds import Sounds
from loro.services import Services


class LoroApp(App[None]):
    TITLE = "loro"

    def __init__(self, services: Services, units: list[Unit]) -> None:
        super().__init__()
        self.services, self.units = services, units

    def on_mount(self) -> None:
        try:
            self.services.audio.wake_output()
        except (AudioError, OSError) as error:
            self.notify(f"No sound output: {error}", severity="error")
        self.push_screen(Sounds(self.services, self.units))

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
    LoroApp(Services(db, Audio(), tts, config, data / "takes"), load_units(REPO_DATA)).run()
    db.close()


if __name__ == "__main__":
    main()
