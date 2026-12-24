"""`loro setup`: downloads and data import. The only code that may use the network."""

import hashlib
import shutil
import urllib.request
from pathlib import Path

from loro.audio.tts import VOICE
from loro.config import REPO_DATA, data_dir
from loro.core.db import Database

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


def sha256(path: Path) -> str:
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def check_disk(folder: Path, extra: int) -> None:
    usage = shutil.disk_usage(folder)
    if (usage.used + extra) / (usage.used + usage.free) > MAX_DISK_USE:
        raise SystemExit(f"Not downloading: {folder} would be over {MAX_DISK_USE:.0%} full.")


def download(name: str, digest: str, size: int, folder: Path) -> None:
    target = folder / name
    if target.exists() and sha256(target) == digest:
        print(f"  {name}: already there")
        return
    check_disk(folder, size)
    print(f"  {name}: downloading {size / 1e6:.1f} MB from huggingface.co")
    tmp = target.with_name(name + ".part")
    with urllib.request.urlopen(f"{BASE}/{name}", timeout=60) as response, tmp.open("wb") as f:
        shutil.copyfileobj(response, f)
    if sha256(tmp) != digest:
        tmp.unlink()
        raise SystemExit(f"{name}: checksum does not match; nothing was installed.")
    tmp.replace(target)


def run() -> None:
    voices = data_dir() / "voices"
    voices.mkdir(parents=True, exist_ok=True)
    print("Voice")
    for name, (digest, size) in FILES.items():
        download(name, digest, size, voices)
    db = Database(data_dir() / "loro.db")
    print(f"Phrases\n  {db.import_phrases(REPO_DATA / 'phrases.tsv')} imported")
    db.close()
    print("Ready. Start with: uv run loro")
