"""Grammar rules, and exercises made from the example sentences of the verbs."""

import random
import re
import tomllib
from collections import Counter
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import astuple, dataclass, field, replace
from datetime import UTC, datetime
from itertools import chain
from pathlib import Path

from loro.core import srs
from loro.core.content import Phrase, Word
from loro.core.db import Database
from loro.core.grading import (
    ARTICLES,
    Grade,
    Result,
    by_word,
    classify,
    distance,
    grade,
    normalise,
)
from loro.core.language import later, read, tr
from loro.core.pronouns import (
    CLITICS,
    REVERSED,
    THIRD,
    load_pronoun_sentences,
    pronouns_in,
    wrong_pronoun,
)
from loro.core.rest import Resting
from loro.core.session import PRODUCE, SPACING, local_midnight, relaxed, to_blame
from loro.core.subjects import question_before
from loro.core.verbs import (
    PEOPLE,
    PERFECT,
    PRESENT,
    PRONOUNS,
    TENSES,
    Sentence,
    Verb,
    find_form,
    tense_name,
)
from loro.core.vocabulary import Lexicon, aim, judge_words, word_forms

GRAMMAR = "grammar"
GAP, SWAP, NEGATE, FUTURE, TRANSLATE = "gap", "swap", "negate", "future", "translate"
REPLACE, VERB, TENSE = "replace", "verb", "tense"
PERSONAL = "personal"  # with a before the object, or without
MATCH = "match"  # the article or adjective that goes with a noun
# Words that go with one tense -> what stands in the same sentence in the present
CUES = {
    "hoy": "todos los días",
    "esta mañana": "cada mañana",
    "esta semana": "cada semana",
    "este año": "cada año",
    "ayer": "hoy",
    "anoche": "esta noche",
    "la semana pasada": "esta semana",
    "el año pasado": "este año",
    "antes": "ahora",
    "mañana": "hoy",
    "la semana que viene": "esta semana",
    "el año que viene": "este año",
}
IR = ("voy", "vas", "va", "vamos", "vais", "van")
RULES_PER_DAY = 1
SETTLED = 8  # answers before a rule makes room for the next one
READY = 0.7  # and the share of the latest that must be right
FRESH = 0.75  # share of questions about a rule that is not settled yet
ADVERBS = {"hoy", "siempre", "nunca", "aquí"}  # may stand before a verb that has no subject
RECORDED_WEIGHT = 3  # sentences that a real person says come up more often
MEMORY = 12  # latest sentences that do not come up again


@dataclass(frozen=True)
class Rule:
    id: str
    title: str
    text: str
    examples: tuple[Phrase, ...]
    verbs: tuple[str, ...]
    people: tuple[int, ...]
    kinds: tuple[str, ...]
    table: tuple[str, ...]
    tenses: tuple[str, ...] = (PRESENT,)


@dataclass(frozen=True)
class Exercise:
    rule: Rule
    kind: str
    sentence: Sentence
    person: int
    task: str
    shown: str
    expected: str
    phrase: Phrase  # the whole right sentence, to hear and to practise
    accepted: tuple[str, ...] = ()  # besides the expected text
    hints: tuple[str, ...] = ()

    @property
    def translation(self) -> bool:
        return self.kind == TRANSLATE


@dataclass(frozen=True)
class Grammar:
    rules: tuple[Rule, ...]
    verbs: Mapping[str, Verb]
    words: Mapping[str, str]  # translations of words outside the deck
    forms: Mapping[str, str]  # irregular forms -> their deck word
    pronouns: Mapping[str, Sequence[Sentence]] = field(default_factory=dict)  # rule -> sentences
    same: tuple[tuple[tuple[str, ...], str], ...] = ()  # (verbs, pattern for the German)

    def same_in_german(self, exercise: Exercise, typed: str, *, strict: bool) -> str:
        """Another verb that was typed, if all else is right and the German sentence fits both."""
        s = exercise.sentence
        if exercise.kind != TRANSLATE:  # otherwise the verb is given
            return ""
        for verbs, german in self.same:
            if s.verb not in verbs or not re.search(german, s.phrase.de, re.IGNORECASE):
                continue
            for name in verbs:
                verb = self.verbs[name].of(s.tense) if name in self.verbs else None
                if name == s.verb or verb is None or len(verb.forms) != 6:
                    continue
                form = verb.forms[s.person]
                es, *also = (
                    _replace(replace(s, phrase=replace(s.phrase, es=text)), form)
                    for text in (s.phrase.es, *s.also)
                    if find_form(text, [s.form])
                )
                other = replace(
                    exercise,
                    sentence=replace(
                        s, verb=name, form=form, phrase=replace(s.phrase, es=es), also=tuple(also)
                    ),
                    expected=es,
                    accepted=tuple(also),
                )
                if check(other, typed, self.verbs, strict=strict).correct:
                    return name
        return ""

    def pool(self, rule: Rule) -> list[Sentence]:
        """All sentences for the exercises of a rule."""
        if rule.id in self.pronouns:
            return list(self.pronouns[rule.id])
        verbs = (self.verbs[v].of(t) for v in rule.verbs for t in rule.tenses)
        own = {s.rule for v in self.verbs.values() for t in _tables(v) for s in t.sentences}
        only = rule.id if rule.id in own else ""
        return [s for v in verbs if v for s in v.sentences if s.rule == only]

    def verb(self, sentence: Sentence) -> Verb | None:
        """In the tense of the sentence. None for me gusta, which is no verb in the deck."""
        verb = self.verbs.get(sentence.verb)
        return verb.of(sentence.tense) if verb else None

    def words_in(self, lexicon: Lexicon) -> dict[str, list[str]]:
        """Sentence -> its deck words, the verb first."""
        found = {}
        tables = [t for v in self.verbs.values() for t in _tables(v)]
        for s in chain(*(t.sentences for t in tables), *self.pronouns.values()):
            found[s.phrase.es] = _deck_words(s, lexicon)
        return found


def _deck_words(sentence: Sentence, lexicon: Lexicon) -> list[str]:
    words = [w.es for w in lexicon.words_in(_replace(sentence, " "))]
    return list(dict.fromkeys([sentence.verb, *words]))


