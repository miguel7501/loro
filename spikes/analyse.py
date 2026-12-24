"""Summarise spike A native scores: pass rate per word, per pair, and false alarms."""

import json
from collections import defaultdict

from common import HERE, PAIRS

for m in ("cnam", "mouthfool", "facebook"):
    f = HERE / f"out/a_{m}_native.json"
    if not f.exists():
        continue
    rows = json.loads(f.read_text())
    print(f"\n## {m}\n")
    print(
        "| set | pair | word: correct/clips (speakers) | word: correct/clips (speakers) | worst word | pass |"
    )
    print("|---|---|---|---|---|---|")
    for s in ("isolated", "sentence"):
        for pair in PAIRS:
            cells, rates = [], []
            for w in pair:
                r = [x for x in rows if x["set"] == s and x["word"] == w]
                ok = sum(x["margins"]["pair"] > 0 for x in r)
                rates.append(ok / len(r) if r else 0.0)
                cells.append(f"{w}: {ok}/{len(r)} ({len({x['speaker'] for x in r})})")
            passed = "yes" if min(rates) >= 0.9 else "no"
            print(
                f"| {s} | {'/'.join(pair)} | {cells[0]} | {cells[1]} | {min(rates):.0%} | {passed} |"
            )
    print("\nNative clips where an error variant beat the target (threshold 0):\n")
    for s in ("isolated", "sentence"):
        alarms: dict[str, list[bool]] = defaultdict(list)
        for x in rows:
            if x["set"] == s:
                for k, v in x["margins"].items():
                    if k != "pair":
                        alarms[f"{x['word']}→{k}"].append(v < 0)
        print(f"- {s}: " + ", ".join(f"{k} {sum(v)}/{len(v)}" for k, v in alarms.items()))
