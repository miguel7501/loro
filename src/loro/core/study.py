"""What to study: the daily plan, and the sessions that every tab starts."""

import random
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime

from loro.audio.recordings import Recording
from loro.config import Config
from loro.core import srs
from loro.core.content import FOUND, OWN, Phrase, Unit, Word
from loro.core.corrections import Correction, apply, everything, saved_as
from loro.core.db import Database, Item, Mistake, SavedError
from loro.core.dictation import DICTATE, DictationSession, Sentences
from loro.core.grading import Result, classify, normalise
from loro.core.grammar import Aim, Grammar, GrammarSession
from loro.core.hints import Hint, Hints
from loro.core.language import later, tr
from loro.core.listening import ListeningSession
from loro.core.quiz import PairQuiz
from loro.core.rest import Resting
from loro.core.session import SPACING, DrillSession, ReviewSession, local_midnight
from loro.core.skills import Skill, kinds_for, skill_of
from loro.core.translate import Draft, NewWord
from loro.core.verbs import PRESENT, TENSES, make_verb
from loro.core.vocabulary import Lexicon, aim, judge_words, pins, word_forms

VERBS_FIRST = 6  # verbs of the current grammar rule that come before other new words
FORMS = 3  # the latest different forms of a verb that went wrong and are practised
IN_SENTENCES = (Skill.AGREEMENT, Skill.SMALL_WORDS, Skill.HEARING)
PAIR_MEMORY = 12  # latest answers per pair of sounds that say how well they are told apart
REPEATED = 2  # mistakes of one kind on one word that earn it an extra drill
NOT_PLANNED = "none"  # state of the repeated mistakes if there were none until the plan was done
AHEAD = 36  # extra exercises over which the split of the plan evens out


class Turn:
    """Counts the exercises of one turn in Today."""

    def __init__(self, questions: int) -> None:
        self._questions = questions
        self.answered = 0
        self.changed: Callable[[], None] = lambda: None  # called after each question

    def question_done(self) -> bool:
        """Returns whether the turn is over."""
        self.answered += 1
        self.changed()
        return self.answered >= self._questions


@dataclass(frozen=True)
class Step:
    name: str
    title: str
    exercises: int  # in a day
    in_a_row: int  # in one turn
    needs_mic: bool = False
    extra_in_a_row: int = 1  # after the plan is done


STEPS = (
    Step("listen", later("Listen and repeat"), 4, 1, needs_mic=True),
    Step("review", later("Review"), 24, 4, extra_in_a_row=2),
    Step("mistakes", later("Repeated mistakes"), 4, 2),  # only on days when there are any
    Step("grammar", later("Grammar"), 8, 2),
    Step("hear", later("Hear the difference"), 4, 2),
    Step("dictation", later("Dictation"), 6, 2),
    Step(
        "voices", later("Listen and understand"), 4, 2
    ),  # only with recordings that fit the known words
)


@dataclass(frozen=True)
class Progress:
    step: Step
    answered: int
    state: str  # "" (open), "done" or "skipped"

    @property
    def left(self) -> int:
        return max(0, self.step.exercises - self.answered)


def found_word(w: NewWord, example: Phrase) -> Word:
    """A word that is not in the deck."""
    return Word(
        es=w.es,
        pos=w.pos,
        gender=w.gender,
        de=w.de,
        en=w.en,
        note=w.note,
        example=example,
        tags=FOUND,
        verb=make_verb(w.es, w.forms, w.others) if w.pos == "verb" else None,
    )


