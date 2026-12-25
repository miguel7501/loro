"""Play through Loro's audio code and check what arrives. Run it with tools/silent.sh."""

import os
import subprocess
import sys
import threading
import time

import numpy as np

from loro.audio.io import Audio, Clip

RATE = 22050


def main() -> None:
    sink = os.environ.get("PULSE_SINK", "")
    if not sink.startswith("loro_silent"):
        sys.exit("Run it with tools/silent.sh, or it would be heard.")
    # Noise, since unlike a tone it matches at one position only. Smoothed, to survive resampling
    rng = np.random.default_rng(1)
    clip = Clip(
        np.convolve(rng.normal(0, 9000, RATE), np.ones(8) / 8, "same").astype(np.int16), RATE
    )
    # Small blocks, since the last unfinished one is lost when the recorder stops
    command = f"parec -d {sink}.monitor --rate={RATE} --channels=1 --format=s16le --latency-msec=20"
    recorder = subprocess.Popen(command.split(), stdout=subprocess.PIPE)
    assert recorder.stdout
    chunks: list[bytes] = []
    stream = recorder.stdout
    reader = threading.Thread(target=lambda: chunks.extend(iter(lambda: stream.read(4096), b"")))
    reader.start()
    time.sleep(1)  # silence first
    audio = Audio(use_mic=False)
    audio.wake_output()
    audio.play([clip], audio.claim())
    time.sleep(0.5)
    audio.close()
    recorder.terminate()
    reader.join()
    raw = b"".join(chunks)
    heard = np.frombuffer(raw[: len(raw) // 2 * 2], np.int16).astype(float)
    if len(heard) < len(clip.samples) or not heard.any():
        sys.exit("FAILED: nothing arrived")

    def match(part: np.ndarray) -> tuple[float, int]:
        """Best correlation with the recording, and where."""
        size = len(heard) + len(part)
        product = np.fft.irfft(np.fft.rfft(heard, size) * np.conj(np.fft.rfft(part, size)), size)
        at = int(np.argmax(product[: len(heard) - len(part) + 1]))
        found = heard[at : at + len(part)]
        return float(found @ part / (np.linalg.norm(found) * np.linalg.norm(part) + 1e-9)), at

    tenth = RATE // 10
    source = clip.samples.astype(float)
    first, start = match(source[:tenth])
    last, end = match(source[-tenth:])
    before = heard[: max(0, start - tenth)]
    print(f"first 0.1 s: {first:.2f}, last 0.1 s: {last:.2f} (1 = identical)")
    print(f"length: {(end + tenth - start) / RATE:.3f} s of {len(source) / RATE:.3f} s")
    print(f"loudest sample before it: {np.abs(before).max(initial=0):.0f}")
    if min(first, last) < 0.95:
        sys.exit("FAILED: the start or the end is missing")
    print("OK: the whole sound arrived")


if __name__ == "__main__":
    main()
