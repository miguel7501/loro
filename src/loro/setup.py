"""`loro setup`: downloads the voice and the recordings. The only code that may use the network."""

import hashlib
import shutil
import urllib.request
import zipfile
from http.client import HTTPException
from pathlib import Path

from loro.audio.recordings import Recording, convert, load_recordings
from loro.audio.tts import VOICE
from loro.config import REPO_DATA, data_dir
from loro.core.language import tr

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
RECORDING_SIZE = 500_000  # at most, for one with its slow copy


def sha256(path: Path) -> str:
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def check_disk(folder: Path, extra: int) -> None:
    usage = shutil.disk_usage(folder)
    if (usage.used + extra) / (usage.used + usage.free) > MAX_DISK_USE:
        raise SystemExit(
            tr(
                "Not downloading: {folder} would be over {MAX_DISK_USE:.0%} full.",
                folder=folder,
                MAX_DISK_USE=MAX_DISK_USE,
            )
        )


def download(name: str, digest: str, size: int, folder: Path, url: str = "") -> None:
    target = folder / name
    if target.exists() and sha256(target) == digest:
        print(tr("  {name}: already there", name=name))
        return
    check_disk(folder, size)
    print(tr("  {name}: downloading {size:.1f} MB", name=name, size=size / 1000000.0))
    tmp = target.with_name(name + ".part")
    try:
        with (
            urllib.request.urlopen(url or f"{BASE}/{name}", timeout=60) as response,
            tmp.open("wb") as f,
        ):
            shutil.copyfileobj(response, f)
    except (OSError, HTTPException) as error:  # such as no internet
        raise SystemExit(
            tr("{name}: could not be downloaded: {error}", name=name, error=error)
        ) from error
    if sha256(tmp) != digest:
        tmp.unlink()
        raise SystemExit(tr("{name}: checksum does not match; nothing was installed.", name=name))
    tmp.replace(target)


def download_recordings(recordings: list[Recording]) -> None:
    """All of them are in one archive, which is deleted afterwards."""
    missing = [r for r in recordings if not r.ready]
    print(
        tr(
            "Studio recordings: {there} of {recordings} there",
            there=len(recordings) - len(missing),
            recordings=len(recordings),
        )
    )
    if not missing:
        return
    if shutil.which("ffmpeg") is None:
        print(tr("  Install ffmpeg to get them. Loro also works without."))
        return
    folder = missing[0].folder
    folder.mkdir(parents=True, exist_ok=True)
    check_disk(folder, len(missing) * RECORDING_SIZE + STUDIO_SIZE)
    download("sharvard.zip", STUDIO_SHA, STUDIO_SIZE, folder, STUDIO_URL)
    archive, wav = folder / "sharvard.zip", folder / "studio.wav.part"
    with zipfile.ZipFile(archive) as z:
        for recording in missing:
            wav.write_bytes(z.read(recording.source))
            convert(wav, recording)
    wav.unlink()
    archive.unlink()


def run() -> None:
    voices = data_dir() / "voices"
    voices.mkdir(parents=True, exist_ok=True)
    print(tr("Voice"))
    for name, (digest, size) in FILES.items():
        download(name, digest, size, voices)
    download_recordings(load_recordings(REPO_DATA, data_dir() / "recordings"))
    print(tr("Ready. Start with: uv run loro"))
