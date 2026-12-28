"""Sort the deck, which is the order of learning, by how common the words are.

Usage: uv run python tools/sort_deck.py
Words with a real recording come a bit earlier. Entries that the frequency list does not have, such
as phrases, keep their place, so a new one has to be put where it belongs by hand. So do the first
words, since the most common ones of all, de and que, are no way to begin. The list is the one that
tools/check_deck.py describes.
"""

import csv
import re
from pathlib import Path

from loro.config import REPO_DATA

FREQUENCY = Path.home() / ".cache/loro/frequency.csv"
FIRST = 50
RANKS = {"mío": 600, "tuyo": 790, "suyo": 590}  # the list counts mi, tu and su as these
WORD, EXAMPLE = 0.8, 0.9  # the rank counts as this much less if a person says it


def column(name: str, field: str) -> set[str]:
    with (REPO_DATA / name).open(encoding="utf-8", newline="") as f:
        return {r[field] for r in csv.DictReader(f, delimiter="\t", quoting=csv.QUOTE_NONE)}


def ranks() -> dict[str, int]:
    found = dict(RANKS)
    with FREQUENCY.open(encoding="utf-8", newline="") as f:
        for i, r in enumerate(csv.DictReader(f), 1):
            found.setdefault(r["spanish"], i)
    return found


def main() -> None:
    rank, words, sentences = (
        ranks(),
        column("studio_words.tsv", "es"),
        column("studio_sentences.tsv", "es"),
    )
    path = REPO_DATA / "starter_words.tsv"
    head, *lines = path.read_text(encoding="utf-8").splitlines()
    names = head.split("\t")

    def score(line: str) -> float | None:
        r = dict(zip(names, line.split("\t"), strict=True))
        word = re.sub(r"^(el|la|los|las) ", "", r["es"]) if r["gender"] else r["es"]
        if r["pos"] == "verb":
            word = re.sub(r"(?<=[aeií]r)se$", "", word)
        place = rank.get(word)
        if place is None:
            return None
        return place * (
            WORD if r["es"] in words else EXAMPLE if r["example_es"] in sentences else 1
        )

    scores = {line: s for line in lines[FIRST:] if (s := score(line)) is not None}
    common = iter(sorted(scores, key=scores.__getitem__))
    lines = [next(common) if line in scores else line for line in lines]
    path.write_text("\n".join([head, *lines]) + "\n", encoding="utf-8")

    order = {line.split("\t")[0]: i for i, line in enumerate(lines)}
    path = REPO_DATA / "de/words.tsv"
    head, *notes = path.read_text(encoding="utf-8").splitlines()
    notes.sort(key=lambda line: order[line.split("\t")[0]])
    path.write_text("\n".join([head, *notes]) + "\n", encoding="utf-8")
    print(f"{len(scores)} sorted, {len(lines) - len(scores)} kept their place")


if __name__ == "__main__":
    main()
