"""Everything that has to be right before a commit: uv run python tools/check.py

Runs ruff, basedpyright and all tests, the slow ones included. The tests are dealt out to several
processes by the time that they took in the last run, so that all end at about the same moment."""

import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).parent.parent
TIMES = ROOT / ".pytest_cache" / "times.json"
PYTEST = [sys.executable, "-m", "pytest", "-q", "-m", "slow or not slow", "-p", "no:cacheprovider"]
UNKNOWN = 3.0  # seconds for a new test
LONGEST = 120


def start(*command: str) -> subprocess.Popen[str]:
    pipe = subprocess.PIPE
    return subprocess.Popen(command, cwd=ROOT, text=True, stdout=pipe, stderr=subprocess.STDOUT)


def deal(tests: list[str], times: dict[str, float], hands: int) -> list[list[str]]:
    """The longest first, each to the process that has the least to do."""
    dealt: list[list[str]] = [[] for _ in range(hands)]
    load = [0.0] * hands
    for test in sorted(tests, key=lambda t: -times.get(t, UNKNOWN)):
        least = load.index(min(load))
        dealt[least].append(test)
        load[least] += times.get(test, UNKNOWN)
    return [hand for hand in dealt if hand]


def main() -> int:
    began = time.monotonic()
    checks = {
        "ruff": start(sys.executable, "-m", "ruff", "check", "--output-format", "concise"),
        "format": start(sys.executable, "-m", "ruff", "format", "--check"),
        "types": start(sys.executable, "-m", "basedpyright"),
    }
    listed = start(*PYTEST, "--collect-only").communicate()[0]
    tests = [line for line in listed.splitlines() if re.match(r"tests/\S+\.py::", line)]
    if not tests:
        print(listed)
    times = json.loads(TIMES.read_text()) if TIMES.exists() else {}
    hands = deal(tests, times, max(2, (os.cpu_count() or 2) // 2))
    options = ("--durations=0", "--durations-min=0", "-vv")
    parts = {f"tests {i}": start(*PYTEST, *options, *h) for i, h in enumerate(hands, 1)}

    good, passed, skipped, took = bool(tests), 0, 0, dict.fromkeys(tests, 0.0)
    for name, process in {**checks, **parts}.items():
        try:
            output = process.communicate(timeout=LONGEST)[0]
        except subprocess.TimeoutExpired:
            process.kill()
            output = f"{process.communicate()[0]}\nStopped after {LONGEST} s."
        end = output.rpartition("\n=")[2]
        passed += sum(map(int, re.findall(r"(\d+) passed", end)))
        skipped += sum(map(int, re.findall(r"(\d+) skipped", end)))
        for seconds, test in re.findall(
            r"^([\d.]+)s (?:call|setup|teardown) +(.+)$", output, re.MULTILINE
        ):
            if test in took:
                took[test] += float(seconds)
        if process.returncode:
            good = False
            print(f"--- {name}\n{output.partition('= slowest durations =')[0][-6000:]}")
    if passed + skipped != len(tests):
        good = False
    if good:
        TIMES.parent.mkdir(exist_ok=True)
        TIMES.write_text(json.dumps(took))
    seconds = time.monotonic() - began
    left_out = f", {skipped} skipped" if skipped else ""  # the voice is not downloaded yet
    print(
        f"{'Good' if good else 'NOT GOOD'}: {passed} of {len(tests)} tests passed{left_out}, "
        f"{seconds:.0f} s"
    )
    return 0 if good else 1


if __name__ == "__main__":
    sys.exit(main())
