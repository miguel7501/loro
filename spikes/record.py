"""Spike A step 4: record yourself, correctly and with deliberate errors.

Run: uv run python spikes/record.py     (files stay in spikes/takes/, git-ignored)
"""

import sys

import numpy as np
import sounddevice as sd
import soundfile as sf
from common import HERE, SR

REPEATS = 3
WORDS = ["pero", "perro", "caro", "carro", "casa", "caza", "pena", "peña"]
PROMPTS = [(w, "ok", "say it as well as you can") for w in WORDS] + [
    ("perro", "ʁ", "ERROR: German throat r"),
    ("carro", "ʁ", "ERROR: German throat r"),
    ("pero", "ʁ", "ERROR: German throat r"),
    ("caro", "ʁ", "ERROR: German throat r"),
    ("casa", "z", "ERROR: buzzing s, as in German 'Hase'"),
    ("caza", "ts", "ERROR: German z, as in 'Katze'"),
    ("caza", "s", "ERROR: plain s instead of th"),
    ("peña", "n", "ERROR: plain n instead of ñ"),
]


def record() -> np.ndarray:
    chunks: list[np.ndarray] = []
    with sd.InputStream(
        SR, channels=1, dtype="float32", callback=lambda d, *_: chunks.append(d.copy())
    ):
        input("   recording... Enter to stop ")
    return np.concatenate(chunks)[:, 0] if chunks else np.zeros(0, np.float32)


def main() -> None:
    out = HERE / "takes"
    out.mkdir(exist_ok=True)
    print("Listen first if unsure: spikes/listen.py. Ctrl+C quits; finished takes are kept.\n")
    for word, kind, hint in PROMPTS:
        for n in range(1, REPEATS + 1):
            path = out / f"{word}__{kind}__{n}.wav"
            if path.exists():
                continue
            while True:
                input(f"{word}  ({hint}) {n}/{REPEATS}: Enter to start ")
                x = record()
                peak = float(np.abs(x).max()) if x.size else 0.0
                if len(x) < 0.3 * SR or peak < 0.02 or peak > 0.99:
                    print(f"   too short, quiet or clipped (peak {peak:.2f}); again")
                    continue
                sf.write(path, x, SR)
                break
    print("Done. Tell Claude, or score with: uv run python spikes/spike_a.py facebook user")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit("\nstopped")
