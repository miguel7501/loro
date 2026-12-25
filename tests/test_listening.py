import random
import shutil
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
    man = {r.phrase.es: r for r in found if not r.cut and not r.woman}
    woman = {r.phrase.es: r for r in found if not r.cut and r.woman}
    assert len(man) == len({r.audio_id for r in man.values()}) > 50
    assert man.keys() == woman.keys()
    assert all(r.phrase.de and r.phrase.en for r in man.values())
    assert not any(r.phrase.de for r in woman.values())  # else every sentence would come twice
    assert len({r.path() for r in found}) == len(found)


def test_every_sentence_is_one_exercise(tmp_path: Path) -> None:
    study, _ = study_with(tmp_path, "Soy una mujer.")
    (man,) = study.recordings()
    woman = Recording(1, Phrase("Soy una mujer.", "", ""), man.folder, woman=True)
    cut = Recording(1, Phrase("la mujer", "", ""), man.folder, (100, 400))
    for r in (woman, cut):
        for slow in (False, True):
            write_wav(r.path(slow=slow), Clip(np.zeros(9, np.int16), 48000))
    study._recordings += [woman, cut]
    start_words(study, "ser", "la mujer")
    heard = study.listening().next()
    assert heard
    assert heard.recording == man
    assert study.listening().counts()[1] == 1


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


def test_the_man_comes_first(tmp_path: Path) -> None:
    woman, man = (
        Recording(5, Phrase("la mujer", "", ""), tmp_path, (0, 9), w) for w in (True, False)
    )
    assert man.path().name == "shd005.0-9.wav"
    assert woman.path().name == "shd005f.0-9.wav"
    for r in (woman, man):
        for slow in (False, True):
            write_wav(r.path(slow=slow), Clip(np.zeros(9, np.int16), 48000))
    recordings = Recordings([woman, man])
    assert recordings.find("La mujer") == [man, woman]
    man.path().unlink()
    assert recordings.find("la mujer") == [woman]
    assert recordings.find("el hombre") == []


def test_studio_download(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    man, woman = (Recording(7, Phrase("uno", "", ""), tmp_path, woman=w) for w in (False, True))

    def download(name: str, _sha: str, _size: int, folder: Path, _url: str) -> None:
        with zipfile.ZipFile(folder / name, "w") as z:
            z.writestr("sig/M/shd007.wav", b"man")
            z.writestr("sig/F/shd007.wav", b"woman")

    def convert(source: Path, recording: Recording) -> None:
        assert source.read_bytes() == (b"woman" if recording.woman else b"man")
        for slow in (False, True):
            recording.path(slow=slow).touch()

    monkeypatch.setattr(setup, "download", download)
    monkeypatch.setattr(setup, "convert", convert)
    monkeypatch.setattr(setup.shutil, "which", lambda _: "ffmpeg")
    setup.download_recordings([man, woman])
    assert man.ready
    assert woman.ready
    assert len(list(tmp_path.iterdir())) == 4  # the archive is gone


def test_missing_files_are_left_out(tmp_path: Path) -> None:
    study, _ = study_with(tmp_path, "Soy una mujer.", "Eres una mujer.")
    study.recordings()[0].path(slow=True).unlink()
    assert [r.audio_id for r in study.recordings()] == [2]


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
    assert found.find("La mujer") == [word]
    assert found.find("Es la mujer.") == []


def test_the_cut_words_are_sound() -> None:
    cuts = [r for r in load_recordings(REPO_DATA, Path("x")) if r.cut]
    deck = {w.es for w in WORDS}
    assert len({(c.phrase.es, c.woman) for c in cuts}) == len(cuts)
    assert len({c.phrase.es for c in cuts}) > 150
    for c in cuts:
        assert c.phrase.es in deck
        assert c.cut
        assert 120 <= c.cut[1] - c.cut[0] <= 3000
