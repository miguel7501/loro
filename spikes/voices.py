"""Compare the real voices with each other and with the computer.

Run: uv run python spikes/voices.py     (ratings go to spikes/out/voices.tsv)

The first run makes the clips, from what tools/cut_words.py keeps in ~/.cache/loro/sharvard and
from the recordings that `loro setup` downloaded.
"""

import csv
import sys
import zipfile

from common import HERE

sys.path.insert(0, str(HERE.parent / "tools"))

from cut_words import STUDIO, Aligner, is_right, studio_sentences  # type: ignore

from loro.audio.io import Audio, match_loudness, read_wav, write_wav
from loro.audio.recordings import Recording, convert, load_recordings, load_words
from loro.audio.tts import Tts
from loro.config import REPO_DATA, data_dir
from loro.core.content import Phrase
from loro.core.vocabulary import word_forms

CLIPS, LOG = HERE / "out/voices", HERE / "out/voices.tsv"
VOICES = {"m": "studio man", "f": "studio woman", "a": "arh", "c": "computer"}
WORDS = 10
STUDIO_SENTENCES = (11, 81, 144, 325, 508)
ARH_SENTENCES = 5


def make() -> None:
    CLIPS.mkdir(parents=True, exist_ok=True)
    folder = data_dir() / "recordings"
    tts = Tts(data_dir() / "voices", data_dir() / "tts")
    lines = []

    def save(voice: str, text: str, recording: Recording | None = None) -> None:
        for slow in (False, True):
            clip = read_wav(recording.path(slow=slow)) if recording else tts.get(text, 1 + slow / 2)
            name = f"{len(lines):02}_{voice}{'s' if slow else ''}.wav"
            write_wav(CLIPS / name, match_loudness(clip))

    def studio(number: int, text: str, cut: tuple[int, int] | None, woman: bool) -> Recording:
        """Made in a folder of its own, since both speakers have the same file names."""
        name = f"shd{number:03}.wav"
        own = CLIPS / ("F" if woman else "M")
        own.mkdir(exist_ok=True)
        source = own / "source" / name
        source.parent.mkdir(exist_ok=True)
        source.write_bytes(archive.read(f"sig/{own.name}/{name}"))
        recording = Recording(-number, Phrase(text, "", ""), own, cut)
        convert(source, recording)
        return recording

    with zipfile.ZipFile(STUDIO / "sig.zip") as archive:
        sentences = studio_sentences()
        aligner = Aligner()
        cuts = load_words(REPO_DATA, folder)
        arh = {r.phrase.es: r for r in cuts if not r.studio and r.ready}
        for man in (r for r in cuts if r.studio and r.phrase.es in arh):
            if len(lines) == WORDS:
                break
            text, number = man.phrase.es, -man.audio_id
            whole = studio(number, text, None, True)
            sentence, wanted = word_forms(sentences[number - 1]), word_forms(text)
            at = next(i for i in range(99) if sentence[i : i + len(wanted)] == wanted)
            cut = aligner.find(whole.path(), sentences[number - 1], at, len(wanted))
            if not cut or cut[1] - cut[0] < 120:
                continue
            woman = studio(number, text, cut, True)
            if not is_right(woman, CLIPS):
                continue
            save("m", text, studio(number, text, man.cut, False))
            save("f", text, woman)
            save("a", text, arh[text])
            save("c", text)
            lines.append(f"mfac\t{text}\n")
        for number in STUDIO_SENTENCES:
            text = sentences[number - 1]
            save("m", text, studio(number, text, None, False))
            save("f", text, studio(number, text, None, True))
            save("c", text)
            lines.append(f"mfc\t{text}\n")
    ready = [r for r in load_recordings(REPO_DATA, folder) if not r.studio and r.ready]
    good = [r for r in ready if 5 <= len(word_forms(r.phrase.es)) <= 8]
    for recording in good[:: max(1, len(good) // ARH_SENTENCES)][:ARH_SENTENCES]:
        save("a", recording.phrase.es, recording)
        save("c", recording.phrase.es)
        lines.append(f"ac\t{recording.phrase.es}\n")
    (CLIPS / "list.txt").write_text("".join(lines), encoding="utf-8")


def play(audio: Audio, number: int, key: str) -> None:
    print(f"    {VOICES[key[0]]}{', slow' if key.endswith('s') else ''}", flush=True)
    audio.play([read_wav(CLIPS / f"{number:02}_{key}.wav")], audio.claim())


def summary() -> None:
    with LOG.open(encoding="utf-8", newline="") as f:
        rows = list(csv.reader(f, delimiter="\t"))
    print("\nAverage rating (1 is best):")
    for key, name in VOICES.items():
        for kind, sentence in (("words", False), ("sentences", True)):
            marks = [
                int(r[2])
                for r in rows
                if r[1] == key and r[0].endswith((".", "?", "!")) == sentence
            ]
            if marks:
                print(f"  {name:13} {kind:10} {sum(marks) / len(marks):.1f}  ({len(marks)} rated)")


def main() -> None:
    if not (CLIPS / "list.txt").exists():
        print("Making the clips, this takes a moment ...")
        make()
    items = [
        line.split("\t") for line in (CLIPS / "list.txt").read_text(encoding="utf-8").splitlines()
    ]
    done = set()
    if LOG.exists():
        done = {line.split("\t")[0] for line in LOG.read_text(encoding="utf-8").splitlines()}
    print("Each voice says the same. Play one again: m = studio man, f = studio woman, a = arh,")
    print("c = computer; ms, fs, as, cs = slow. Enter = all again, n = skip, q = quit.")
    print("Rate all of them, one digit each in the order shown: 1 = good, 2 = usable, 3 = bad.\n")
    audio = Audio(use_mic=False)
    audio.wake_output()
    try:
        for number, (voices, text) in enumerate(items):
            if text in done:
                continue
            print(f"[{number + 1}/{len(items)}] {text}")
            keys = list(voices)
            while True:
                for key in keys:
                    play(audio, number, key)
                keys = []
                example = "123"[: len(voices)].ljust(len(voices), "1")
                a = input(f"  [{' '.join(voices)} | rate, like {example} | n q] ").strip().lower()
                if a == "q":
                    return
                if a == "n":
                    break
                if len(a) == len(voices) and set(a) <= set("123"):
                    with LOG.open("a", encoding="utf-8") as f:
                        f.writelines(f"{text}\t{v}\t{r}\n" for v, r in zip(voices, a, strict=True))
                    break
                if a == "":
                    keys = list(voices)
                elif a[0] in voices and a[1:] in ("", "s"):
                    keys = [a]
    except (EOFError, KeyboardInterrupt):
        print()
    finally:
        audio.close()
        if LOG.exists():
            summary()


if __name__ == "__main__":
    main()
