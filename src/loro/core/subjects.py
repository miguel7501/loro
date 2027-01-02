"""Where yo, tú, nosotros or vosotros was left out in a sentence of the deck. The app shows them in
grey and the computer voice says them, at the user's request; recordings stay as they are."""

import re
from dataclasses import dataclass
from functools import cache

from loro.config import REPO_DATA


@dataclass(frozen=True)
class Subject:
    at: int  # in the sentence without it
    text: str  # with the space that belongs to it
    first: bool  # the next word loses its capital letter


class _Shown:
    on = True  # subject_pronouns in the settings


def show_subjects(on: bool) -> None:
    _Shown.on = on


def subject(es: str) -> Subject | None:
    return _load().get(es) if _Shown.on else None


def with_subject(es: str) -> str:
    return _put_in(es, subject(es))


def both_ways(es: str) -> list[str]:
    """The sentence, and with or without its subject: neither is ever a mistake."""
    left_out = _load().get(es)
    without = re.sub(
        r"^(¿?)(?:Yo|Tú|Nosotr[oa]s|Vosotr[oa]s) (\w)", lambda m: m[1] + m[2].upper(), es
    )
    return list(dict.fromkeys([es, _put_in(es, left_out), without]))


PEOPLE = {0: ("yo",), 1: ("tú",), 3: ("nosotros", "nosotras"), 4: ("vosotros", "vosotras")}
_ENDINGS = ((3, r"mos$"), (4, r"([áéí]|ste)is$"), (1, r"([aeá]s|ste)$"), (0, r"(o|oy)$"))
_QUESTION = re.compile(
    r"¿(?:(?:y|pero) )?(?:(?P<prep>a|con|de|desde|en|hacia|hasta|para|por|sin|sobre) )?"
    r"(?P<word>qué|quién(?:es)?|cómo|cuándo|a?dónde|cuál(?:es)?|cuánt[oa]s?)(?P<rest>(?: \w+)*) ?",
    re.IGNORECASE,
)
_HAVE = {"he", "has", "ha", "hemos", "habéis", "han"}
_NEXT_CLAUSE = {"que", "si", "cuando", "porque", "como", "donde", "mientras", "y", "o", "pero"}
_BEFORE_VERB = {"no", "me", "te", "se", "nos", "os", "lo", "la", "le", "los", "las", "les"}


def question_before(text: str) -> tuple[int, bool] | None:
    """If a question word with its preposition and noun is all that stands before the verb: where
    it ends, and whether it is por qué. In Spain the subject does not go between the two:
    ¿Qué estudias tú?, never ¿Qué tú estudias? Only por qué allows it, to stress the subject."""
    found = _QUESTION.search(text)
    if found is None or found.end() != len(text):
        return None
    if _NEXT_CLAUSE & set(found["rest"].lower().split()):
        return None
    reason = (found["prep"] or "").lower() == "por" and found["word"].lower() == "qué"
    return found.end("word"), reason


@dataclass(frozen=True)
class Early:
    """A subject between a question word and its verb."""

    es: str
    right: str  # with the subject after the verb
    small: bool  # hardly a mistake


def with_any_subject(es: str, de: str) -> list[str]:
    """A sentence of the user, which is not in the list, with each subject that fits a verb in it.
    Only for comparing with what was typed: some of them are odd. The German tells yo from él where
    the form is the same. The third person is left out, as it is unclear who is meant."""
    return [text for text, early in _with_subjects(es, de) if early is None]


def early_subjects(es: str, de: str) -> list[Early]:
    """The same with the subject where it is a mistake."""
    return [early for _, early in _with_subjects(es, de) if early]


def _with_subjects(es: str, de: str) -> list[tuple[str, Early | None]]:
    words = list(re.finditer(r"[^\W\d_]+", es))
    found: list[tuple[str, Early | None]] = []
    for number, word in enumerate(words):
        first = number
        while first and words[first - 1][0].lower() in _BEFORE_VERB:
            first -= 1
        if first and words[first - 1][0].lower() in {p for all_ in PEOPLE.values() for p in all_}:
            continue  # it is there already
        people = _people(word[0].lower())
        if people >= {0, 2} and not re.search(r"\b(ich|mich|mir)\b", de.lower()):
            people = people - {0}
        at = words[first].start()
        question = question_before(es[:at])
        for pronoun in (p for n in sorted(people) for p in PEOPLE.get(n, ())):
            begins = es[at].isupper()
            text = (pronoun.capitalize() if begins else pronoun) + " "
            whole = _put_in(es, Subject(at, text, begins))
            if question is None:
                found.append((whole, None))
                continue
            perfect = word[0].lower() in _HAVE and number + 1 < len(words)
            end = words[number + perfect].end()
            right = f"{es[:end]} {pronoun}{es[end:]}"
            start = es.rindex("¿", 0, at) + 1
            first_of_all = (
                f"{es[:start]}{pronoun.capitalize()} {es[start].lower()}{es[start + 1 :]}"
            )
            found += [(right, None), (first_of_all, None)]
            found.append((whole, Early(whole, right, question[1])))
    return found


def _people(form: str) -> set[int]:
    """Whose verb form this is. By its ending if the verb is not in the deck."""
    if known := _forms().get(form):
        return known
    return next(({n} for n, ending in _ENDINGS if re.search(ending, form)), set())


@cache
def _forms() -> dict[str, set[int]]:
    from loro.core.verbs import HAVE, PERFECT, load_verbs

    forms: dict[str, set[int]] = {form: {n} for n, form in enumerate(HAVE)}
    for verb in load_verbs(REPO_DATA).values():
        for table in (verb, *verb.others.values()):
            if table.tense != PERFECT and len(table.forms) == 6:
                for n, form in enumerate(table.forms):
                    forms.setdefault(form.split()[-1], set()).add(n)
    return forms


def _put_in(es: str, s: Subject | None) -> str:
    if s is None:
        return es
    rest = es[s.at :]
    return es[: s.at] + s.text + (rest[0].lower() + rest[1:] if s.first else rest)


@cache
def _load() -> dict[str, Subject]:
    lines = (REPO_DATA / "subjects.tsv").read_text(encoding="utf-8").splitlines()[1:]
    return dict(map(_read, lines))


def _read(line: str) -> tuple[str, Subject]:
    """The pronoun is in square brackets: "[Yo] tengo hambre.", "¿Qué quieres [tú]?" """
    found = re.fullmatch(r"(.*)\[(\w+)\](.*)", line)
    if found is None:
        raise ValueError(f"subjects.tsv: {line}")
    before, pronoun, after = found.groups()
    if before.endswith(" ") and not after.startswith(" "):  # at the end or before a comma
        return before[:-1] + after, Subject(len(before) - 1, f" {pronoun}", first=False)
    first = pronoun[0].isupper()
    rest = after.removeprefix(" ")
    es = before + (rest[0].upper() + rest[1:] if first else rest)
    return es, Subject(len(before), f"{pronoun} ", first)
