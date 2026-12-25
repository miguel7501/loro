import io
import random
import shutil
import subprocess
import wave
import zipfile
from datetime import timedelta
from pathlib import Path

import numpy as np
import pytest
from test_study import GRAMMAR, UNITS, WORDS, Clock, start_words

from loro import setup
from loro.audio import recordings as recordings_module
from loro.audio.io import Clip, read_wav, write_wav
from loro.audio.recordings import Recording, Recordings, load_recordings
from loro.audio.recordings import load_words as load_cuts
from loro.config import REPO_DATA, Config
from loro.core.content import Phrase
from loro.core.db import Database
from loro.core.study import Study


def make(folder: Path, *texts: str) -> list[Recording]:
    made = [Recording(i, Phrase(es, "de", "en"), folder) for i, es in enumerate(texts, 1)]
    for r in made:
        for slow in (False, True):
            write_wav(r.path(slow=slow), Clip(np.full(900, 5000, np.int16), 32000))
    return made


def study_with(tmp_path: Path, *texts: str) -> tuple[Study, Clock]:
    db, clock = Database(tmp_path / "loro.db"), Clock()
    db.load_deck(WORDS)
    found = make(tmp_path / "recordings", *texts)
    rng = random.Random(1)
    return Study(db, UNITS, WORDS, Config(), GRAMMAR, clock, rng, recordings=found), clock


def test_the_list_is_sound() -> None:
    found = load_recordings(REPO_DATA, Path("x"))
    assert len(found) > 400
    assert len({r.audio_id for r in found}) == len({r.phrase.es for r in found}) == len(found)
    assert all(bool(r.phrase.de) == bool(r.phrase.en) for r in found)
    listed = {r.phrase.es for r in found}
    assert sum(w.example.es in listed for w in WORDS) > 480


def test_sentences_fit_the_known_words(tmp_path: Path) -> None:
    hard = "Los vecinos venden manzanas."
    study, _ = study_with(tmp_path, hard, "Soy una mujer alta.", "Soy una mujer.")
    assert study.listening().next() is None  # nothing is known yet
    assert "voices" not in [p.step.name for p in study.plan()]
    start_words(study, "ser", "la mujer")
    assert "voices" in [p.step.name for p in study.plan()]
    session = study.listening()
    first = session.next()
    assert first
    assert first.recording.phrase.es == "Soy una mujer."  # no unknown word
    session.rate(first, 3)
    second = session.next()
    assert second
    assert second.recording.phrase.es == "Soy una mujer alta."
    assert [w.es for w in session.new_words(second)] == ["alto"]
    session.rate(second, 3)
    again = session.next()  # never the one with too many unknown words
    assert again
    assert again.recording == first.recording


def test_not_understood_comes_back_and_words_are_not_touched(tmp_path: Path) -> None:
    study, clock = study_with(tmp_path, "Soy una mujer.", "Eres una mujer.", "Es una mujer.")
    start_words(study, "ser", "la mujer")
    before = (study.db.started_words(), study.db.word_results_after(0), study.review().counts())
    answers = study.summary()[0]
    session = study.listening()
    for rating in (1, 4, 4):
        heard = session.next()
        assert heard
        session.rate(heard, rating)
    after = (study.db.started_words(), study.db.word_results_after(0), study.review().counts())
    assert after == before
    assert study.summary()[0] == answers + 3
    clock.now += timedelta(minutes=11)
    assert study.listening().counts() == (1, 0, 3)
    clock.now += timedelta(days=60)
    assert study.listening().counts()[0] == 3


def test_the_studio_voice_wins(tmp_path: Path) -> None:
    arh, studio = (Recording(i, Phrase("la mujer", "", ""), tmp_path, (0, 9)) for i in (5, -5))
    assert studio.path().name == "shd005.0-9.wav"
    assert arh.path().name == "5.0-9.wav"
    for r in (arh, studio):
        for slow in (False, True):
            write_wav(r.path(slow=slow), Clip(np.zeros(9, np.int16), 32000))
    assert Recordings([arh, studio]).find("la mujer") is studio