class Study:
    def __init__(
        self,
        db: Database,
        units: Sequence[Unit],
        words: Sequence[Word],
        config: Config,
        grammar: Grammar,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        rng: random.Random | None = None,
        recordings: Sequence[Recording] = (),
    ) -> None:
        self._rng = rng or random.Random()
        self.db, self.units, self.words, self.config = db, list(units), list(words), config
        self._clock = clock
        self.grammar_data = grammar
        self._lexicon: tuple[int, Lexicon, dict[str, list[str]]] | None = None
        self._sentences: tuple[int, Sentences] | None = None
        self._hints: tuple[int, Hints] | None = None
        self._resting = Resting(db)
        self._recordings = list(recordings)
        self._recorded: tuple[int, Sentences] | None = None
        # The word that Review asks about right now. A new one is only saved once it is rated
        self.on_card: Callable[[], set[str]] = set

    # Sessions

    def grammar(
        self, *, rule: str = "", only: Sequence[int] = (), aims: Sequence[Aim] = ()
    ) -> GrammarSession:
        grammar = self.grammar_data
        if aims:  # the user's own verbs, too
            own = {w.es: w.verb for w in self.words if w.verb}
            grammar = replace(grammar, verbs=own | dict(grammar.verbs))
        return GrammarSession(
            self.db,
            grammar,
            self.words,
            rule=rule,
            only=only,
            aims=aims,
            strict_accents=self.config.strict_accents,
            clock=self._clock,
            recorded=self.real_texts,
        )

    def lexicon(self) -> Lexicon:
        """Made anew only when words were added or deleted."""
        if self._lexicon is None or self._lexicon[0] != len(self.words):
            lexicon = Lexicon(self.words, self.grammar_data.forms)
            self._lexicon = (len(self.words), lexicon, self.grammar_data.words_in(lexicon))
        return self._lexicon[1]

    def dictation_sentences(self) -> Sentences:
        """Made anew only when words were added or deleted."""
        if self._sentences is None or self._sentences[0] != len(self.words):
            grammar = [s.phrase for v in self.grammar_data.verbs.values() for s in v.sentences]
            recorded = [r.phrase for r in self._recordings if r.phrase.de and r.ready]
            phrases = [*recorded, *(w.example for w in self.words if not w.own), *grammar]
            small = self.grammar_data.words
            sentences = Sentences(phrases, self.words, self.lexicon(), small)
            self._sentences = (len(self.words), sentences)
        return self._sentences[1]

    def hints(self, word: Word, *, recognising: bool) -> tuple[Hint, ...]:
        """For a card that is still open."""
        sentences = self.dictation_sentences()
        if self._hints is None or self._hints[0] != len(self.words):
            own = [w.example for w in self.words if w.own]
            self._hints = (len(self.words), Hints(self.words, [*own, *sentences.phrases()]))
        own = {w.es for w in self.words if w.own}
        return self._hints[1].for_word(
            word,
            recognising=recognising,
            unknown=dict.fromkeys(own, 0) | sentences.unknown_counts(self.db.started_words()),
            met={*own, *self.db.dictated(), *self.db.met_sentences()},
            rng=self._rng,
        )

    def recordings(self) -> list[Recording]:
        """Those that are downloaded."""
        return [r for r in self._recordings if r.ready]

    def real_texts(self) -> set[str]:
        """Texts that a real person says."""
        return {r.phrase.es for r in self.recordings()}

    def listening(self) -> ListeningSession:
        if self._recorded is None or self._recorded[0] != len(self.words):
            phrases = [r.phrase for r in self._recordings if r.phrase.de]
            small = self.grammar_data.words
            sentences = Sentences(phrases, self.words, self.lexicon(), small)
            self._recorded = (len(self.words), sentences)
        sentences = [r for r in self.recordings() if r.phrase.de]
        return ListeningSession(self.db, sentences, self.words, self._recorded[1], self._clock)

    def met_words(self) -> list[str]:
        """Words that the user asked for, those from their own sentences and from the grammar
        exercises done so far, if never asked in Review. The latest of each kind come first."""
        self.lexicon()
        assert self._lexicon
        in_sentence = self._lexicon[2]
        words = self.db.wanted_words() + self.db.words_of_own_sentences()
        for sentence in self.db.met_sentences():
            words += in_sentence.get(sentence, [])
        started = self.db.started_words()
        return [es for es in dict.fromkeys(words) if es not in started]

    def new_words(self) -> tuple[list[str], int]:
        """(words met in sentences, number of other words) that are still to be learned."""
        met, started = self.met_words(), self.db.started_words()
        waiting = sum(w.es not in started for w in self.words)
        return met, waiting - len(met)

    def _preferred(self) -> list[str]:
        return self.met_words() + self.wanted_verbs()

    def wanted_verbs(self) -> list[str]:
        """The first verbs of the latest grammar rule, to be learned before other new words."""
        started = self.db.rules()
        rule = next((r for r in self.grammar_data.rules if started and r.id == started[-1]), None)
        return list(rule.verbs[:VERBS_FIRST]) if rule else []

    def tenses(self) -> list[str]:
        """Those whose lesson was read. The present is always there."""
        started = self.db.rules()
        known = {t for r in self.grammar_data.rules if r.id in started for t in r.tenses}
        return [t for t in TENSES if t == PRESENT or t in known]

    def review(self) -> ReviewSession:
        return ReviewSession(
            self.db,
            self.words,
            new_per_day=self.config.new_per_day,
            auto_new=self.config.auto_new_words,
            strict_accents=self.config.strict_accents,
            clock=self._clock,
            prefer=self._preferred,
            lexicon=self.lexicon,
            resting=self._resting,
        )

    def dictation(self, only: Sequence[int] = ()) -> DictationSession:
        return DictationSession(
            self.db,
            self.words,
            only=only,
            sentences=self.dictation_sentences(),
            recorded=self.real_texts,
            strict_accents=self.config.strict_accents,
            clock=self._clock,
            lexicon=self.lexicon,
            resting=self._resting,
        )

    def drill(self, items: Sequence[int]) -> DrillSession:
        return DrillSession(
            self.db,
            self.words,
            items,
            strict_accents=self.config.strict_accents,
            clock=self._clock,
            lexicon=self.lexicon,
            resting=self._resting,
        )

    def fix(self, mistakes: Sequence[Mistake]) -> ReviewSession | GrammarSession:
        """Practise some mistakes, all about the same skill. Fixed ones only if nothing else."""
        chosen = [m for m in mistakes if not m.fixed] or list(mistakes)
        skill = skill_of(chosen[0].source, chosen[0].category)
        aims = [a for m in chosen for a in self.aims(m)]
        if aims and skill in (Skill.CONJUGATION, Skill.SMALL_WORDS):
            return self.grammar(aims=list(dict.fromkeys(aims)))
        items = list(dict.fromkeys(m.item_id for m in chosen))
        items += dict.fromkeys(m.item_id for m in chosen if m.count >= REPEATED)
        return self.dictation(items) if skill in IN_SENTENCES else self.drill(items)

    def aims(self, mistake: Mistake) -> list[Aim]:
        """What to practise with grammar exercises, if they fit this mistake."""
        word = self.find(mistake.es)
        verb = word.verb if word else None
        if mistake.category == Result.FORM and verb:
            found = [
                Aim(mistake.es, t, p) for t, p, _ in mistake.details[-FORMS:] if t and verb.of(t)
            ]
            return found or [Aim(mistake.es)]
        if mistake.category == Result.SMALL_WORD:
            return [Aim(mistake.es, rule=r) for _, _, r in mistake.details[-FORMS:] if r]
        return []

    def _repeated(self) -> list[Mistake]:
        return [m for m in self.db.mistakes() if not m.fixed and m.count >= REPEATED]

    def repeated_mistakes(self) -> list[int]:
        return list(dict.fromkeys(m.item_id for m in self._repeated()))

    def fix_repeated(self) -> ReviewSession | GrammarSession:
        """Those about one skill. Twice each, since that is what settles a mistake."""
        first, *others = self._repeated()
        skill = skill_of(first.source, first.category)
        same = [first, *(m for m in others if skill_of(m.source, m.category) is skill)]
        aims = [a for m in same for a in self.aims(m)]
        if aims and skill in (Skill.CONJUGATION, Skill.SMALL_WORDS):
            return self.grammar(aims=list(dict.fromkeys(aims)) * 2)
        items = list(dict.fromkeys(m.item_id for m in same))
        return self.dictation(items * 2) if skill in IN_SENTENCES else self.drill(items * 2)

    def change_kind(self, number: int, skill: Skill) -> str:
        """The learner says what a saved mistake is about. Returns the word that is practised, or
        "" if the mistake can not be about that."""
        found = self.db.saved_errors([number])
        category = kinds_for(found[0].source).get(skill) if found else None
        if category is None:
            return ""
        error = found[0]
        word, detail = self.find(error.es), error.detail
        if category is Result.FORM:
            if word is None or word.verb is None:  # a sentence of the user, or another word in it
                word = self._verb_in(error)
            if word is None or word.verb is None:
                return ""
            detail = detail if "tense" in detail else aim(word.verb, error.expected)
        es = word.es if word else error.es
        with self.db.transaction():
            if category.word_known:
                self.db.forgive_word(number)
                self._resting.start_over()
            self.db.sort_error(number, category, es, detail)
            if category is Result.SMALL_WORD and "rule" not in detail:
                self.db.practise_words(number)
        return es

    def _verb_in(self, error: SavedError) -> Word | None:
        """The verb of the sentence, first one that was not typed right."""
        lexicon, typed = self.lexicon(), set(word_forms(normalise(error.actual)))
        forms = [
            f for f in word_forms(normalise(error.expected)) if (w := lexicon.get(f)) and w.verb
        ]
        chosen = next((f for f in forms if f not in typed), next(iter(forms), ""))
        return lexicon.get(chosen)

    def sort_errors(self) -> None:
        """Those from before mistakes had skills, by what was typed. It happens once."""
        old = self.db.unsorted_errors()
        if not old:
            return
        lexicon, have = self.lexicon(), self.db.started_words() - self.db.refused_words()
        words = {w.es: w for w in self.words}
        with self.db.transaction():
            for number, category, es, right, typed in old:
                word, result = words.get(es), Result(category)
                if word and result not in (Result.FORM, Result.SMALL_WORD):
                    if normalise(right) == normalise(es) and not word.own:
                        result = classify(right, typed)
                    else:
                        found = judge_words(right, typed, lexicon, {} if word.own else pins(word))
                        if found.get(es, Result.EXACT) is not Result.EXACT:
                            result = found[es]
                        elif word.own:
                            wrong = [
                                (w, r)
                                for w, r in found.items()
                                if r is not Result.EXACT and (w in have or r is Result.FORM)
                            ]
                            es, result = wrong[0] if wrong else (es, result)
                verb = words[es].verb if es in words else None
                detail = aim(verb, right) if verb and result is Result.FORM else {}
                if result is Result.EXACT:
                    result = Result(category)
                self.db.sort_error(number, result, es, detail)

    def pair_weights(self) -> dict[str, float]:
        """Contrast -> share of wrong answers among the latest ones, so how often it comes. One
        that was hardly tried counts as weak."""
        accuracy = self.db.pair_accuracy(PAIR_MEMORY)
        counts = {p.contrast: accuracy.get(p.contrast, (0, 0)) for u in self.units for p in u.pairs}
        return {c: (total - right + 1) / (total + 2) for c, (right, total) in counts.items()}

    def weakest_unit(self) -> Unit:
        """The one with the sounds that are hardest to tell apart."""
        weights = self.pair_weights()
        units = (u for u in self.units if u.pairs)
        return max(units, key=lambda u: max(weights[p.contrast] for p in u.pairs))

    def quiz(self, unit: Unit | None = None) -> PairQuiz:
        """Without a unit, the weakest one."""
        return PairQuiz((unit or self.weakest_unit()).pairs, self._rng, self.pair_weights())

    def to_repeat(self) -> list[Item]:
        """Learned words with the fewest recordings first, then the words of a sound unit. Words
        that rest come last."""
        resting = self._resting.items(self._clock().astimezone().date())
        learned = self.db.learned_words()
        items = [i for i in learned if i.id not in resting]
        items += self.db.items_for(self.weakest_unit().snippets) + learned
        return list({item.id: item for item in items}.values())

    # Words that the user asks for

    def look_up(self, es: str) -> Word | None:
        """The word of the vocabulary that is meant."""
        if word := self.find(es) or self.lexicon().match(es, "", ""):
            return word
        return None if " " in es else self.lexicon().get(es.lower())  # another form of it

    def learning(self, word: Word) -> bool:
        return word.es in self.db.started_words() - self.db.refused_words()

    def refuse(self, word: Word) -> None:
        """No card for this word of the deck, unless the user asks for it later."""
        self.db.refuse_word(word.es, self._clock())

    def want(self, word: Word) -> None:
        """Learn it before other new words."""
        self.db.want_word(word.es, self._clock())

    def correct(self, changes: Mapping[tuple[str, str], tuple[str, str]]) -> None:
        """(Spanish text, field) -> (old text, new text). Running sessions see it at once."""
        found = [
            Correction(es, saved_as(name), new, old) for (es, name), (old, new) in changes.items()
        ]
        self.db.correct(found, self._clock())
        self.apply_corrections({(c.es, c.field): c.value for c in found})

    def apply_corrections(self, values: Mapping[tuple[str, str], str]) -> None:
        recorded = [r.phrase for r in self._recordings]
        apply(everything(self.words, self.grammar_data, self.units, recorded), values)

    # The user's own sentences

    def added(self) -> list[Word]:
        """The words and sentences that the user added, the oldest first."""
        wanted = self.db.wanted_words()
        return [w for w in self.words if w.own or (w.tags == FOUND and w.es in wanted)]

    def add(self, draft: Draft) -> str:
        """Make the right kind of card. Returns what happened, for the user."""
        es = draft.es
        if draft.example:
            if word := self.look_up(es):
                if self.learning(word):
                    return tr("You are learning {es} already.", es=word.es)
                self.want(word)
                return tr("{es} comes next among your new words.", es=word.es)
            if any(normalise(w.es) == normalise(es) for w in draft.new):
                self._add_word(draft)
                return tr("Added: {es}\nIt comes next among your new words.", es=es)
        if self.add_sentence(draft):
            return tr("Added: {es}\nIt comes up next in Review.", es=es)
        return tr("You have a card for this already.")

    def _add_word(self, draft: Draft) -> None:
        now = self._clock()
        assert draft.example
        details = next(w for w in draft.new if normalise(w.es) == normalise(draft.es))
        word = found_word(details, draft.example)
        self.db.add_own_words("", [], [word], now)
        self.db.want_word(word.es, now)
        self.words.append(word)

    def find(self, es: str) -> Word | None:
        return next((w for w in self.words if normalise(w.es) == normalise(es)), None)

    def add_sentence(self, draft: Draft, *, all_words: bool = True) -> bool:
        """Make a card. False if there is one already. Running sessions see it at once. Without
        all words, only those that the user has: the others are offered one by one."""
        if self.find(draft.es):
            return False
        now = self._clock()
        word = Word(
            es=draft.es,
            pos="phrase",
            gender="",
            de=draft.de,
            en=draft.en,
            note=draft.note,
            example=Phrase(draft.es, draft.de, draft.en),
            tags=OWN,
            also=draft.also,
        )
        known, new = self.words_of(draft)
        if not all_words:
            offered = {w.es for w, _ in self.to_offer(draft)}
            known, new = [w for w in known if w.es not in offered], []
        self.db.add_own_sentence(word, now, srs.new_card(now).state_json)
        self.db.add_own_words(word.es, [w.es for w in known + new], new, now)
        self.words += [*new, word]
        return True

    def to_offer(self, draft: Draft) -> list[tuple[Word, NewWord | None]]:
        """The words of a sentence that the user neither has nor asked for, and what the model
        wrote about those that are not in the deck."""
        known, new = self.words_of(draft)
        details = {w.es: w for w in draft.new}
        have = self.db.started_words() | {*self.db.wanted_words()}
        have |= {*self.db.words_of_own_sentences()} | self.on_card()
        offers: list[tuple[Word, NewWord | None]] = [(w, details[w.es]) for w in new]
        return offers + [(w, None) for w in known if w.es not in have]

    def take(self, sentence: str, word: Word) -> None:
        """The user wants this word of the sentence."""
        new = [] if self.find(word.es) else [word]
        self.db.add_own_words(sentence, [word.es], new, self._clock())
        self.words += new
        self.want(word)

    def words_of(self, draft: Draft) -> tuple[list[Word], list[Word]]:
        """(words that are in the deck, words to be added to it)"""
        lexicon, details = self.lexicon(), {w.es: w for w in draft.new}
        known: dict[str, Word] = {}
        new: dict[str, Word] = {}
        for es in dict.fromkeys([*draft.words, *details]):
            w = details.get(es)
            if (
                (word := lexicon.match(es, w.pos if w else "", w.gender if w else ""))
                or w is None
                and (word := lexicon.get(es))
            ):
                known[word.es] = word
            elif w:
                new[es] = found_word(w, Phrase(draft.es, draft.de, draft.en))
        if not known and not new:  # better than nothing
            known = {w.es: w for w in lexicon.words_in(draft.es)}
        new.pop(draft.es, None)  # a single word or expression is its own card
        return list(known.values()), list(new.values())

    def remove(self, word: Word) -> None:
        """A word or sentence that the user added."""
        if word.own:
            gone = {word.es, *self.db.remove_own_sentence(word.es)}
        else:
            gone = {word.es} if self.db.remove_own_word(word.es) else set()
        self.words[:] = [w for w in self.words if w.es not in gone]
        self._lexicon = self._sentences = self._recorded = None  # another word may come instead

    # The plan for today

    def day(self) -> str:
        return local_midnight(self._clock()).date().isoformat()

    def plan(self) -> list[Progress]:
        saved = self.db.plan(self.day())
        plan = [Progress(s, *saved.get(s.name, (0, ""))) for s in STEPS]
        plan = [p if p.state or p.left else replace(p, state="done") for p in plan]
        if saved.get("mistakes", (0, ""))[1] == NOT_PLANNED:
            plan = [p for p in plan if p.step.name != "mistakes"]
        elif not self.repeated_mistakes():  # none today, or all fixed by now
            plan = [
                replace(p, state=p.state or "done") if p.step.name == "mistakes" else p
                for p in plan
                if p.step.name != "mistakes" or p.step.name in saved
            ]
        if self.listening().next() is None:
            plan = [p for p in plan if p.step.name != "voices"]
        return plan

    def pick(self, last: str = "", *, use_mic: bool = True) -> Progress | None:
        """What comes next: a random open step, but not the same twice in a row if possible.
        Steps with many turns left are more likely, so that they all last until the end."""
        steps = [p for p in self.plan() if not p.state and (use_mic or not p.step.needs_mic)]
        steps = self._fitting(steps, last)
        if not steps:
            if "mistakes" not in self.db.plan(self.day()):  # later ones do not open it again
                self.db.save_step(self.day(), "mistakes", 0, NOT_PLANNED)
            return None
        return self._rng.choices(steps, [p.left / p.step.in_a_row + 0.1 for p in steps])[0]

    def pick_extra(self, last: str = "", *, use_mic: bool = True) -> Step:
        """What comes after the plan is done, without an end: the same split, in shorter turns.
        Kinds that are behind are more likely, also after many of another one in its tab."""
        plan = [p for p in self.plan() if use_mic or not p.step.needs_mic]
        plan = [p for p in plan if p.step.name != "mistakes"]
        if self.repeated_mistakes():
            state = self.db.plan(self.day()).get("mistakes", (0, ""))[1]
            plan += [Progress(s, 0, state) for s in STEPS if s.name == "mistakes"]
        plan = [p for p in plan if p.state != "skipped"] or plan
        done = self._extras()
        whole = sum(p.step.exercises for p in plan)
        total = sum(done.get(p.step.name, 0) for p in plan)

        def weight(step: Step) -> float:
            share = step.exercises / whole
            behind = share * (total + AHEAD) - done.get(step.name, 0)
            # Never only this kind, and never without it for long
            behind = max(share * AHEAD / 2, min(behind, share * AHEAD * 2))
            return behind / step.extra_in_a_row

        steps = [p.step for p in self._fitting(plan, last)]
        return self._rng.choices(steps, [weight(s) for s in steps])[0]

    def _fitting(self, steps: list[Progress], last: str) -> list[Progress]:
        """Those that have something good to ask now, if possible not the last one again."""
        steps = [p for p in steps if p.step.name != "dictation" or self.can_ask(p.step)]
        steps = [p for p in steps if self._spaced(p.step.name)] or steps
        return [p for p in steps if p.step.name != last] or steps

    def can_ask(self, step: Step) -> bool:
        """Is there anything to ask of that kind? Most always have something."""
        if step.name == "mistakes":
            return bool(self.repeated_mistakes())
        if step.name == "dictation":
            return bool(self.db.never_dictated() or self.db.cards((DICTATE,)))
        return True

    def _spaced(self, step: str) -> bool:
        """Can this step ask for a word that was not asked just now? If not, it can wait."""
        if step == "mistakes":
            return bool(set(self.repeated_mistakes()) - set(self.db.recent_items(SPACING)))
        if step == "dictation":
            question = self.dictation().next()
            return question is not None and question.others is None
        return True

    def save_step(self, step: Step, answered: int, state: str = "") -> None:
        self.db.save_step(self.day(), step.name, answered, state)

    def count_exercise(self, kind: str) -> None:
        """From any tab. It fills the plan first, and is an extra one after that."""
        self.db.count_exercise(self.day(), kind)

    def _extras(self) -> dict[str, int]:
        """How many of each kind were done today beyond the plan."""
        planned = {s.name: s.exercises for s in STEPS}
        return {
            kind: max(0, answered - (0 if state == NOT_PLANNED else planned[kind]))
            for kind, (answered, state) in self.db.plan(self.day()).items()
            if kind in planned
        }

    def extra(self) -> int:
        return sum(self._extras().values())

    def summary(self) -> tuple[int, int, int]:
        """(answers, right answers, new words) of today."""
        midnight = local_midnight(self._clock())
        return *self.db.answers_since(midnight), self.db.words_started_since(midnight)