def _tables(verb: Verb) -> tuple[Verb, ...]:
    return (verb, *verb.others.values())


def load_grammar(folder: Path, verbs: Mapping[str, Verb]) -> Grammar:
    raw = tomllib.loads((folder / "grammar.toml").read_text(encoding="utf-8"))
    texts = read("grammar.toml")  # in the language of the interface
    groups: dict[str, list[str]] = {}
    for v in verbs.values():
        if len(v.forms) == 6 and v.forms == v.regular:
            groups.setdefault(f"regular-{v.group}", []).append(v.infinitive)

    for tense in TENSES:
        for v in verbs.values():
            if (table := v.of(tense)) and table.sentences:
                kind = "regular" if table.is_regular else "irregular"
                groups.setdefault(f"{kind} {tense}", []).append(v.infinitive)
                groups.setdefault(f"all {tense}", []).append(v.infinitive)
    pronouns = load_pronoun_sentences(folder, verbs)
    own: dict[str, list[str]] = {}  # rules with sentences of their own -> verbs
    for s in chain(*(t.sentences for v in verbs.values() for t in _tables(v))):
        if s.rule:
            own.setdefault(s.rule, []).append(s.verb)

    def rule(r: dict) -> Rule:
        if r["id"] in pronouns:
            names = [s.verb for s in pronouns[r["id"]]]
        elif r["id"] in own:
            names = own[r["id"]]
        else:
            names = [v for name in r["verbs"] for v in groups.get(name, [name])]
        return Rule(
            id=r["id"],
            title=r["title"],
            text=r["text"].strip(),
            examples=tuple(Phrase(*e) for e in r["examples"]),
            verbs=tuple(dict.fromkeys(names)),
            people=tuple(r.get("people", range(6))),
            kinds=tuple(r["kinds"]),
            table=tuple(r["table"]),
            tenses=tuple(r.get("tenses", (PRESENT,))),
        )

    return Grammar(
        tuple(rule({**r, **texts.get(r["id"], {})}) for r in raw["rule"]),
        verbs,
        raw["words"],
        raw["forms"],
        pronouns,
        tuple((tuple(s["verbs"]), s["german"]) for s in raw["same_in_german"]),
    )


def _replace(sentence: Sentence, new: str) -> str:
    """The sentence with another text in place of the verb form."""
    es = sentence.phrase.es
    found = find_form(es, [sentence.form])
    assert found
    _, start, end = found
    if es[start].isupper():
        new = new[0].upper() + new[1:]
    return es[:start] + new + es[end:]


def _starts_with_verb(sentence: Sentence) -> bool:
    return sentence.phrase.es.lstrip("¿").lower().startswith(sentence.form)


def fits(rule: Rule, kind: str, sentence: Sentence) -> bool:
    """Can this sentence be used for this kind of exercise?"""
    if kind == REPLACE:
        return bool(sentence.source)
    if kind == MATCH:
        return bool(sentence.match)
    if kind == GAP and sentence.pronoun:
        return f"{sentence.pronoun} {sentence.form}" in sentence.phrase.es.lower()
    if kind == TENSE:
        return sentence.simple and _cue(sentence) is not None
    if kind == SWAP:
        return sentence.simple
    if sentence.person not in rule.people:
        return False
    if kind == NEGATE:
        return sentence.simple and _starts_with_verb(sentence)
    if kind == FUTURE:
        return sentence.simple and _starts_with_verb(sentence) and sentence.verb != "ir"
    if rule.id == "ir-a":  # its other verbs are only there for the future
        return sentence.verb == "ir"
    return True


def _cue(sentence: Sentence) -> tuple[str, str, str] | None:
    """(the word for the time, the one for the present, the sentence with the latter)"""
    es = sentence.phrase.es
    for cue in sorted(CUES, key=len, reverse=True):
        if found := re.search(rf"(?<!\w){cue}(?!\w)", es, re.IGNORECASE):
            now = CUES[cue]
            new = now[0].upper() + now[1:] if es[found.start()].isupper() else now
            return cue, now, es[: found.start()] + new + es[found.end() :]
    return None


def _pronoun_exercise(
    rule: Rule, kind: str, s: Sentence, hints: Sequence[str]
) -> tuple[str, str, str, tuple[str, ...], tuple[str, ...]]:
    """(task, shown, expected, also accepted, hints)"""
    es, gloss = s.phrase.es, s.phrase.gloss
    noun = f"   ({s.noun})" if s.noun else ""
    if kind == GAP:
        at = es.lower().index(f"{s.pronoun} {s.form}")
        shown = f"{es[:at]}___{es[at + len(s.pronoun) :]}{noun}\n{gloss}"
        short = [p for a in s.also if (p := pronouns_in(a, s.form, s.verb)) and p != s.pronoun]
        return tr("Fill in the pronoun"), shown, s.pronoun, (es, *s.also, *short), ()
    if kind == VERB:
        shown = f"{_replace(s, '___')}   ({s.verb.split()[-1]})\n{gloss}"
        return tr("Fill in the verb"), shown, s.form, (es, *s.also), ()
    if kind == REPLACE:
        note = tr("Now with a pronoun instead of {noun}", noun=s.noun)
        return tr("Use a pronoun"), f"{s.source}\n\n{note}\n{gloss}", es, s.also, ()
    shown = f"{s.phrase.de}{noun}\n{s.phrase.en}"
    return tr("Say it in Spanish"), shown, es, s.also, tuple(hints)


