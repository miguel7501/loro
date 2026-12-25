"""Grammar rules, and exercises made from the example sentences of the verbs."""

import random
import re
import tomllib
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from loro.core import srs
from loro.core.content import Phrase, Word
from loro.core.db import Database
from loro.core.grading import ARTICLES, Grade, Result, distance, grade, normalise
from loro.core.rest import Resting
from loro.core.session import PRODUCE, SPACING, local_midnight, relaxed, to_blame
from loro.core.verbs import PEOPLE, PRONOUNS, Sentence, Verb, find_form
from loro.core.vocabulary import Lexicon, judge_words, word_forms

GRAMMAR = "grammar"
GAP, SWAP, NEGATE, FUTURE, TRANSLATE = "gap", "swap", "negate", "future", "translate"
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

    def words_in(self, lexicon: Lexicon) -> dict[str, list[str]]:
        """Sentence -> its deck words, the verb first."""
        found = {}
        for verb in self.verbs.values():
            for s in verb.sentences:
                rest = _replace(s, " ")
                words = [w.es for w in lexicon.words_in(rest)]
                found[s.phrase.es] = list(dict.fromkeys([verb.infinitive, *words]))
        return found


def load_grammar(folder: Path, verbs: Mapping[str, Verb]) -> Grammar:
    raw = tomllib.loads((folder / "grammar.toml").read_text(encoding="utf-8"))
    groups: dict[str, list[str]] = {}
    for v in verbs.values():
        if len(v.forms) == 6 and v.forms == v.regular:
            groups.setdefault(f"regular-{v.group}", []).append(v.infinitive)

    def rule(r: dict) -> Rule:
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
        )

    return Grammar(tuple(rule(r) for r in raw["rule"]), verbs, raw["words"], raw["forms"])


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


def make(
    rule: Rule, kind: str, sentence: Sentence, verb: Verb, rng: random.Random, hints: Sequence[str]
) -> Exercise:
    es, gloss = sentence.phrase.es, sentence.phrase.gloss
    person, phrase, accepted = sentence.person, sentence.phrase, sentence.also
    name = "ser or estar?" if rule.id == "ser-estar" else verb.infinitive
    if kind == GAP:
        task, shown = "Fill the gap", f"{_replace(sentence, '___')}   ({name})\n{gloss}"
        return Exercise(
            rule, kind, sentence, person, task, shown, sentence.form, phrase, (es, *accepted)
        )
    if kind == TRANSLATE:
        task, shown = "Say it in Spanish", f"{sentence.phrase.de}\n{sentence.phrase.en}"
        return Exercise(
            rule, kind, sentence, person, task, shown, es, phrase, accepted, tuple(hints)
        )
    if kind == SWAP:
        person = rng.choice([p for p in rule.people if p != sentence.person])
        who = PRONOUNS[person][0]
        expected = _replace(sentence, verb.forms[person])
        task, note = "Change the person", f"Now with: {who}"
    elif kind == NEGATE:
        expected = _replace(sentence, f"no {sentence.form}")
        task, note = "Say the opposite", "Now with: no"
    else:
        expected = _replace(sentence, f"{IR[person]} a {verb.infinitive}")
        task, note = "Put it in the future", "Now with: ir a"
    phrase = Phrase(expected, note.removeprefix("Now "), f"from: {es}")
    return Exercise(
        rule, kind, sentence, person, task, f"{es}\n{gloss}\n\n{note}", expected, phrase
    )


def _verb_span(exercise: Exercise, text: str) -> tuple[int, int] | None:
    """Where the verb is, with a no before it."""
    form = re.escape(_verb_in(exercise))
    found = re.search(rf"(?<!\w)(no )?{form}(?!\w)", text, re.IGNORECASE)
    return found.span() if found else None


def _takes_pronoun(exercise: Exercise) -> bool:
    """Not if the sentence names someone else already: mi madre está enferma."""
    es = exercise.phrase.es
    before = es[: (_verb_span(exercise, es) or (0, 0))[0]]
    return exercise.person not in (2, 5) or set(word_forms(before)) <= ADVERBS


