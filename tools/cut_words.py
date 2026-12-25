"""Cut single words out of recorded sentences.

Usage: uv run python tools/cut_words.py [--minutes N]    from Tatoeba, for data/recorded_words.tsv
       uv run python tools/cut_words.py --studio         from Sharvard, for data/studio_words.tsv

For every deck word without a recording, sentences are tried that end with it, or else start with
it. To find the word, the computer voice says the same sentence, its word times are known, and both
are lined up. A cut is only kept if voxtype (Whisper) hears exactly that word. Can be stopped and
continued. The app does not need this tool. Its source files live in ~/.cache/loro:

  curl --create-dirs -O --output-dir ~/.cache/loro \
    https://downloads.tatoeba.org/exports/per_language/spa/spa_sentences_with_audio.tsv.bz2
  curl -O --output-dir ~/.cache/loro \
    https://downloads.tatoeba.org/exports/per_language/spa/spa_sentences_detailed.tsv.bz2

For --studio, lists-ortho.pdf and the folder M from sig.zip have to be in ~/.cache/loro/sharvard:
https://zenodo.org/records/3547446
"""

import bz2
import json
import re
import subprocess
import sys
import tempfile
import time
from collections import defaultdict
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
from check_recordings import heard, plain

from loro import setup
from loro.audio.io import Clip, match_loudness, read_wav, write_wav
from loro.audio.recordings import Recording, Recordings, convert, load_recordings
from loro.audio.recordings import load_words as load_cuts
from loro.audio.tts import SPEAKER, VOICE
from loro.config import REPO_DATA, data_dir
from loro.core.content import Phrase, Word, load_words
from loro.core.vocabulary import word_forms

CACHE = Path.home() / ".cache/loro"
TARGET = REPO_DATA / "recorded_words.tsv"
STUDIO, STUDIO_TARGET = CACHE / "sharvard", REPO_DATA / "studio_words.tsv"
TRIED = CACHE / "tried_cuts.json"  # word -> recordings that were no good
SPEAKER_NAME = "arh"
CANDIDATES, STUDIO_CANDIDATES = 5, 10  # sentences per word
JOBS = 6
HEADER = "es\taudio_id\tstart_ms\tend_ms\tsentence\n"
RATE = 16_000
HOP = 80  # 5 ms


# Which sentences


def rows(name: str) -> Iterator[list[str]]:
    with bz2.open(CACHE / name, "rt", encoding="utf-8") as f:
        for line in f:
            yield line.rstrip("\n").split("\t")


def effort(text: str, at: int, count: int) -> float:
    """How hard the word is to cut out: easy after a pause or before a silent closure."""
    tokens = re.findall(r"[^\W\d_]+|[^\w\s]", text.lower())
    words = [i for i, token in enumerate(tokens) if token[0].isalpha()]
    first = tokens[words[at]]
    paused = words[at] > 0 and tokens[words[at] - 1] in ",;:.-"
    if at == 0 or paused:
        score = 0.0
    elif first[0] in "ptckq":
        score = 1.0
    elif first[0] in "sfzjx":
        score = 1.5
    elif first[0] in "mnlr":
        score = 2.0
    else:  # b, d, g and vowels run into the word before
        score = 3.0
    if at + count < len(words):
        score += 2.5  # the end has to be found as well, and the melody goes on
    if "?" in text:
        score += 2.0  # the melody rises
    return score + 0.1 * len(words)


def candidates(words: list[Word]) -> dict[str, list[tuple[float, int, str, int]]]:
    """Word -> (effort, recording, sentence, position), the easiest first."""
    audio = {
        r[0]: int(r[1]) for r in rows("spa_sentences_with_audio.tsv.bz2") if r[2] == SPEAKER_NAME
    }
    wanted = {tuple(word_forms(w.es)): w.es for w in words}
    lengths = {len(forms) for forms in wanted}
    found = defaultdict(list)
    for number, _, text, *_ in rows("spa_sentences_detailed.tsv.bz2"):
        if number not in audio or re.search(r"\d", text):
            continue
        forms = word_forms(text)
        if len(forms) > 9:
            continue
        for n in lengths:
            for at in {0, len(forms) - n}:
                es = wanted.get(tuple(forms[at : at + n])) if 0 <= at and n < len(forms) else None
                if es:
                    found[es].append((effort(text, at, n), audio[number], text, at))
    return {es: sorted(options)[: 4 * CANDIDATES] for es, options in found.items()}