def make(
    rule: Rule,
    kind: str,
    sentence: Sentence,
    verb: Verb | None,
    rng: random.Random,
    hints: Sequence[str],
    present: Verb | None = None,
    to: int | None = None,
) -> Exercise:
    """The verb in the tense of the sentence, and in the present. To: change to this person."""
    if sentence.pronoun:
        task, shown, expected, also, hints = _pronoun_exercise(rule, kind, sentence, hints)
        return Exercise(
            *(rule, kind, sentence, sentence.person, task, shown, expected, sentence.phrase),
            accepted=also,
            hints=hints,
        )
    assert verb
    es, gloss = sentence.phrase.es, sentence.phrase.gloss
    person, phrase, accepted = sentence.person, sentence.phrase, sentence.also
    name = tr("ser or estar?") if rule.id == "ser-estar" else verb.infinitive
    tense = "" if sentence.tense == PRESENT else tense_name(sentence.tense)
    if len(rule.tenses) > 1:
        tense = tr(" or ").join(map(tense_name, rule.tenses)) + "?"
    if tense:
        name += f", {tense}"
    if kind == GAP:
        task, shown = tr("Fill the gap"), f"{_replace(sentence, '___')}   ({name})\n{gloss}"
        return Exercise(
            rule, kind, sentence, person, task, shown, sentence.form, phrase, (es, *accepted)
        )
    if kind == MATCH:
        task, shown = tr("Make it match"), f"{_gapped(sentence)}   ({sentence.shown})\n{gloss}"
        return Exercise(
            rule, kind, sentence, person, task, shown, sentence.match, phrase, (es, *accepted)
        )
    if kind == PERSONAL:
        task = tr("With a or without?")
        shown = f"{_without_a(sentence)}\n{gloss}\n\n{tr('Write the whole sentence.')}"
        return Exercise(rule, kind, sentence, person, task, shown, es, phrase, accepted)
    if kind == TRANSLATE:
        task, shown = tr("Say it in Spanish"), f"{sentence.phrase.de}\n{sentence.phrase.en}"
        if tense:
            shown += f"\n\n({tense})"
        return Exercise(
            rule, kind, sentence, person, task, shown, es, phrase, accepted, tuple(hints)
        )
    if kind == TENSE:
        cue, now, _ = _cue(sentence) or ("", "", "")
        assert present
        old = _replace(sentence, present.forms[person])
        shown = _cue(replace(sentence, phrase=replace(phrase, es=old)))
        assert shown
        note = tr("Now with: {cue}, not {now}", cue=cue, now=now)
        shown = f"{shown[2]}\n{gloss}\n\n{note} ({tense})"
        task = tr("Change the tense")
        return Exercise(rule, kind, sentence, person, task, shown, es, phrase, accepted)
    if kind == SWAP:
        if to is None:
            to = rng.choice([p for p in rule.people if p != sentence.person])
        person = to
        who = PRONOUNS[person][0]
        expected = _replace(sentence, verb.forms[person])
        task, change = tr("Change the person"), who
    elif kind == NEGATE:
        expected = _replace(sentence, f"no {sentence.form}")
        task, change = tr("Say the opposite"), "no"
    else:
        expected = _replace(sentence, f"{IR[person]} a {verb.infinitive}")
        task, change = tr("Put it in the future"), "ir a"
    note = tr("Now with: {change}", change=change)
    phrase = Phrase(expected, tr("with: {change}", change=change), tr("from: {es}", es=es))
    return Exercise(
        rule, kind, sentence, person, task, f"{es}\n{gloss}\n\n{note}", expected, phrase
    )


def _gapped(sentence: Sentence) -> str:
    """Without the word that has to match."""
    return re.sub(
        rf"(?<!\w){sentence.match}(?!\w)", "___", sentence.phrase.es, count=1, flags=re.IGNORECASE
    )


def _stem(word: str) -> str:
    return re.sub(r"(es|[aeo]?s?)$", "", word)


def _matches_not(exercise: Exercise, typed: str) -> str:
    """Another form of the word that has to match, if that was typed: bueno for buenas."""
    want = exercise.sentence.match
    if exercise.kind != MATCH:
        return ""
    for word in normalise(typed).split():
        article = want in ARTICLES and word in ARTICLES
        if word != want and (article or (want not in ARTICLES and _stem(word) == _stem(want))):
            return word
    return ""


def _why_match(exercise: Exercise, typed: str) -> str:
    if not _matches_not(exercise, typed):
        return ""
    s = exercise.sentence
    return tr(
        "{noun}: {kind}, so here it is {right}.",
        noun=s.noun[0].upper() + s.noun[1:],
        kind=tr({"el": THIRD["lo"]}.get(s.noun.split()[0]) or THIRD[s.noun.split()[0]]),
        right=s.match,
    )


def _object(text: str, form: str) -> tuple[str, str, str]:
    """(up to the verb, a or al or nothing, the object)"""
    found = find_form(text, [form])
    end = found[2] if found else len(text)
    rest = text[end:].lstrip()
    word, _, after = rest.partition(" ")
    return (text[:end], word, after) if word in ("a", "al") else (text[:end], "", rest)


def _without_a(sentence: Sentence) -> str:
    before, a, after = _object(sentence.phrase.es, sentence.form)
    return f"{before} ___ {'el ' if a == 'al' else ''}{after}"


def _personal_a(exercise: Exercise, typed: str) -> str:
    """What is wrong about the a before a person, if the lesson is about that."""
    if exercise.rule.id != "personal-a":
        return ""
    form = exercise.sentence.form
    _, want, _ = _object(normalise(exercise.sentence.phrase.es), form)
    text = normalise(typed)
    if find_form(text, [form]) is None:
        return ""
    _, got, after = _object(text, form)
    if want and not got:
        why = tr("This is a certain person or a pet, so a comes before it")
        return tr("{why}, and a + el is al.", why=why) if want == "al" else f"{why}."
    if got and not want:
        if exercise.sentence.verb == "tener":
            return tr("Tener takes no a, not even with people.")
        return tr("No a here: it is a thing, or nobody in particular.")
    if got == "a" and after.startswith("el "):
        return tr("A and el always become al.")
    return ""


def _verb_span(exercise: Exercise, text: str) -> tuple[int, int] | None:
    """Where the verb is, with a no before it."""
    form = re.escape(_verb_in(exercise))
    objects = rf"(?:(?:{'|'.join(CLITICS)}) )*"
    found = re.search(rf"(?<!\w)(no )?{objects}{form}(?!\w)", text, re.IGNORECASE)
    return found.span() if found else None


