"""What every screen needs, bundled."""

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from loro.audio.io import Audio
from loro.audio.recordings import Recording
from loro.audio.tts import Tts
from loro.config import Config
from loro.core.db import Database
from loro.core.translate import Translator


@dataclass(frozen=True)
class Services:
    db: Database
    audio: Audio
    tts: Tts
    config: Config
    takes_dir: Path
    translator: Translator | None = None
    recordings: Sequence[Recording] = ()
