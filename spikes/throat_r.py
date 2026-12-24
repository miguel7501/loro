"""Follow-up: detect a throat r via any of ʁ, x, ɣ. Usage: throat_r.py MODEL SHARD SHARDS | report"""

import json
import sys

import torch
from common import HERE, Recogniser, espeak, load_audio, swap_word
from spike_a import rows

THROAT = ("ʁ", "x", "ɣ")
WORDS = ("pero", "perro", "caro", "carro")


def pick() -> list[dict]:
    n: dict[tuple[str, str], int] = {}
    out = [r for r in rows("user") if r["word"] in WORDS]
    for r in rows("native"):
        k = (r["set"], r["word"])
        n[k] = n.get(k, 0) + 1
        if r["word"] in WORDS and n[k] <= 30:  # 30 per word is enough here
            out.append(r)
    return out


def main() -> None:
    if sys.argv[1] == "report":
        for m in ("mouthfool", "facebook"):
            res = [
                x
                for f in sorted((HERE / "out").glob(f"throat_{m}_*.json"))
                for x in json.loads(f.read_text())
            ]
            print(m, len(res), "clips; throat variant beats BOTH tap and trill by more than t")
            for t in (0, 1, 2):
                cells = {}
                for g in ("ʁ", "ok", "isolated", "sentence"):
                    for w in WORDS:
                        xs = [x["gap"] for x in res if x["set"] == g and x["word"] == w]
                        cells[f"{g}:{w}"] = f"{sum(v > t for v in xs)}/{len(xs)}"
                print("  t =", t, cells)
        return
    name, shard, shards = sys.argv[1], int(sys.argv[2]), int(sys.argv[3])
    torch.set_num_threads(4)
    rec, out = Recogniser(name), []
    for r in pick()[shard::shards]:
        lp = rec.logprobs(load_audio(HERE / r["file"]))
        # Use a placeholder comparison so only the pair word's own r changes.
        base = espeak(r["text"])
        a = espeak(swap_word(r["text"], r["word"], r["word"].replace("rr", "r")))
        b = espeak(swap_word(r["text"], r["word"], r["word"].replace("rr", "r").replace("r", "rr")))
        assert base in (a, b)
        seqs = [a, b] + [
            tuple(
                tuple(t if p != q else p for p, q in zip(wa, wb, strict=True))
                for wa, wb in zip(a, b, strict=True)
            )
            for t in THROAT
        ]
        enc = [e for s in seqs if (e := rec.encode(s)) is not None]
        assert len(enc) == 5
        s = rec.score(lp, enc)
        out.append({"set": r["set"], "word": r["word"], "gap": max(s[2:]) - max(s[:2])})
    (HERE / f"out/throat_{name}_{shard}.json").write_text(json.dumps(out))


if __name__ == "__main__":
    main()