def _takes_pronoun(exercise: Exercise) -> bool:
    """Not if the sentence names someone else already: mi madre está enferma."""
    if exercise.sentence.verb in REVERSED:
        return False
    es = exercise.phrase.es
    before = es[: (_verb_span(exercise, es) or (0, 0))[0]]
    return exercise.person not in (2, 5) or set(word_forms(before)) <= ADVERBS


def _without_pronoun(exercise: Exercise, text: str) -> str:
    """Yo hablo is as right as hablo, but only with the pronoun that fits."""
    words = normalise(text).split()
    if _takes_pronoun(exercise):
        words = [w for w in words if w not in PRONOUNS[exercise.person]]
    return " ".join(words)


def early_subject(exercise: Exercise, typed: str) -> Grade | None:
    """The fitting pronoun between a question word and its verb: ¿Qué tú estudias? Only for answers
    that are right without it, see question_before()."""
    right, pronouns = _nearest(exercise, typed), PRONOUNS[exercise.person]
    words = normalise(typed).split()
    place = next((n for n, w in enumerate(words) if w in pronouns), None)
    span = _verb_span(exercise, right)
    if place is None or span is None or not _takes_pronoun(exercise):
        return None
    question = question_before(right[: span[0]])
    if question is None or set(pronouns) & set(word_forms(right)):
        return None
    asked = len(normalise(right[: question[0]]).split())
    verb = len(normalise(right[: span[1]]).split()) - len(_verb_in(exercise).split())
    return Grade(Result.SMALL_WORD, 2 if question[1] else 1) if asked <= place <= verb else None


@dataclass(frozen=True)
class _Place:
    """Of the pronoun that was typed, in words of the sentence without it."""

    at: int
    start: int  # of the verb, with no and the object pronouns
    end: int
    last: int  # the end of the sentence
    future: bool

    @property
    def fits(self) -> bool:
        """At the start, before or after the verb, or at the end: ¿Son ellos de aquí? is as right
        as ¿Son de aquí ellos?, but not ¿Son de ellos aquí?"""
        behind = {self.end, self.end + 2} if self.future else {self.end}  # voy a comer
        return self.at in {0, self.start, *behind, self.last}


def _place(exercise: Exercise, typed: str) -> _Place | None:
    """None if no fitting pronoun was typed, or if it is in the right answer anyway."""
    right, pronouns = _nearest(exercise, typed), PRONOUNS[exercise.person]
    span, words = _verb_span(exercise, right), normalise(typed).split()
    at = [n for n, w in enumerate(words) if w in pronouns]
    if len(at) != 1 or span is None or not _takes_pronoun(exercise):
        return None
    if set(pronouns) & set(word_forms(right)):
        return None
    start, end = (len(normalise(right[:n]).split()) for n in span)
    last = len(normalise(right).split())
    return _Place(at[0], start, end, last, exercise.kind == FUTURE)


def _misplaced(exercise: Exercise, typed: str) -> bool:
    place = _place(exercise, typed)
    return place is not None and not place.fits


def check(exercise: Exercise, typed: str, verbs: Mapping[str, Verb], *, strict: bool) -> Grade:
    got = _without_pronoun(exercise, typed)
    options = [exercise.expected, *exercise.accepted]
    grades = [grade(_without_pronoun(exercise, o), got, strict_accents=strict) for o in options]
    best = max(grades, key=lambda g: g.rating)
    if best.correct and not (best.result is Result.ACCENT and _other_form(exercise, typed, verbs)):
        if early := early_subject(exercise, typed):
            return early
        return Grade(Result.SMALL_WORD, 1) if _misplaced(exercise, typed) else best
    if _matches_not(exercise, typed):
        article = exercise.sentence.match in ARTICLES
        return Grade(Result.ARTICLE if article else Result.AGREEMENT, 1)
    if _personal_a(exercise, typed):  # one letter, but no spelling mistake
        return Grade(Result.SMALL_WORD, 1)
    if exercise.sentence.pronoun and wrong_pronoun(
        exercise.sentence, _verb_repaired(exercise, typed, verbs)
    ):
        return Grade(Result.SMALL_WORD, 1)
    if _reason(exercise, typed, verbs):
        return Grade(Result.FORM, 1)
    missing, extra = _word_changes(exercise, typed)
    if (missing or extra) and set(missing + extra) <= ARTICLES:
        return Grade(Result.ARTICLE, 1)
    right = _without_pronoun(exercise, _nearest(exercise, typed))
    return grade(right, got, strict_accents=strict)


def _verb_repaired(exercise: Exercise, typed: str, verbs: Mapping[str, Verb]) -> str:
    """With the verb spelled right, as its pronoun is found by it. Another form of it stays."""
    s, words = exercise.sentence, normalise(typed).split()
    if s.form in words or s.verb not in verbs:
        return typed
    verb = verbs[s.verb]
    forms = {f for t in (verb, *verb.others.values()) for f in t.forms}
    return " ".join(
        s.form if w not in forms and classify(s.form, w) is Result.SPELLING else w for w in words
    )


def _other_form(exercise: Exercise, typed: str, verbs: Mapping[str, Verb]) -> bool:
    """Hablo instead of habló is more than a missing accent."""
    if exercise.sentence.tense == PRESENT:
        return False
    verb = verbs[exercise.sentence.verb]
    forms = {f for t in (verb, *verb.others.values()) for f in t.forms}
    return any(find_form(normalise(typed), [f]) for f in forms - {_verb_in(exercise)})


def closest(exercise: Exercise, typed: str) -> str:
    """The right answer that is nearest to what was typed, for the comparison. A fitting pronoun
    is no mistake, so it appears here as well if it was typed."""
    right = _nearest(exercise, typed)
    words = normalise(typed).split()
    own = next((w for w in words if w in PRONOUNS[exercise.person]), "")
    span = _verb_span(exercise, right)
    if (
        not own
        or own in word_forms(right)
        or len(right.split()) == 1
        or span is None
        or not _takes_pronoun(exercise)
    ):
        return right
    at, end = span
    place = _place(exercise, typed)
    if place and place.at == place.last:
        text = right.rstrip("?!. ")
        return f"{text} {own}{right[len(text) :]}"
    if place and place.at == place.end:
        return f"{right[:end]} {own}{right[end:]}"
    if not set(word_forms(right[:at])) <= ADVERBS:  # a question word: the verb follows at once
        return f"{right[:end]} {own}{right[end:]}"
    if own == words[0]:
        at = len(right) - len(right.lstrip("¿¡"))
    if right[at].isupper():
        own = own[0].upper() + own[1:]
        right = right[:at] + right[at].lower() + right[at + 1 :]
    return f"{right[:at]}{own} {right[at:]}"


