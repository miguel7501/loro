"""What to study: the daily plan, and the sessions that every tab starts."""

import random
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime

from loro.config import Config
from loro.core import srs
from loro.core.content import OWN, Phrase, Unit, Word
from loro.core.db import Database, Item, Mistake
from loro.core.dictation import DICTATE, DictationSession
from loro.core.grading import normalise
from loro.core.grammar import GRAMMAR, Grammar, GrammarSession
from loro.core.session import DrillSession, ReviewSession, local_midnight
from loro.core.translate import Draft

IDLE_SECONDS = 120  # a longer pause at one question does not count as study time
VERBS_FIRST = 6  # verbs of the current grammar rule that come before other new words
REPEATED = 2  # mistakes of one kind on one word that earn it an extra drill


class Stopwatch:
    """Limits one turn of the daily plan: a few questions, or less if the time is up."""

    def __init__(
        self, left: float, questions: int, clock: Callable[[], float] = time.monotonic
    ) -> None:
        self._left, self._clock = left, clock
        self._questions = questions
        self.answered = 0
        self._last = clock()
        self.spent = 0.0

    def tick(self) -> None:
        now = self._clock()
        self.spent += min(now - self._last, IDLE_SECONDS)
        self._last = now

    def question_done(self) -> bool:
        """Returns whether the turn is over."""
        self.tick()
        self.answered += 1
        return self.left <= 0 or self.answered >= self._questions

    @property
    def left(self) -> float:
        return max(0.0, self._left - self.spent)


@dataclass(frozen=True)
class Step:
    name: str
    title: str
    minutes: int
    questions: int  # in one turn
    turn_seconds: int  # roughly, to spread the turns evenly over the session
    needs_mic: bool = False


STEPS = (
    Step("listen", "Listen and repeat", 2, 1, 40, needs_mic=True),
    Step("review", "Review", 8, 4, 50),
    Step("mistakes", "Repeated mistakes", 2, 2, 25),  # only on days when there are any
    Step("grammar", "Grammar", 5, 3, 60),
    Step("hear", "Hear the difference", 3, 2, 40),
    Step("dictation", "Dictation", 2, 1, 15),
)


@dataclass(frozen=True)
class Progress:
    step: Step
    seconds: float
    state: str  # "" (open), "done" or "skipped"

    @property
    def left(self) -> float:
        return max(0.0, self.step.minutes * 60 - self.seconds)


class Study:
    def __init__(
        self,
        db: Database,
        units: Sequence[Unit],
        words: Sequence[Word],
        config: Config,
        grammar: Grammar,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        rng: random.Random | None = None,
    ) -> None:
        self._rng = rng or random.Random()
        self.db, self.units, self.words, self.config = db, list(units), list(words), config
        self._clock = clock
        self.grammar_data = grammar

    # Sessions

    def grammar(self, *, rule: str = "", only: Sequence[int] = ()) -> GrammarSession:
        return GrammarSession(
            self.db,
            self.grammar_data,
            self.words,
            rule=rule,
            only=only,
            strict_accents=self.config.strict_accents,
            clock=self._clock,
        )

    def wanted_verbs(self) -> list[str]:
        """The first verbs of the latest grammar rule, to be learned before other new words."""
        started = self.db.rules()
        rules = [r for r in self.grammar_data.rules if r.id in started]
        return list(rules[-1].verbs[:VERBS_FIRST]) if rules else []

    def review(self) -> ReviewSession:
        return ReviewSession(
            self.db,
            self.words,
            new_per_day=self.config.new_per_day,
            auto_new=self.config.auto_new_words,
            strict_accents=self.config.strict_accents,
            clock=self._clock,
            prefer=self.wanted_verbs,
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

    def fix(self, mistakes: Sequence[Mistake]) -> ReviewSession | GrammarSession:
        """Practise some mistakes, all from the same source. Fixed ones only if nothing else."""
        chosen = [m for m in mistakes if not m.fixed] or list(mistakes)
        items = [m.item_id for m in chosen]
        if chosen[0].source == GRAMMAR:
            return self.grammar(only=items)
        items += [m.item_id for m in chosen if m.count >= REPEATED]
        return self.dictation(items) if chosen[0].source == DICTATE else self.drill(items)

    def repeated_mistakes(self) -> list[int]:
        open_ones = [
            m
            for m in self.db.mistakes()
            if not m.fixed and m.count >= REPEATED and m.source != GRAMMAR
        ]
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

    # The user's own sentences

    def sentences(self) -> list[Word]:
        """Oldest first."""
        return [w for w in self.words if w.own]

    def find(self, es: str) -> Word | None:
        return next((w for w in self.words if normalise(w.es) == normalise(es)), None)

    def add_sentence(self, draft: Draft) -> bool:
        """Make a card. False if there is one already. Running sessions see it at once."""
        if self.find(draft.es):
            return False
        now = self._clock()
        word = Word(
            es=draft.es,
            pos="phrase",
            gender="",
            de=draft.de,
            en=draft.en,
            note=draft.note,
            example=Phrase(draft.es, draft.de, draft.en),
            tags=OWN,
            also=draft.also,
        )
        self.db.add_own_sentence(word, now, srs.new_card(now).state_json)
        self.words.append(word)
        return True

    def remove_sentence(self, word: Word) -> None:
        self.db.remove_own_sentence(word.es)
        self.words.remove(word)

    # The plan for today

    def day(self) -> str:
        return local_midnight(self._clock()).date().isoformat()

    def plan(self) -> list[Progress]:
        saved = self.db.plan(self.day())
        plan = [Progress(s, *saved.get(s.name, (0.0, ""))) for s in STEPS]
        if not self.repeated_mistakes():  # none today, or all fixed by now
            plan = [
                replace(p, state=p.state or "done") if p.step.name == "mistakes" else p
                for p in plan
                if p.step.name != "mistakes" or p.step.name in saved
            ]
        return plan

    def pick(self, last: str = "", *, use_mic: bool = True) -> Progress | None:
        """What comes next: a random open step, but not the same twice in a row if possible.
        Steps with many turns left are more likely, so that they all last until the end."""
        steps = [p for p in self.plan() if not p.state and (use_mic or not p.step.needs_mic)]
        if not (self.db.never_dictated() or self.db.cards((DICTATE,))):
            steps = [p for p in steps if p.step.name != "dictation"]
        steps = [p for p in steps if p.step.name != last] or steps
        if not steps:
            return None
        return self._rng.choices(steps, [p.left / p.step.turn_seconds + 0.1 for p in steps])[0]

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
