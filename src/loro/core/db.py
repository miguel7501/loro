"""SQLite schema, migrations and queries. Use a Database only from the thread that made it."""

import json
import sqlite3
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

from loro.core.content import FOUND, OWN, Phrase, Word
from loro.core.corrections import FIELDS, NOTE_DE, Correction
from loro.core.verbs import PRESENT, TENSES, Verb, make_verb

RIGHT_TO_FIX = 2  # right answers after a mistake that settle it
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
    # Position in the vocabulary deck; NULL for items that only belong to a sound unit.
    """
    ALTER TABLE item ADD COLUMN deck_pos INTEGER;
    CREATE INDEX review_card ON review(card_id);
    """,
    # Progress of the daily plan. State: '' (open), 'done' or 'skipped'.
    """
    CREATE TABLE plan(
        day TEXT NOT NULL, step TEXT NOT NULL, seconds REAL NOT NULL, state TEXT NOT NULL,
        PRIMARY KEY (day, step));
    CREATE INDEX error_item ON error(item_id);
    """,
    # Grammar rules that were started, and the answers to their exercises. The item is the verb.
    """
    CREATE TABLE rule(
        id TEXT PRIMARY KEY, started TEXT NOT NULL, fsrs_state_json TEXT NOT NULL,
        due TEXT NOT NULL);
    CREATE TABLE rule_answer(
        id INTEGER PRIMARY KEY, ts TEXT NOT NULL, rule TEXT NOT NULL,
        item_id INTEGER NOT NULL REFERENCES item(id), kind TEXT NOT NULL, sentence TEXT NOT NULL,
        answer_raw TEXT, correct INTEGER NOT NULL, duration_ms INTEGER);
    CREATE INDEX rule_answer_rule ON rule_answer(rule);
    """,
    # Sentences added by the user. The texts are in item.
    """
    CREATE TABLE own_sentence(
        item_id INTEGER PRIMARY KEY REFERENCES item(id), created TEXT NOT NULL,
        also_json TEXT NOT NULL);
    """,
    # Words that such sentences brought into the vocabulary, and all words of each sentence.
    """
    CREATE TABLE own_word(
        item_id INTEGER PRIMARY KEY REFERENCES item(id), created TEXT NOT NULL,
        forms_json TEXT NOT NULL);
    CREATE TABLE own_sentence_word(
        sentence_id INTEGER NOT NULL REFERENCES item(id),
        item_id INTEGER NOT NULL REFERENCES item(id), PRIMARY KEY (sentence_id, item_id));
    """,
    # How each word of an answer went, whichever word was asked for, and what was dictated. For
    # old answers, only the word asked for is known. A long answer was that of a sentence.
    """
    CREATE TABLE word_result(
        id INTEGER PRIMARY KEY, ts TEXT NOT NULL, item_id INTEGER NOT NULL REFERENCES item(id),
        correct INTEGER NOT NULL);
    CREATE INDEX word_result_item ON word_result(item_id);
    INSERT INTO word_result(ts, item_id, correct) SELECT * FROM (
        SELECT ts, item_id, NOT (rating = 1 OR (kind != 'recognise' AND rating = 2))
        FROM review JOIN card ON card.id = card_id
        UNION ALL SELECT ts, item_id, correct FROM rule_answer) ORDER BY ts;
    CREATE TABLE dictated(id INTEGER PRIMARY KEY, ts TEXT NOT NULL, text TEXT NOT NULL);
    INSERT INTO dictated(ts, text)
        SELECT ts, CASE WHEN length(answer_raw) > length(item.es) + 3
            THEN coalesce((SELECT es FROM example WHERE item_id = item.id LIMIT 1), item.es)
            ELSE item.es END
        FROM review JOIN card ON card.id = card_id JOIN item ON item.id = card.item_id
        WHERE kind = 'dictate' ORDER BY review.id;
    """,
    # The daily plan counts exercises instead of seconds.
    """
    CREATE TABLE new_plan(
        day TEXT NOT NULL, step TEXT NOT NULL, answered INTEGER NOT NULL, state TEXT NOT NULL,
        PRIMARY KEY (day, step));
    INSERT INTO new_plan SELECT day, step, 0, state FROM plan;
    DROP TABLE plan;
    ALTER TABLE new_plan RENAME TO plan;
    """,
    # Recordings of a native speaker. Apart from the word cards, which they must not mix with.
    """
    CREATE TABLE listening(
        audio_id INTEGER PRIMARY KEY, fsrs_state_json TEXT NOT NULL, due TEXT NOT NULL);
    CREATE TABLE listening_answer(
        id INTEGER PRIMARY KEY, ts TEXT NOT NULL, rating INTEGER NOT NULL,
        audio_id INTEGER NOT NULL REFERENCES listening(audio_id));
    """,
    # Words that the user asked for, to be learned before other new ones
    """
    CREATE TABLE wanted_word(
        item_id INTEGER PRIMARY KEY REFERENCES item(id), created TEXT NOT NULL);
    """,
    # Pronunciation is not scored after all
    "ALTER TABLE take DROP COLUMN judged; ALTER TABLE take DROP COLUMN result_json;",
    # The user's corrections of the deck. A field is de, en or note.
    """
    CREATE TABLE correction(
        es TEXT NOT NULL, field TEXT NOT NULL, value TEXT NOT NULL, original TEXT NOT NULL,
        ts TEXT NOT NULL, PRIMARY KEY (es, field));
    """,
    # Words that the user does not want a card for
    """
    CREATE TABLE unwanted_word(
        item_id INTEGER PRIMARY KEY REFERENCES item(id), created TEXT NOT NULL);
    """,
    # Mistakes by skill. Those without details are sorted again when the app starts
    "UPDATE error SET category = 'small_word' WHERE category = 'pronoun';",
    # Wrong endings such as bailos were taken for typos
    "UPDATE error SET detail_json = NULL WHERE category = 'spelling';",
    # Memory aids for words. The latest one counts; an empty one means that there is none
    """
    CREATE TABLE memory_aid(
        id INTEGER PRIMARY KEY, item_id INTEGER NOT NULL REFERENCES item(id),
        language TEXT NOT NULL, text TEXT NOT NULL, created TEXT NOT NULL);
    """,
    # The exercise and card where the user left off, at most one row. See core/place.py
    "CREATE TABLE place(id INTEGER PRIMARY KEY CHECK (id = 1), data_json TEXT NOT NULL);",
]