def other_orders(exercise: Exercise, typed: str) -> list[tuple[str, str]]:
    """A question with its subject after and before the verb, and how that sounds, without the
    order that was typed. Not with a question word, as that allows one order only."""
    right, pronouns = _nearest(exercise, typed), PRONOUNS[exercise.person]
    if exercise.kind == GAP and not right.startswith("¿"):  # only the gap was filled in
        right = exercise.phrase.es
    place, span = _place(exercise, typed), _verb_span(exercise, right)
    if span is None or right[: span[0]] != "¿" or exercise.kind == MATCH:
        return []
    if not _takes_pronoun(exercise) or set(pronouns) & set(word_forms(right)):
        return []
    own = next((w for w in normalise(typed).split() if w in pronouns), "")
    if own and (place is None or not place.fits):
        return []
    if not own and exercise.person in (2, 5) and exercise.kind != SWAP:
        return []  # él, ella, usted or a thing?
    own = own or pronouns[0]
    end = span[1]
    if exercise.kind == FUTURE and (whole := re.match(r" a \w+", right[end:])):
        end += whole.end()
    behind = (
        f"{right[:end]} {own}{right[end:]}",
        tr("The same, and the usual order of a question."),
    )
    before = (
        f"¿{own[0].upper()}{own[1:]} {right[1].lower()}{right[2:]}",
        tr("The same, but more as if you check what you assume, or are surprised."),
    )
    if place is None:
        return [behind, before]
    return [before] if place.at else [behind]


def _verb_in(exercise: Exercise) -> str:
    """The verb form in the right answer."""
    if exercise.kind == FUTURE:
        return IR[exercise.person]
    if exercise.kind == SWAP:
        before = exercise.sentence.phrase.es.lower().index(exercise.sentence.form)
        after = len(exercise.sentence.phrase.es) - before - len(exercise.sentence.form)
        return exercise.expected[before : len(exercise.expected) - after]
    return exercise.sentence.form


def _word_changes(exercise: Exercise, typed: str) -> tuple[list[str], list[str]]:
    """(missing words, words too many), if that is all that is wrong."""
    want = _without_pronoun(exercise, _nearest(exercise, typed)).split()
    got = _without_pronoun(exercise, typed).split()
    missing, extra = Counter(want) - Counter(got), Counter(got) - Counter(want)
    kept_want = [w for w in want if w not in missing]
    kept_got = [w for w in got if w not in extra]
    if (
        not got
        or kept_want != kept_got
        or (missing and extra and not (set(missing) | set(extra)) <= ARTICLES)
    ):
        return [], []
    return list(missing), list(extra)


def _nearest(exercise: Exercise, typed: str) -> str:
    whole = [exercise.expected, *exercise.accepted]
    if exercise.kind == GAP and len(typed.split()) <= len(exercise.expected.split()) + 1:
        whole = whole[:1]
    return min(whole, key=lambda text: distance(normalise(text), normalise(typed)))


def _reason(exercise: Exercise, typed: str, verbs: Mapping[str, Verb]) -> str:
    """Why the verb is wrong, or nothing if it is not about the verb."""
    text = normalise(typed)
    if not text:
        return ""
    s, person = exercise.sentence, exercise.person
    if s.pronoun:
        if why := wrong_pronoun(s, _verb_repaired(exercise, typed, verbs)):
            return why
        for forms in REVERSED.values():
            other = {forms[0]: forms[1], forms[1]: forms[0]}.get(s.form)
            if other and find_form(text, [other]):
                many = (
                    tr("several things")
                    if s.form == forms[1]
                    else tr("one thing, or something to do")
                )
                return tr(
                    "The verb goes with the thing, not with the person. Here: {many}, {form}.",
                    many=many,
                    form=s.form,
                )
        if s.verb not in verbs or s.form not in verbs[s.verb].forms:
            return ""
    verb = verbs[s.verb].of(s.tense)
    if verb is None or len(verb.forms) == 1:
        return ""
    right, who = verb.forms[person], PEOPLE[person][0]

    def has(form: str) -> bool:
        return find_form(text, [form]) is not None

    if exercise.kind == FUTURE:
        right = IR[person]
        if not re.search(r"\b(voy|vas|va|vamos|vais|van) a\b", text):
            return tr(
                "The future needs a form of ir, then a, then the infinitive: {right} a ",
                right=right,
            ) + (f"{verb.infinitive}.")
        if not has(right):
            return tr(
                "The form of ir has to match the person. For {who} it is {right}.",
                who=who,
                right=right,
            )
        if not has(verb.infinitive):
            return tr(
                "Only ir changes. The second verb stays {infinitive}.", infinitive=verb.infinitive
            )
        return ""
    if has(right):
        if "no" in normalise(exercise.expected).split() and not has(f"no {right}"):
            return tr("No goes directly before the verb: no {right}.", right=right)
        return ""
    if verb.infinitive in ("ser", "estar"):
        other = verbs["estar" if verb.infinitive == "ser" else "ser"].of(s.tense)
        if other and any(has(f) for f in other.forms):
            why = (
                tr("This says what something is, so it takes ser")
                if verb.infinitive == "ser"
                else tr("This says where something is or what state it is in, so it takes estar")
            )
            return f"{why}: {right}."
    for number, form in enumerate(verb.forms):
        if has(form):
            return tr(
                "{form} goes with {whose}. For {who} it is {right}.",
                form=form,
                whose=PEOPLE[number][0],
                who=who,
                right=right,
            )
    present = verbs[s.verb]
    for tense in TENSES:
        table = present.of(tense)
        if table and table is not verb and (form := next(filter(has, table.forms), "")):
            return tr(
                "{form} is the {other}. This is the {tense}: {right}.",
                form=form,
                other=tense_name(tense),
                tense=tense_name(s.tense),
                right=right,
            )
    if has(verb.infinitive):
        return tr(
            "{infinitive} is the basic form. For {who} it is {right}.",
            infinitive=verb.infinitive,
            who=who,
            right=right,
        )
    if verb.reflexive and has(verb.bare[person]):
        return tr("The little word before the verb is missing or wrong: {right}.", right=right)
    if s.tense == PERFECT:
        have, _, done = verb.bare[person].partition(" ")
        if has(done):
            return tr(
                "For {who} it is {have} before {done}: {right}.",
                who=who,
                have=have,
                done=done,
                right=right,
            )
        if has(have):
            return tr(
                "After {have} comes the participle, {done}: {right}.",
                have=have,
                done=done,
                right=right,
            )
    if verb.bare[person] != verb.regular[person] and has(verb.regular[person]):
        return tr(
            "That would be the regular form, but this one is irregular: {right}.", right=right
        )
    if s.tense == PRESENT and verb.change and person in (3, 4):
        old, new = verb.change
        ending = verb.regular[person][len(verb.stem) :]
        changed = verb.bare[5][: -len(verb.regular[5][len(verb.stem) :])]
        if has(changed + ending):
            return tr(
                "With {who} the {old} does not become {new}, since the stress moves on: {right}.",
                who=who,
                old=old,
                new=new,
                right=right,
            )
    if any(has(f) for f in verb.regular):
        return tr(
            "The person or the vowel does not fit. For {who} it is {right}.", who=who, right=right
        )
    return ""


