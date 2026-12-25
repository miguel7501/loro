"""Sentences and words recorded in a studio by two native speakers from Spain.

They are from the Sharvard corpus (CC BY 4.0), which `loro setup` downloads. Both say the same
sentences. The man comes first; the computer voice was trained on him."""

import csv
import re
import subprocess
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from loro.core.content import Phrase

SLOW = 0.7  # tempo of the slowed-down copy, at the same pitch
RATE = 48_000  # as recorded
FADE = 0.006  # seconds, against clicks where a word was cut out


@dataclass(frozen=True)
class Recording:
    audio_id: int  # number of the sentence
    phrase: Phrase
    folder: Path
    cut: tuple[int, int] | None = None  # only this part, in milliseconds: a word of the sentence
    woman: bool = False

    @property
    def source(self) -> str:
        """In the archive of the corpus."""
        return f"sig/{'F' if self.woman else 'M'}/shd{self.audio_id:03}.wav"

    def path(self, *, slow: bool = False) -> Path:
        part = f".{self.cut[0]}-{self.cut[1]}" if self.cut else ""
        voice = "f" if self.woman else ""
        return self.folder / f"shd{self.audio_id:03}{voice}{part}{'.slow' if slow else ''}.wav"

    @property
    def ready(self) -> bool:
        return self.path().exists() and self.path(slow=True).exists()


class Recordings:
    """Finds the recordings of a text, for every text that the app says."""

    def __init__(self, listed: Iterable[Recording] = ()) -> None:
        self.listed = sorted(listed, key=lambda r: r.woman)
        self._found = defaultdict(list)
        for recording in self.listed:
            self._found[_key(recording.phrase.es)].append(recording)

    def find(self, text: str) -> list[Recording]:
        """Those that are downloaded, the man first."""
        return [r for r in self._found.get(_key(text), []) if r.ready]


def _key(text: str) -> str:
    """Question and exclamation marks matter, since they change the melody."""
    return re.sub(r'[.,;:"“”«»]', "", text).lower().strip()


def load_recordings(data: Path, folder: Path) -> list[Recording]:
    """All that are listed, downloaded or not. Only the man's sentences have a translation, so that
    each is one exercise."""
    found = []
    for r in _rows(data / "studio_sentences.tsv"):
        number = int(r["number"])
        found.append(Recording(number, Phrase(r["es"], r["de"], r["en"]), folder))
        found.append(Recording(number, Phrase(r["es"], "", ""), folder, woman=True))
    for r in _rows(data / "studio_words.tsv"):
        cut = int(r["start_ms"]), int(r["end_ms"])
        phrase = Phrase(r["es"], "", "")
        found.append(Recording(int(r["number"]), phrase, folder, cut, r["voice"] == "F"))
    return found


def _rows(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f, delimiter="\t", quoting=csv.QUOTE_NONE))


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
            str(RATE),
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
