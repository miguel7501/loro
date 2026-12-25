"""Compare what a speech recogniser hears with the text of each recording.

    uv run python tools/check_recordings.py [--voice]

Uses voxtype with the Whisper model "base", which must be installed; its settings are not
changed. With --voice, the computer voice says the same sentences for comparison. A mismatch is a
reason to listen, not proof: the recogniser also makes mistakes."""

import re
import subprocess
import sys
import tempfile
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from loro.audio.io import write_wav
from loro.audio.recordings import Recording, load_recordings
from loro.audio.tts import Tts
from loro.config import REPO_DATA, data_dir

JOBS = 4
NUMBERS = "uno dos tres cuatro cinco seis siete ocho nueve diez once doce trece catorce quince"
DIGITS = {str(i): name for i, name in enumerate(NUMBERS.split(), 1)}
DIGITS |= {"20": "veinte", "30": "treinta", "100": "cien", "1000": "mil"}


def plain(text: str) -> str:
    """Without what cannot be heard: accents that only tell words apart, v and b, h, spaces."""
    for digits, name in DIGITS.items():
        text = re.sub(rf"\b{digits}\b", name, text)
    text = text.lower().replace("ñ", "\0")
    text = "".join(c for c in unicodedata.normalize("NFD", text) if not unicodedata.combining(c))
    text = re.sub(r"(?<!c)h", "", text.replace("v", "b"))
    return re.sub(r"[^\w\0]", "", text)


def heard(wav: Path, folder: Path) -> str:
    small = folder / f"{wav.name}.16k.wav"
    subprocess.run(
        ["ffmpeg", "-nostdin", "-v", "error", "-y", "-i", wav, "-ar", "16000", "-ac", "1", small],
        check=True,
    )
    command = ["voxtype", "-q", "--engine", "whisper", "--model", "base", "--language", "es"]
    result = subprocess.run(
        [*command, "transcribe", str(small)], capture_output=True, text=True, check=True, timeout=60
    )
    lines = [line for line in result.stdout.splitlines() if line.strip()]
    return lines[-1] if lines else ""


def main() -> None:
    folder = data_dir() / "recordings"
    ready = [r for r in load_recordings(REPO_DATA, folder) if r.ready]
    tts = Tts(data_dir() / "voices", data_dir() / "tts")
    with tempfile.TemporaryDirectory() as name:
        tmp = Path(name)

        def check(who: str, wavs: list[tuple[Recording, Path]]) -> None:
            with ThreadPoolExecutor(JOBS) as pool:
                texts = list(pool.map(lambda pair: heard(pair[1], tmp), wavs))
            wrong = [
                (r, text)
                for (r, _), text in zip(wavs, texts, strict=True)
                if plain(text) != plain(r.phrase.es)
            ]
            print(f"{who}: {len(wavs) - len(wrong)} of {len(wavs)} heard as written")
            for r, text in wrong:
                print(f"  {r.audio_id}\t{r.phrase.es}\t{text}")

        for who, woman in (("Man", False), ("Woman", True)):
            check(who, [(r, r.path()) for r in ready if r.woman == woman])
        if "--voice" in sys.argv[1:]:
            spoken = []
            for r in (r for r in ready if not r.woman):
                wav = tmp / f"tts{len(spoken)}.wav"
                write_wav(wav, tts.get(r.phrase.es, 1.0))
                spoken.append((r, wav))
            check("Computer voice", spoken)


if __name__ == "__main__":
    main()
