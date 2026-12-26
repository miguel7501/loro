"""Recording and playback. Starting a recording ends any playback; playback that is started later
may overlap with the end of the recording."""

import os
import threading
import time
import wave
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import sounddevice as sd

AudioError = sd.PortAudioError
RECORD_RATE = 16_000
REMOTE_TAIL = 0.3  # seconds of silence after a sound that goes to another machine
MAX_SECONDS = 10
SPEECH_LEVEL = 0.33  # typical level of the loud parts of the reference voice
MAX_GAIN = 60  # about 36 dB; more would only blow up the noise of an empty take
SILENCE_LATENCY = 0.5  # seconds
# PipeWire hands sound on in blocks of up to 43 ms, and any program can keep it from making them
# shorter. The default buffer of 35 ms then leaves a hole in each block: half of the sound is gone.
PLAY_LATENCY = 0.1  # seconds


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


def match_loudness(clip: Clip) -> Clip:
    """Bring a take to the loudness of the reference voice. For playback only: takes are stored
    as recorded."""
    x = clip.samples.astype(np.float32) / 32768
    size = clip.rate // 50
    if len(x) < size:
        return clip
    frames = x[: len(x) // size * size].reshape(-1, size)
    # The loud parts are the speech, however long the pauses around it are.
    speech = float(np.percentile(np.sqrt((frames**2).mean(1)), 95))
    top = float(np.percentile(np.abs(x), 99.9))
    if speech == 0:
        return clip
    gain = min(SPEECH_LEVEL / speech, 1 / top, MAX_GAIN)
    return Clip((np.clip(x * gain, -1, 1) * 32767).astype(np.int16), clip.rate)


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
    """The microphone can be opened ahead of a recording, because some take over a second to wake
    up and send digital silence until then. Whatever it hears is discarded unless recording.

    The output is kept awake with silence for a similar reason: an idle headset can swallow the
    first half second of a sound.

    With PULSE_SERVER set, sound goes to that server, for example a phone, instead of this machine."""

    def __init__(self, *, use_mic: bool = True) -> None:
        self.use_mic = use_mic  # off: the microphone is never opened
        self._remote = bool(os.environ.get("PULSE_SERVER"))
        self._device = "pulse" if self._remote else None  # the default device ignores the variable
        self._lock = threading.Lock()  # held while playing
        self._ticket = 0  # only the holder of the newest ticket may play
        self._mic: sd.InputStream | None = None
        self._silence: sd.OutputStream | None = None
        self._keep_mic = False
        self._reopen_mic = False  # after rest()
        self._chunks: list[np.ndarray] = []
        self._frames = 0
        self.awake = False  # the open microphone has sent real sound
        self.recording = False
        self.level = 0.0

    @property
    def full(self) -> bool:
        return self._frames >= MAX_SECONDS * RECORD_RATE

    def open_mic(self) -> None:
        if not self.use_mic:
            return
        if self._mic is not None and self._mic.active:
            return
        self._drop_mic()
        self._mic = sd.InputStream(RECORD_RATE, channels=1, dtype="int16", callback=self._on_sound)
        self._mic.start()

    def wake_output(self) -> None:
        """Play silence until close(), so that the output device never goes to sleep."""
        if self._remote or (self._silence is not None and self._silence.active):
            return  # constant silence would cost over 300 MB an hour on the network
        if self._silence is not None:
            self._silence.close()

        def fill(out: np.ndarray, _frames: int, _time: object, _status: object) -> None:
            out.fill(0)

        # The long buffer matters: by default this is called 115 times a second, for 3 to 4% CPU
        self._silence = sd.OutputStream(
            channels=1, dtype="int16", callback=fill, latency=SILENCE_LATENCY
        )
        self._silence.start()

    def rest(self) -> None:
        """Let go of the devices until resume(), while nobody is there. A recording goes on."""
        if self.recording:
            return
        had_mic = self._mic is not None
        self._drop_mic()
        self._reopen_mic = had_mic
        silence, self._silence = self._silence, None
        if silence is not None:
            silence.close()

    def resume(self) -> None:
        self.wake_output()
        if self._reopen_mic:
            self.open_mic()

    def keep_mic(self, keep: bool) -> None:
        """While kept, close_mic() does nothing, so that changing screens causes no delay."""
        self._keep_mic = keep
        if keep:
            self.open_mic()
        else:
            self.close_mic()

    def close_mic(self) -> None:
        if not self._keep_mic:
            self._drop_mic()

    def _drop_mic(self) -> None:
        self._reopen_mic = False
        mic, self._mic = self._mic, None
        self.awake = False
        if mic is not None:
            mic.close()

    def _on_sound(self, data: np.ndarray, _frames: int, _time: object, _status: object) -> None:
        samples = data[:, 0]
        if not self.awake:
            if not samples.any():
                return
            self.awake = True
        if self.recording and not self.full:
            self._chunks.append(samples.copy())
            self._frames += len(samples)
            self.level = peak(samples)

    def claim(self) -> int:
        """Cancel any playback, running or still loading, and return a ticket for play()."""
        self._ticket += 1
        return self._ticket

    def cancel(self, ticket: int) -> None:
        """End this playback, but leave a newer one alone."""
        if ticket == self._ticket:
            self.claim()

    def play(self, clips: Iterable[Clip], ticket: int) -> None:
        """Play clips in order until done or a newer claim. Blocks: call from a worker.

        Clips may come from a generator, which can then wait for a clip that is still recorded."""
        with self._lock:
            self.wake_output()  # normally awake already
            for clip in clips:
                if ticket != self._ticket:
                    return
                if not clip.samples.size:
                    continue
                # What is still on its way at the end gets lost
                tail = REMOTE_TAIL if self._remote else PLAY_LATENCY
                pad = np.zeros(round(tail * clip.rate), np.int16)
                samples = np.concatenate([clip.samples, pad])
                sd.play(samples, clip.rate, device=self._device, latency=PLAY_LATENCY)
                # Poll rather than sd.wait(), so that a newer claim always lands.
                while sd.get_stream().active and ticket == self._ticket:
                    time.sleep(0.02)
                sd.stop()

    def start_recording(self) -> None:
        if self.recording or not self.use_mic:
            return
        self.claim()
        with self._lock:  # waits until playback has stopped
            self.open_mic()
        self._chunks, self._frames, self.level = [], 0, 0.0
        self.recording = True

    def stop_recording(self) -> Clip:
        if not self.recording:
            raise RuntimeError("not recording")
        self.recording = False
        samples = np.concatenate(self._chunks) if self._chunks else np.zeros(0, np.int16)
        return Clip(samples[: MAX_SECONDS * RECORD_RATE], RECORD_RATE)

    def close(self) -> None:
        if self.recording:
            self.stop_recording()
        self.keep_mic(False)
        self.claim()
        with self._lock:  # wait until playback has stopped
            if self._silence is not None:
                self._silence.close()
                self._silence = None