# Where the word is


class Aligner:
    def __init__(self) -> None:
        import onnxruntime
        from piper_tts import PiperVoice, SynthesisConfig

        model = data_dir() / "voices" / f"{VOICE}.onnx"
        self._voice = PiperVoice.load(model)
        self._config = SynthesisConfig(speaker_id=SPEAKER, noise_scale=0.3, noise_w_scale=0.3)

        def field(tag: int, content: bytes) -> bytes:
            return bytes([tag, len(content)]) + content

        # The voice can report the length of every sound, if that tensor is an output of the model.
        # Fields appended to a protobuf file are merged: model.graph.output.name
        output = field(0x3A, field(0x62, field(0x0A, b"/Ceil_output_0")))
        self._voice.session = onnxruntime.InferenceSession(
            model.read_bytes() + output, providers=["CPUExecutionProvider"]
        )

    def find(self, wav: Path, text: str, at: int, count: int) -> tuple[int, int] | None:
        """Start and end of some words in a recording, in milliseconds."""
        said, rate, gaps = self._say(text)
        total = len(word_forms(text))
        if len(gaps) != total - 1:
            return None
        clip = read_wav(wav)
        real = clip.samples / 32768
        real_start, real_end = _speech(real, clip.rate)
        said_start, said_end = _speech(said, rate)
        path = _line_up(
            _features(_resample(said[said_start:said_end], rate)),
            _features(_resample(real[real_start:real_end], clip.rate)),
        )

        def place(gap: int) -> int:
            frame = (gaps[gap] - said_start / rate) * RATE / HOP
            near = [j for i, j in path if abs(i - frame) <= 1]
            guess = real_start + int((np.mean(near) if near else 0) * HOP / RATE * clip.rate)
            return _quietest(real, clip.rate, guess)

        start = place(at - 1) if at else real_start
        end = place(at + count - 1) if at + count < total else real_end
        return round(start * 1000 / clip.rate), round(end * 1000 / clip.rate)

    def _say(self, text: str) -> tuple[np.ndarray, int, list[float]]:
        """The sound, its rate, and the times between the words."""
        parts, gaps, done = [], [], 0
        rate = 1
        for chunk in self._voice.synthesize(text, self._config, include_alignments=True):
            rate, at = chunk.sample_rate, done
            for sound in chunk.phoneme_alignments or []:
                if sound.phoneme == " ":
                    gaps.append((at + sound.num_samples / 2) / rate)
                at += sound.num_samples
            parts.append(chunk.audio_float_array)
            done += len(chunk.audio_float_array)
            gaps.append(done / rate)  # between two sentences
        return np.concatenate(parts), rate, gaps[:-1]


