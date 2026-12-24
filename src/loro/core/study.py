"""What to study: the daily plan, and the sessions that every tab starts."""

import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime

from loro.config import Config
from loro.core.content import Unit, Word
from loro.core.db import Database, Item, Mistake
from loro.core.dictation import DICTATE, DictationSession
from loro.core.session import DrillSession, ReviewSession, local_midnight

IDLE_SECONDS = 120  # a longer pause at one question does not count as study time
REPEATED = 2  # mistakes of one kind on one word that earn it an extra drill


class Stopwatch:
    """Study time for one step of the plan."""

    def __init__(self, left: float, clock: Callable[[], float] = time.monotonic) -> None:
        self._left, self._clock = left, clock
        self._last = clock()
        self.spent = 0.0

    def tick(self) -> None:
        now = self._clock()
        self.spent += min(now - self._last, IDLE_SECONDS)
        self._last = now

    @property
    def left(self) -> float:
        return max(0.0, self._left - self.spent)


@dataclass(frozen=True)
class Step:
    name: str
    title: str
    minutes: int


STEPS = (
    Step("listen", "Listen and repeat", 5),
    Step("review", "Review", 8),
    Step("mistakes", "Repeated mistakes", 2),  # only on days when there are any
    Step("hear", "Hear the difference", 5),
    Step("dictation", "Dictation", 2),
)


@dataclass(frozen=True)
class Progress:
    step: Step
    seconds: float
    state: str  # "" (open), "done" or "skipped"


class Study:
    def __init__(
        self,
        db: Database,
        units: Sequence[Unit],
        words: Sequence[Word],
        config: Config,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self.db, self.units, self.words, self.config = db, list(units), list(words), config
        self._clock = clock

    # Sessions

    def review(self) -> ReviewSession:
        return ReviewSession(
            self.db,
            self.words,
            new_per_day=self.config.new_per_day,
            strict_accents=self.config.strict_accents,
            clock=self._clock,
        )

    def dictation(self, only: Sequence[int] = ()) -> DictationSession:
        return DictationSession(
            self.db,
            self.words,
            only=only,
            strict_accents=self.config.strict_accents,
            clock=self._clock,
        )

    def drill(self, items: Sequence[int]) -> DrillSession:
        return DrillSession(
            self.db,
            self.words,
            items,
            strict_accents=self.config.strict_accents,
            clock=self._clock,
        )

    def fix(self, mistakes: Sequence[Mistake]) -> ReviewSession:
        """Practise some mistakes, all from the same source. Fixed ones only if nothing else."""
        chosen = [m for m in mistakes if not m.fixed] or list(mistakes)
        items = [m.item_id for m in chosen]
        items += [m.item_id for m in chosen if m.count >= REPEATED]
        return self.dictation(items) if chosen[0].source == DICTATE else self.drill(items)

    def repeated_mistakes(self) -> list[int]:
        open_ones = [m for m in self.db.mistakes() if not m.fixed and m.count >= REPEATED]
        return list(dict.fromkeys(m.item_id for m in open_ones))

    def weakest_unit(self) -> Unit:
        """The sound unit with the worst answers; one hardly tried counts as weak."""
        accuracy = self.db.pair_accuracy()

        def score(unit: Unit) -> float:
            counts = [accuracy.get(c, (0, 0)) for c in {p.contrast for p in unit.pairs}]
            return (sum(r for r, _ in counts) + 1) / (sum(t for _, t in counts) + 2)

        return min((u for u in self.units if u.pairs), key=score)

    def to_repeat(self) -> list[Item]:
        """Learned words with the fewest recordings first, then the words of a sound unit."""
        items = self.db.learned_words() + self.db.items_for(self.weakest_unit().snippets)
        return list({item.id: item for item in items}.values())

    # The plan for today

    def day(self) -> str:
        return local_midnight(self._clock()).date().isoformat()

    def plan(self) -> list[Progress]:
        saved = self.db.plan(self.day())
        steps = [
            s for s in STEPS if s.name != "mistakes" or s.name in saved or self.repeated_mistakes()
        ]
        return [Progress(s, *saved.get(s.name, (0.0, ""))) for s in steps]

    def current(self) -> Progress | None:
        return next((p for p in self.plan() if not p.state), None)

    def save_step(
        self, step: Step, seconds: float, state: str = "", day: str | None = None
    ) -> None:
        self.db.save_step(day or self.day(), step.name, seconds, state)

    def restart(self) -> None:
        self.db.clear_plan(self.day())

    def summary(self) -> tuple[int, int, int]:
        """(answers, right answers, new words) of today."""
        midnight = local_midnight(self._clock())
        return *self.db.answers_since(midnight), self.db.words_started_since(midnight)
