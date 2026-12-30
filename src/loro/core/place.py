"""Where the user left off, to go on there after Loro was closed."""

import json
from collections.abc import Sequence
from dataclasses import asdict, dataclass, field

from loro.core.db import Database
from loro.core.language import tr
from loro.core.study import STEPS, Study


@dataclass(frozen=True)
class Place:
    tab: str  # of the start screen, from where the exercise was started
    choice: str = ""  # there: the kind in Today, a unit, a grammar rule or a skill
    kind: str = ""  # of the exercise, see KIND of the screens
    label: str = ""  # what the card shows, without giving the answer away
    card: dict = field(default_factory=dict)  # empty if it was answered
    todo: Sequence = ()  # what is left of a fixed list

    def way(self, study: Study) -> str:
        """Today › Review"""
        parts = [tr(self.tab.capitalize())]
        if self.tab == "today":
            parts += [tr(s.title) for s in STEPS if s.name == self.choice]
        elif self.tab == "sounds":
            parts += [u.title for n, u in enumerate(study.units) if str(n) == self.choice]
            parts.append(tr("Hear the difference" if self.kind == "hear" else "Listen and repeat"))
        elif self.tab == "grammar":
            rules = [r.title for r in study.grammar_data.rules if r.id == self.choice]
            parts += rules or [tr("Everything, mixed")]
        elif self.choice:
            parts.append(tr(self.choice))
        return " › ".join(parts)


def save(db: Database, place: Place | None) -> None:
    """None: nothing to go on with."""
    db.save_place(json.dumps(asdict(place), ensure_ascii=False) if place else "")


def load(db: Database) -> Place | None:
    text = db.place()
    return Place(**json.loads(text)) if text else None
