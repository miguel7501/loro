"""What every screen needs, bundled."""

from dataclasses import dataclass
from pathlib import Path

from loro.audio.io import Audio
from loro.audio.tts import Tts
from loro.config import Config
from loro.core.db import Database


@dataclass(frozen=True)
class Services:
    db: Database
    audio: Audio
    tts: Tts
    config: Config
    takes_dir: Path
