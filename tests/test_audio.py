import threading
import time
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from loro.audio import io
from loro.audio.io import MAX_SECONDS, RECORD_RATE, Audio, Clip, read_wav, write_wav
from loro.audio.tts import Tts


class FakeDevice:
    """Stands in for sounddevice and records what happened, in order."""

    def __init__(self) -> None:
        self.log: list[str] = []
        self.active = False
        self.callback = None

    def play(self, _samples: np.ndarray, rate: int) -> None:
        self.log.append(f"play {rate}")
        self.active = True

    def stop(self) -> None:
        self.log.append("stop")
        self.active = False

    def get_stream(self) -> SimpleNamespace:
        return SimpleNamespace(active=self.active)

    def InputStream(self, _rate: int, *, callback, **_: object) -> SimpleNamespace:
        self.callback = callback
        return SimpleNamespace(
            start=lambda: self.log.append("record"), stop=lambda: None, close=lambda: None
        )


@pytest.fixture
def device(monkeypatch: pytest.MonkeyPatch) -> FakeDevice:
    fake = FakeDevice()
    monkeypatch.setattr(io, "sd", fake)
    return fake


CLIP = Clip(np.arange(100, dtype=np.int16), 22_050)


def wait_for(condition) -> None:
    end = time.monotonic() + 2
    while not condition():
        assert time.monotonic() < end, "timed out"
        time.sleep(0.005)


def test_recording_stops_playback_first(device: FakeDevice) -> None:
    audio = Audio()
    player = threading.Thread(target=audio.play, args=([CLIP, CLIP], audio.claim()))
    player.start()
    wait_for(lambda: device.active)
    audio.start_recording()
    player.join(2)
    assert device.log == ["play 22050", "stop", "record"]


def test_stale_playback_never_starts(device: FakeDevice) -> None:
    audio = Audio()
    ticket = audio.claim()  # the voice is still loading when the user starts recording
    audio.start_recording()
    player = threading.Thread(target=audio.play, args=([CLIP], ticket))
    player.start()
    audio.stop_recording()
    player.join(2)
    assert not player.is_alive()
    assert device.log == ["record"]


def test_recording_is_capped(device: FakeDevice) -> None:
    audio = Audio()
    audio.start_recording()
    assert device.callback
    block = np.full((RECORD_RATE, 1), 16384, np.int16)
    for _ in range(MAX_SECONDS + 3):
        device.callback(block, len(block), None, None)
    assert audio.full
    assert audio.level == 0.5
    assert audio.stop_recording().seconds == MAX_SECONDS
    assert not audio.recording


def test_device_is_free_after_failed_recording(
    device: FakeDevice, monkeypatch: pytest.MonkeyPatch
) -> None:
    audio = Audio()
    good = device.InputStream

    def broken(*_: object, **__: object) -> None:
        raise OSError("no microphone")

    monkeypatch.setattr(device, "InputStream", broken)
    with pytest.raises(OSError):
        audio.start_recording()
    monkeypatch.setattr(device, "InputStream", good)
    audio.start_recording()
    assert audio.recording


def test_wav_round_trip(tmp_path: Path) -> None:
    write_wav(tmp_path / "a" / "x.wav", CLIP)
    back = read_wav(tmp_path / "a" / "x.wav")
    assert back.rate == CLIP.rate
    assert (back.samples == CLIP.samples).all()


def test_tts_cache(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    calls = []
    monkeypatch.setattr(
        Tts, "_synthesise", lambda _, text, scale: calls.append((text, scale)) or CLIP
    )
    for scale in (1.5, 1.5, 1.0):
        Tts(tmp_path, tmp_path / "cache").get("el perro", scale)
    assert calls == [("el perro", 1.5), ("el perro", 1.0)]


@pytest.mark.slow
def test_real_voice(tmp_path: Path) -> None:
    from loro.config import data_dir

    tts = Tts(data_dir() / "voices", tmp_path)
    slow, normal = tts.get("el perro", 1.5), tts.get("el perro", 1.0)
    assert slow.seconds > normal.seconds > 0.3
    assert normal.peak > 0.1
