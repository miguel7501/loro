import hashlib
from collections import namedtuple
from pathlib import Path

import pytest

from loro import setup
from loro.config import Config, load_config


def test_config_defaults_and_overrides(tmp_path: Path) -> None:
    path = tmp_path / "config.toml"
    assert load_config(path) == Config(slow_scale=1.5, normal_scale=1.0)
    path.write_text("slow_scale = 2")
    assert load_config(path).slow_scale == 2.0
    path.write_text("new_per_day = 3\nstrict_accents = true")
    assert load_config(path) == Config(new_per_day=3, strict_accents=True)


@pytest.mark.parametrize(
    "text",
    [
        "slow = 2",
        "slow_scale = 0",
        'slow_scale = "x"',
        "slow_scale = true",
        "= 1",
        "new_per_day = 1.5",
        "new_per_day = -1",
        "strict_accents = 1",
        "auto_new_words = 1",
    ],
)
def test_bad_config_is_refused(tmp_path: Path, text: str) -> None:
    path = tmp_path / "config.toml"
    path.write_text(text)
    with pytest.raises(ValueError):
        load_config(path)


def test_setup_refuses_to_fill_the_disk(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    usage = namedtuple("usage", "total used free")
    monkeypatch.setattr(setup.shutil, "disk_usage", lambda _: usage(100, 85, 15))
    setup.check_disk(tmp_path, 4)
    with pytest.raises(SystemExit):
        setup.check_disk(tmp_path, 6)


def test_setup_skips_files_already_present(tmp_path: Path) -> None:
    (tmp_path / "f").write_bytes(b"voice")  # network is blocked, so a download would fail
    setup.download("f", hashlib.sha256(b"voice").hexdigest(), 5, tmp_path)


@pytest.mark.parametrize("line", ['ask_first = "gpt"', 'llama_url = "9931"', 'llama_model = ""'])
def test_wrong_settings_for_questions(tmp_path: Path, line: str) -> None:
    path = tmp_path / "config.toml"
    path.write_text(line)
    with pytest.raises(ValueError, match=line.split()[0]):
        load_config(path)
