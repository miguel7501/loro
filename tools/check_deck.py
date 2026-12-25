"""Check data/starter_words.tsv against the Wiktionary extract from kaikki.org.

Usage: uv run python tools/check_deck.py
A tool for editing the deck; the app does not need it. Its two source files live in ~/.cache/loro and
can be deleted at any time. To fetch them again:

  curl --create-dirs -o ~/.cache/loro/es.jsonl.gz \\
    https://kaikki.org/dictionary/Spanish/kaikki.org-dictionary-Spanish.jsonl.gz
  curl -o ~/.cache/loro/frequency.csv \\
    https://raw.githubusercontent.com/doozan/spanish_data/master/frequency.csv
"""

import csv
import gzip
import json
import re
from collections import defaultdict
from pathlib import Path

CACHE = Path.home() / ".cache/loro"
DECK = Path(__file__).parents[1] / "data/starter_words.tsv"
POS = {"interj": "intj"}
GENDERS = {"masculine": "m", "feminine": "f"}
STOP = {"to", "the", "a", "an", "be", "of", "something", "in", "or"}
AMERICAN = re.compile(r"America|Mexico|Argentina|Colombia|Chile|Peru|Caribbean|Cuba|Venezuela")


def tokens(text: str) -> list[str]:
    return re.findall(r"[^\W\d_]+", text)


def main() -> None:
    if not (CACHE / "es.jsonl.gz").exists() or not (CACHE / "frequency.csv").exists():
        raise SystemExit(__doc__)
    rows = list(csv.DictReader(DECK.open(encoding="utf-8"), delimiter="\t"))
    lemma = {
        r["es"]: re.sub(r"^(el|la|los|las) ", "", r["es"]) if r["gender"] else r["es"] for r in rows
    }
    wanted = set(lemma.values())
    in_text = {t for r in rows for t in tokens(r["es"] + " " + r["example_es"])}
    in_text |= {t.lower() for t in in_text}
    known: set[str] = set()
    entries: dict[str, list[dict]] = defaultdict(list)
    with gzip.open(CACHE / "es.jsonl.gz", "rt", encoding="utf-8") as f:
        for line in f:
            e = json.loads(line)
            word = e.get("word", "")
            if word in in_text:
                known.add(word)
            if word in wanted:
                entries[word].append(e)
    rank = {}
    for i, r in enumerate(csv.DictReader((CACHE / "frequency.csv").open(encoding="utf-8")), 1):
        rank.setdefault(r["spanish"], i)

    problems = 0

    def report(es: str, text: str) -> None:
        nonlocal problems
        problems += 1
        print(f"{es}: {text}")

    for r in rows:
        es, word = r["es"], lemma[r["es"]]
        for t in tokens(es + " " + r["example_es"]):
            if t not in known and t.lower() not in known:
                report(es, f"the word {t!r} is not in the extract")
        if r["pos"] == "phrase":
            continue
        found = [e for e in entries[word] if e["pos"] == POS.get(r["pos"], r["pos"])]
        if not found:
            have = sorted({e["pos"] for e in entries[word]})
            report(es, f"no {r['pos']} entry; the extract has {have}")
            found = entries[word]
        senses = [
            s for e in found for s in e.get("senses", []) if "form-of" not in s.get("tags", [])
        ]
        if r["gender"]:
            genders = {GENDERS[t] for s in senses for t in s.get("tags", []) if t in GENDERS}
            for e in found:
                for h in e.get("head_templates", []):
                    genders |= set(re.findall(r"\b([mf])\b", h.get("expansion", "")[len(word) :]))
            if r["gender"] not in genders:
                report(es, f"gender {r['gender']}, the extract says {sorted(genders)}")
            allowed = {"m": {"el", "los"}, "f": {"la", "las"}}[r["gender"]]
            if word in ("agua", "hambre"):  # el before a stressed a, although feminine
                allowed = {"el"}
            if es.split()[0] not in allowed:
                report(es, f"article does not match gender {r['gender']}")
        glosses = " ".join(g for s in senses for g in s.get("glosses", [])).lower()
        meaning = {t for t in tokens(re.sub(r"\(.*?\)", "", r["en"]).lower())} - STOP
        if meaning and not meaning & set(tokens(glosses)):
            report(es, f"meaning {r['en']!r} not found among the glosses")
        plain = [
            s
            for s in senses
            if not AMERICAN.search(" ".join(s.get("tags", []) + s.get("raw_tags", [])))
        ]
        if senses and not plain:
            report(es, "every sense is marked as Latin American")
        if rank.get(word, 0) > 5000:
            report(es, f"not frequent: rank {rank[word]}")
    print(f"\n{len(rows)} entries checked, {problems} to look at")


if __name__ == "__main__":
    main()
