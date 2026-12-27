import threading
import time
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from loro.audio import io
from loro.audio.io import (
    MAX_GAIN,
    MAX_SECONDS,
    RECORD_RATE,
    SPEECH_LEVEL,
    Audio,
    Clip,
    match_loudness,
    read_wav,
    write_wav,
)
from loro.audio.tts import VOICE, Tts
from loro.config import data_dir


class FakeDevice:
    """Stands in for sounddevice and records what happened, in order."""

    def __init__(self) -> None:
        self.log: list[str] = []
        self.active = False
        self.callback = None
        self.mics_open = 0
        self.played = np.zeros(0, np.int16)
        self.latency = 0.0

    def play(self, samples: np.ndarray, rate: int, device: str | None, latency: float) -> None:
        self.played, self.latency = samples, latency
        self.log.append(f"play {rate}" + (f" on {device}" if device else ""))
        self.active = True

    def stop(self) -> None:
        self.log.append("stop")
        self.active = False

    def get_stream(self) -> SimpleNamespace:
        return SimpleNamespace(active=self.active)

    def InputStream(self, _rate: int, *, callback, **_: object) -> SimpleNamespace:
        self.callback = callback
        self.mics_open += 1

        def close() -> None:
            self.mics_open -= 1

        return SimpleNamespace(start=lambda: self.log.append("mic"), close=close, active=True)

    def OutputStream(self, *, callback, **_: object) -> SimpleNamespace:
        block = np.ones((10, 1), np.int16)
        callback(block, 10, None, None)
        assert not block.any()
        self.log.append("awake")
        return SimpleNamespace(
            start=lambda: None, close=lambda: self.log.append("asleep"), active=True
        )

    def hear(self, value: int, frames: int = 160) -> None:
        assert self.callback
        self.callback(np.full((frames, 1), value, np.int16), frames, None, None)


@pytest.fixture
def device(monkeypatch: pytest.MonkeyPatch) -> FakeDevice:
    monkeypatch.delenv("PULSE_SERVER", raising=False)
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
    assert device.log == ["awake", "play 22050", "stop", "mic"]


def test_stale_playback_never_starts(device: FakeDevice) -> None:
    audio = Audio()
    ticket = audio.claim()  # the voice is still loading when the user starts recording
    audio.start_recording()
    player = threading.Thread(target=audio.play, args=([CLIP], ticket))
    player.start()
    audio.stop_recording()
    player.join(2)
    assert not player.is_alive()
    assert not [entry for entry in device.log if entry.startswith("play")]


def test_cancel_leaves_a_newer_playback_alone(device: FakeDevice) -> None:
    audio = Audio()
    old, new = audio.claim(), audio.claim()
    audio.cancel(old)
    player = threading.Thread(target=audio.play, args=([CLIP], new))
    player.start()
    wait_for(lambda: device.active)
    audio.cancel(new)
    player.join(2)
    assert device.log == ["awake", "play 22050", "stop"]


def test_reference_may_start_while_the_recording_ends(device: FakeDevice) -> None:
    audio = Audio()
    audio.start_recording()
    device.hear(5)

    def clips():
        yield CLIP
        device.hear(6)  # still recorded, although the reference has played
        yield audio.stop_recording()

    player = threading.Thread(target=audio.play, args=(clips(), audio.claim()))
    player.start()
    wait_for(lambda: device.active)
    device.active = False  # the reference has ended
    wait_for(lambda: f"play {io.RECORD_RATE}" in device.log)
    device.active = False
    player.join(2)
    assert device.log[-4:] == ["play 22050", "stop", f"play {io.RECORD_RATE}", "stop"]
    assert not audio.recording


def test_kept_microphone_stays_open_between_screens(device: FakeDevice) -> None:
    audio = Audio()
    audio.keep_mic(True)
    device.hear(5)
    audio.open_mic()
    audio.close_mic()
    assert audio.awake
    assert device.log.count("mic") == 1
    audio.keep_mic(False)
    assert device.mics_open == 0
    audio.keep_mic(True)
    audio.close()
    assert device.mics_open == 0


def test_the_microphone_stays_closed_in_no_mic_mode(device: FakeDevice) -> None:
    audio = Audio(use_mic=False)
    audio.open_mic()
    audio.keep_mic(True)
    audio.start_recording()
    assert not audio.recording
    assert device.log == []


