"""AUC per pair: how well a model separates the two words, whatever the threshold (0.5 = chance)."""

import json

from common import HERE, PAIRS

for m in ("cnam", "mouthfool", "facebook"):
    rows = json.loads((HERE / f"out/a_{m}_native.json").read_text())
    for s in ("isolated", "sentence"):
        cells = []
        for a, b in PAIRS:
            # Score in favour of word a, for clips that really are a, and really are b.
            pa = [x["margins"]["pair"] for x in rows if x["set"] == s and x["word"] == a]
            pb = [-x["margins"]["pair"] for x in rows if x["set"] == s and x["word"] == b]
            auc = sum((p > q) + 0.5 * (p == q) for p in pa for q in pb) / (len(pa) * len(pb))
            cells.append(f"{a}/{b} {auc:.2f}")
        print(f"{m:10} {s:9}", "  ".join(cells))
