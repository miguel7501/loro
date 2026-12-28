import hashlib
import re
from collections import namedtuple
from pathlib import Path
from urllib.error import URLError

import pytest

from loro import setup
from loro.config import REPO_DATA, Config, Provider, config_file, load_config, write_example
from loro.core.providers import askers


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


def test_setup_without_internet_says_so(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def fail(*_: object, **__: object) -> None:
        raise URLError("no internet")

    monkeypatch.setattr(setup.urllib.request, "urlopen", fail)
    with pytest.raises(SystemExit, match="no internet"):
        setup.download("f", "", 5, tmp_path)


def providers(path: Path, *tables: str) -> tuple[Provider, ...]:
    path.write_text("".join(f"[[providers]]\n{t}\n" for t in tables))
    return load_config(path).providers


def test_language_models(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "config.toml"
    monkeypatch.setenv("SOME_KEY", "secret")
    found = providers(
        path,
        'kind = "ollama"\nmodel = "gemma4:26b"',
        'kind = "openai"\nmodel = "m"\nurl = "https://example.com/v1"\napi_key_env = "SOME_KEY"',
        'kind = "llama.cpp"',
        'kind = "claude"',
    )
    assert found[0] == Provider("ollama", "http://127.0.0.1:11434", "gemma4:26b")
    assert found[1].key() == "secret"
    assert [p.kind for p in found] == ["ollama", "openai", "llama.cpp", "claude"]
    assert found[3].model == "sonnet"
    made = askers(found)
    assert [a.name for a in made] == [
        "gemma4:26b, Ollama",
        "m (example.com)",
        "llama.cpp",
        "Claude",
    ]


@pytest.mark.parametrize(
    ("table", "why"),
    [
        ('model = "x"', "kind must be"),
        ('kind = "gpt"', "kind must be"),
        ('kind = "ollama"', "needs a model"),
        ('kind = "ollama"\nmodel = 3', "quotation marks"),
        ('kind = "ollama"\nmodel = "x"\nurl = "127.0.0.1"', "url must look like"),
        ('kind = "openai"\nmodel = "x"', "url must look like"),
        ('kind = "ollama"\nmodel = "x"\napi_key = "x"', "only the kind openai"),
        ('kind = "claude"\nurl = "x"', "claude has no url"),
        ('kind = "ollama"\nmodell = "x"', "unknown settings: modell"),
        ('kind = "openai"\nurl = "http://a/v1"\nmodel = "x"\napi_key_env = "NO_KEY"', "not set"),
    ],
)
def test_wrong_language_models(tmp_path: Path, table: str, why: str) -> None:
    with pytest.raises(ValueError, match=why):
        providers(tmp_path / "config.toml", table)


def test_a_key_in_the_file_is_for_the_owner_only(tmp_path: Path) -> None:
    path = tmp_path / "config.toml"
    table = 'kind = "openai"\nurl = "https://example.com/v1"\nmodel = "x"\napi_key = "secret"'
    path.touch(mode=0o600)
    found = providers(path, table)
    assert found[0].key() == "secret"
    assert "secret" not in repr(found)
    path.chmod(0o644)
    with pytest.raises(ValueError, match="chmod 600"):
        load_config(path)


@pytest.mark.parametrize("folder", ["", "de"])
def test_the_example_can_be_switched_on(tmp_path: Path, folder: str) -> None:
    text = (REPO_DATA / folder / "config.toml").read_text()
    path = tmp_path / "config.toml"
    path.write_text(text)
    assert load_config(path) == Config()
    path.write_text(
        re.sub(r"^# (?=\[\[|[a-z_]+ = )", "", text, flags=re.MULTILINE).replace(
            'api_key_env = "MY_KEY"', ""
        )
    )
    assert [p.kind for p in load_config(path).providers] == [
        "ollama",
        "llama.cpp",
        "openai",
        "claude",
    ]


def test_an_existing_file_is_left_alone(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    write_example()
    assert "[[providers]]" in config_file().read_text()
    config_file().write_text("new_per_day = 3")
    write_example()
    assert load_config().new_per_day == 3
