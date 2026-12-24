"""Spike B: play the Piper clips and note a verdict for each.

Run: uv run python spikes/listen.py     (verdicts go to spikes/out/verdicts.tsv)
"""

import sounddevice as sd
import soundfile as sf
from common import HERE

KEYS = {"m": "M_normal", "f": "F_normal", "ms": "M_slow", "fs": "F_slow"}


def main() -> None:
    d = HERE / "out/piper"
    log = HERE / "out/verdicts.tsv"
    done = {line.split("\t")[0] for line in log.read_text().splitlines()} if log.exists() else set()
    print("m/f = male/female, ms/fs = slow, 1 = good, 2 = usable, 3 = bad, q = quit\n")
    for line in (d / "list.txt").read_text().splitlines():
        name, text = line.split("\t")
        if name in done:
            continue
        play = ["m", "f"]
        while True:
            for k in play:
                x, sr = sf.read(d / f"{name}_{KEYS[k]}.wav")
                sd.play(x, sr, blocking=True)
            a = input(f"{text}  [m f ms fs | 1 2 3 | q] ").strip().lower()
            if a == "q":
                return
            if a in ("1", "2", "3"):
                with log.open("a") as f:
                    f.write(f"{name}\t{text}\t{a}\n")
                break
            play = [a] if a in KEYS else ["m", "f"]


if __name__ == "__main__":
    main()