def test_studio_download(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    wanted = Recording(-7, Phrase("uno", "", ""), tmp_path)

    def download(name: str, _sha: str, _size: int, folder: Path, _url: str) -> None:
        with zipfile.ZipFile(folder / name, "w") as z:
            z.writestr("sig/M/shd007.wav", b"seven")

    def convert(source: Path, recording: Recording) -> None:
        assert source.read_bytes() == b"seven"
        for slow in (False, True):
            recording.path(slow=slow).touch()

    monkeypatch.setattr(setup, "download", download)
    monkeypatch.setattr(setup, "convert", convert)
    monkeypatch.setattr(setup.shutil, "which", lambda _: "ffmpeg")
    setup.download_studio([wanted])
    assert wanted.ready
    assert len(list(tmp_path.iterdir())) == 2


def test_missing_files_are_left_out(tmp_path: Path) -> None:
    study, _ = study_with(tmp_path, "Soy una mujer.", "Eres una mujer.")
    study.recordings()[0].path(slow=True).unlink()
    assert [r.audio_id for r in study.recordings()] == [2]


def mp3(_url: str, timeout: int) -> io.BytesIO:
    return io.BytesIO(b"sound")


def test_download_goes_on_where_it_stopped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    pauses: list[float] = []
    converted: list[int] = []

    def convert(source: Path, recording: Recording) -> None:
        assert source.read_bytes() == b"sound"
        converted.append(recording.audio_id)
        if recording.audio_id == 3:
            raise subprocess.CalledProcessError(1, "ffmpeg")
        make_files = Clip(np.zeros(9, np.int16), 32000)
        write_wav(recording.path(), make_files)
        write_wav(recording.path(slow=True), make_files)

    monkeypatch.setattr(setup.time, "sleep", pauses.append)
    monkeypatch.setattr(setup.urllib.request, "urlopen", mp3)
    monkeypatch.setattr(setup, "convert", convert)
    monkeypatch.setattr(setup.shutil, "which", lambda _: "ffmpeg")
    (first,) = make(tmp_path, "uno")
    others = [Recording(i, Phrase("a", "b", "c"), tmp_path) for i in (2, 3, 4)]
    setup.download_recordings([first, *others])
    assert converted == [2, 3, 4]
    assert pauses == [8, 8]
    assert "3 failed" in capsys.readouterr().out
    assert not list(tmp_path.glob("*.part"))
    setup.download_recordings([first, *others])
    assert converted == [2, 3, 4, 3]


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")
def test_the_slow_copy_is_longer(tmp_path: Path) -> None:
    source = tmp_path / "source.wav"
    tone = np.sin(np.arange(32000) / 20) * 9000
    write_wav(source, Clip(tone.astype(np.int16), 32000))
    recording = Recording(1, Phrase("a", "b", "c"), tmp_path)
    recordings_module.convert(source, recording)
    assert recording.ready
    lengths = []
    for slow in (False, True):
        with wave.open(str(recording.path(slow=slow))) as w:
            lengths.append(w.getnframes() / w.getframerate())
    assert lengths[0] == pytest.approx(1, abs=0.05)
    assert lengths[1] == pytest.approx(1 / 0.7, abs=0.1)


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")
def test_a_word_is_cut_out_of_its_sentence(tmp_path: Path) -> None:
    source = tmp_path / "source.wav"
    sound = np.concatenate([np.zeros(16000), np.sin(np.arange(16000) / 20) * 9000])
    write_wav(source, Clip(sound.astype(np.int16), 32000))
    word = Recording(1, Phrase("la mujer", "", ""), tmp_path, (500, 900))
    sentence = Recording(1, Phrase("Es la mujer.", "", ""), tmp_path)
    recordings_module.convert(source, word)
    assert word.ready
    assert not sentence.ready  # the same recording, but another file
    clip = read_wav(word.path())
    assert clip.seconds == pytest.approx(0.4, abs=0.01)
    assert abs(int(clip.samples[0])) < 300  # no click
    assert np.abs(clip.samples[1000:-1000]).max() > 8000
    assert read_wav(word.path(slow=True)).seconds == pytest.approx(0.4 / 0.7, abs=0.08)
    found = Recordings([sentence, word])
    assert found.find("La mujer") is word
    assert found.find("Es la mujer.") is None


def test_the_cut_words_are_sound() -> None:
    cuts = load_cuts(REPO_DATA, Path("x"))
    deck = {w.es for w in WORDS}
    assert len({(c.phrase.es, c.studio) for c in cuts}) == len(cuts)
    for c in cuts:
        assert c.phrase.es in deck
        assert c.cut
        assert 120 <= c.cut[1] - c.cut[0] <= 3000
