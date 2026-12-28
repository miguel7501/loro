"""Write data/verb_forms.tsv: the tenses of every verb in the deck, from Wiktionary.

Usage: uv run python tools/make_verb_forms.py
Needs the extract that tools/check_deck.py describes. The app only reads the result.
"""

import csv
import gzip
import json
import sys
from pathlib import Path

ROOT = Path(__file__).parents[1]
EXTRACT = Path.home() / ".cache/loro/es.jsonl.gz"
PEOPLE = [(p, n) for n in ("singular", "plural") for p in ("first", "second", "third")]
SKIP = {"vos-form", "subjunctive", "imperative", "negative"}
REFLEXIVE = ("me", "te", "se", "nos", "os", "se")
HAVE = ("he", "has", "ha", "hemos", "habéis", "han")
PARTICIPLES = {"freír": "frito"}  # freído, which Wiktionary has first, is rare
TENSES = {"present": "present", "past": "preterite", "imperfect": "imperfect", "future": "future"}


def forms_of(entry: dict, tense: str) -> list[str]:
    """Six forms, or fewer if the entry has no table."""
    found = []
    for person, number in PEOPLE:
        want = {f"{person}-person", number, tense, "indicative"}
        for form in entry.get("forms", []):
            tags = set(form.get("tags", []))
            if form.get("source") == "conjugation" and want <= tags and not tags & SKIP:
                found.append(form["form"])  # later ones are reflexive or rare
                break
    return found


def participle(entry: dict) -> str:
    if entry["word"] in PARTICIPLES:
        return PARTICIPLES[entry["word"]]
    want = {"participle", "past", "masculine", "singular"}
    for form in entry.get("forms", []):
        if form.get("source") == "conjugation" and want <= set(form.get("tags", [])):
            return form["form"]
    return ""


def tenses_of(entry: dict) -> dict[str, list[str]]:
    tenses = {name: forms_of(entry, tag) for name, tag in TENSES.items()}
    if done := participle(entry):
        tenses["perfect"] = [f"{have} {done}" for have in HAVE]
    return tenses


def main() -> None:
    with (ROOT / "data/starter_words.tsv").open(encoding="utf-8") as f:
        verbs = [r["es"] for r in csv.DictReader(f, delimiter="\t") if r["pos"] == "verb"]
    verbs.remove("hay")  # a form of its own, without persons
    wanted = {v.removesuffix("se") for v in verbs}
    tables: dict[str, dict[str, list[str]]] = {}
    with gzip.open(EXTRACT, "rt", encoding="utf-8") as f:
        for line in f:
            if '"conjugation"' not in line:
                continue
            entry = json.loads(line)
            word = entry.get("word")
            if word in wanted and word not in tables and entry.get("pos") == "verb":
                tenses = tenses_of(entry)
                if len(tenses) == 5 and all(len(forms) == 6 for forms in tenses.values()):
                    tables[word] = tenses
    if missing := wanted - set(tables):
        sys.exit(f"no table for {sorted(missing)}")
    with (ROOT / "data/verb_forms.tsv").open("w", encoding="utf-8", newline="") as f:
        out = csv.writer(f, delimiter="\t", lineterminator="\n")
        out.writerow(["verb", "tense", "yo", "tu", "el", "nosotros", "vosotros", "ellos"])
        for v in verbs:
            for tense in ("present", "perfect", "past", "imperfect", "future"):
                forms = tables[v.removesuffix("se")][tense]
                if v.endswith("se"):
                    forms = [f"{me} {form}" for me, form in zip(REFLEXIVE, forms, strict=True)]
                out.writerow([v, tense, *forms])
    print(f"{len(verbs)} verbs written")


if __name__ == "__main__":
    main()
