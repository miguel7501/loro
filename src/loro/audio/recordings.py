"""Sentences and words recorded by native speakers from Spain.

- Studio: the male speaker of the Sharvard corpus (CC BY 4.0), on whom the computer voice was
  trained. Preferred, for its sound.
- arh from Castile, for Tatoeba (CC BY-NC-ND 3.0): private use is fine, but not copies in this
  repository.

`loro setup` downloads both."""

import csv
import re
import subprocess
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from loro.core.content import Phrase

SLOW = 0.7  # tempo of the slowed-down copy, at the same pitch
RATE, STUDIO_RATE = 32_000, 48_000  # as recorded
FADE = 0.006  # seconds, against clicks where a word was cut out


@dataclass(frozen=True)
class Recording:
    audio_id: int  # at Tatoeba, or minus the number of a studio sentence
    phrase: Phrase
    folder: Path
    cut: tuple[int, int] | None = None  # only this part, in milliseconds: a word of the sentence

    @property
    def studio(self) -> bool:
        return self.audio_id < 0

    @property
    def source(self) -> str:
        return f"shd{-self.audio_id:03}" if self.studio else str(self.audio_id)

    def path(self, *, slow: bool = False) -> Path:
        part = f".{self.cut[0]}-{self.cut[1]}" if self.cut else ""
        return self.folder / f"{self.source}{part}{'.slow' if slow else ''}.wav"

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


def load_words(data: Path, folder: Path) -> list[Recording]:
    """Words cut out of sentences, found by tools/cut_words.py. The studio ones come last, so that
    they win if a word is in both files."""
    found = []
    for name in ("recorded_words.tsv", "studio_words.tsv"):
        with (data / name).open(encoding="utf-8", newline="") as f:
            rows = list(csv.DictReader(f, delimiter="\t", quoting=csv.QUOTE_NONE))
        found += [
            Recording(
                int(r["audio_id"]),
                Phrase(r["es"], "", ""),
                folder,
                (int(r["start_ms"]), int(r["end_ms"])),
            )
            for r in rows
        ]
    return found


def convert(source: Path, recording: Recording) -> None:
    """Make the two WAV files that the app plays."""
    for slow in (True, False):
        target = recording.path(slow=slow)
        tmp = target.with_name(target.name + ".tmp")
        filters = []
        if recording.cut:
            start, end = (ms / 1000 for ms in recording.cut)
            filters = [
                f"atrim={start}:{end}",
                "asetpts=PTS-STARTPTS",
                f"afade=in:d={FADE}",
                f"afade=out:st={end - start - FADE:.3f}:d={FADE}",
            ]
        if slow:
            filters.append(f"atempo={SLOW}")
        effects = ["-af", ",".join(filters)] if filters else []
        output = [
            "-ac",
            "1",
            "-ar",
            str(STUDIO_RATE if recording.studio else RATE),
            "-c:a",
            "pcm_s16le",
            "-f",
            "wav",
            str(tmp),
        ]
        subprocess.run(
            ["ffmpeg", "-nostdin", "-v", "error", "-y", "-i", str(source), *effects, *output],
            check=True,
            timeout=60,
        )
        tmp.replace(target)
