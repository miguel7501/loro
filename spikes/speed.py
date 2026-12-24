"""Judgement latency: audio -> log-probabilities -> 12 scored variants. Usage: speed.py cpu|cuda"""

import json
import statistics
import sys
import time

import numpy as np
import torch
from common import HERE, SR, Recogniser, load_audio

dev = sys.argv[1]
if dev == "cpu":
    torch.set_num_threads(12)
speech = load_audio(HERE / "clips/cv" / next(iter(sorted((HERE / "clips/cv").iterdir()))).name)
print(torch.__version__, dev)
for name in ("cnam", "mouthfool", "facebook"):
    t0 = time.perf_counter()
    rec = Recogniser(name)
    dtypes = [torch.float32] + ([torch.float16] if dev == "cuda" else [])
    rec.model.to(dev)
    load = time.perf_counter() - t0
    ref = None
    for dt in dtypes:
        rec.model.to(dt)
        for secs in (1.5, 3.0, 5.0):
            x = np.resize(speech, int(secs * SR))
            ts = []
            for i in range(13):
                t0 = time.perf_counter()
                with torch.inference_mode():
                    v = rec.fe(x, sampling_rate=SR, return_tensors="pt").input_values.to(dev, dt)
                    lp = rec.model(v).logits[0].float().cpu().log_softmax(-1)
                rec.score(lp, [[5, 9, 5, 9, 12 + k % 4, 16] for k in range(12)])
                ts.append((time.perf_counter() - t0) * 1000)
            first, rest = ts[0], ts[3:]
            print(
                json.dumps(
                    {
                        "model": name,
                        "dtype": str(dt)[6:],
                        "clip_s": secs,
                        "load_s": round(load, 1),
                        "first_ms": round(first),
                        "median_ms": round(statistics.median(rest)),
                        "max_ms": round(max(rest)),
                    }
                )
            )
            if secs == 3.0:
                if ref is None:
                    ref = lp
                else:
                    print(
                        "   fp16 vs fp32 max logprob diff on top tokens:",
                        round(float((ref - lp)[ref > -5].abs().max()), 3),
                    )
