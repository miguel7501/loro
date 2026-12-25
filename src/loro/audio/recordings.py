"""Sentences recorded by a native speaker from Castile, for Tatoeba.

The licence (CC BY-NC-ND 3.0) allows private use but no copies in this repository, so
`loro setup` downloads them."""

import csv
import re
import subprocess
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from loro.core.content import Phrase

SLOW = 0.7  # tempo of the slowed-down copy, at the same pitch
RATE = 32_000  # as recorded


@dataclass(frozen=True)
class Recording:
    audio_id: int
    phrase: Phrase
    folder: Path

    def path(self, *, slow: bool = False) -> Path:
        return self.folder / f"{self.audio_id}{'.slow' if slow else ''}.wav"

    @property
    def ready(self) -> bool:
        return self.path().exists() and self.path(slow=True).exists()


class Recordings:
    """Finds the recording of a text, for every text that the app says."""

    def __init__(self, listed: Iterable[Recording] = ()) -> None:
        self.listed = list(listed)
        self._found = {_key(r.phrase.es): r for r in self.listed}

    def find(self, text: str) -> Recording | None:
        """None if there is none, or if it is not downloaded yet."""
        recording = self._found.get(_key(text))
        return recording if recording and recording.ready else None


def _key(text: str) -> str:
    """Question and exclamation marks matter, since they change the melody."""
    return re.sub(r'[.,;:"“”«»]', "", text).lower().strip()


def load_recordings(data: Path, folder: Path) -> list[Recording]:
    """All that are listed, downloaded or not. Those without a translation are for texts that have
    it elsewhere."""
    with (data / "recordings.tsv").open(encoding="utf-8", newline="") as f:
        return [
            Recording(int(r["audio_id"]), Phrase(r["es"], r["de"], r["en"]), folder)
            for r in csv.DictReader(f, delimiter="\t", quoting=csv.QUOTE_NONE)
        ]


def convert(mp3: Path, recording: Recording) -> None:
    """Make the two WAV files that the app plays."""
    for slow in (True, False):
        target = recording.path(slow=slow)
        tmp = target.with_name(target.name + ".tmp")
        tempo = ["-af", f"atempo={SLOW}"] if slow else []
        output = ["-ac", "1", "-ar", str(RATE), "-c:a", "pcm_s16le", "-f", "wav", str(tmp)]
        subprocess.run(
            ["ffmpeg", "-nostdin", "-v", "error", "-y", "-i", str(mp3), *tempo, *output],
            check=True,
            timeout=60,
        )
        tmp.replace(target)
