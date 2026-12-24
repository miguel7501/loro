"""Recording and playback. One Audio object owns both, so they can never overlap."""

import threading
import time
import wave
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import sounddevice as sd

AudioError = sd.PortAudioError
RECORD_RATE = 16_000
MAX_SECONDS = 10
LEAD_IN = 0.25  # seconds of silence first; Bluetooth speakers swallow the start of a sound


@dataclass(frozen=True)
class Clip:
    samples: np.ndarray  # int16, mono
    rate: int

    @property
    def seconds(self) -> float:
        return len(self.samples) / self.rate

    @property
    def peak(self) -> float:
        return peak(self.samples)


def peak(samples: np.ndarray) -> float:
    return float(np.abs(samples.astype(np.int32)).max()) / 32768 if samples.size else 0.0


def read_wav(path: Path) -> Clip:
    with wave.open(str(path), "rb") as w:
        if w.getnchannels() != 1 or w.getsampwidth() != 2:
            raise ValueError(f"{path} is not 16-bit mono")
        return Clip(np.frombuffer(w.readframes(w.getnframes()), np.int16), w.getframerate())


def write_wav(path: Path, clip: Clip) -> None:
    """Write through a temporary file, so an interrupted write never leaves a broken clip."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    with wave.open(str(tmp), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(clip.rate)
        w.writeframes(clip.samples.tobytes())
    tmp.replace(path)


class Audio:
    def __init__(self) -> None:
        self._lock = threading.Lock()  # held while the sound device is in use
        self._ticket = 0  # only the holder of the newest ticket may play
        self._input: sd.InputStream | None = None
        self._chunks: list[np.ndarray] = []
        self._frames = 0
        self.level = 0.0

    @property
    def recording(self) -> bool:
        return self._input is not None

    @property
    def full(self) -> bool:
        return self._frames >= MAX_SECONDS * RECORD_RATE

    def claim(self) -> int:
        """Cancel any playback, running or still loading, and return a ticket for play()."""
        self._ticket += 1
        return self._ticket

    def play(self, clips: list[Clip], ticket: int) -> None:
        """Play clips in order until done or a newer claim. Blocks: call from a worker."""
        with self._lock:
            for clip in clips:
                if ticket != self._ticket:
                    return
                silence = np.zeros(int(LEAD_IN * clip.rate), np.int16)
                sd.play(np.concatenate([silence, clip.samples]), clip.rate)
                # Poll rather than sd.wait(), so that a newer claim always lands.
                while sd.get_stream().active and ticket == self._ticket:
                    time.sleep(0.02)
                sd.stop()

    def start_recording(self) -> None:
        if self.recording:
            return
        self.claim()
        self._chunks, self._frames, self.level = [], 0, 0.0

        def callback(data: np.ndarray, _frames: int, _time: object, _status: object) -> None:
            if not self.full:
                self._chunks.append(data[:, 0].copy())
                self._frames += len(data)
                self.level = peak(data)

        self._lock.acquire()
        try:
            stream = sd.InputStream(RECORD_RATE, channels=1, dtype="int16", callback=callback)
            stream.start()
        except BaseException:
            self._lock.release()
            raise
        self._input = stream

    def stop_recording(self) -> Clip:
        stream = self._input
        if stream is None:
            raise RuntimeError("not recording")
        try:
            stream.stop()
            stream.close()
        finally:
            self._input = None
            self._lock.release()
        samples = np.concatenate(self._chunks) if self._chunks else np.zeros(0, np.int16)
        return Clip(samples[: MAX_SECONDS * RECORD_RATE], RECORD_RATE)

    def close(self) -> None:
        if self.recording:
            self.stop_recording()
        self.claim()
        with self._lock:  # wait until the device is free
            pass
