import sqlite3
from pathlib import Path

import pytest

from loro.core import db as db_module
from loro.core.content import Phrase
from loro.core.db import KEEP_TAKES, Database

DOG = Phrase("el perro", "der Hund", "the dog")


def test_import_updates_and_keeps_id(tmp_path: Path) -> None:
    db = Database(tmp_path / "loro.db")
    (first,) = db.items_for([DOG])
    _, again = db.items_for([Phrase("rojo", "rot", "red"), Phrase(DOG.es, DOG.de, "the hound")])
    assert (first.id, again.en) == (again.id, "the hound")


def test_pair_accuracy(tmp_path: Path) -> None:
    db = Database(tmp_path / "loro.db")
    for chosen in ("casa", "caza", "casa"):
        db.add_pair_answer("s/θ", "casa", chosen)
    assert db.pair_accuracy() == {"s/θ": (2, 3)}


def test_only_newest_recordings_are_kept(tmp_path: Path) -> None:
    db = Database(tmp_path / "loro.db")
    db.items_for([DOG])
    wavs = [tmp_path / f"{i}.wav" for i in range(KEEP_TAKES + 2)]
    for wav in wavs:
        wav.write_bytes(b"x")
        db.add_take(1, wav)
    assert [t.wav for t in db.takes(1)] == wavs[2:]
    assert [w.exists() for w in wavs] == [False, False] + [True] * KEEP_TAKES
    assert db.conn.execute("SELECT count(*) FROM take").fetchone()[0] == KEEP_TAKES + 2


def test_migration_backs_up_first(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "loro.db"
    db = Database(path)
    db.items_for([DOG])
    db.close()
    assert not list(tmp_path.glob("*.bak"))
    new = [*db_module.MIGRATIONS, "ALTER TABLE item ADD COLUMN extra TEXT"]
    monkeypatch.setattr(db_module, "MIGRATIONS", new)
    db = Database(path)
    assert db.version == len(new)
    (backup,) = tmp_path.glob("*.bak")
    old = sqlite3.connect(backup)
    assert old.execute("PRAGMA user_version").fetchone()[0] == len(new) - 1
    assert old.execute("SELECT es FROM item").fetchall() == [("el perro",)]


def test_failed_migration_changes_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "loro.db"
    Database(path).close()
    good = db_module.MIGRATIONS
    monkeypatch.setattr(db_module, "MIGRATIONS", [*good, "CREATE TABLE extra(x); SELECT nonsense"])
    with pytest.raises(sqlite3.Error):
        Database(path)
    monkeypatch.setattr(db_module, "MIGRATIONS", good)
    db = Database(path)
    assert db.version == len(good)
    assert not db.conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'extra'").fetchall()


def test_newer_database_is_refused(tmp_path: Path) -> None:
    db = Database(tmp_path / "loro.db")
    db.conn.execute("PRAGMA user_version = 99")
    db.close()
    with pytest.raises(RuntimeError, match="newer"):
        Database(tmp_path / "loro.db")
