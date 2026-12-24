"""Shared helpers for the phase 0 spikes: models, phonemes and CTC scoring."""

import json
import os
import re
import subprocess
from functools import cache
from pathlib import Path

os.environ.setdefault("HF_HUB_OFFLINE", "1")

import numpy as np
import soundfile as sf
import soxr
import torch
from huggingface_hub import hf_hub_download
from transformers import AutoFeatureExtractor, AutoModelForCTC

HERE = Path(__file__).parent
SR = 16_000
PAIRS = [("pero", "perro"), ("caro", "carro"), ("casa", "caza"), ("pena", "peña")]
PARTNER = {a: b for p in PAIRS for a, b in (p, p[::-1])}
MODELS = {
    "cnam": ("Cnam-LMSSC/wav2vec2-spanish-phonemizer", "6e8a11b261acab0fb6ab6258b7082a2e88b4ed36"),
    "mouthfool": (
        "mouthfool/wav2vec2-large-lv60-spanish-phone",
        "cf7ea8632b34453ff55e85a3870c00f54368f788",
    ),
    "facebook": (
        "facebook/wav2vec2-xlsr-53-espeak-cv-ft",
        "2c733782da5604684829819a5eb744c193fe9398",
    ),
}
# Likely German-speaker errors for the one sound that differs within each pair.
CONFUSIONS = {
    "r": ["ɾ", "ʁ"],
    "ɾ": ["ʁ", "r", "l"],
    "θ": ["ts", "s"],
    "s": ["z", "ʃ", "θ"],
    "ɲ": ["n"],
    "n": ["ɲ"],
}


def load_audio(path: Path) -> np.ndarray:
    """Decode with ffmpeg (handles opus, mp3, wav) to 16 kHz mono float32."""
    if path.suffix == ".wav":
        x, sr = sf.read(path, dtype="float32", always_2d=True)
        return soxr.resample(x.mean(1), sr, SR).astype(np.float32)
    cmd = ["ffmpeg", "-v", "error", "-i", str(path), "-ac", "1", "-ar", str(SR), "-f", "f32le", "-"]
    return np.frombuffer(subprocess.run(cmd, capture_output=True, check=True).stdout, np.float32)


@cache
def espeak(text: str) -> tuple[tuple[str, ...], ...]:
    """Text -> words -> phonemes, without stress marks."""
    cmd = ["espeak-ng", "-v", "es", "-q", "--ipa", "--sep=_", "--", text]
    out = subprocess.run(cmd, capture_output=True, check=True, text=True).stdout
    out = re.sub(r"\([a-z-]+\)", " ", out)  # language-switch markers
    out = re.sub(r"[ˈˌ‖|]", "", out)
    return tuple(ph for w in out.split() if (ph := tuple(p for p in w.split("_") if p)))


class Recogniser:
    def __init__(self, name: str) -> None:
        repo, rev = MODELS[name]
        self.name = name
        self.fe = AutoFeatureExtractor.from_pretrained(repo, revision=rev)
        self.model = AutoModelForCTC.from_pretrained(repo, revision=rev).eval()
        vocab_file = hf_hub_download(repo, "vocab.json", revision=rev)
        self.vocab: dict[str, int] = json.loads(Path(vocab_file).read_text())
        self.inv = {v: k for k, v in self.vocab.items()}
        self.blank: int = self.model.config.pad_token_id
        self.sep = self.vocab.get("|")

    @torch.inference_mode()
    def logprobs(self, audio: np.ndarray) -> torch.Tensor:
        pad = np.zeros(int(0.3 * SR), np.float32)  # clips cut tight lose their first sound
        x = self.fe(np.concatenate([pad, audio, pad]), sampling_rate=SR, return_tensors="pt")
        return self.model(x.input_values).logits[0].log_softmax(-1)

    def ids(self, phoneme: str) -> list[int] | None:
        """Vocabulary ids for one phoneme; split into characters if it is not one token."""
        if phoneme in self.vocab:
            return [self.vocab[phoneme]]
        out = [self.vocab.get(c) for c in phoneme]
        return None if None in out else [i for i in out if i is not None]

    def encode(self, words: tuple[tuple[str, ...], ...]) -> list[int] | None:
        out: list[int] = []
        for w in words:
            if out and self.sep is not None:
                out.append(self.sep)
            for p in w:
                i = self.ids(p)
                if i is None:
                    return None
                out += i
        return out

    def score(self, lp: torch.Tensor, seqs: list[list[int]]) -> list[float]:
        """CTC log-likelihood of each candidate sequence."""
        n = len(seqs)
        loss = torch.nn.functional.ctc_loss(
            lp.unsqueeze(1).expand(-1, n, -1),
            torch.tensor([i for s in seqs for i in s]),
            torch.full((n,), lp.shape[0]),
            torch.tensor([len(s) for s in seqs]),
            blank=self.blank,
            reduction="none",
        )
        return [-float(v) for v in loss]

    def greedy(self, lp: torch.Tensor) -> str:
        ids = torch.unique_consecutive(lp.argmax(-1)).tolist()
        return " ".join(self.inv[i] for i in ids if i != self.blank)


def swap_word(text: str, word: str, other: str) -> str:
    return re.sub(rf"\b{word}\b", other, text, flags=re.IGNORECASE)


def candidates(text: str, word: str) -> dict[str, tuple[tuple[str, ...], ...]]:
    """The target, its pair partner, and German-type variants of the differing sound."""
    target, partner = espeak(text), espeak(swap_word(text, word, PARTNER[word]))
    out = {"target": target, "pair": partner}
    if [len(w) for w in target] != [len(w) for w in partner]:
        return out
    diff = [(i, j) for i, w in enumerate(target) for j, p in enumerate(w) if p != partner[i][j]]
    sounds = {target[i][j] for i, j in diff}
    if len(sounds) == 1:
        for alt in CONFUSIONS.get(sounds.pop(), []):
            v = [list(w) for w in target]
            for i, j in diff:
                v[i][j] = alt
            out[alt] = tuple(tuple(w) for w in v)
    return out
