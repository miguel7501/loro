"""`loro setup`: downloads the voice and the recordings. The only code that may use the network."""

import hashlib
import shutil
import subprocess
import time
import urllib.request
import zipfile
from pathlib import Path

from loro.audio.recordings import Recording, convert, load_recordings, load_words
from loro.audio.tts import VOICE
from loro.config import REPO_DATA, data_dir

BASE = (
    "https://huggingface.co/rhasspy/piper-voices/resolve/"
    "97f2183611472245675bc257b5849a85ad0e853e/es/es_ES/sharvard/medium"
)
# name: (sha256, size in bytes)
FILES = {
    f"{VOICE}.onnx": (
        "234dc4cf0fdb53ccb76b9b2c4d7ef1330364762674c1b78c1b62d8608c528a54",
        76_753_841,
    ),
    f"{VOICE}.onnx.json": (
        "c3d92a576c2fb5ac5120c9feeb6dd09e6577a564e20c75b91981ee1ceb441a90",
        6_160,
    ),
}
MAX_DISK_USE = 0.90
STUDIO_URL = "https://zenodo.org/api/records/3547446/files/sig.zip/content"
STUDIO_SHA, STUDIO_SIZE = (
    "a09a65a67d5092383d91f0180be8501b869bb1780148d12272c47517a70ce427",
    264_595_839,
)
RECORDINGS_URL = "https://tatoeba.org/en/audio/download/{}"
PAUSE_SECONDS = 8  # between two requests, as tatoeba.org/robots.txt asks for
RECORDING_SIZE = 500_000  # at most, for one with its slow copy
MAX_FAILURES = 5  # in a row


def sha256(path: Path) -> str:
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def check_disk(folder: Path, extra: int) -> None:
    usage = shutil.disk_usage(folder)
    if (usage.used + extra) / (usage.used + usage.free) > MAX_DISK_USE:
        raise SystemExit(f"Not downloading: {folder} would be over {MAX_DISK_USE:.0%} full.")


def download(name: str, digest: str, size: int, folder: Path, url: str = "") -> None:
    target = folder / name
    if target.exists() and sha256(target) == digest:
        print(f"  {name}: already there")
        return
    check_disk(folder, size)
    print(f"  {name}: downloading {size / 1e6:.1f} MB")
    tmp = target.with_name(name + ".part")
    with (
        urllib.request.urlopen(url or f"{BASE}/{name}", timeout=60) as response,
        tmp.open("wb") as f,
    ):
        shutil.copyfileobj(response, f)
    if sha256(tmp) != digest:
        tmp.unlink()
        raise SystemExit(f"{name}: checksum does not match; nothing was installed.")
    tmp.replace(target)


def download_studio(recordings: list[Recording]) -> None:
    """All of them are in one archive, which is deleted afterwards."""
    missing = [r for r in recordings if not r.ready]
    print(f"Studio recordings: {len(recordings) - len(missing)} there")
    if not missing or shutil.which("ffmpeg") is None:
        return
    folder = missing[0].folder
    folder.mkdir(parents=True, exist_ok=True)
    check_disk(folder, len(missing) * RECORDING_SIZE + STUDIO_SIZE)
    download("sharvard.zip", STUDIO_SHA, STUDIO_SIZE, folder, STUDIO_URL)
    archive, wav = folder / "sharvard.zip", folder / "studio.wav.part"
    with zipfile.ZipFile(archive) as z:
        for recording in missing:
            wav.write_bytes(z.read(f"sig/M/{recording.source}.wav"))
            convert(wav, recording)
    wav.unlink()
    archive.unlink()


def fetch(audio_id: int, target: Path) -> None:
    """Wait PAUSE_SECONDS between two calls."""
    url = RECORDINGS_URL.format(audio_id)
    with urllib.request.urlopen(url, timeout=60) as response, target.open("wb") as f:
        shutil.copyfileobj(response, f)


def download_recordings(recordings: list[Recording]) -> None:
    """Slow, but it can be stopped at any time and goes on where it was."""
    missing = [r for r in recordings if not r.ready]
    print(f"Recordings from tatoeba.org: {len(recordings) - len(missing)} there")
    if not missing:
        return
    if shutil.which("ffmpeg") is None:
        print("  Install ffmpeg to get the others. Loro also works without them.")
        return
    folder = missing[0].folder
    folder.mkdir(parents=True, exist_ok=True)
    check_disk(folder, len(missing) * RECORDING_SIZE)
    minutes = len(missing) * PAUSE_SECONDS / 60
    print(f"  Downloading {len(missing)} from tatoeba.org, about {minutes:.0f} minutes.")
    print("  You can stop with Ctrl+C, use Loro meanwhile, and run this again later.")
    failures = 0
    for number, recording in enumerate(missing, 1):
        if number > 1:
            time.sleep(PAUSE_SECONDS)
        mp3 = folder / f"{recording.audio_id}.mp3.part"
        try:
            fetch(recording.audio_id, mp3)
            convert(mp3, recording)
            failures = 0
        except (OSError, subprocess.SubprocessError) as error:
            print(f"  {recording.audio_id} failed: {error}", flush=True)
            failures += 1
            if failures == MAX_FAILURES:
                raise SystemExit("Too many failures. Try again later.") from error
        finally:
            mp3.unlink(missing_ok=True)
        if number % 20 == 0:
            print(f"  {number} of {len(missing)}", flush=True)


def run() -> None:
    voices = data_dir() / "voices"
    voices.mkdir(parents=True, exist_ok=True)
    print("Voice")
    for name, (digest, size) in FILES.items():
        download(name, digest, size, voices)
    folder = data_dir() / "recordings"
    recordings = load_words(REPO_DATA, folder) + load_recordings(REPO_DATA, folder)
    download_studio([r for r in recordings if r.studio])
    download_recordings([r for r in recordings if not r.studio])
    print("Ready. Start with: uv run loro")
