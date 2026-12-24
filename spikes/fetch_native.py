"""Stream Common Voice / MSWC archives and keep only the clips selected for spike A.

Usage: fetch_native.py META_DIR [--skip-cv]   (META_DIR holds mswc_sel.json and cv_sel.json)
"""

import json
import shutil
import sys
import tarfile
import time
import urllib.request
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

HF = "https://huggingface.co/datasets"
OUT = Path(__file__).parent / "clips"
MAX_PERO_CASA = 80  # plenty of these; no need to keep every one


def stream(job: tuple[str, str, frozenset[str]]) -> tuple[str, list[str]]:
    kind, path, wanted = job
    repo = "MLCommons/ml_spoken_words" if kind == "mswc" else "fsicoli/common_voice_22_0"
    got: list[str] = []
    for attempt in range(4):
        try:
            url = f"{HF}/{repo}/resolve/main/{path}"
            with urllib.request.urlopen(url, timeout=60) as resp:
                with tarfile.open(fileobj=resp, mode="r|*", bufsize=1 << 20) as tar:
                    for m in tar:
                        parts = m.name.split("/")
                        key = parts[-1]
                        if m.isfile() and key in wanted:
                            f = tar.extractfile(m)
                            assert f is not None
                            dest = OUT / kind / key
                            dest.write_bytes(f.read())
                            got.append(key)
            return path, got
        except OSError as e:
            print(f"retry {path}: {e}", flush=True)
            time.sleep(5 * (attempt + 1))
    print(f"FAILED {path}", flush=True)
    return path, got


def main() -> None:
    du = shutil.disk_usage(Path(__file__).parent)
    if du.used / (du.used + du.free) > 0.90:
        sys.exit("disk is over 90% full; not downloading")
    meta = Path(sys.argv[1])
    for k in ("mswc", "cv"):
        (OUT / k).mkdir(parents=True, exist_ok=True)
    mswc, cv = (json.loads((meta / f"{k}_sel.json").read_text()) for k in ("mswc", "cv"))

    def cap(rows: list[dict]) -> list[dict]:
        n: dict[str, int] = {}
        keep = []
        for r in rows:
            n[r["word"]] = n.get(r["word"], 0) + 1
            if r["word"] not in ("pero", "casa") or n[r["word"]] <= MAX_PERO_CASA:
                keep.append(r)
        return keep

    mswc, main_cv = cap(mswc), cap([r for r in cv if r["split"] != "other"])
    other = [r for r in cv if r["split"] == "other" and r["word"] not in ("pero", "casa")]
    (OUT / "index.json").write_text(
        json.dumps({"mswc": mswc, "cv": main_cv + other}, ensure_ascii=False, indent=0)
    )
    w_m = frozenset(r["link"].replace("/", "_") for r in mswc)
    w_c = frozenset(r["path"] for r in main_cv)
    w_o = frozenset(r["path"] for r in other)
    carro = {r["path"] for r in other if r["word"] == "carro"}
    jobs = [("cv", f"audio/es/train/es_train_{i}.tar", w_c) for i in range(9)]
    jobs += [("cv", f"audio/es/{s}/es_{s}_0.tar", w_c) for s in ("dev", "test")]
    for s, n in (("train", 16), ("dev", 3), ("test", 3)):
        jobs += [("mswc", f"data/opus/es/{s}/audio/{i}.tar.gz", w_m) for i in range(n)]
    if "--skip-cv" in sys.argv:  # resume after the Common Voice part finished
        jobs = [j for j in jobs if j[0] == "mswc"]
    t0 = time.time()
    with ProcessPoolExecutor(8) as pool:
        for f in as_completed([pool.submit(stream, j) for j in jobs]):
            p, got = f.result()
            print(f"{time.time() - t0:5.0f}s {p}: {len(got)}", flush=True)
        # Stop rule fixed in advance: enough *carro* clips, regardless of model scores.
        found: set[str] = set()
        for start in range(0, 29, 4):
            batch = [
                ("cv", f"audio/es/other/es_other_{i}.tar", w_o) for i in range(start, start + 4)
            ]
            for p, got in pool.map(stream, batch[: 29 - start]):
                found |= set(got) & carro
                print(f"{time.time() - t0:5.0f}s {p}: {len(got)}", flush=True)
            if len(found) >= 4:
                break
    print("DONE", {k: len(list((OUT / k).iterdir())) for k in ("mswc", "cv")}, "carro+", len(found))


if __name__ == "__main__":
    main()
