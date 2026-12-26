"""Object pronouns: the sentences for their exercises, and what is wrong with an answer."""

import csv
import re
from collections.abc import Mapping
from pathlib import Path

from loro.core.content import Phrase
from loro.core.grading import normalise
from loro.core.verbs import PRESENT, Sentence, Verb, find_form

CLITICS = ("me", "te", "se", "nos", "os", "lo", "la", "los", "las", "le", "les")
_ONE = "|".join(sorted(CLITICS, key=len, reverse=True))
HELPERS = ("ir", "poder", "querer", "tener")  # verbs that may stand before the one with the pronoun
# Verbs like gustar: deck entry -> (form for one thing, form for several)
REVERSED = {"me gusta": ("gusta", "gustan"), "me duele": ("duele", "duelen")}
THIRD = {
    "lo": "masculine, one thing",
    "la": "feminine, one thing",
    "los": "masculine, several",
    "las": "feminine, several",
}
PERSONS = {
    "me": "mich and mir",
    "te": "dich and dir",
    "nos": "uns",
    "os": "euch",
    "le": "ihm, ihr and Ihnen (one person)",
    "les": "ihnen (several people)",
}


def pronouns_in(text: str, form: str, infinitive: str) -> str:
    """Those before the verb form, or at the end of the infinitive. "" if there are none."""
    text = normalise(text)
    before = re.search(rf"(?<!\w)((?:(?:{_ONE}) )+){re.escape(form)}(?!\w)", text)
    if before:
        return before[1].strip()
    attached = re.search(rf"(?<!\w){re.escape(infinitive)}((?:{_ONE})+)(?!\w)", text)
    return " ".join(re.findall(_ONE, attached[1])) if attached else ""


def load_pronoun_sentences(folder: Path, verbs: Mapping[str, Verb]) -> dict[str, list[Sentence]]:
    """Rule -> its sentences."""
    rules: dict[str, list[Sentence]] = {}
    path = folder / "pronoun_sentences.tsv"
    with path.open(encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f, delimiter="\t", quoting=csv.QUOTE_NONE))
    for r in rows:
        es, name = r["es"], r["verb"]
        if name in REVERSED:
            one, several = REVERSED[name]
            found = [(form, person) for form, person in ((one, 2), (several, 5))]
            form, person = next(x for x in found if find_form(es, [x[0]]))
        else:
            options = [verbs[v] for v in dict.fromkeys([name, *HELPERS])]
            verb, at = next((v, f) for v in options if (f := find_form(es, v.forms)))
            form, person = verb.forms[at[0]], at[0]
        pronoun = pronouns_in(es, form, name)
        if not pronoun:
            raise ValueError(f"no pronoun in {es!r}")
        # La carta is der Brief here, not die Karte. Without that, ihn looks like a mistake.
        german = f"{r['de']} ({r['noun_de']})" if r["noun_de"] else r["de"]
        rules.setdefault(r["rule"], []).append(
            Sentence(
                verb=name,
                form=form,
                person=person,
                phrase=Phrase(es, german, r["en"]),
                simple=False,
                also=(r["also"],) if r["also"] else (),
                tense=PRESENT,
                pronoun=pronoun,
                noun=r["noun"],
                source=r["from"],
            )
        )
    return rules


def wrong_pronoun(sentence: Sentence, typed: str) -> str:
    """What is wrong with the pronoun or its place, or nothing if it is something else."""
    s, text = sentence, normalise(typed)
    words, want = text.split(), s.pronoun
    if not words:
        return ""
    if all(w in CLITICS for w in words):
        got = text
    else:
        got = pronouns_in(text, s.form, s.verb)
    if got == want:
        return ""
    if got:
        return _why(s, got)
    form = re.escape(s.form)
    if s.form not in words:
        return ""  # the verb is wrong
    if re.search(rf"(?<!\w)(?:{_ONE}) {re.escape(s.verb)}(?!\w)", text):
        return (
            f"The pronoun can not stand between the two verbs: {want} {s.form}, or at the end "
            f"of {s.verb}."
        )
    if re.search(rf"(?<!\w){form} {want}(?!\w)", text):
        return f"The pronoun goes before the verb: {want} {s.form}."
    if s.noun and s.noun.split()[-1].lower() in words:
        return f"{want} takes the place of {s.noun}, so {s.noun} goes."
    if re.search(rf"(?<!\w)[eé]l {form}(?!\w)", text):
        return f"El means the, as in el profesor. Before the verb it is {want}."
    return f"The pronoun is missing: {want}."


def _why(s: Sentence, got: str) -> str:
    want, noun = s.pronoun.split(), s.noun or "the thing"
    typed = got.split()
    if len(want) == 2:
        if typed == want[::-1]:
            return f"The person comes first, then the thing: {s.pronoun}."
        if want[0] == "se" and typed[0] in ("le", "les"):
            return f"Before lo, la, los and las, le and les become se: {s.pronoun}."
        if len(typed) == 1:
            return f"Two pronouns are needed, the person and the thing: {s.pronoun}."
        if typed[0] == want[0]:
            return f"{want[1]} is right for {noun} ({THIRD[want[1]]}): {s.pronoun}."
    wrong, right = typed[0], want[0]
    if len(typed) > len(want):
        return f"Only one pronoun is needed: {s.pronoun}."
    if right in THIRD:
        if wrong in ("le", "les"):
            return f"Le and les are for someone who gets something. For {noun} it is {right}."
        return f"{right} is right for {noun} ({THIRD[right]})."
    if right in ("le", "les") and wrong in THIRD:
        return f"This is about who gets or hears something, so it is {right}, not {wrong}."
    if right in PERSONS:
        other = f" {wrong.capitalize()} means {PERSONS[wrong]}." if wrong in PERSONS else ""
        return f"It is {right}, which means {PERSONS[right]}.{other}"
    return f"It should be {s.pronoun}."
