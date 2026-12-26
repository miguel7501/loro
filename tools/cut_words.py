"""Cut single words out of the studio sentences, for data/studio_words.tsv.

Usage: uv run python tools/cut_words.py

For every deck word and both speakers, the sentences with the word are tried, the easiest first. To
find the word, the computer voice says the same sentence, its word times are known, and both are
lined up. A cut is only kept if voxtype (Whisper) hears exactly that word. Words that are in the
file already stay as they are: to get another cut of one, delete its line.

The app does not need this tool. lists-ortho.pdf and sig.zip have to be in ~/.cache/loro/sharvard:
https://zenodo.org/records/3547446
"""

import csv
import re
import subprocess
import tempfile
import zipfile
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path

import numpy as np
from check_recordings import heard, plain

from loro.audio.io import Clip, match_loudness, read_wav, write_wav
from loro.audio.recordings import Recording, convert
from loro.audio.tts import SPEAKER, VOICE
from loro.config import REPO_DATA, data_dir
from loro.core.content import Phrase, load_words
from loro.core.vocabulary import word_forms

CORPUS = Path.home() / ".cache/loro/sharvard"
TARGET = REPO_DATA / "studio_words.tsv"
COLUMNS = ("es", "voice", "number", "start_ms", "end_ms", "sentence")
CANDIDATES = 12  # sentences per word
JOBS = 6
RATE = 16_000
HOP = 80  # 5 ms
REJECTED = {("estar", 497)}  # its first vowel is missing in the spectrum, though Whisper hears it


# Which sentences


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


def studio_sentences() -> list[str]:
    pdf = str(CORPUS / "lists-ortho.pdf")
    text = subprocess.run(
        ["pdftotext", "-layout", pdf, "-"], capture_output=True, text=True, check=True
    )
    found = [m[1].strip() for m in re.finditer(r"^\s*\d+\.\s+(.+)$", text.stdout, re.MULTILINE)]
    assert len(found) == 700
    return found


def candidates(sentences: list[str]) -> dict[str, list[tuple[float, int, int, int]]]:
    """Word -> (effort, index of the sentence, position, number of words), the easiest first."""
    forms = [word_forms(s) for s in sentences]
    found = {}
    for word in load_words(REPO_DATA):
        wanted = word_forms(word.es)
        n = len(wanted)
        options = sorted(
            (effort(sentences[i], at, n), i, at, n)
            for i, f in enumerate(forms)
            for at in range(len(f) - n + 1)
            if f[at : at + n] == wanted and (word.es, i + 1) not in REJECTED
        )
        if options:
            found[word.es] = options[:CANDIDATES]
    return found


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


def main() -> None:
    with TARGET.open(encoding="utf-8", newline="") as f:
        lines = list(csv.reader(f, delimiter="\t", quoting=csv.QUOTE_NONE))[1:]
    there = {(es, voice) for es, voice, *_ in lines}
    sentences = studio_sentences()
    options = candidates(sentences)
    aligner = Aligner()

    def find(job: tuple[str, str]) -> list[str] | None:
        es, voice = job
        with tempfile.TemporaryDirectory() as name, zipfile.ZipFile(CORPUS / "sig.zip") as archive:
            tmp = Path(name)
            for _, i, at, n in options[es]:
                part = Recording(i + 1, Phrase(es, "", ""), tmp, woman=voice == "F")
                wav = tmp / "sentence.wav"
                wav.write_bytes(archive.read(part.source))
                cut = aligner.find(wav, sentences[i], at, n)
                if cut and 120 <= cut[1] - cut[0] <= 3000:
                    part = replace(part, cut=cut)
                    convert(wav, part)
                    if is_right(part, tmp):
                        return [es, voice, str(i + 1), str(cut[0]), str(cut[1]), sentences[i]]
        return None

    jobs = [(es, voice) for es in options for voice in "MF" if (es, voice) not in there]
    print(f"{len(jobs)} cuts to find", flush=True)
    with ThreadPoolExecutor(JOBS) as pool:
        found = [line for line in pool.map(find, jobs) if line]
    order = {es: i for i, es in enumerate(options)}
    lines = sorted([*lines, *found], key=lambda line: (order.get(line[0], 0), line[1] == "F"))
    text = "".join("\t".join(line) + "\n" for line in [COLUMNS, *lines])
    TARGET.write_text(text, encoding="utf-8")
    man, woman = ({line[0] for line in lines if line[1] == voice} for voice in "MF")
    print(f"Man {len(man)}, woman {len(woman)}, together {len(man | woman)} of {len(options)}.")


if __name__ == "__main__":
    main()
