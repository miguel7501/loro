"""tools/check_llm.py: only the tasks that a change touches are run again."""

import sys
from collections import Counter
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent / "tools"))

import check_llm  # type: ignore

from loro.core import tips

TASKS = [*check_llm.TASKS, *check_llm.NEW]


def test_a_change_touches_only_its_own_tasks(monkeypatch: pytest.MonkeyPatch) -> None:
    before = {check_llm.key(t): check_llm.sent(t, "gemma") for t in TASKS}
    assert len(before) == len(TASKS)
    assert before == {check_llm.key(t): check_llm.sent(t, "gemma") for t in TASKS}
    monkeypatch.setitem(tips._SMALL, tips.EXPLAIN, "Be brief.")
    touched = [t for t in TASKS if check_llm.sent(t, "gemma") != before[check_llm.key(t)]]
    assert {t.kind for t in touched} == {"explanation"}


def test_every_task_has_its_own_name() -> None:
    secret = [*check_llm.SECOND, *check_llm.SECOND_PAIRS]
    names = [
        check_llm.key(t) for t in [*TASKS, *check_llm.PAIRS, *check_llm.GERMAN, *secret]
    ]  # or the results of two would be counted as one
    assert len(set(names)) == len(names)
    twins = [n for n in names if n.endswith(check_llm.IN_GERMAN)]
    assert twins and {n.removesuffix(check_llm.IN_GERMAN) for n in twins} <= set(names)


def test_the_small_version_keeps_to_its_time() -> None:
    picked = check_llm.chosen(TASKS, 100)
    kinds = Counter(t.kind for t in picked)
    assert set(kinds) == set(check_llm.TAKES)
    assert sum(check_llm.RUNS * check_llm.TAKES[t.kind] for t in picked) <= 100
