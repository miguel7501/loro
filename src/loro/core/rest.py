"""Words the user knows take a rest: first until tomorrow, then for more and more days."""

from datetime import date, datetime, timedelta

from loro.core.db import Database

FIRST_RUN = 3  # right answers in a row until a word rests for the first time
NEXT_RUN = 2  # and after each rest, until the next one, which is twice as long
LONGEST = 64  # days


class Resting:
    """Follows the results of every word. A mistake ends the rest and starts from the beginning.
    Right answers during a rest, such as in a sentence about another word, change nothing."""

    def __init__(self, db: Database) -> None:
        self._db = db
        self.start_over()

    def start_over(self) -> None:
        """Also needed when an old result was deleted."""
        self._seen = 0  # id of the last result that was looked at
        self._run: dict[int, int] = {}
        self._days: dict[int, int] = {}  # length of the latest rest
        self._until: dict[int, date] = {}

    def items(self, today: date) -> set[int]:
        for number, ts, item_id, right in self._db.word_results_after(self._seen):
            self._seen = number
            self._add(item_id, datetime.fromisoformat(ts).astimezone().date(), right)
        return {item_id for item_id, until in self._until.items() if until > today}

    def _add(self, item_id: int, day: date, right: bool) -> None:
        if not right:
            for state in (self._run, self._days, self._until):
                state.pop(item_id, None)
            return
        if item_id in self._until and self._until[item_id] > day:
            return
        run = self._run.get(item_id, 0) + 1
        days = self._days.get(item_id, 0)
        if run >= (NEXT_RUN if days else FIRST_RUN):
            run, days = 0, min(LONGEST, days * 2 or 1)
            self._days[item_id] = days
            self._until[item_id] = day + timedelta(days=days)
        self._run[item_id] = run
