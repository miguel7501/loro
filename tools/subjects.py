"""Suggests yo, tú, nosotros or vosotros for the sentences that leave them out, for
data/subjects.tsv:  uv run python tools/subjects.py > new.tsv   Read them before they go there."""

import csv
import re
import tomllib

from loro.config import REPO_DATA
from loro.core.content import load_words
from loro.core.grammar import load_grammar

SUBJECTS = [
    "yo",
    "tú",
    "él",
    "ella",
    "usted",
    "nosotros",
    "nosotras",
    "vosotros",
    "vosotras",
    "ellos",
    "ellas",
    "ustedes",
]
PERSONS = {0: "yo", 1: "tú", 3: "nosotros", 4: "vosotros"}
BEFORE = {"no", "me", "te", "se", "nos", "os", "lo", "la", "los", "las", "le", "les"}
# Forms that are mostly other words, or other persons
OTHER = {
    "como",
    "cuenta",
    "uso",
    "vino",
    "para",
    "sobre",
    "nada",
    "entre",
    "corto",
    "limpio",
    "bajo",
}
OTHER |= {"hay", "había", "hubo", "habrá", "ha"}
ASKING = (
    r"(qué|quién|quiénes|cómo|cuándo|dónde|adónde|cuál|cuáles|cuánto|cuánta|cuántos|cuántas|por)"
)


GERMAN = {"yo": "ich mir mich", "tú": "du dir dich", "nosotros": "wir uns", "vosotros": "ihr euch"}


def sentences() -> dict[str, str]:
    """Spanish -> German"""
    words = load_words(REPO_DATA)
    found = {w.example.es: w.example.de for w in words}
    for name in ("verb", "tense", "pronoun", "studio"):
        with (REPO_DATA / f"{name}_sentences.tsv").open(encoding="utf-8", newline="") as file:
            for row in csv.DictReader(file, delimiter="\t"):
                found.setdefault(row["es"], row["de"])
    rules = tomllib.loads((REPO_DATA / "grammar.toml").read_text(encoding="utf-8"))
    for rule in rules.get("rules", rules.get("rule", [])):
        for es, de, _en in rule.get("examples", []):
            found.setdefault(es, de)
    return found


def persons() -> dict[str, set[int]]:
    verbs = {w.es: w.verb for w in load_words(REPO_DATA) if w.verb}
    found: dict[str, set[int]] = {}
    for verb in load_grammar(REPO_DATA, verbs).verbs.values():
        for table in (verb, *verb.others.values()):
            for person, form in enumerate(table.forms):
                *_, first = [w for w in form.split() if w not in BEFORE][:1] or [form]
                found.setdefault(first.lower(), set()).add(person)
    return found


def suggest(es: str, de: str, known: dict[str, set[int]]) -> str:
    """With the pronoun in square brackets, or nothing."""
    words = list(re.finditer(r"[^\W\d_]+", es))
    plain = [w[0].lower() for w in words]
    if set(plain) & set(SUBJECTS):
        return ""
    for i, word in enumerate(plain):
        who = known.get(word, set())
        if word in OTHER or len(who) != 1 or not who <= PERSONS.keys():
            continue
        if i and plain[i - 1] in ("el", "la", "un", "una", "mi", "tu", "su", "del", "al", "de"):
            continue
        pronoun = PERSONS[next(iter(who))]
        if not set(GERMAN[pronoun].split()) & set(re.findall(r"\w+", de.lower())):
            continue
        first = i
        while first and plain[first - 1] in BEFORE:
            first -= 1
        if re.search(rf"¿\W*(\w+ )?{ASKING}\b", es.lower()) and first:
            perfect = word in ("he", "has", "hemos", "habéis")
            at = words[i + perfect].end()
            return f"{es[:at]} [{pronoun}]{es[at:]}"
        at = words[first].start()
        rest = es[at:]
        if es[at].isupper():
            pronoun, rest = pronoun.capitalize(), rest[0].lower() + rest[1:]
        return f"{es[:at]}[{pronoun}] {rest}"
    return ""


if __name__ == "__main__":
    known = persons()
    print("es")
    for es, de in sentences().items():
        if found := suggest(es, de, known):
            print(found)
