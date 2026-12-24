"""Piper reference voice with a file cache."""

import hashlib
import threading
from pathlib import Path

import numpy as np

from loro.audio.io import Clip, read_wav, write_wav

VOICE = "es_ES-sharvard-medium"
SPEAKER = 0  # male; the user rejected the female voice in spike B


class Tts:
    def __init__(self, voice_dir: Path, cache_dir: Path) -> None:
        self._model = voice_dir / f"{VOICE}.onnx"
        self._cache = cache_dir
        self._lock = threading.Lock()
        self._voice = None

    def _path(self, text: str, scale: float) -> Path:
        key = f"{VOICE}|{SPEAKER}|{scale:.3f}|{text}"
        return self._cache / f"{hashlib.sha256(key.encode()).hexdigest()[:32]}.wav"

    def get(self, text: str, scale: float) -> Clip:
        """Return the spoken text. Slow on first use: call from a worker thread."""
        path = self._path(text, scale)
        with self._lock:
            if not path.exists():
                write_wav(path, self._synthesise(text, scale))
        return read_wav(path)

    def _synthesise(self, text: str, scale: float) -> Clip:
        from piper_tts import PiperVoice, SynthesisConfig  # heavy, so imported on first use

        if self._voice is None:
            self._voice = PiperVoice.load(self._model)
        config = SynthesisConfig(speaker_id=SPEAKER, length_scale=scale)
        chunks = list(self._voice.synthesize(text, config))
        if not chunks:
            raise ValueError(f"the voice produced no audio for {text!r}")
        samples = np.concatenate([np.frombuffer(c.audio_int16_bytes, np.int16) for c in chunks])
        return Clip(samples, chunks[0].sample_rate)
