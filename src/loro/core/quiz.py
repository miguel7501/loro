"""Hear the difference: which word of a minimal pair was played?"""

import random
from collections.abc import Mapping, Sequence

from loro.core.content import Pair, Phrase


class PairQuiz:
    """Endless questions. The sounds that are hard to tell apart come more often, and the pairs of
    each one in random order, every one once and then again."""

    def __init__(
        self,
        pairs: Sequence[Pair],
        rng: random.Random | None = None,
        weights: Mapping[str, float] | None = None,
    ) -> None:
        """Weights: contrast -> how often it comes, otherwise all pairs are equally likely."""
        if not pairs:
            raise ValueError("no pairs to ask about")
        self._pairs = list(pairs)
        self._rng = rng or random.Random()
        self._weights = weights
        self._queue: list[Pair] = []
        self.asked = self.right = 0
        self.next()

    def next(self) -> None:
        if not self._queue:
            self._queue = self._rng.sample(self._pairs, len(self._pairs))
        self.pair = self._weighted() if self._weights else self._queue.pop()
        self.target = self._rng.choice((1, 2))
        self.chosen: int | None = None

    def _weighted(self) -> Pair:
        assert self._weights
        contrasts = list(dict.fromkeys(p.contrast for p in self._pairs))
        weights = [self._weights.get(c, 1) for c in contrasts]
        contrast = self._rng.choices(contrasts, weights)[0]
        mine = [p for p in self._pairs if p.contrast == contrast]
        if not any(p in self._queue for p in mine):
            self._queue += self._rng.sample(mine, len(mine))
        pair = next(p for p in self._queue if p.contrast == contrast)
        self._queue.remove(pair)
        return pair

    def noted(self) -> dict:
        """To ask it again later, see ask_again()."""
        return {"pair": [self.pair.a.es, self.pair.b.es, self.pair.sentence], "target": self.target}

    def ask_again(self, noted: Mapping) -> bool:
        """Whether that pair is one of these."""
        for pair in self._pairs:
            if [pair.a.es, pair.b.es, pair.sentence] == noted.get("pair"):
                self._queue = [p for p in (*self._queue, self.pair) if p != pair]
                self.pair, self.target, self.chosen = pair, noted["target"], None
                return True
        return False

    def word(self, number: int) -> Phrase:
        return self.pair.a if number == 1 else self.pair.b

    def answer(self, number: int) -> bool:
        """Only the first answer to a question counts."""
        if self.chosen is not None:
            raise RuntimeError("already answered")
        self.chosen = number
        self.asked += 1
        self.right += number == self.target
        return number == self.target