def reason(exercise: Exercise, typed: str, verbs: Mapping[str, Verb]) -> str:
    """What is wrong, in words, if that can be told."""
    if (
        why := _why_match(exercise, typed)
        or _personal_a(exercise, typed)
        or _reason(exercise, typed, verbs)
    ):
        return why
    if _misplaced(exercise, typed) and check(exercise, typed, verbs, strict=False).result is (
        Result.SMALL_WORD
    ):
        return tr(
            "The subject goes right before or after the verb: {right}",
            right=closest(exercise, typed),
        )
    missing, extra = _word_changes(exercise, typed)
    if missing and extra:
        return tr(
            "The article should be {missing}, not {extra}.",
            missing=", ".join(missing),
            extra=", ".join(extra),
        )
    if missing:
        return tr("The verb is right. Missing: {missing}.", missing=", ".join(missing))
    if extra:
        return tr("The verb is right. Too much: {extra}.", extra=", ".join(extra))
    return ""


@dataclass(frozen=True)
class Lesson:
    rule: Rule


@dataclass(frozen=True)
class Aim:
    """What went wrong: a form of a verb, or something that a rule is about."""

    es: str  # the verb
    tense: str = PRESENT
    person: int = -1  # any
    rule: str = ""


class GrammarSession:
    """Lessons and exercises, endless. Every answer is saved at once."""

    def __init__(
        self,
        db: Database,
        grammar: Grammar,
        words: Sequence[Word],
        *,
        rule: str = "",
        only: Sequence[int] = (),
        aims: Sequence[Aim] = (),
        strict_accents: bool = False,
        recorded: Callable[[], set[str]] = set,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        rng: random.Random | None = None,
    ) -> None:
        """With a rule, only that one. With only, just the sentences of these verbs (items).
        With aims, exercises about just these, until each was right."""
        self._aims = list(aims) if aims else None
        self._words = {w.es: w for w in words}
        self._recorded = recorded  # texts that a real person says
        self._db, self.grammar, self._strict = db, grammar, strict_accents
        self._clock, self._rng = clock, rng or random.Random()
        self._ids = db.item_ids()
        self._rule = next((r for r in grammar.rules if r.id == rule), None)
        self._only = {es for es, item_id in self._ids.items() if item_id in set(only)}
        self._resting = Resting(db)
        self._bonus = 0
        self._lexicon = Lexicon(words, grammar.forms)

    @property
    def started(self) -> list[Rule]:
        """The latest one last."""
        rules = {r.id: r for r in self.grammar.rules}
        return [rules[i] for i in self._db.rules() if i in rules]

    empty = later("All done.")
    saved: tuple[int, ...] = ()  # the mistakes in the last answer
    instead = ""  # another verb in it that is the same in German
    late_subject = ""  # the right order, if the subject was too early in the last answer

    def new_words(self, exercise: Exercise) -> list[Word]:
        """Words of the sentence that the user has no card for. Once it is answered, they come
        before other new words, see Study.met_words()."""
        started = self._db.started_words()
        words = _deck_words(exercise.sentence, self._lexicon)
        return [self._words[es] for es in words if es not in started and es in self._words]

    @property
    def todo(self) -> Sequence[Aim]:
        return self._aims or ()

    def _next_aim(self) -> Aim:
        assert self._aims
        for avoid in relaxed(self._db.recent_items(SPACING)):
            if found := next((a for a in self._aims if self._ids[a.es] not in avoid), None):
                return found
        return self._aims[0]

    def _aimed(self, aim: Aim) -> Exercise:
        rules = [*self.started, *self.grammar.rules]
        if aim.rule and (rule := next((r for r in rules if r.id == aim.rule), None)):
            return self._exercise(rule, {aim.es})
        table = self.grammar.verbs[aim.es].of(aim.tense)
        assert table
        person = aim.person if aim.person >= 0 else self._rng.randrange(len(table.forms))
        fitting = [r for r in rules if aim.es in r.verbs and aim.tense in r.tenses]
        rule = next(iter(fitting), self.grammar.rules[0])
        options = [(GAP, s) for s in table.sentences if s.person == person and not s.rule]
        options += [
            (SWAP, s) for s in table.sentences if s.simple and s.person != person and not s.rule
        ]
        latest = self._db.last_sentences(MEMORY)
        options = [o for o in options if o[1].phrase.es not in latest] or options
        kind, sentence = self._rng.choice(options) if options else (GAP, self._bare(table, person))
        hints = self._hints(sentence, self._db.started_words())
        return make(rule, kind, sentence, table, self._rng, hints, to=person)

    def _bare(self, table: Verb, person: int) -> Sentence:
        """For a verb without sentences: only who, and the form."""
        who, form, word = PRONOUNS[person][0], table.forms[person], self._words[table.infinitive]
        phrase = Phrase(f"{who[0].upper()}{who[1:]} {form}.", f"{who}: {word.de}", word.en)
        return Sentence(table.infinitive, form, person, phrase, simple=False, tense=table.tense)

    def progress(self) -> str:
        if self._aims is not None:
            return tr("{todo} to go", todo=len(self._aims))
        return tr(
            "{started} of {rules} rules", started=len(self.started), rules=len(self.grammar.rules)
        )

    def more_rules(self) -> bool:
        """Ask for the next rule now. False if there is none left."""
        if self._aims is not None:
            return False
        self._bonus = 1
        return self._next_rule() is not None

    def _next_rule(self) -> Rule | None:
        ids = self._db.rules()
        return next((r for r in self.grammar.rules if r.id not in ids), None)

    def _ready(self) -> bool:
        """Time for a new rule? One a day, and only once the latest one has settled."""
        if self._bonus:
            return True
        started = self.started
        if not started:
            return True
        today = self._db.rules_started_since(local_midnight(self._clock()))
        latest = self._db.rule_results(started[-1].id, SETTLED)
        settled = len(latest) >= SETTLED and sum(latest) >= READY * len(latest)
        return today < RULES_PER_DAY and settled

    def next(self) -> Lesson | Exercise | None:
        if self._aims is not None:
            if not self._aims:
                return None
            self._aim = self._next_aim()
            return self._aimed(self._aim)
        if self._rule:
            if self._rule.id not in self._db.rules():
                return Lesson(self._rule)
            return self._exercise(self._rule)
        if self._only:
            fitting = [r for r in self.started or self.grammar.rules if self._only & set(r.verbs)]
            return self._exercise(self._rng.choice(fitting or list(self.grammar.rules)))
        if self._ready() and (new := self._next_rule()):
            return Lesson(new)
        return self._exercise(self._pick_rule())

    def noted(self, step: Lesson | Exercise) -> dict:
        """To show it again later, see again()."""
        if isinstance(step, Lesson):
            return {"lesson": step.rule.id}
        s = step.sentence
        noted = {"rule": step.rule.id, "kind": step.kind, "person": step.person}
        noted |= {"verb": s.verb, "tense": s.tense, "es": s.phrase.es}
        return noted | ({"aim": list(astuple(self._aim))} if self._aims else {})

    def again(self, noted: Mapping) -> Lesson | Exercise | None:
        """None if there is no such exercise any more."""
        rules = {r.id: r for r in self.grammar.rules}
        if "lesson" in noted:
            rule = rules.get(noted["lesson"])
            return Lesson(rule) if rule and rule.id not in self._db.rules() else None
        rule = rules.get(noted.get("rule", ""))
        if rule is None:
            return None
        if self._aims is not None:
            aim = Aim(*noted.get("aim", [""]))
            if aim not in self._aims:
                return None
            self._aim = aim
        verb = self.grammar.verbs.get(noted["verb"])
        table = verb.of(noted["tense"]) if verb else None
        options = [*self.grammar.pool(rule), *(table.sentences if table else ())]
        if self._aims and table:
            options.append(self._bare(table, noted["person"]))
        sentence = next(
            (s for s in options if s.phrase.es == noted["es"] and s.verb == noted["verb"]), None
        )
        if sentence is None or not (sentence.pronoun or table):
            return None
        hints = self._hints(sentence, self._db.started_words())
        kind, person = noted["kind"], noted["person"]
        return make(rule, kind, sentence, table, self._rng, hints, verb, to=person)

    def learned(self, lesson: Lesson) -> None:
        """The lesson was read. Its exercises start now."""
        now = self._clock()
        self._db.add_rule(lesson.rule.id, now, srs.new_card(now).state_json)
        self._bonus = 0

    def _pick_rule(self) -> Rule:
        started = self.started
        newest = started[-1]
        settled = len(self._db.rule_results(newest.id, SETTLED)) >= SETTLED
        if len(started) == 1 or (not settled and self._rng.random() < FRESH):
            return newest
        due = self._db.rules_due(self._clock())
        last = self._db.last_rule()
        if waiting := [r for r in started if r.id in due and r.id != last]:
            return min(waiting, key=lambda r: due[r.id])
        weights = [
            1 + 2 * self._db.rule_results(r.id, SETTLED).count(False) + 2 * (r == newest)
            for r in started
        ]
        return self._rng.choices(started, weights)[0]

    def _exercise(self, rule: Rule, only: Collection[str] = ()) -> Exercise:
        only = only or self._only
        right = sum(self._db.rule_results(rule.id, 1000))
        easy = rule.kinds[0]
        kinds = {0: [easy], 1: [easy], 2: [k for k in rule.kinds if k != TRANSLATE]}
        kind = self._rng.choice(kinds.get(right // 2, rule.kinds))
        recent, known = self._db.last_sentences(MEMORY), self._db.started_words()
        wrong, recorded = self._db.wrong_sentences(rule.id), self._recorded()
        pool = [
            s
            for s in self.grammar.pool(rule)
            if fits(rule, kind, s) and (not only or s.verb in only)
        ]
        if not pool:  # a single verb may have no sentence for this kind
            kind = TRANSLATE if rule.id in self.grammar.pronouns else GAP
            every = self.grammar.pool(rule)
            pool = [s for s in every if not only or s.verb in only] or every
        fresh = [s for s in pool if s.phrase.es not in recent] or pool
        # Not a verb that was just asked, here or in Review, unless the rule has no other
        for avoid in relaxed(self._db.recent_items(SPACING)):
            if spaced := [s for s in fresh if self._ids[s.verb] not in avoid]:
                fresh = spaced
                break
        resting = self._resting.items(self._clock().astimezone().date())
        trouble = {m.es for m in self._db.mistakes() if m.category == Result.FORM and not m.fixed}
        weights = [
            (3 if s.verb in trouble else 1)
            * (4 if s.verb in known and self._ids[s.verb] not in resting else 1)
            * (3 if s.phrase.es in wrong else 1)
            * (RECORDED_WEIGHT if s.phrase.es in recorded and kind in (GAP, TRANSLATE) else 1)
            for s in fresh
        ]
        sentence = self._rng.choices(fresh, weights)[0]
        verb = self.grammar.verb(sentence)
        present = self.grammar.verbs.get(sentence.verb)
        return make(rule, kind, sentence, verb, self._rng, self._hints(sentence, known), present)

    def _hints(self, sentence: Sentence, known: set[str]) -> list[str]:
        """Translations of the words that the user has not started yet."""
        hints = []
        form = rf"(?<!\w){re.escape(sentence.form)}(?!\w)"
        text = re.sub(form, " ", sentence.phrase.es.lower(), count=1)
        if sentence.verb not in known:
            hints.append(sentence.verb)
        for token in word_forms(text):
            if sentence.pronoun and token in CLITICS:
                continue  # that is what the exercise asks for
            if word := next(iter(self._lexicon.words_in(token)), None):
                if word.es not in known:
                    asked = sentence.match in ARTICLES and word.es.startswith(("el ", "la "))
                    es = word.es.split(" ", 1)[1] if asked else word.es  # or it tells the answer
                    hints.append(f"{es} = {word.de}")
            elif token in self.grammar.words:
                hints.append(f"{token} = {self.grammar.words[token]}")
        return list(dict.fromkeys(hints))

    def _judge(self, exercise: Exercise, typed: str, result: Grade) -> dict[str, Result]:
        """Deck word -> how it was typed. The verb is always among them."""
        verb = exercise.sentence.verb
        if exercise.kind == MATCH:  # the verb was given
            return {self._matching(exercise.sentence): result.result}
        if self.late_subject:
            words = {verb: Result.EXACT}
        elif result.correct or not typed.strip():
            words = {verb: result.result}
        else:
            words = {verb: Result.EXACT}
            form = {f: verb for f in word_forms(_verb_in(exercise))}
            if exercise.kind == FUTURE:
                form = {f: "ir" for f in form}
            right = closest(exercise, typed)
            words |= judge_words(right, typed, self._lexicon, form)
            if result.result is Result.FORM or all(r is Result.EXACT for r in words.values()):
                words[verb] = result.result
            if result.result is Result.SMALL_WORD:
                own = words[verb] in (Result.SPELLING, Result.FORM)
                slip = words[verb] if own else Result.EXACT
                words = {verb: slip}  # none of the other words was wrong
        if exercise.kind != TRANSLATE:  # the other words were given, so only copied
            return {es: r for es, r in words.items() if es == verb or r is not Result.EXACT}
        return words

    def _matching(self, s: Sentence) -> str:
        """The deck word that is asked for: the adjective, or the noun if it is about its article."""
        name = s.noun if s.match in ARTICLES else s.shown
        word = self._lexicon.named(name) or next(
            iter(self._lexicon.words_in(name.split()[-1])), None
        )
        return word.es if word else s.verb

    def answer(self, exercise: Exercise, typed: str, duration_ms: int) -> Grade:
        """Grade and save it."""
        saved: list[int] = []
        now = self._clock()
        result = check(exercise, typed, self.grammar.verbs, strict=self._strict)
        self.instead = ""
        if not result.correct:
            self.instead = self.grammar.same_in_german(exercise, typed, strict=self._strict)
            result = Grade(Result.SYNONYM, 2) if self.instead else result
        # Nothing else is wrong then: other mistakes are told first
        plain = _without_pronoun(exercise, typed)
        early = (
            result.result is Result.SMALL_WORD
            and early_subject(exercise, typed)
            and check(exercise, plain, self.grammar.verbs, strict=self._strict).correct
        )
        self.late_subject = closest(exercise, typed) if early else ""
        item_id = self._ids[exercise.sentence.verb]
        with self._db.transaction():
            state, due = self._db.rule_card(exercise.rule.id) or (None, now)
            if state and (due <= now or not result.correct):  # otherwise it is extra practice
                card = srs.review(state, 3 if result.correct else 1, now)
                self._db.update_rule(exercise.rule.id, card.state_json, card.due)
            self._db.add_rule_answer(
                now,
                exercise.rule.id,
                item_id,
                exercise.kind,
                exercise.sentence.phrase.es,
                typed,
                result.correct,
                duration_ms,
            )
            words = self._judge(exercise, typed, result)
            self._db.add_word_results(
                now,
                {
                    self._ids[es]: r is Result.EXACT
                    for es, r in words.items()
                    if es in self._ids and (r is Result.EXACT or not r.word_known)
                },
            )
            if result.result is not Result.EXACT and typed.strip():
                right = closest(exercise, typed)
                started = self._db.started_words() - self._db.refused_words()
                if result.result is Result.SMALL_WORD:
                    about = {"rule": exercise.rule.id}
                    saved.append(
                        self._db.add_error(
                            now, GRAMMAR, Result.SMALL_WORD, item_id, right, typed, about
                        )
                    )
                for es, category in to_blame(words, exercise.sentence.verb, result.result, False):
                    if es == exercise.sentence.verb:
                        detail = {"tense": exercise.sentence.tense, "person": exercise.person}
                        if category is not Result.FORM or exercise.kind == FUTURE:
                            detail = {}
                        saved.append(
                            self._db.add_error(
                                now, GRAMMAR, category, item_id, right, typed, detail
                            )
                        )
                    elif es in started:  # a mistake like in any other translation
                        word = self._words.get(es)
                        detail = (
                            aim(word.verb, right)
                            if category is Result.FORM and word and word.verb
                            else {}
                        )
                        number = self._db.add_error(
                            now, PRODUCE, category, self._ids[es], right, typed, detail
                        )
                        saved.append(number)
        self.saved = tuple(saved)
        if self._aims:
            self._aims.remove(self._aim)
            if not result.correct:
                self._aims.append(self._aim)
        rule = [result.result] if result.result is Result.SMALL_WORD else []
        return by_word(result, [*words.values(), *rule])
