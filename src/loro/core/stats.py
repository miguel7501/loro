"""How well the user is doing, next to what Loro aims for, and a report for others to send."""

from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta
from importlib.metadata import PackageNotFoundError, version
from itertools import pairwise
from math import sqrt

from loro.config import Config
from loro.core import srs
from loro.core.content import FOUND, OWN
from loro.core.db import Database
from loro.core.grammar import READY, SETTLED
from loro.core.language import later
from loro.core.skills import Skill, skill_of
from loro.core.study import STEPS

DAYS = 14  # the usual period
BREAK = timedelta(hours=12)  # before an answer, so that it is about remembering
ENOUGH = 20  # answers before they are judged
RETENTION = srs._scheduler.desired_retention  # what the scheduler aims for
HEARING = 0.9  # user's decision
TOLERANCE = 0.03  # at least so far from the target to be too hard or too easy
PAIR_MEMORY = 12  # latest answers per pair of sounds
HARD_MISTAKES, HARD_MEMORY = 3, 12  # so many wrong among the last answers make a card a hard one
SITTING = timedelta(minutes=3)  # a longer gap between two answers was a pause

ON_TARGET, HARD, EASY = later("on target"), later("hard"), later("easy")
TOO_EARLY = later("too early to say")


@dataclass(frozen=True)
class Score:
    name: str
    right: int
    total: int
    target: float
    small: int = 0  # right answers with a small mistake, such as an accent
    enough: int = ENOUGH
    at_least: bool = False  # there is no "too easy", and no tolerance either
    before: float | None = None  # the share in the period before, if that had enough answers

    @property
    def share(self) -> float:
        return self.right / self.total if self.total else 0

    @property
    def verdict(self) -> str:
        """With few answers, a share says less, so it may be further from the target."""
        if self.total < self.enough:
            return TOO_EARLY
        if self.at_least:
            return ON_TARGET if self.share >= self.target else HARD
        near = max(TOLERANCE, sqrt(self.target * (1 - self.target) / self.total))
        if abs(self.share - self.target) <= near:
            return ON_TARGET
        return HARD if self.share < self.target else EASY

    @property
    def change(self) -> int | None:
        """In percentage points."""
        if self.before is None or self.total < self.enough:
            return None
        return round(100 * self.share) - round(100 * self.before)


@dataclass(frozen=True)
class Stats:
    days: int | None  # the period, or None for everything
    typed: Score
    dictated: Score
    listened: Score
    rules: list[Score] = field(default_factory=list)  # by id
    pairs: list[Score] = field(default_factory=list)
    hard_cards: int = 0
    typed_cards: int = 0
    hard_mistakes: int = 0  # of all typing mistakes in the period
    mistakes: int = 0
    hard_words: list[str] = field(default_factory=list)  # only those of the deck
    skills: list[tuple[Skill, int]] = field(default_factory=list)
    started: int = 0  # in the period
    words: int = 0  # so far
    learned: int = 0
    practised: int = 0  # days
    length: int = 0  # of the period in days, not longer ago than the first answer
    exercises: float = 0  # per day of practice
    planned: int = 0
    finished: int = 0
    minutes: float = 0  # per day of practice