@dataclass(frozen=True)
class Item:
    id: int
    es: str
    de: str
    en: str


@dataclass(frozen=True)
class Card:
    id: int
    item_id: int
    kind: str
    state_json: str


@dataclass(frozen=True)
class Mistake:
    """All errors of one kind on one item."""

    source: str
    category: str
    item_id: int
    es: str
    count: int
    expected: str  # of the latest one
    actual: str
    fixed: bool
    details: tuple[tuple[str, int, str], ...] = ()  # (tense, person, grammar rule)


@dataclass(frozen=True)
class Take:
    id: int
    wav: Path


def _stored_verb(infinitive: str, stored: dict[str, list[str]] | list[str]) -> Verb | None:
    """At first only the present was stored."""
    tenses = {PRESENT: stored} if isinstance(stored, list) else stored
    return make_verb(infinitive, tenses.get(PRESENT, []), tenses)


def utc(moment: datetime) -> str:
    """Fixed-width UTC text, so that times sort as text."""
    return moment.astimezone(UTC).isoformat(timespec="microseconds")


@dataclass(frozen=True)
class SavedError:
    number: int
    source: str
    category: str
    es: str
    expected: str
    actual: str
    detail: dict


def _details(joined: str | None) -> tuple[tuple[str, int, str], ...]:
    found = [json.loads(d) for d in (joined or "").split("|") if d]
    return tuple(
        dict.fromkeys(
            (d.get("tense", ""), d.get("person", -1), d.get("rule", "")) for d in found if d
        )
    )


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
                       ON CONFLICT(es) DO UPDATE SET
                           de = iif(deck_pos IS NULL, excluded.de, de),
                           en = iif(deck_pos IS NULL, excluded.en, en)
                       RETURNING id, es, de, en""",
                    (p.es, p.de, p.en),
                ).fetchone()
            )
            for p in phrases
        ]

    @contextmanager
    def transaction(self) -> Iterator[None]:
        self.conn.execute("BEGIN IMMEDIATE")
        try:
            yield
        except BaseException:
            self.conn.execute("ROLLBACK")
            raise
        self.conn.execute("COMMIT")

    # Vocabulary deck

    def load_deck(self, words: Sequence[Word]) -> None:
        """Make the deck match the file. Words are matched by their Spanish text."""
        with self.transaction():
            self.conn.execute("UPDATE item SET deck_pos = NULL")
            for pos, w in enumerate(words):
                (item_id,) = self.conn.execute(
                    """INSERT INTO item(es, pos, gender, de, en, note, tags, deck_pos)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                       ON CONFLICT(es) DO UPDATE SET
                           pos = excluded.pos, gender = excluded.gender, de = excluded.de,
                           en = excluded.en, note = excluded.note, tags = excluded.tags,
                           deck_pos = excluded.deck_pos
                       RETURNING id""",
                    (w.es, w.pos, w.gender, w.de, w.en, w.note, w.tags, pos),
                ).fetchone()
                self.conn.execute("DELETE FROM example WHERE item_id = ?", (item_id,))
                if w.own:
                    continue
                self.conn.execute(
                    "INSERT INTO example(item_id, es, de, en, source) VALUES (?, ?, ?, ?, 'loro')",
                    (item_id, w.example.es, w.example.de, w.example.en),
                )

    # Corrections

    def corrections(self) -> list[Correction]:
        rows = self.conn.execute("SELECT es, field, value, original FROM correction ORDER BY ts")
        return [Correction(*row) for row in rows]

    def correct(self, corrections: Sequence[Correction], now: datetime) -> None:
        """The first original stays. Going back to it ends the correction."""
        with self.transaction():
            for c in corrections:
                assert c.field in (*FIELDS, NOTE_DE)
                column = "note" if c.field == NOTE_DE else c.field
                self.conn.execute(
                    """INSERT INTO correction VALUES (?, ?, ?, ?, ?)
                       ON CONFLICT DO UPDATE SET value = excluded.value, ts = excluded.ts""",
                    (c.es, c.field, c.value, c.original, utc(now)),
                )
                self.conn.execute(f"UPDATE item SET {column} = ? WHERE es = ?", (c.value, c.es))
                if column != "note":
                    self.conn.execute(
                        f"UPDATE example SET {c.field} = ? WHERE es = ?", (c.value, c.es)
                    )
            self.conn.execute("DELETE FROM correction WHERE value = original")

    # The user's own sentences

    def own_sentences(self) -> list[Word]:
        """Oldest first."""
        rows = self.conn.execute(
            """SELECT es, de, en, note, also_json FROM own_sentence
               JOIN item ON item.id = item_id ORDER BY created, item_id"""
        )
        return [
            Word(
                es=es,
                pos="phrase",
                gender="",
                de=de,
                en=en,
                note=note,
                example=Phrase(es, de, en),
                tags=OWN,
                also=tuple(json.loads(also)),
            )
            for es, de, en, note, also in rows
        ]

    def add_own_sentence(self, w: Word, now: datetime, state_json: str) -> None:
        """Store it with its cards. Typing it is due at once, the meaning a day later, since the
        user has just seen it."""
        with self.transaction():
            (item_id,) = self.conn.execute(
                """INSERT INTO item(es, pos, gender, de, en, note, tags, deck_pos)
                   VALUES (?, ?, ?, ?, ?, ?, ?, (SELECT coalesce(max(deck_pos), 0) + 1 FROM item))
                   ON CONFLICT(es) DO UPDATE SET
                       pos = excluded.pos, gender = excluded.gender, de = excluded.de,
                       en = excluded.en, note = excluded.note, tags = excluded.tags,
                       deck_pos = excluded.deck_pos
                   RETURNING id""",
                (w.es, w.pos, w.gender, w.de, w.en, w.note, w.tags),
            ).fetchone()
            self.conn.execute(
                "INSERT OR REPLACE INTO own_sentence VALUES (?, ?, ?)",
                (item_id, utc(now), json.dumps(w.also, ensure_ascii=False)),
            )
            for kind, due in (("produce", now), ("recognise", now + timedelta(days=1))):
                self.conn.execute(
                    """INSERT INTO card(item_id, kind, fsrs_state_json, due) VALUES (?, ?, ?, ?)
                       ON CONFLICT(item_id, kind) DO UPDATE SET due = min(due, excluded.due)""",
                    (item_id, kind, state_json, utc(due)),
                )

    def refuse_word(self, es: str, now: datetime) -> None:
        """It is not asked, until the user wants it."""
        with self.transaction():
            (item_id,) = self.conn.execute("SELECT id FROM item WHERE es = ?", (es,)).fetchone()
            self.conn.execute(
                "INSERT OR REPLACE INTO unwanted_word VALUES (?, ?)", (item_id, utc(now))
            )
            self.conn.execute("DELETE FROM wanted_word WHERE item_id = ?", (item_id,))
            self.conn.execute("UPDATE card SET suspended = 1 WHERE item_id = ?", (item_id,))

    def memory_aids(self, es: str, language: str) -> list[str]:
        """All that this word ever had, the latest last."""
        rows = self.conn.execute(
            """SELECT text FROM memory_aid JOIN item ON item.id = item_id
               WHERE es = ? AND language = ? ORDER BY memory_aid.id""",
            (es, language),
        )
        return [text for (text,) in rows]

    def add_memory_aid(self, es: str, language: str, text: str, now: datetime) -> None:
        with self.transaction():
            self.conn.execute(
                """INSERT INTO memory_aid(item_id, language, text, created)
                   SELECT id, ?, ?, ? FROM item WHERE es = ?""",
                (language, text, utc(now), es),
            )

    def refused_words(self) -> set[str]:
        rows = self.conn.execute("SELECT es FROM unwanted_word JOIN item ON id = item_id")
        return {es for (es,) in rows}

    def want_word(self, es: str, now: datetime) -> None:
        with self.transaction():
            mine = "item_id = (SELECT id FROM item WHERE es = ?)"
            self.conn.execute(f"DELETE FROM unwanted_word WHERE {mine}", (es,))
            self.conn.execute(f"UPDATE card SET suspended = 0 WHERE {mine}", (es,))
            self.conn.execute(
                "INSERT OR REPLACE INTO wanted_word SELECT id, ? FROM item WHERE es = ?",
                (utc(now), es),
            )

    def wanted_words(self) -> list[str]:
        """The latest first."""
        rows = self.conn.execute(
            "SELECT es FROM wanted_word JOIN item ON id = item_id ORDER BY created DESC, id DESC"
        )
        return [es for (es,) in rows]

    def own_words(self) -> list[Word]:
        rows = self.conn.execute(
            """SELECT item.es, pos, gender, item.de, item.en, note, forms_json,
                      example.es, example.de, example.en
               FROM own_word JOIN item ON item.id = own_word.item_id
               JOIN example ON example.item_id = item.id ORDER BY created, item.id"""
        )
        return [
            Word(
                *row,
                example=Phrase(*example),
                tags=FOUND,
                verb=_stored_verb(row[0], json.loads(forms)) if row[1] == "verb" else None,
            )
            for *row, forms, x, y, z in rows
            for example in [(x, y, z)]
        ]

    def add_own_words(
        self, sentence: str, words: Sequence[str], new: Sequence[Word], now: datetime
    ) -> None:
        """Store the new words of an own sentence, and link it with all of its words."""
        with self.transaction():
            for w in new:
                (item_id,) = self.conn.execute(
                    """INSERT INTO item(es, pos, gender, de, en, note, tags, deck_pos)
                       VALUES (?, ?, ?, ?, ?, ?, ?,
                               (SELECT coalesce(max(deck_pos), 0) + 1 FROM item))
                       ON CONFLICT(es) DO UPDATE SET
                           pos = excluded.pos, gender = excluded.gender, de = excluded.de,
                           en = excluded.en, note = excluded.note, tags = excluded.tags,
                           deck_pos = excluded.deck_pos
                       RETURNING id""",
                    (w.es, w.pos, w.gender, w.de, w.en, w.note, w.tags),
                ).fetchone()
                tenses = {t: v.forms for t in TENSES if w.verb and (v := w.verb.of(t))}
                forms = json.dumps(tenses, ensure_ascii=False)
                self.conn.execute(
                    "INSERT OR REPLACE INTO own_word VALUES (?, ?, ?)", (item_id, utc(now), forms)
                )
                self.conn.execute("DELETE FROM example WHERE item_id = ?", (item_id,))
                self.conn.execute(
                    "INSERT INTO example(item_id, es, de, en, source) VALUES (?, ?, ?, ?, 'own')",
                    (item_id, w.example.es, w.example.de, w.example.en),
                )
            for es in words:
                self.conn.execute(
                    """INSERT OR IGNORE INTO own_sentence_word
                       SELECT s.id, w.id FROM item AS s, item AS w WHERE s.es = ? AND w.es = ?""",
                    (sentence, es),
                )

    def words_of_own_sentences(self) -> list[str]:
        """The words of the newest sentence first."""
        rows = self.conn.execute(
            """SELECT item.es FROM own_sentence JOIN own_sentence_word AS link
               ON link.sentence_id = own_sentence.item_id JOIN item ON item.id = link.item_id
               ORDER BY created DESC, link.rowid"""
        )
        return list(dict.fromkeys(es for (es,) in rows))

    def remove_own_sentence(self, es: str) -> list[str]:
        """It is no longer asked. Its answers stay, and count again if it is added again. Words
        that only came from this sentence and were never started go too: returns those."""
        with self.transaction():
            self.conn.execute(
                """DELETE FROM own_sentence_word
                   WHERE sentence_id = (SELECT id FROM item WHERE es = ?)""",
                (es,),
            )
            gone = self.conn.execute(
                """SELECT item.id, es FROM own_word JOIN item ON item.id = own_word.item_id
                   WHERE item.id NOT IN (SELECT item_id FROM own_sentence_word)
                   AND item.id NOT IN (SELECT item_id FROM card)
                   AND item.id NOT IN (SELECT item_id FROM wanted_word)"""
            ).fetchall()
            for item_id, _ in gone:
                self.conn.execute("DELETE FROM own_word WHERE item_id = ?", (item_id,))
                self.conn.execute("UPDATE item SET deck_pos = NULL WHERE id = ?", (item_id,))
            self.conn.execute(
                "DELETE FROM own_sentence WHERE item_id = (SELECT id FROM item WHERE es = ?)", (es,)
            )
            self.conn.execute("UPDATE item SET deck_pos = NULL WHERE es = ?", (es,))
        return [word for _, word in gone]

    def remove_own_word(self, es: str) -> bool:
        """It is no longer asked, unless an own sentence contains it. True if it is gone."""
        mine = "(SELECT id FROM item WHERE es = ?)"
        with self.transaction():
            self.conn.execute(f"DELETE FROM wanted_word WHERE item_id = {mine}", (es,))
            if self.conn.execute(
                f"SELECT 1 FROM own_sentence_word WHERE item_id = {mine}", (es,)
            ).fetchone():
                return False
            self.conn.execute(f"DELETE FROM own_word WHERE item_id = {mine}", (es,))
            self.conn.execute("UPDATE item SET deck_pos = NULL WHERE es = ?", (es,))
        return True

    def item(self, item_id: int) -> Item:
        row = self.conn.execute("SELECT id, es, de, en FROM item WHERE id = ?", (item_id,))
        return Item(*row.fetchone())

    def example_of(self, item_id: int) -> Phrase | None:
        """The example sentence of a deck word."""
        row = self.conn.execute(
            """SELECT example.es, example.de, example.en FROM example
               JOIN item ON item.id = item_id WHERE item_id = ? AND deck_pos IS NOT NULL""",
            (item_id,),
        ).fetchone()
        return Phrase(*row) if row else None

    def item_ids(self) -> dict[str, int]:
        return dict(self.conn.execute("SELECT es, id FROM item WHERE deck_pos IS NOT NULL"))

    def cards_due(self, before: datetime, kinds: Sequence[str]) -> list[Card]:
        """Cards of deck words due up to a time, earliest first."""
        marks = ", ".join("?" * len(kinds))
        rows = self.conn.execute(
            f"""SELECT card.id, item_id, kind, fsrs_state_json FROM card
                JOIN item ON item.id = item_id
                WHERE NOT suspended AND deck_pos IS NOT NULL AND due <= ? AND kind IN ({marks})
                ORDER BY due, card.id""",
            (utc(before), *kinds),
        )
        return [Card(*row) for row in rows]

    def cards(self, kinds: Sequence[str]) -> list[Card]:
        """All cards of deck words, whenever they are due."""
        return self.cards_due(datetime.max.replace(tzinfo=UTC), kinds)

    def recent_mistakes(self, last: int) -> dict[int, int]:
        """Item -> mistakes among its last answers, wherever the word appeared. A missing accent
        counts as one too."""
        rows = self.conn.execute(
            """SELECT item_id, sum(NOT correct) FROM (
                   SELECT item_id, correct, row_number() OVER (
                       PARTITION BY item_id ORDER BY id DESC) AS age FROM word_result)
               WHERE age <= ? GROUP BY item_id""",
            (last,),
        )
        return dict(rows.fetchall())

    def typed_streaks(self) -> dict[int, int]:
        """Item -> right translations into Spanish in a row, up to now."""
        rows = self.conn.execute(
            """SELECT item_id, count(*) FROM review JOIN card ON card.id = card_id
               WHERE kind = 'produce' AND review.id > coalesce(
                   (SELECT max(wrong.id) FROM review AS wrong
                    WHERE wrong.card_id = review.card_id AND NOT wrong.correct), 0)
               GROUP BY item_id"""
        )
        return dict(rows.fetchall())

    def times_wrong(self, card_id: int, last: int) -> int:
        """Among the last answers to this card."""
        row = self.conn.execute(
            """SELECT count(*) FROM (SELECT rating FROM review WHERE card_id = ?
               ORDER BY id DESC LIMIT ?) WHERE rating = 1""",
            (card_id, last),
        ).fetchone()
        return row[0]

    def latest_results(self, count: int) -> list[bool]:
        """Were the latest answers right?"""
        rows = self.conn.execute("SELECT correct FROM review ORDER BY id DESC LIMIT ?", (count,))
        return [bool(correct) for (correct,) in rows]

    def recent_items(self, count: int) -> list[int]:
        """The words of the latest answers of every kind, newest first. For a grammar exercise
        that is its verb."""
        rows = self.conn.execute(
            """SELECT item_id FROM (
                   SELECT * FROM (SELECT item_id, ts, review.id AS n FROM review
                       JOIN card ON card.id = card_id ORDER BY review.id DESC LIMIT :count)
                   UNION ALL SELECT * FROM (SELECT item_id, ts, id FROM rule_answer
                       ORDER BY id DESC LIMIT :count))
               ORDER BY ts DESC, n DESC LIMIT :count""",
            {"count": count},
        )
        return [item_id for (item_id,) in rows]

    def last_answers(self, count: int) -> list[tuple[int, bool]]:
        """(item, was it a new word) for the latest answers, newest first."""
        rows = self.conn.execute(
            """SELECT item_id, kind = 'recognise' AND NOT EXISTS (
                   SELECT 1 FROM review AS older
                   WHERE older.card_id = review.card_id AND older.id < review.id)
               FROM review JOIN card ON card.id = card_id ORDER BY review.id DESC LIMIT ?""",
            (count,),
        )
        return [(item_id, bool(new)) for item_id, new in rows]

    def new_items(self, prefer: Sequence[str] = ()) -> dict[str, int]:
        """Deck words without a card -> their items: preferred ones first, then by deck."""
        rows = self.conn.execute(
            """SELECT es, id FROM item WHERE deck_pos IS NOT NULL
               AND id NOT IN (SELECT item_id FROM card)
               AND id NOT IN (SELECT item_id FROM unwanted_word) ORDER BY deck_pos"""
        )
        items = dict(rows.fetchall())
        return {es: items[es] for es in [*prefer, *items] if es in items}

    def next_new_item(self, prefer: Sequence[str] = ()) -> int | None:
        return next(iter(self.new_items(prefer).values()), None)

    def started_words(self) -> set[str]:
        """Also those that the user does not want a card for: they need no explanation either."""
        rows = self.conn.execute(
            """SELECT es FROM item WHERE id IN (SELECT item_id FROM card)
               OR id IN (SELECT item_id FROM unwanted_word)"""
        )
        return {es for (es,) in rows}

    def newest_words(self, most: int) -> list[str]:
        """Those that the user started last."""
        rows = self.conn.execute(
            """SELECT es FROM item JOIN card ON item_id = item.id
               GROUP BY item.id ORDER BY min(card.id) DESC LIMIT ?""",
            (most,),
        )
        return [es for (es,) in rows]

    def words_started_since(self, start: datetime) -> int:
        """Without the user's own sentences, which are no new words."""
        return self.conn.execute(
            """SELECT count(*) FROM (SELECT min(ts) AS first FROM review JOIN card
               ON card.id = card_id WHERE kind = 'recognise'
               AND item_id NOT IN (SELECT item_id FROM own_sentence) GROUP BY card_id)
               WHERE first >= ?""",
            (utc(start),),
        ).fetchone()[0]

    def add_card(self, item_id: int, kind: str, state_json: str, due: datetime) -> int | None:
        """Returns the new id, or None if the item already has a card of this kind."""
        row = self.conn.execute(
            """INSERT INTO card(item_id, kind, fsrs_state_json, due) VALUES (?, ?, ?, ?)
               ON CONFLICT(item_id, kind) DO NOTHING RETURNING id""",
            (item_id, kind, state_json, utc(due)),
        ).fetchone()
        return row[0] if row else None

    def update_card(self, card_id: int, state_json: str, due: datetime) -> None:
        self.conn.execute(
            "UPDATE card SET fsrs_state_json = ?, due = ? WHERE id = ?",
            (state_json, utc(due), card_id),
        )

    def add_review(
        self,
        card_id: int,
        now: datetime,
        rating: int,
        answer_raw: str | None,
        correct: bool,
        duration_ms: int,
    ) -> None:
        self.conn.execute(
            """INSERT INTO review(card_id, ts, rating, answer_raw, correct, duration_ms)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (card_id, utc(now), rating, answer_raw, correct, duration_ms),
        )

    def add_word_results(self, now: datetime, results: Mapping[int, bool]) -> None:
        """Item -> was it right in this answer?"""
        self.conn.executemany(
            "INSERT INTO word_result(ts, item_id, correct) VALUES (?, ?, ?)",
            [(utc(now), item_id, right) for item_id, right in results.items()],
        )

    def word_results_after(self, number: int) -> list[tuple[int, str, int, bool]]:
        """(number, time, item, was it right) for the results after this number."""
        rows = self.conn.execute(
            "SELECT id, ts, item_id, correct FROM word_result WHERE id > ? ORDER BY id", (number,)
        )
        return [(n, ts, item_id, bool(right)) for n, ts, item_id, right in rows]

    def add_dictated(self, now: datetime, text: str) -> None:
        self.conn.execute("INSERT INTO dictated(ts, text) VALUES (?, ?)", (utc(now), text))

    def dictated(self) -> dict[str, int]:
        """Text -> a number that is higher the later it was dictated."""
        return dict(self.conn.execute("SELECT text, max(id) FROM dictated GROUP BY text"))

    def add_error(
        self,
        now: datetime,
        source: str,
        category: str,
        item_id: int,
        expected: str,
        actual: str,
        detail: Mapping[str, object] | None = None,
    ) -> int:
        """Detail: tense and person of a verb form, or the grammar rule. Returns its number."""
        added = self.conn.execute(
            """INSERT INTO error(ts, source, category, item_id, expected, actual, detail_json)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (utc(now), source, category, item_id, expected, actual, json.dumps(detail or {})),
        )
        assert added.lastrowid
        return added.lastrowid

    def saved_errors(self, numbers: Sequence[int]) -> list[SavedError]:
        rows = self.conn.execute(
            f"""SELECT error.id, source, category, es, expected, actual, detail_json FROM error
                JOIN item ON item.id = item_id
                WHERE error.id IN ({",".join("?" * len(numbers))}) ORDER BY error.id""",
            tuple(numbers),
        )
        return [SavedError(*row, detail=json.loads(d or "{}")) for *row, d in rows]  # type: ignore

    def practise_words(self, number: int) -> None:
        """Without a grammar rule, right answers in other exercises are what fixes it."""
        self.conn.execute(
            "UPDATE error SET source = 'produce' WHERE id = ? AND source = 'grammar'", (number,)
        )

    def forgive_word(self, number: int) -> None:
        """What went wrong says nothing against the word, so that answer does not count as wrong."""
        self.conn.execute(
            """DELETE FROM word_result WHERE NOT correct AND (ts, item_id) IN
               (SELECT ts, item_id FROM error WHERE id = ?)""",
            (number,),
        )

    def unsorted_errors(self) -> list[tuple[int, str, str, str, str]]:
        """(number, category, word, expected, actual) from before there were details."""
        return self.conn.execute(
            """SELECT error.id, category, es, expected, actual FROM error
               JOIN item ON item.id = item_id WHERE detail_json IS NULL ORDER BY error.id"""
        ).fetchall()

    def sort_error(self, number: int, category: str, es: str, detail: Mapping[str, object]) -> None:
        self.conn.execute(
            """UPDATE error SET category = ?, detail_json = ?,
               item_id = (SELECT id FROM item WHERE es = ?) WHERE id = ?""",
            (category, json.dumps(detail), es, number),
        )

    def mistakes(self) -> list[Mistake]:
        """Mistakes with deck words, latest first."""
        rows = self.conn.execute(
            # With max(), SQLite takes the other columns from the row with the latest error.
            """WITH latest AS (
                   SELECT source, category, item_id, item.es, count(*) AS n, max(error.id) AS last,
                          ts, expected, actual, group_concat(detail_json, '|') AS details
                   FROM error JOIN item ON item.id = item_id WHERE deck_pos IS NOT NULL
                   GROUP BY source, category, item_id)
               SELECT source, category, item_id, es, n, expected, actual,
                      (SELECT count(*) FROM review JOIN card ON card.id = card_id
                       WHERE card.item_id = latest.item_id AND kind != 'recognise'
                       AND rating >= 3 AND review.ts > latest.ts AND category != 'form'
                       AND NOT (category = 'small_word' AND source = 'grammar'))
                      + (SELECT count(*) FROM rule_answer
                         WHERE rule_answer.item_id = latest.item_id AND correct
                         AND rule_answer.ts > latest.ts
                         AND (source = 'grammar' OR category = 'form')) >= ?, details
               FROM latest ORDER BY last DESC""",
            (RIGHT_TO_FIX,),
        )
        return [
            Mistake(*row, fixed=bool(fixed), details=_details(details))  # type: ignore
            for *row, fixed, details in rows
        ]

    def never_dictated(self) -> list[int]:
        """Words that were recognised at least once but have no dictation card, in deck order."""
        rows = self.conn.execute(
            """SELECT id FROM item WHERE deck_pos IS NOT NULL
               AND id IN (SELECT item_id FROM card WHERE kind = 'produce')
               AND id NOT IN (SELECT item_id FROM card WHERE kind = 'dictate')
               AND id NOT IN (SELECT item_id FROM unwanted_word)
               ORDER BY deck_pos"""
        )
        return [item_id for (item_id,) in rows]

    def learned_words(self) -> list[Item]:
        """Started deck words, those with the fewest recordings first, then the latest."""
        rows = self.conn.execute(
            """SELECT item.id, es, de, en FROM item JOIN card ON card.item_id = item.id
               WHERE kind = 'recognise' AND deck_pos IS NOT NULL
               ORDER BY (SELECT count(*) FROM take WHERE take.item_id = item.id), card.id DESC"""
        )
        return [Item(*row) for row in rows]

    # The daily plan

    def plan(self, day: str) -> dict[str, tuple[int, str]]:
        rows = self.conn.execute("SELECT step, answered, state FROM plan WHERE day = ?", (day,))
        return {step: (answered, state) for step, answered, state in rows}

    def save_step(self, day: str, step: str, answered: int, state: str) -> None:
        self.conn.execute(
            """INSERT INTO plan VALUES (?, ?, ?, ?) ON CONFLICT(day, step)
               DO UPDATE SET answered = excluded.answered, state = excluded.state""",
            (day, step, answered, state),
        )

    def count_exercise(self, day: str, step: str) -> None:
        self.conn.execute(
            """INSERT INTO plan VALUES (?, ?, 1, '')
               ON CONFLICT(day, step) DO UPDATE SET answered = answered + 1""",
            (day, step),
        )

    def place(self) -> str:
        row = self.conn.execute("SELECT data_json FROM place").fetchone()
        return row[0] if row else ""

    def save_place(self, data_json: str) -> None:
        self.conn.execute("INSERT OR REPLACE INTO place VALUES (1, ?)", (data_json,))

    def answers_since(self, start: datetime) -> tuple[int, int]:
        """(all, right)"""
        return self.conn.execute(
            """SELECT count(*), coalesce(sum(correct), 0) FROM (
                   SELECT ts, correct FROM review UNION ALL SELECT ts, correct FROM rule_answer
                   UNION ALL SELECT ts, rating > 1 FROM listening_answer)
               WHERE ts >= ?""",
            (utc(start),),
        ).fetchone()

    # Recordings of a native speaker

    def listening(self) -> dict[int, str]:
        """Recording -> state of its card, for those heard so far."""
        return dict(self.conn.execute("SELECT audio_id, fsrs_state_json FROM listening"))

    def listening_due(self, before: datetime) -> list[int]:
        rows = self.conn.execute(
            "SELECT audio_id FROM listening WHERE due <= ? ORDER BY due", (utc(before),)
        )
        return [audio_id for (audio_id,) in rows]

    def last_listened(self, count: int) -> list[int]:
        rows = self.conn.execute(
            "SELECT audio_id FROM listening_answer ORDER BY id DESC LIMIT ?", (count,)
        )
        return [audio_id for (audio_id,) in rows]

    def listened_order(self) -> list[int]:
        """The one heard the longest ago comes first."""
        rows = self.conn.execute(
            "SELECT audio_id FROM listening_answer GROUP BY audio_id ORDER BY max(id)"
        )
        return [audio_id for (audio_id,) in rows]

    def save_listening(
        self, audio_id: int, now: datetime, rating: int, state_json: str, due: datetime
    ) -> None:
        with self.transaction():
            self.conn.execute(
                """INSERT INTO listening VALUES (?, ?, ?) ON CONFLICT(audio_id) DO UPDATE
                   SET fsrs_state_json = excluded.fsrs_state_json, due = excluded.due""",
                (audio_id, state_json, utc(due)),
            )
            self.conn.execute(
                "INSERT INTO listening_answer(ts, rating, audio_id) VALUES (?, ?, ?)",
                (utc(now), rating, audio_id),
            )

    # Grammar

    def rules(self) -> list[str]:
        """The rules that were started, the latest one last."""
        return [
            rule for (rule,) in self.conn.execute("SELECT id FROM rule ORDER BY started, rowid")
        ]

    def rules_started_since(self, start: datetime) -> int:
        return self.conn.execute(
            "SELECT count(*) FROM rule WHERE started >= ?", (utc(start),)
        ).fetchone()[0]

    def add_rule(self, rule: str, now: datetime, state_json: str) -> None:
        self.conn.execute(
            "INSERT INTO rule VALUES (?, ?, ?, ?) ON CONFLICT(id) DO NOTHING",
            (rule, utc(now), state_json, utc(now)),
        )

    def rule_card(self, rule: str) -> tuple[str, datetime] | None:
        """(state, due)"""
        row = self.conn.execute(
            "SELECT fsrs_state_json, due FROM rule WHERE id = ?", (rule,)
        ).fetchone()
        return (row[0], datetime.fromisoformat(row[1])) if row else None

    def update_rule(self, rule: str, state_json: str, due: datetime) -> None:
        self.conn.execute(
            "UPDATE rule SET fsrs_state_json = ?, due = ? WHERE id = ?",
            (state_json, utc(due), rule),
        )

    def rules_due(self, before: datetime) -> dict[str, str]:
        """Rule -> since when it is due."""
        rows = self.conn.execute("SELECT id, due FROM rule WHERE due <= ?", (utc(before),))
        return dict(rows.fetchall())

    def rule_results(self, rule: str, count: int) -> list[bool]:
        """Were the latest answers to this rule right?"""
        rows = self.conn.execute(
            "SELECT correct FROM rule_answer WHERE rule = ? ORDER BY id DESC LIMIT ?", (rule, count)
        )
        return [bool(correct) for (correct,) in rows]

    def last_rule(self) -> str:
        row = self.conn.execute("SELECT rule FROM rule_answer ORDER BY id DESC LIMIT 1").fetchone()
        return row[0] if row else ""

    def last_sentences(self, count: int) -> set[str]:
        rows = self.conn.execute(
            "SELECT sentence FROM rule_answer ORDER BY id DESC LIMIT ?", (count,)
        )
        return {sentence for (sentence,) in rows}

    def met_sentences(self) -> list[str]:
        """All sentences of the grammar exercises done so far, newest first."""
        rows = self.conn.execute(
            "SELECT sentence FROM rule_answer GROUP BY sentence ORDER BY max(id) DESC"
        )
        return [sentence for (sentence,) in rows]

    def wrong_sentences(self, rule: str) -> set[str]:
        """Sentences whose latest answer was wrong."""
        rows = self.conn.execute(  # with max(), SQLite takes the other columns from that row
            "SELECT sentence, correct, max(id) FROM rule_answer WHERE rule = ? GROUP BY sentence",
            (rule,),
        )
        return {sentence for sentence, correct, _ in rows if not correct}

    def add_rule_answer(
        self,
        now: datetime,
        rule: str,
        item_id: int,
        kind: str,
        sentence: str,
        answer_raw: str,
        correct: bool,
        duration_ms: int,
    ) -> None:
        self.conn.execute(
            """INSERT INTO rule_answer(
                   ts, rule, item_id, kind, sentence, answer_raw, correct, duration_ms)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (utc(now), rule, item_id, kind, sentence, answer_raw, correct, duration_ms),
        )

    # Minimal pairs

    def add_pair_answer(self, contrast: str, target: str, chosen: str) -> None:
        self.conn.execute(
            "INSERT INTO pair_answer(ts, contrast, target, chosen) VALUES (?, ?, ?, ?)",
            (datetime.now(UTC).isoformat(), contrast, target, chosen),
        )

    def pair_accuracy(self, last: int = -1) -> dict[str, tuple[int, int]]:
        """Contrast -> (right answers, all answers). Last: only so many of the latest of each."""
        rows = self.conn.execute(
            """SELECT contrast, sum(target = chosen), count(*) FROM (
                   SELECT *, row_number() OVER (PARTITION BY contrast ORDER BY id DESC) AS age
                   FROM pair_answer)
               WHERE ? < 0 OR age <= ? GROUP BY contrast""",
            (last, last),
        )
        return {contrast: (right, total) for contrast, right, total in rows}

    def takes(self, item_id: int) -> list[Take]:
        """Takes that still have a recording, oldest first."""
        rows = self.conn.execute(
            "SELECT id, wav_path FROM take WHERE item_id = ? AND wav_path IS NOT NULL ORDER BY id",
            (item_id,),
        )
        return [Take(i, Path(p)) for i, p in rows]

    def add_take(self, item_id: int, wav: Path) -> None:
        """Store a take and delete recordings beyond the newest KEEP_TAKES of this item."""
        self.conn.execute(
            "INSERT INTO take(item_id, ts, wav_path) VALUES (?, ?, ?)",
            (item_id, datetime.now(UTC).isoformat(), str(wav)),
        )
        for old in self.takes(item_id)[:-KEEP_TAKES]:
            old.wav.unlink(missing_ok=True)
            self.conn.execute("UPDATE take SET wav_path = NULL WHERE id = ?", (old.id,))
