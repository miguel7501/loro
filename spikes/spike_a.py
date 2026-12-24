"""Spike A: does each model prefer the word that was actually said?

Usage: spike_a.py MODEL [native|tts|user]   -> spikes/out/a_<model>_<set>.json
"""

import json
import sys

import torch
from common import HERE, PAIRS, Recogniser, candidates, load_audio

CHECK = [
    "θ",
    "s",
    "ɾ",
    "r",
    "ɲ",
    "x",
    "β",
    "ð",
    "ɣ",
    "ʝ",
    "ʎ",
    "ʁ",
    "z",
    "v",
    "ts",
    "ə",
    "ʃ",
    "ç",
    "h",
]


def rows(which: str) -> list[dict]:
    if which == "native":
        idx = json.loads((HERE / "clips/index.json").read_text())
        out = [
            {
                **r,
                "set": "isolated",
                "file": f"clips/mswc/{r['link'].replace('/', '_')}",
                "text": r["word"],
            }
            for r in idx["mswc"]
        ]
        out += [
            {**r, "set": "sentence", "file": f"clips/cv/{r['path']}", "text": r["sentence"]}
            for r in idx["cv"]
        ]
        return [r for r in out if (HERE / r["file"]).exists()]
    if which == "tts":
        return [
            {"set": "tts", "word": w, "text": w, "speaker": s, "file": f"out/piper/{w}_{s}_{v}.wav"}
            for p in PAIRS
            for w in p
            for s in "MF"
            for v in ("normal", "slow")
        ]
    return [
        {
            "set": p.stem.split("__")[1],
            "word": p.stem.split("__")[0],
            "text": p.stem.split("__")[0],
            "speaker": "user",
            "file": f"takes/{p.name}",
        }
        for p in sorted((HERE / "takes").glob("*.wav"))
        if not p.stem.startswith("caza__ok")  # user: said these wrongly by mistake
    ]


def main() -> None:
    name, which = sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else "native"
    torch.set_num_threads(6)
    rec = Recogniser(name)
    print(name, "in vocabulary:", {c: c in rec.vocab for c in CHECK})
    results, skipped = [], 0
    for r in rows(which):
        lp = rec.logprobs(load_audio(HERE / r["file"]))
        enc = {k: rec.encode(v) for k, v in candidates(r["text"], r["word"]).items()}
        ok = {k: v for k, v in enc.items() if v is not None}
        if "target" not in ok or "pair" not in ok or len(ok["target"]) >= lp.shape[0]:
            skipped += 1
            continue
        s = dict(zip(ok, rec.score(lp, list(ok.values())), strict=True))
        margins = {k: s["target"] - v for k, v in s.items() if k != "target"}
        results.append({**r, "margins": margins, "heard": rec.greedy(lp)})
    out = HERE / "out" / f"a_{name}_{which}.json"
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps(results, ensure_ascii=False, indent=1))
    print(f"{name}: scored {len(results)}, skipped {skipped}")


if __name__ == "__main__":
    main()