def _without_pronoun(exercise: Exercise, text: str) -> str:
    """Yo hablo is as right as hablo, but only with the pronoun that fits."""
    words = normalise(text).split()
    if _takes_pronoun(exercise):
        words = [w for w in words if w not in PRONOUNS[exercise.person]]
    return " ".join(words)


def check(exercise: Exercise, typed: str, verbs: Mapping[str, Verb], *, strict: bool) -> Grade:
    got = _without_pronoun(exercise, typed)
    options = [exercise.expected, *exercise.accepted]
    grades = [grade(_without_pronoun(exercise, o), got, strict_accents=strict) for o in options]
    best = max(grades, key=lambda g: g.rating)
    if best.correct:
        return best
    if _reason(exercise, typed, verbs):
        return Grade(Result.FORM, 1)
    missing, extra = _word_changes(exercise, typed)
    if (missing or extra) and set(missing + extra) <= ARTICLES:
        return Grade(Result.ARTICLE, 1)
    right = _without_pronoun(exercise, _nearest(exercise, typed))
    return grade(right, got, strict_accents=strict)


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
    if not set(word_forms(right[:at])) <= ADVERBS:  # a question word: the verb follows at once
        return f"{right[:end]} {own}{right[end:]}"
    if own == words[0]:
        at = len(right) - len(right.lstrip("¿¡"))
    if right[at].isupper():
        own = own[0].upper() + own[1:]
        right = right[:at] + right[at].lower() + right[at + 1 :]
    return f"{right[:at]}{own} {right[at:]}"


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
    verb, person = verbs[exercise.sentence.verb], exercise.person
    if len(verb.forms) == 1:
        return ""
    right, who = verb.forms[person], PEOPLE[person][0]

    def has(form: str) -> bool:
        return find_form(text, [form]) is not None

    if exercise.kind == FUTURE:
        right = IR[person]
        if not re.search(r"\b(voy|vas|va|vamos|vais|van) a\b", text):
            return f"The future needs a form of ir, then a, then the infinitive: {right} a " + (
                f"{verb.infinitive}."
            )
        if not has(right):
            return f"The form of ir has to match the person. For {who} it is {right}."
        if not has(verb.infinitive):
            return f"Only ir changes. The second verb stays {verb.infinitive}."
        return ""
    if has(right):
        if "no" in normalise(exercise.expected).split() and not has(f"no {right}"):
            return f"No goes directly before the verb: no {right}."
        return ""
    if verb.infinitive in ("ser", "estar"):
        other = verbs["estar" if verb.infinitive == "ser" else "ser"]
        if any(has(f) for f in other.forms):
            why = (
                "This says what something is, so it takes ser"
                if verb.infinitive == "ser"
                else "This says where something is or what state it is in, so it takes estar"
            )
            return f"{why}: {right}."
    for number, form in enumerate(verb.forms):
        if has(form):
            return f"{form} goes with {PEOPLE[number][0]}. For {who} it is {right}."
    if has(verb.infinitive):
        return f"{verb.infinitive} is the basic form. For {who} it is {right}."
    if verb.reflexive and has(verb.bare[person]):
        return f"The little word before the verb is missing or wrong: {right}."
    if verb.bare[person] != verb.regular[person] and has(verb.regular[person]):
        return f"That would be the regular form, but this one is irregular: {right}."
    if verb.change and person in (3, 4):
        old, new = verb.change
        ending = verb.regular[person][len(verb.stem) :]
        changed = verb.bare[5][: -len(verb.regular[5][len(verb.stem) :])]
        if has(changed + ending):
            return (
                f"With {who} the {old} does not become {new}, since the stress moves on: {right}."
            )
    if any(has(f) for f in verb.regular):
        return f"The person or the vowel does not fit. For {who} it is {right}."
    return ""


def reason(exercise: Exercise, typed: str, verbs: Mapping[str, Verb]) -> str:
    """What is wrong, in words, if that can be told."""
    if why := _reason(exercise, typed, verbs):
        return why
    missing, extra = _word_changes(exercise, typed)
    if missing and extra:
        return f"The article should be {', '.join(missing)}, not {', '.join(extra)}."
    if missing:
        return f"The verb is right. Missing: {', '.join(missing)}."
    if extra:
        return f"The verb is right. Too much: {', '.join(extra)}."
    return ""


