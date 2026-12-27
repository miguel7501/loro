"""What every screen needs, bundled."""

from dataclasses import dataclass, field
from pathlib import Path

from loro.audio.io import Audio
from loro.audio.recordings import Recordings
from loro.audio.tts import Tts
from loro.config import Config
from loro.core.ask import Asker
from loro.core.db import Database
from loro.core.explain import Explainer
from loro.core.providers import next_asker


@dataclass(frozen=True)
class Services:
    db: Database
    audio: Audio
    tts: Tts
    config: Config
    takes_dir: Path
    recordings: Recordings = field(default_factory=Recordings)
    askers: list[Asker] = field(default_factory=list)  # the first one is used, Ctrl+T switches
    explainer: Explainer = field(default_factory=Explainer)

    def switch_asker(self) -> None:
        place = next_asker(self.askers)
        self.askers[:] = [*self.askers[place:], *self.askers[:place]]
