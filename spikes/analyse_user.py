"""User takes: are correct ones left alone, and are deliberate errors detected (threshold 0)?"""

import json
from collections import defaultdict

from common import HERE

for m in ("cnam", "mouthfool", "facebook"):
    print(f"\n{m}")
    groups: dict[tuple[str, str], list[dict]] = defaultdict(list)
    for x in json.loads((HERE / f"out/a_{m}_user.json").read_text()):
        groups[x["word"], x["set"]].append(x)
    for (word, kind), xs in sorted(groups.items(), key=lambda g: (g[0][1] != "ok", g[0])):
        if kind == "ok":
            hit = sum(min(x["margins"].values()) > 0 for x in xs)
            label = "accepted"
        elif kind not in xs[0]["margins"]:
            print(f"  {word:6} {kind:3} cannot be represented")
            continue
        else:
            hit = sum(x["margins"][kind] < 0 for x in xs)
            label = "detected"
        detail = " ; ".join(
            x["heard"] + " " + str({k: round(v, 1) for k, v in x["margins"].items() if k != "pair"})
            for x in xs
        )
        print(f"  {word:6} {kind:3} {label} {hit}/{len(xs)}   {detail}")