def collect(
    db: Database, rules: Sequence[str], now: datetime, *, days: int | None = DAYS, mic: bool = True
) -> Stats:
    """Rules: the ids in the order of the lessons. Without days, everything so far."""
    today = now.astimezone().date()
    first = today - timedelta(days=days - 1) if days else date.min
    earlier = first - timedelta(days=days) if days else date.min

    def score(name: str, answers: Sequence[tuple[date, int]]) -> Score:
        mine = [r for d, r in answers if d >= first]
        old = [r for d, r in answers if earlier <= d < first] if days else []
        before = sum(r > 1 for r in old) / len(old) if len(old) >= ENOUGH else None
        right, small = sum(r > 1 for r in mine), sum(r == 2 for r in mine)
        return Score(name, right, len(mine), RETENTION, small, before=before)

    listened = [
        (_day(ts), rating)
        for ts, rating in db.conn.execute("SELECT ts, rating FROM listening_answer")
    ]
    hard = _hard_cards(db)
    wrong = [
        card
        for card, ts in db.conn.execute(
            """SELECT card_id, ts FROM review JOIN card ON card.id = card_id
               WHERE kind = 'produce' AND rating = 1"""
        )
        if _day(ts) >= first
    ]
    skills = Counter(
        skill_of(source, category)
        for ts, source, category in db.conn.execute("SELECT ts, source, category FROM error")
        if _day(ts) >= first
    )
    times = _times(db)
    active = {t.astimezone().date() for t in times if t.astimezone().date() >= first}
    begun = [_day(ts) for ts in _first_reviews(db)]
    start = max(first, min((t.astimezone().date() for t in times), default=today))
    plans = _plans(db, first)
    count = len(active) or 1
    return Stats(
        days=days,
        typed=score("typed", _after_break(db, "produce")),
        dictated=score("dictated", _after_break(db, "dictate")),
        listened=replace(score("listened", listened), small=0),  # "hard" is no mistake there
        rules=_rules(db, rules),
        pairs=_pairs(db),
        hard_cards=len(hard),
        typed_cards=db.conn.execute("SELECT count(*) FROM card WHERE kind = 'produce'").fetchone()[
            0
        ],
        hard_mistakes=sum(card in hard for card in wrong),
        mistakes=len(wrong),
        hard_words=[es for es in hard.values() if es],
        skills=skills.most_common(),
        started=sum(d >= first for d in begun),
        words=len(begun),
        learned=_learned(db),
        practised=len(active),
        length=(today - start).days + 1,
        exercises=sum(answered for p in plans.values() for answered, _ in p.values()) / count,
        planned=sum(s.exercises for s in STEPS if s.name != "mistakes"),
        finished=sum(_finished(p, mic=mic) for p in plans.values()),
        minutes=_sitting(times, first).total_seconds() / 60 / count,
    )


def _day(ts: str) -> date:
    return datetime.fromisoformat(ts).astimezone().date()


def _after_break(db: Database, kind: str) -> list[tuple[date, int]]:
    """Day and rating of the answers long after the previous one to the same card. The first one
    of a card is never among them: it says nothing about remembering."""
    rows = db.conn.execute(
        """SELECT card_id, ts, rating FROM review JOIN card ON card.id = card_id
           WHERE kind = ? ORDER BY card_id, review.id""",
        (kind,),
    ).fetchall()
    return [
        (_day(ts), rating)
        for (card, before, _), (same, ts, rating) in pairwise(rows)
        if card == same and datetime.fromisoformat(ts) - datetime.fromisoformat(before) >= BREAK
    ]


def _rules(db: Database, rules: Sequence[str]) -> list[Score]:
    started, scores = db.rules(), []
    for rule in rules:
        if rule in started:
            latest = db.rule_results(rule, SETTLED)
            scores.append(
                Score(rule, sum(latest), len(latest), READY, enough=SETTLED, at_least=True)
            )
    return scores


def _pairs(db: Database) -> list[Score]:
    """The hardest first."""
    rows = db.conn.execute(
        """SELECT contrast, sum(target = chosen), count(*) FROM (
               SELECT *, row_number() OVER (PARTITION BY contrast ORDER BY id DESC) AS age
               FROM pair_answer) WHERE age <= ? GROUP BY contrast""",
        (PAIR_MEMORY,),
    )
    scores = [Score(c, right, total, HEARING, enough=PAIR_MEMORY) for c, right, total in rows]
    return sorted(scores, key=lambda s: s.share)


def _hard_cards(db: Database) -> dict[int, str]:
    """Typed card -> its word, or nothing if it is not one of the deck but the user's own."""
    rows = db.conn.execute(
        """SELECT card_id, CASE WHEN deck_pos IS NOT NULL AND coalesce(tags, '') NOT IN (?, ?)
                      AND item.id NOT IN (SELECT item_id FROM own_word)
                      AND item.id NOT IN (SELECT item_id FROM own_sentence) THEN es ELSE '' END
           FROM (SELECT card_id, rating,
                        row_number() OVER (PARTITION BY card_id ORDER BY id DESC) AS age
                 FROM review) AS latest
           JOIN card ON card.id = card_id JOIN item ON item.id = item_id
           WHERE kind = 'produce' AND age <= ?
           GROUP BY card_id HAVING sum(rating = 1) >= ? ORDER BY sum(rating = 1) DESC, es""",
        (OWN, FOUND, HARD_MEMORY, HARD_MISTAKES),
    )
    return dict(rows.fetchall())