def _speech(x: np.ndarray, rate: int) -> tuple[int, int]:
    """Without the silence around it."""
    size = rate // 100
    level = np.sqrt((x[: len(x) // size * size].reshape(-1, size) ** 2).mean(1))
    loud = np.flatnonzero(level > max(level.max() * 0.03, 1e-4))
    return max(0, int(loud[0] - 1) * size), min(len(x), int(loud[-1] + 2) * size)


def _quietest(x: np.ndarray, rate: int, guess: int) -> int:
    """The quietest 10 ms within 50 ms of a guess."""
    size, reach = rate // 100, rate // 20
    places = range(max(0, guess - reach), min(len(x) - size, guess + reach), size // 4)
    return min(places, key=lambda p: float((x[p : p + size] ** 2).sum())) + size // 2


def _resample(x: np.ndarray, rate: int) -> np.ndarray:
    if rate > RATE:
        kernel = np.sinc(np.arange(-32, 33) * RATE / rate * 0.95) * np.hanning(65)
        x = np.convolve(x, kernel / kernel.sum(), "same")
    return np.interp(np.arange(int(len(x) * RATE / rate)) * rate / RATE, np.arange(len(x)), x)


def _features(x: np.ndarray) -> np.ndarray:
    """Cepstra and their changes, every 5 ms."""
    width, size, bands = 400, 512, 26
    x = np.pad(np.append(x[0], x[1:] - 0.97 * x[:-1]), width // 2)
    frames = np.lib.stride_tricks.sliding_window_view(x, width)[::HOP] * np.hanning(width)
    power = np.abs(np.fft.rfft(frames, size)) ** 2
    mel = np.linspace(2595 * np.log10(1 + 80 / 700), 2595 * np.log10(1 + 7600 / 700), bands + 2)
    edges = 700 * (10 ** (mel / 2595) - 1) / RATE * size
    bins = np.arange(size // 2 + 1)
    filters = [
        np.clip(np.minimum((bins - a) / (b - a), (c - bins) / (c - b)), 0, None)
        for a, b, c in zip(edges, edges[1:], edges[2:], strict=False)
    ]
    cosines = np.cos(np.pi * np.outer(np.arange(13), np.arange(bands) + 0.5) / bands)
    cepstra = np.log(power @ np.array(filters).T + 1e-6) @ cosines.T
    cepstra = (cepstra - cepstra.mean(0)) / (cepstra.std(0) + 1e-6)
    return np.hstack([cepstra, 2 * np.gradient(cepstra, axis=0)])


def _line_up(a: np.ndarray, b: np.ndarray) -> list[tuple[int, int]]:
    """Dynamic time warping: which frame of a belongs to which of b."""
    apart = np.sqrt(np.maximum((a**2).sum(1)[:, None] + (b**2).sum(1) - 2 * a @ b.T, 0)).tolist()
    cost = [[float("inf")] * (len(b) + 1) for _ in range(len(a) + 1)]
    cost[0][0] = 0
    for i, line in enumerate(apart, 1):
        before, now = cost[i - 1], cost[i]
        for j, d in enumerate(line, 1):
            now[j] = d + min(before[j - 1], before[j], now[j - 1])
    path, i, j = [], len(a), len(b)
    while i and j:
        path.append((i - 1, j - 1))
        _, i, j = min((cost[p][q], p, q) for p, q in ((i - 1, j - 1), (i - 1, j), (i, j - 1)))
    return path


# Everything together


def is_right(recording: Recording, tmp: Path) -> bool:
    """Does the recogniser hear this word? Said once, or twice, since it is bad at short sounds."""
    clip = match_loudness(read_wav(recording.path()))
    silence = np.zeros(clip.rate * 2 // 5, np.int16)
    padded = tmp / "word.wav"
    misheard = []
    for times in (1, 2):
        write_wav(
            padded, Clip(np.concatenate([silence, *[clip.samples, silence] * times]), clip.rate)
        )
        text = heard(padded, tmp)
        if plain(text) == plain(recording.phrase.es) * times:
            return True
        misheard.append(text)
    print(f"    {recording.phrase.es}: {recording.audio_id} {recording.cut} {misheard}", flush=True)
    return False


def studio_sentences() -> list[str]:
    pdf = str(STUDIO / "lists-ortho.pdf")
    text = subprocess.run(
        ["pdftotext", "-layout", pdf, "-"], capture_output=True, text=True, check=True
    )
    found = [m[1].strip() for m in re.finditer(r"^\s*\d+\.\s+(.+)$", text.stdout, re.MULTILINE)]
    assert len(found) == 700
    return found


def studio() -> None:
    """Everything is on the disk, so all words are done anew, in a few minutes."""
    sentences = studio_sentences()
    forms = [word_forms(s) for s in sentences]
    options = {}
    for word in load_words(REPO_DATA):
        wanted = word_forms(word.es)
        n = len(wanted)
        options[word.es] = sorted(
            (effort(sentences[i], at, n), i, at, n)
            for i, f in enumerate(forms)
            for at in range(len(f) - n + 1)
            if f[at : at + n] == wanted
        )[:STUDIO_CANDIDATES]
    aligner = Aligner()

    def find(es: str) -> str | None:
        with tempfile.TemporaryDirectory() as name:
            for _, i, at, n in options[es]:
                wav = STUDIO / "M" / f"shd{i + 1:03}.wav"
                cut = aligner.find(wav, sentences[i], at, n)
                if cut and 120 <= cut[1] - cut[0] <= 3000:
                    part = Recording(-(i + 1), Phrase(es, "", ""), Path(name), cut)
                    convert(wav, part)
                    if is_right(part, Path(name)):
                        return f"{es}\t{part.audio_id}\t{cut[0]}\t{cut[1]}\t{sentences[i]}\n"
        return None

    wanted = [es for es, found in options.items() if found]
    with ThreadPoolExecutor(JOBS) as pool:
        lines = [line for line in pool.map(find, wanted) if line]
    STUDIO_TARGET.write_text(HEADER + "".join(lines), encoding="utf-8")
    print(f"{len(lines)} of {len(wanted)} words found.")


def main() -> None:
    if sys.argv[1:] == ["--studio"]:
        studio()
        return
    minutes = float(sys.argv[2]) if sys.argv[1:2] == ["--minutes"] else 1e9
    stop = time.monotonic() + 60 * minutes
    folder = data_dir() / "recordings"
    folder.mkdir(parents=True, exist_ok=True)
    sentences = load_recordings(REPO_DATA, folder)
    known = Recordings([*sentences, *load_cuts(REPO_DATA, folder)])
    ready = {r.audio_id for r in sentences if r.ready}
    listed = {known_key(r.phrase.es) for r in known.listed}
    todo = [w for w in load_words(REPO_DATA) if known_key(w.es) not in listed]
    options = candidates(todo)
    tried: dict[str, list[int]] = json.loads(TRIED.read_text()) if TRIED.exists() else {}
    aligner, last, found = Aligner(), 0.0, 0
    print(f"{len(todo)} words to find, {len(options)} with sentences", flush=True)
    with tempfile.TemporaryDirectory() as name:
        tmp = Path(name)
        for word in todo:
            before = tried.setdefault(word.es, [])
            # Those that are here already cost nothing
            order = sorted(options.get(word.es, []), key=lambda o: (o[1] not in ready, o))
            for _, audio_id, text, at in order[: max(0, CANDIDATES - len(before))]:
                if audio_id in before:
                    continue
                if time.monotonic() > stop:
                    print(f"Time is up. {found} found.")
                    return
                whole = Recording(audio_id, Phrase(text, "", ""), folder)
                if audio_id not in ready:
                    time.sleep(max(0, last + setup.PAUSE_SECONDS - time.monotonic()))
                    last = time.monotonic()
                    whole = Recording(audio_id, Phrase(text, "", ""), tmp)
                    try:
                        setup.fetch(audio_id, tmp / "sound.mp3")
                        convert(tmp / "sound.mp3", whole)
                    except (OSError, subprocess.SubprocessError) as error:
                        print(f"  {audio_id} failed: {error}", flush=True)
                        continue
                cut = aligner.find(whole.path(), text, at, len(word_forms(word.es)))
                if cut and 120 <= cut[1] - cut[0] <= 3000:
                    part = Recording(audio_id, Phrase(word.es, "", ""), tmp, cut)
                    convert(whole.path(), part)
                    if is_right(part, tmp):
                        convert(whole.path(), Recording(audio_id, part.phrase, folder, cut))
                        with TARGET.open("a", encoding="utf-8") as f:
                            f.write(f"{word.es}\t{audio_id}\t{cut[0]}\t{cut[1]}\t{text}\n")
                        found += 1
                        break
                before.append(audio_id)
                TRIED.write_text(json.dumps(tried, ensure_ascii=False))
            else:
                print(f"  not found: {word.es}", flush=True)
    print(f"{found} found.")


def known_key(text: str) -> str:
    return " ".join(word_forms(text))


if __name__ == "__main__":
    main()
