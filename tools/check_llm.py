"""Do the instructions for the language models still work after a change?

    uv run python tools/check_llm.py            about 2 minutes: the tasks whose instructions changed
    uv run python tools/check_llm.py --full     every task: long, only if the user says so

    --only TEXT   tasks with this in their kind or name, changed or not, such as "explanation"
    --pairs       the tasks asked in English and the same ones asked in German, each five times
    --claude      Claude does the tasks, too. After a change in ask.py, translate.py or explain.py;
                  tips.py is only for small models
    --judge       Claude looks for mistakes in the texts, which the checks here can not see
    --german      the instructions for the German interface, which are remembered apart, with more
                  tasks as somebody asks who only knows German
    --model NAME  another one instead, remembered apart. ollama/NAME for a model of Ollama
    --accept      only remembers the instructions of now as checked

The model is Gemma on llama.cpp. What is sent for a task is compared with the last time,
so that a task that a change does not touch is not run: its result would only show chance. The time
goes into repetitions instead. A task counts as worse only if it fails more often than not."""

import argparse
import hashlib
import json
import random
import re
import sys
import time
from collections import Counter
from collections.abc import Sequence
from itertools import zip_longest
from pathlib import Path

from compare_models import (
    GEMMA,
    GERMAN,
    IN_GERMAN,
    NEW,
    PAIRS,
    SECOND,
    SECOND_PAIRS,
    TASKS,
    Local,
    Task,
    asker_for,
    judge,
)

from loro.core import tips
from loro.core.ask import Asker, AskError, Call, Message

KEPT = Path(__file__).parent.parent / ".llm_checks"
SECONDS = 100  # for the small version, without loading the model
TAKES = {"question": 4, "correction": 5, "translation": 10, "new card": 8, "change": 3.5}
TAKES |= {"explanation": 1.5}
RUNS, MORE = 2, 3  # MORE if those of a task do not agree
PAIR_RUNS = 5  # for every task, so that both languages are measured alike
CLAUDE_AT_ONCE = 4
LOCAL_AT_ONCE = 3  # for --full and --pairs. The server takes several, and they are faster together


WORD_LISTS = ("Known list: ", "Words that the learner knows: ")


class Sent(Exception):
    """What a model would get."""


class Recorder:
    name = ""

    def __init__(self, model: str) -> None:
        self.model = model

    def ask(self, system: str, messages: Sequence[Message], call: Call) -> list[str]:
        if self.model != "claude":
            system += tips.tips(self.model, call.job) + json.dumps(call.schema)
        # New words in the lists of known ones are no change of the instructions
        lines = f"{system}{call.last}".split("\n")
        system = "\n".join(x for x in lines if len(x) < 3000 and not x.startswith(WORD_LISTS))
        raise Sent("\n".join([system, *(m.text for m in messages)]))


def key(task: Task) -> str:
    return f"{task.kind}, {task.name}"


def sent(task: Task, model: str) -> str:
    try:
        task.run(Recorder(model), Call())  # type: ignore
    except Sent as text:
        return hashlib.sha256(str(text).encode()).hexdigest()[:16]
    raise AssertionError(f"{key(task)} asks nothing")


def chosen(tasks: list[Task], seconds: float) -> list[Task]:
    """Of every kind in turn, as many as can be repeated in that time."""
    kinds = [[t for t in tasks if t.kind == kind] for kind in TAKES]
    for kind in kinds:
        random.shuffle(kind)  # so that it is not always the same ones that are left out
    picked, left = [], seconds
    for task in (t for row in zip_longest(*kinds) for t in row if t):
        if left >= RUNS * TAKES[task.kind]:
            picked.append(task)
            left -= RUNS * TAKES[task.kind]
    return picked


def once(asker: Asker, task: Task) -> dict:
    try:
        answer, wrong = task.run(asker, Call())
    except AskError as error:
        answer, wrong = "", [f"no answer: {error}"]
    return {"kind": task.kind, "name": task.name, "given": task.given, "answer": answer} | {
        "wrong": wrong
    }


def do(asker: Asker, tasks: list[Task], at_once: int, runs: int = RUNS) -> list[dict]:
    from concurrent.futures import ThreadPoolExecutor

    with ThreadPoolExecutor(at_once) as pool:
        results = list(pool.map(lambda t: once(asker, t), tasks * runs))
        good = Counter(name(r) for r in results if not r["wrong"])
        unsure = [t for t in tasks if runs == RUNS and 0 < good[key(t)] < RUNS]
        return results + list(pool.map(lambda t: once(asker, t), unsure * MORE))


def name(result: dict) -> str:
    return f"{result['kind']}, {result['name']}"


def is_good(result: dict) -> bool:
    return not result["wrong"] and result.get("mark", "right") == "right"