def test_sound_goes_to_a_remote_server(device: FakeDevice, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PULSE_SERVER", "tcp:phone:4713")
    audio = Audio()
    audio.wake_output()
    assert device.log == []  # no constant silence over the network
    player = threading.Thread(target=audio.play, args=([CLIP], audio.claim()))
    player.start()
    wait_for(lambda: device.active)
    device.active = False
    player.join(2)
    assert device.log[0] == "play 22050 on pulse"


def test_empty_clips_are_skipped(device: FakeDevice) -> None:
    audio = Audio()
    audio.play([Clip(np.zeros(0, np.int16), 16_000)], audio.claim())
    assert device.log == ["awake"]


def test_output_stays_awake_until_close(device: FakeDevice) -> None:
    audio = Audio()
    audio.wake_output()
    audio.wake_output()
    device.active = False
    audio.start_recording()
    audio.stop_recording()
    assert device.log == ["awake", "mic"]
    audio.close()
    assert device.log[-1] == "asleep"


def test_recording_is_capped(device: FakeDevice) -> None:
    audio = Audio()
    audio.start_recording()
    for _ in range(MAX_SECONDS + 3):
        device.hear(16384, RECORD_RATE)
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


def test_open_mic_keeps_nothing_until_recording(device: FakeDevice) -> None:
    audio = Audio()
    audio.open_mic()
    device.hear(5)
    audio.start_recording()
    device.hear(7)
    assert set(audio.stop_recording().samples) == {7}
    device.hear(9)
    audio.start_recording()
    device.hear(0)  # an awake microphone may well record silence
    assert set(audio.stop_recording().samples) == {0}
    assert device.log == ["mic"]  # opened once
    audio.close()
    assert device.mics_open == 0


def test_silence_of_a_waking_mic_is_dropped(device: FakeDevice) -> None:
    audio = Audio()
    audio.start_recording()
    device.hear(0)
    assert not audio.awake
    device.hear(3)
    assert audio.awake
    assert set(audio.stop_recording().samples) == {3}


def speech(level: float) -> Clip:
    """A second of silence, a second of tone with the given RMS, a second of silence."""
    t = np.arange(RECORD_RATE) / RECORD_RATE
    tone = level * np.sqrt(2) * np.sin(2 * np.pi * 200 * t)
    gap = np.zeros(RECORD_RATE)
    samples = np.concatenate([gap, tone, gap]) * 32767
    return Clip(samples.astype(np.int16), RECORD_RATE)


@pytest.mark.parametrize("level", [0.01, 0.1, 0.6])
def test_quiet_and_loud_takes_end_up_equally_loud(level: float) -> None:
    clip = match_loudness(speech(level))
    middle = clip.samples[RECORD_RATE : 2 * RECORD_RATE] / 32768
    assert middle.std() == pytest.approx(SPEECH_LEVEL, rel=0.03)


def test_boost_is_limited() -> None:
    silence = Clip(np.zeros(RECORD_RATE, np.int16), RECORD_RATE)
    assert match_loudness(silence).peak == 0
    faint = speech(0.0005)
    assert match_loudness(faint).peak <= faint.peak * MAX_GAIN + 0.001
    assert match_loudness(Clip(np.ones(3, np.int16), RECORD_RATE)).peak < 0.001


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
@pytest.mark.skipif(
    not (data_dir() / "voices" / f"{VOICE}.onnx").exists(), reason="needs: uv run loro setup"
)
def test_real_voice(tmp_path: Path) -> None:
    tts = Tts(data_dir() / "voices", tmp_path)
    slow, normal = tts.get("el perro", 1.5), tts.get("el perro", 1.0)
    assert slow.seconds > normal.seconds > 0.3
    assert normal.peak > 0.1


def test_rest_lets_go_of_the_devices(device: FakeDevice) -> None:
    audio = Audio()
    audio.wake_output()
    audio.rest()
    assert device.log == ["awake", "asleep"]
    audio.resume()
    assert device.log == ["awake", "asleep", "awake"]  # the microphone was not open before
    audio.start_recording()
    audio.rest()  # not while recording
    assert device.log[3:] == ["mic"]
    audio.stop_recording()
    audio.rest()
    audio.resume()
    assert device.log[-2:] == ["awake", "mic"]


def test_a_long_block_of_the_sound_server_leaves_no_holes(device: FakeDevice) -> None:
    """Up to 2048 samples at 48 kHz. The buffer is lost at the end, so that has to be silence."""
    audio = Audio()
    player = threading.Thread(target=lambda: audio.play([CLIP], audio.claim()))
    player.start()
    wait_for(lambda: device.active)
    device.active = False
    player.join(2)
    assert device.latency > 2 * 2048 / 48_000
    extra = len(device.played) - len(CLIP.samples)
    assert extra >= device.latency * CLIP.rate
    assert not device.played[-extra:].any()