@dataclass(frozen=True)
class Lesson:
    rule: Rule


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
        strict_accents: bool = False,
        recorded: Callable[[], set[str]] = set,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        rng: random.Random | None = None,
    ) -> None:
        """With a rule, only that one. With only, just the sentences of these verbs (items)."""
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
        ids = self._db.rules()
        return [r for r in self.grammar.rules if r.id in ids]

    def progress(self) -> str:
        return f"{len(self.started)} of {len(self.grammar.rules)} rules"

    def more_rules(self) -> bool:
        """Ask for the next rule now. False if there is none left."""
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

    def _exercise(self, rule: Rule) -> Exercise:
        right = sum(self._db.rule_results(rule.id, 1000))
        easy = rule.kinds[0]
        kinds = {0: [easy], 1: [easy], 2: [k for k in rule.kinds if k != TRANSLATE]}
        kind = self._rng.choice(kinds.get(right // 2, rule.kinds))
        recent, known = self._db.last_sentences(MEMORY), self._db.started_words()
        wrong, recorded = self._db.wrong_sentences(rule.id), self._recorded()
        pool = [
            s
            for v in rule.verbs
            for s in self.grammar.verbs[v].sentences
            if fits(rule, kind, s) and (not self._only or v in self._only)
        ]
        if not pool:  # a single verb may have no sentence for this kind
            kind = GAP
            pool = [
                s
                for v in rule.verbs
                for s in self.grammar.verbs[v].sentences
                if not self._only or v in self._only
            ]
        fresh = [s for s in pool if s.phrase.es not in recent] or pool
        # Not a verb that was just asked, here or in Review, unless the rule has no other
        for avoid in relaxed(self._db.recent_items(SPACING)):
            if spaced := [s for s in fresh if self._ids[s.verb] not in avoid]:
                fresh = spaced
                break
        resting = self._resting.items(self._clock().astimezone().date())
        weights = [
            (4 if s.verb in known and self._ids[s.verb] not in resting else 1)
            * (3 if s.phrase.es in wrong else 1)
            * (RECORDED_WEIGHT if s.phrase.es in recorded and kind in (GAP, TRANSLATE) else 1)
            for s in fresh
        ]
        sentence = self._rng.choices(fresh, weights)[0]
        verb = self.grammar.verbs[sentence.verb]
        return make(rule, kind, sentence, verb, self._rng, self._hints(sentence, known))

    def _hints(self, sentence: Sentence, known: set[str]) -> list[str]:
        """Translations of the words that the user has not started yet."""
        hints = []
        text = re.sub(re.escape(sentence.form), " ", sentence.phrase.es.lower(), count=1)
        if sentence.verb not in known:
            hints.append(sentence.verb)
        for token in word_forms(text):
            if word := self._lexicon.get(token):
                if word.es not in known:
                    hints.append(f"{word.es} = {word.de}")
            elif token in self.grammar.words:
                hints.append(f"{token} = {self.grammar.words[token]}")
        return list(dict.fromkeys(hints))

    def _judge(self, exercise: Exercise, typed: str, result: Grade) -> dict[str, Result]:
        """Deck word -> how it was typed. The verb is always among them."""
        verb = exercise.sentence.verb
        if result.correct or not typed.strip():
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
        if exercise.kind != TRANSLATE:  # the other words were given, so only copied
            return {es: r for es, r in words.items() if es == verb or r is not Result.EXACT}
        return words

    def answer(self, exercise: Exercise, typed: str, duration_ms: int) -> Grade:
        """Grade and save it."""
        now = self._clock()
        result = check(exercise, typed, self.grammar.verbs, strict=self._strict)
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
                {self._ids[es]: r is Result.EXACT for es, r in words.items() if es in self._ids},
            )
            if result.result is not Result.EXACT and typed.strip():
                right = closest(exercise, typed)
                started = self._db.started_words()
                for es, category in to_blame(words, exercise.sentence.verb, result.result, False):
                    if es == exercise.sentence.verb:
                        self._db.add_error(now, GRAMMAR, category, item_id, right, typed)
                    elif es in started:  # a mistake like in any other translation
                        self._db.add_error(now, PRODUCE, category, self._ids[es], right, typed)
        return result
