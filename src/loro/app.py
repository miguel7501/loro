"""Textual app and command line entry point."""

import sys
from pathlib import Path

from textual.app import App

from loro.audio.io import Audio
from loro.audio.tts import VOICE, Tts
from loro.config import Config, data_dir, load_config
from loro.core.db import Database, Item
from loro.screens.listen_repeat import ListenRepeat


class LoroApp(App[None]):
    TITLE = "loro"

    def __init__(
        self, item: Item, db: Database, audio: Audio, tts: Tts, config: Config, takes: Path
    ) -> None:
        super().__init__()
        self.audio = audio
        self.first_screen = ListenRepeat(item, db, audio, tts, config, takes)

    def on_mount(self) -> None:
        self.push_screen(self.first_screen)

    def on_unmount(self) -> None:
        self.audio.close()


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
    item = db.first_item()
    if item is None:
        raise SystemExit("No phrases yet. Run: uv run loro setup")
    LoroApp(item, db, Audio(), Tts(data / "voices", data / "tts"), config, data / "takes").run()
    db.close()


if __name__ == "__main__":
    main()