def _first_reviews(db: Database) -> list[str]:
    """When each word was started. Own sentences are no words."""
    rows = db.conn.execute(
        """SELECT min(ts) FROM review JOIN card ON card.id = card_id
           WHERE item_id NOT IN (SELECT item_id FROM own_sentence) GROUP BY item_id"""
    )
    return [ts for (ts,) in rows]


def _learned(db: Database) -> int:
    """Typed right at least once, and past the learning steps."""
    rows = db.conn.execute(
        """SELECT fsrs_state_json FROM card WHERE kind = 'produce'
           AND item_id NOT IN (SELECT item_id FROM own_sentence)"""
    )
    return sum(srs.is_learned(state) for (state,) in rows)


def _times(db: Database) -> list[datetime]:
    """Of every answer and recording, in order."""
    tables = ("review", "rule_answer", "pair_answer", "listening_answer", "take")
    found = db.conn.execute(" UNION ALL ".join(f"SELECT ts FROM {t}" for t in tables))
    return sorted(datetime.fromisoformat(ts) for (ts,) in found)


def _sitting(times: Sequence[datetime], first: date) -> timedelta:
    gaps = (b - a for a, b in pairwise(times) if a.astimezone().date() >= first)
    return sum((g for g in gaps if g <= SITTING), timedelta())


def _plans(db: Database, first: date) -> dict[str, dict[str, tuple[int, str]]]:
    plans: dict[str, dict[str, tuple[int, str]]] = {}
    for day, step, answered, state in db.conn.execute(
        "SELECT day, step, answered, state FROM plan WHERE day >= ?", (first.isoformat(),)
    ):
        plans.setdefault(day, {})[step] = (answered, state)
    return plans


def _finished(plan: Mapping[str, tuple[int, str]], *, mic: bool) -> bool:
    """Is nothing left open? Measured by the plan of today. Skipped kinds do not count as open, but
    something has to be done. Some days have no mistakes to repeat or no recording that fits."""
    steps = [s for s in STEPS if s.name != "mistakes" and (mic or not s.needs_mic)]
    steps = [s for s in steps if s.name in plan or s.name != "voices"]
    found = [(s, *plan.get(s.name, (0, ""))) for s in steps]
    over = all(state in ("done", "skipped") or n >= s.exercises for s, n, state in found)
    return over and any(state != "skipped" for _, _, state in found)


# The report


def _version() -> str:
    try:
        return version("loro")
    except PackageNotFoundError:
        return "?"


def _line(label: str, s: Score) -> str:
    small = f", {s.small} of them with a small mistake" if s.small else ""
    if s.change:
        small += f", {s.change:+} points"
    share = f"{s.share:4.0%}" if s.total else "   –"
    return f"{label:<28}{share} of {s.total} right{small} (target {s.target:.0%}): {s.verdict}"


def report(stats: Stats, config: Config, *, words: bool = False) -> str:
    """For others to send to whoever asks how Loro works for them. Always in English. No answers, no
    own words or sentences. The hard words of the deck only if wanted."""
    s = stats
    period = f"the last {s.length} days" if s.days else f"everything, {s.length} days"
    accents = "strict" if config.strict_accents else "not strict"
    parts = [
        f"Loro {_version()}, {period}",
        f"Settings: {config.new_per_day} new words a day, accents {accents}",
        "",
        "REMEMBERING",
        _line("Words, typed after 12 h", s.typed),
        _line("Dictation after 12 h", s.dictated),
        _line("Real voices, own rating", s.listened),
        f"Hard cards: {s.hard_cards} of {s.typed_cards}",
        f"Typing mistakes on them: {s.hard_mistakes} of {s.mistakes}",
        "",
        f"GRAMMAR, last {SETTLED} answers each",
        *(_line(r.name, r) for r in s.rules),
        "",
        f"SOUNDS, last {PAIR_MEMORY} answers each",
        *(_line(p.name, p) for p in s.pairs),
        "",
        "MISTAKES",
        *(f"{skill.value:<28}{count:4}" for skill, count in s.skills),
        "",
        "PACE",
        f"Words: {s.started} started, {s.words} in all, {s.learned} learned",
        f"Practised on {s.practised} of {s.length} days",
        f"On such a day: {s.exercises:.0f} exercises, {s.minutes:.0f} minutes",
        f"Plans of {s.planned} exercises finished: {s.finished}",
        "",
    ]
    if words:
        parts += ["HARD WORDS", ", ".join(s.hard_words) or "none", ""]
    return "\n".join([*parts, "What was too easy?", "", "What was too hard?", ""])