def report(model: str, results: list[dict], old: dict[str, dict], hidden: set[str]) -> dict:
    """Prints it and returns what to keep. Hidden: tasks that may not be used for tuning."""
    runs = Counter(map(name, results))
    good = Counter(name(r) for r in results if is_good(r))
    print(f"\n{model}: {good.total()} of {runs.total()} answers good, {len(runs)} tasks")
    for kind in TAKES:
        mine = [t for t in runs if t.startswith(f"{kind}, ")]
        if mine:
            print(f"  {kind:<12} {sum(good[t] for t in mine)}/{sum(runs[t] for t in mine)}")
    secret = [t for t in runs if t in hidden]
    if secret:
        part = f"{sum(good[t] for t in secret)}/{sum(runs[t] for t in secret)}"
        print(f"  not for tuning: {part} (their mistakes are not shown)")
    for t in runs:
        before = old.get(t)
        worse = before and before["good"] * 2 > before["runs"] and good[t] * 2 < runs[t]
        better = (
            before
            and before["runs"]
            and before["good"] * 2 <= before["runs"]
            and good[t] * 2 > runs[t]
        )
        change = "WORSE " if worse else "better " if better else ""
        if t in hidden or (good[t] == runs[t] and not change):
            continue
        was = f", was {before['good']}/{before['runs']}" if before and before["runs"] else ""
        why = [w for r in results if name(r) == t for w in (*r["wrong"], r.get("mistake", "")) if w]
        print(f"  {change}{t}: {good[t]}/{runs[t]}{was}  {'; '.join(dict.fromkeys(why))[:230]}")
    return {t: {"good": good[t], "runs": runs[t]} for t in runs}


def compare(results: list[dict]) -> None:
    """The tasks that were asked in both languages: good answers in English and in German."""
    runs, good = Counter(map(name, results)), Counter(name(r) for r in results if is_good(r))
    both = [t for t in runs if t + IN_GERMAN in runs]
    if not both:
        return
    print("  the same tasks asked in English and in German:")
    for kind in TAKES:
        if mine := [t for t in both if t.startswith(f"{kind}, ")]:
            rows = [mine, [t + IN_GERMAN for t in mine]]
            english, german = (f"{sum(good[t] for t in r)}/{sum(runs[t] for t in r)}" for r in rows)
            print(f"    {kind:<12} {english:>7} {german:>7}")
    for t in both:
        english, german = good[t] / runs[t], good[t + IN_GERMAN] / runs[t + IN_GERMAN]
        if abs(english - german) >= 0.4:
            print(f"    {t}: {english:.0%} in English, {german:.0%} in German")


def in_use(asker: Local, model: str) -> str:
    """Another model that is loaded: the user may be working with it."""
    states = asker._states(Call(), wait=10)
    return next((m for m, state in states.items() if state == "loaded" and m != model), "")


def check(model: str, options: argparse.Namespace) -> bool:
    apart = re.sub(r"[/:]", "-", model) + ("-de" if options.german else "")
    file = KEPT / f"{apart}.json"
    old = json.loads(file.read_text(encoding="utf-8")) if file.exists() else {}
    base = [*TASKS, *NEW, *PAIRS, *(GERMAN if options.german else [])]
    secret = [*SECOND, *SECOND_PAIRS]
    everything = options.full or options.pairs
    tasks = [*base, *(secret if everything else [])]
    now = {key(t): sent(t, model) for t in [*base, *secret]}
    if options.accept:
        KEPT.mkdir(exist_ok=True)
        kept = {t: old.get(t, {"good": 0, "runs": 0}) | {"sent": s} for t, s in now.items()}
        file.write_text(json.dumps(kept, indent=1, ensure_ascii=False), encoding="utf-8")
        return True
    if options.pairs:
        twins = {key(t).removesuffix(IN_GERMAN) for t in [*PAIRS, *SECOND_PAIRS]}
        tasks = [t for t in tasks if key(t).removesuffix(IN_GERMAN) in twins]
    elif options.only:
        tasks = [t for t in tasks if options.only in key(t)]
    elif not options.full:
        tasks = [t for t in tasks if old.get(key(t), {}).get("sent") != now[key(t)]]
    if not tasks:
        print(f"{model}: no task gets anything else than the last time.")
        return True
    # Claude answers several at once, and faster
    picked = tasks if everything else chosen(tasks, SECONDS * (5 if model == "claude" else 1))
    if len(picked) < len(tasks):
        print(f"{model}: {len(picked)} of the {len(tasks)} changed tasks, the others need --full.")
    began, runs = time.monotonic(), PAIR_RUNS if options.pairs else RUNS
    if model == "claude":
        results = do(asker_for(model), picked, CLAUDE_AT_ONCE, runs)
    else:
        asker = asker_for(model)
        if isinstance(asker, Local) and (other := in_use(asker, model)):
            raise SystemExit(f"{other} is loaded, someone may be using it. Try again later.")
        list(asker.ask("Say hello.", [Message("user", "Hola")], Call()))  # loads it
        results = do(asker, picked, LOCAL_AT_ONCE if everything else 1, runs)
    KEPT.mkdir(exist_ok=True)
    answers = KEPT / f"{apart}-answers.json"
    answers.write_text(json.dumps(results, indent=1, ensure_ascii=False), encoding="utf-8")
    if options.judge:
        judge([answers], quiet=True)
        results = json.loads(answers.read_text(encoding="utf-8"))
    kept = report(model, results, old, {key(t) for t in secret})
    compare(results)
    print(f"  {time.monotonic() - began:.0f} s. All answers: {answers}")
    old |= {t: {**r, "sent": now[t]} for t, r in kept.items()}
    file.write_text(json.dumps(old, indent=1, ensure_ascii=False), encoding="utf-8")
    return all(r["good"] * 2 >= r["runs"] for r in kept.values())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    for flag in ("--full", "--pairs", "--claude", "--judge", "--accept", "--german"):
        parser.add_argument(flag, action="store_true")
    parser.add_argument("--only", default="")
    parser.add_argument("--model", default=GEMMA)
    given = parser.parse_args()
    models = [
        given.model,
        *(["claude"] if given.claude else []),
    ]
    good = [check(m, given) for m in models]
    sys.exit(0 if all(good) else 1)
