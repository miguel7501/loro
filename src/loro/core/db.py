"""SQLite schema, migrations and queries. Use a Database only from the thread that made it."""

import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from loro.core.content import Phrase

KEEP_TAKES = 5

# One entry per schema version; never edit an entry that has shipped, add a new one.
MIGRATIONS = [
    """
    CREATE TABLE item(
        id INTEGER PRIMARY KEY, es TEXT NOT NULL UNIQUE, pos TEXT, gender TEXT,
        de TEXT NOT NULL, en TEXT NOT NULL, note TEXT, tags TEXT, freq_rank INTEGER);
    CREATE TABLE example(
        id INTEGER PRIMARY KEY, item_id INTEGER NOT NULL REFERENCES item(id),
        es TEXT NOT NULL, de TEXT, en TEXT, source TEXT);
    CREATE TABLE card(
        id INTEGER PRIMARY KEY, item_id INTEGER NOT NULL REFERENCES item(id),
        kind TEXT NOT NULL CHECK (kind IN ('recognise', 'produce', 'dictate')),
        fsrs_state_json TEXT NOT NULL, due TEXT NOT NULL,
        suspended INTEGER NOT NULL DEFAULT 0, UNIQUE (item_id, kind));
    CREATE TABLE review(
        id INTEGER PRIMARY KEY, card_id INTEGER NOT NULL REFERENCES card(id),
        ts TEXT NOT NULL, rating INTEGER NOT NULL, answer_raw TEXT,
        correct INTEGER, duration_ms INTEGER);
    CREATE TABLE take(
        id INTEGER PRIMARY KEY, item_id INTEGER NOT NULL REFERENCES item(id),
        ts TEXT NOT NULL, wav_path TEXT, judged INTEGER NOT NULL DEFAULT 0, result_json TEXT);
    CREATE TABLE error(
        id INTEGER PRIMARY KEY, ts TEXT NOT NULL, source TEXT NOT NULL, category TEXT NOT NULL,
        item_id INTEGER REFERENCES item(id), expected TEXT, actual TEXT, detail_json TEXT);
    CREATE INDEX card_due ON card(due) WHERE NOT suspended;
    CREATE INDEX take_item ON take(item_id);
    """,
    """
    CREATE TABLE pair_answer(
        id INTEGER PRIMARY KEY, ts TEXT NOT NULL, contrast TEXT NOT NULL,
        target TEXT NOT NULL, chosen TEXT NOT NULL);
    CREATE INDEX pair_answer_contrast ON pair_answer(contrast);
    """,
]


@dataclass(frozen=True)
class Item:
    id: int
    es: str
    de: str
    en: str


@dataclass(frozen=True)
class Take:
    id: int
    wav: Path
    judged: bool


class Database:
    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        self.conn = sqlite3.connect(path, isolation_level=None)
        self.conn.execute("PRAGMA foreign_keys = ON")
        self._migrate()

    def close(self) -> None:
        self.conn.close()

    @property
    def version(self) -> int:
        return self.conn.execute("PRAGMA user_version").fetchone()[0]

    def _migrate(self) -> None:
        start = self.version
        if start > len(MIGRATIONS):
            raise RuntimeError(f"{self.path} was made by a newer version of loro")
        for number, script in enumerate(MIGRATIONS[start:], start + 1):
            if start > 0:  # a new database has nothing to back up
                self._backup(number - 1)
            try:
                self.conn.executescript(f"BEGIN; {script}; PRAGMA user_version = {number}; COMMIT;")
            except sqlite3.Error:
                if self.conn.in_transaction:
                    self.conn.execute("ROLLBACK")
                raise

    def _backup(self, version: int) -> None:
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%f")
        copy = sqlite3.connect(self.path.with_name(f"{self.path.stem}.v{version}.{stamp}.bak"))
        with copy:
            self.conn.backup(copy)
        copy.close()

    def items_for(self, phrases: Sequence[Phrase]) -> list[Item]:
        """Add or update phrases by their Spanish text, so ids and history survive."""
        return [
            Item(
                *self.conn.execute(
                    """INSERT INTO item(es, de, en) VALUES (?, ?, ?)
                       ON CONFLICT(es) DO UPDATE SET de = excluded.de, en = excluded.en
                       RETURNING id, es, de, en""",
                    (p.es, p.de, p.en),
                ).fetchone()
            )
            for p in phrases
        ]

    def add_pair_answer(self, contrast: str, target: str, chosen: str) -> None:
        self.conn.execute(
            "INSERT INTO pair_answer(ts, contrast, target, chosen) VALUES (?, ?, ?, ?)",
            (datetime.now(UTC).isoformat(), contrast, target, chosen),
        )

    def pair_accuracy(self) -> dict[str, tuple[int, int]]:
        """Contrast -> (right answers, all answers)."""
        rows = self.conn.execute(
            "SELECT contrast, sum(target = chosen), count(*) FROM pair_answer GROUP BY contrast"
        )
        return {contrast: (right, total) for contrast, right, total in rows}

    def takes(self, item_id: int) -> list[Take]:
        """Takes that still have a recording, oldest first."""
        rows = self.conn.execute(
            "SELECT id, wav_path, judged FROM take"
            " WHERE item_id = ? AND wav_path IS NOT NULL ORDER BY id",
            (item_id,),
        )
        return [Take(i, Path(p), bool(j)) for i, p, j in rows]

    def add_take(self, item_id: int, wav: Path) -> None:
        """Store a take and delete recordings beyond the newest KEEP_TAKES of this item."""
        self.conn.execute(
            "INSERT INTO take(item_id, ts, wav_path) VALUES (?, ?, ?)",
            (item_id, datetime.now(UTC).isoformat(), str(wav)),
        )
        for old in self.takes(item_id)[:-KEEP_TAKES]:
            old.wav.unlink(missing_ok=True)
            self.conn.execute("UPDATE take SET wav_path = NULL WHERE id = ?", (old.id,))
