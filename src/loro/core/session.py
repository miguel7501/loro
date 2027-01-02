"""The review session. All state is in the database, so it can stop and continue at any time."""

import random
import re
import unicodedata
from collections.abc import Callable, Collection, Iterator, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta

from loro.core import srs
from loro.core.content import Phrase, Word
from loro.core.db import Card, Database
from loro.core.grading import Grade, Result, by_word, closest, grade, normalise
from loro.core.language import later, tr
from loro.core.rest import Resting
from loro.core.subjects import Early, both_ways, early_subjects, with_any_subject
from loro.core.vocabulary import Lexicon, aim, judge_words, pins

RECOGNISE, PRODUCE = "recognise", "produce"
# Freshly learned cards come back after 10 minutes. With nothing else to do, show them early
# instead of making the user wait.
LEARN_AHEAD = timedelta(minutes=20)
NEW_WORD_GAP = 2  # other questions between two new words
MANY_DUE = 20  # with more reviews waiting, new words only come on demand
MISTAKE_MEMORY = 8  # answers per word that count for extra practice; older mistakes are forgiven
MISTAKE_WEIGHT = 2  # each recent mistake makes a word this much likelier, relative to a clean one
# Extra practice asks for typing this many times as often as for the meaning. In simulations this
# makes about 80% of all questions about known words typed ones.
TYPING_WEIGHT = 2.5
SURE_STREAK = 3  # right translations into Spanish in a row that make the meaning a safe bet
READY_ANSWERS, READY_SHARE = 20, 0.9  # so many of the latest answers right: ready for more words
HARD_MISTAKES, HARD_MEMORY = 3, 12  # so many wrong among the last answers make a card a hard one
SPACING = 10  # questions of any kind before the same word comes back, if there are enough words


@dataclass(frozen=True)
class Question:
    word: Word
    item_id: int
    kind: str
    card: Card | None  # None for a new word
    extra: bool = False  # practice before the card is due
    phrase: Phrase | None = None  # asked for instead of the word itself
    others: int | None = None  # answers since this word was last asked, if fewer than SPACING

    @property
    def expected(self) -> str:
        return self.phrase.es if self.phrase else self.word.es

    def nearest(self, typed: str) -> str:
        """The right answer to compare with. Translating leaves more choice than the subject."""
        options = self.word.also if self.kind == PRODUCE else ()
        right = [o for es in (self.expected, *options) for o in both_ways(es)]
        if self.word.own:
            right += [o for es in right for o in with_any_subject(es, self.word.de)]
        if early := self.early_subject(typed):
            return early.right
        return closest(right, typed)

    def early_subject(self, typed: str) -> Early | None:
        """If all that is wrong in a sentence of the user is a subject right after a question word."""
        if not self.word.own or self.kind != PRODUCE:
            return None
        right = [o for es in (self.expected, *self.word.also) for o in both_ways(es)]
        if any(grade(es, typed).correct for es in right):
            return None
        found = (e for es in right for e in early_subjects(es, self.word.de))
        return next((e for e in found if grade(e.es, typed).correct), None)


def local_midnight(now: datetime) -> datetime:
    return now.astimezone().replace(hour=0, minute=0, second=0, microsecond=0)


def relaxed(recent: Sequence[int]) -> Iterator[Sequence[int]]:
    """Items to avoid, newest first: at first all of them, then fewer and fewer, down to none.
    So if a word has to come back early, it is the one that was asked the longest ago."""
    return (recent[:count] for count in range(len(recent), -1, -1))


class Drill:
    """A fixed list of items. Those answered wrong come again at the end. Items that were not
    asked lately come first, but a short list has to repeat."""

    def __init__(self, items: Sequence[int]) -> None:
        self.todo = list(items)

    def next(self, recent: Sequence[int]) -> int | None:
        if not self.todo:
            return None
        for avoid in relaxed(recent):
            if item := next((i for i in self.todo if i not in avoid), None):
                return item
        return None

    def answered(self, item_id: int, *, right: bool) -> None:
        self.todo.remove(item_id)
        if not right:
            self.todo.append(item_id)


def to_blame(
    words: Mapping[str, Result], asked: str, result: Result, own: bool
) -> list[tuple[str, Result]]:
    """(word, category) for the list of mistakes. A sentence of the user only stands there itself
    if none of its words is to blame."""
    wrong = [(es, r) for es, r in words.items() if es and r is not Result.EXACT]
    if own:
        return [w for w in wrong if w[0] != asked] or [(asked, result)]
    return wrong


def _meanings(gloss: str) -> set[str]:
    return {normalise(part) for part in re.split(r"[,/]", re.sub(r"\(.*?\)", "", gloss))} - {""}


class ReviewSession:
    more_words = True  # can add new words on demand
    todo: Sequence[int] = ()  # of a fixed list
    saved: tuple[int, ...] = ()  # the mistakes in the last answer
    late_subject = ""  # the right order, if the subject was too early in the last answer
    empty = later("No words to practise yet.")

    def __init__(
        self,
        db: Database,
        words: Sequence[Word],
        *,
        new_per_day: int = 8,
        auto_new: bool = True,
        strict_accents: bool = False,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        rng: random.Random | None = None,
        prefer: Callable[[], Sequence[str]] = tuple,
        lexicon: Callable[[], Lexicon] | None = None,
        resting: Resting | None = None,
    ) -> None:
        """Words that prefer() names come before other new words."""
        self._db, self._clock, self._prefer = db, clock, prefer
        self._new_per_day, self._auto_new, self._strict = new_per_day, auto_new, strict_accents
        self._source, self._by_id = words, {}
        self._resting = resting or Resting(db)
        self._lexicon = lexicon or (lambda: Lexicon(self._source, {}))
        self._rng = rng or random.Random()
        self._bonus = 0  # new words asked for on demand
        # Questions since the last new word. This continues from the saved answers, or quitting
        # often would keep new words away.
        latest = db.last_answers(NEW_WORD_GAP)
        self._since_new = next((i for i, (_, new) in enumerate(latest) if new), len(latest))

    @property
    def _words(self) -> dict[int, Word]:
        """By item. Follows the list, to which the user can add sentences at any time."""
        if len(self._by_id) != len(self._source) or (
            self._source and next(reversed(self._by_id.values())) is not self._source[-1]
        ):
            ids = self._db.item_ids()
            self._by_id = {ids[w.es]: w for w in self._source}
        return self._by_id

    def _new_left(self) -> int:
        midnight = local_midnight(self._clock())
        if self._db.next_new_item(self._prefer()) is None:
            return 0
        return max(0, self._new_per_day + self._bonus - self._db.words_started_since(midnight))

    def counts(self) -> tuple[int, int, int]:
        """(cards due now, new words left of the daily amount, words learned so far). The user's
        own sentences are not words."""
        resting = self.resting()
        due = [c for c in self._due(self._clock()) if c.item_id not in resting]
        words = self._words
        known = sum(not words[c.item_id].own for c in self._db.cards((RECOGNISE,)))
        return len(due), self._new_left(), known

    def _due(self, before: datetime) -> list[Card]:
        """Without the meaning of words whose latest translation into Spanish was right: who can
        type a word knows what it means."""
        typed = self._db.typed_streaks()
        cards = self._db.cards_due(before, (RECOGNISE, PRODUCE))
        return [c for c in cards if c.kind != RECOGNISE or c.item_id not in typed]

    def resting(self) -> set[int]:
        """Words that are known well enough to be left out today."""
        return self._resting.items(self._clock().astimezone().date())

    def progress(self) -> str:
        due, _left, known = self.counts()
        return tr(
            "{due} due · {new} new today · {known} words",
            due=due,
            new=self.new_today(),
            known=known,
        )

    def new_today(self) -> int:
        return self._db.words_started_since(local_midnight(self._clock()))

    def coming(self, count: int) -> list[str]:
        """The new words that come next."""
        return list(self._db.new_items(self._prefer()))[:count]

    def add_new_words(self, count: int) -> int:
        """Raise today's limit on demand; the next question is a new word. Returns how many are left."""
        # On top of what was started today, which may be far beyond the daily amount already
        self._bonus = self.new_today() + self._new_left() + count - self._new_per_day
        self._since_new = NEW_WORD_GAP
        return self._new_left()

    def next(self) -> Question | None:
        """None only means that nothing was ever learned, or that a drill is over."""
        recent = self._db.recent_items(SPACING)
        question = self._choose(recent)
        if question and question.item_id in recent:
            return replace(question, others=recent.index(question.item_id))
        return question

    @staticmethod
    def noted(question: Question) -> dict:
        """To ask it again later, see again()."""
        p = question.phrase
        return {
            "es": question.word.es,
            "kind": question.kind,
            "extra": question.extra,
            "phrase": [p.es, p.de, p.en] if p else None,
        }

    def again(self, noted: Mapping) -> Question | None:
        """None if it can not be asked any more."""
        found = next(((i, w) for i, w in self._words.items() if w.es == noted.get("es")), None)
        if found is None or (self.todo and found[0] not in self.todo):
            return None
        item_id, word = found
        kind, phrase = noted["kind"], noted["phrase"]
        card = next((c for c in self._db.cards((kind,)) if c.item_id == item_id), None)
        if card is None and kind == PRODUCE and not self.todo:
            return None
        return Question(
            word, item_id, kind, card, noted["extra"], Phrase(*phrase) if phrase else None
        )

    def _choose(self, recent: list[int]) -> Question | None:
        """Due cards with new words mixed in, then freshly learned cards, then extra practice.

        If all of that goes well, more new words take the place of some extra practice.

        A word that was in one of the last few answers waits, whether it was asked here, in
        dictation or in grammar. Words that are known well rest for a day or more. So the more
        is known, the more new words come up. Only if there is nothing else, words come back
        early."""
        resting = self.resting()
        avoid = {*recent, *resting}
        due = self._due(self._clock())
        busy = not self._bonus and sum(c.item_id not in resting for c in due) > MANY_DUE
        new = self._next_new(recent) if self._new_left() and not busy else None
        if new is not None and self._since_new >= NEW_WORD_GAP:
            return self._new_question(new)
        if question := self._first_typed(avoid) or self._scheduled(avoid):
            return question
        if new is not None:  # words that are known already go in between, if there are enough
            return self._extra(avoid) or self._new_question(new)
        practice = self._extra(avoid)
        more = self._next_new(recent) if self._auto_new else None
        if more is not None:
            known = {c.item_id for c in self._db.cards((RECOGNISE,))}
            all_rest = bool(known) and known <= resting
            wanted = practice is None or self._since_new >= NEW_WORD_GAP
            if all_rest or (wanted and self._ready_for_more()):
                return self._new_question(more)
        if practice:
            return practice
        for skip in (resting, set()):
            for early in relaxed(recent):
                if question := self._scheduled({*early, *skip}) or self._extra({*early, *skip}):
                    return question
        return None

    def _next_new(self, avoid: Sequence[int]) -> int | None:
        """A verb may have been in a grammar exercise just now."""
        items = self._db.new_items(self._prefer()).values()
        return next((i for i in items if i not in avoid), None)

    def _ready_for_more(self) -> bool:
        """New words beyond the daily amount. Only asked when nothing is due, so that reviews
        cannot pile up, and only if the user gets most answers right."""
        latest = self._db.latest_results(READY_ANSWERS)
        return self._auto_new and sum(latest) >= READY_SHARE * READY_ANSWERS

    def _new_question(self, item_id: int) -> Question:
        return Question(self._words[item_id], item_id, RECOGNISE, None)

    def _first_typed(self, avoid: Collection[int]) -> Question | None:
        """A typed card that was never asked. Sentences that the user has just added come first."""
        due = self._db.cards_due(self._clock(), (PRODUCE,))
        for card in sorted(due, key=lambda c: not self._words[c.item_id].own):
            if card.item_id not in avoid and srs.is_new(card.state_json):
                return self._question(card)
        return None

    def _scheduled(self, avoid: Collection[int]) -> Question | None:
        """The first card that is due now or very soon, leaving out some items."""
        now = self._clock()
        for before in (now, now + LEARN_AHEAD):
            due = [c for c in self._due(before) if c.item_id not in avoid]
            for card in sorted(due, key=lambda c: c.kind != PRODUCE):  # typing first
                return self._question(card)
        return None

    def _extra(self, avoid: Collection[int]) -> Question | None:
        card = self._pick_extra(avoid)
        return self._question(card, extra=True) if card else None

    def _pick_extra(
        self, avoid: Collection[int], kinds: Sequence[str] = (RECOGNISE, PRODUCE)
    ) -> Card | None:
        """A random known card. Typing and words with recent mistakes are more likely. The
        meaning only comes if the latest translation into Spanish was not right."""
        streaks = self._db.typed_streaks()
        cards = [c for c in self._db.cards(kinds) if c.item_id not in avoid]
        cards = [c for c in cards if c.kind != RECOGNISE or c.item_id not in streaks]
        if not cards:
            return None
        mistakes = self._db.recent_mistakes(MISTAKE_MEMORY)
        weights = [
            (1 + MISTAKE_WEIGHT * mistakes.get(c.item_id, 0))
            * (1 if c.kind == RECOGNISE else TYPING_WEIGHT)
            for c in cards
        ]
        return self._rng.choices(cards, weights)[0]

    def _question(self, card: Card, *, extra: bool = False) -> Question:
        return Question(self._words[card.item_id], card.item_id, card.kind, card, extra)

    def also_correct(self, question: Question, typed: str) -> bool:
        """Is this a different deck word that shares a German and an English meaning?"""
        want = question.word
        return any(
            w.es != want.es
            and normalise(w.es) == normalise(typed)
            and _meanings(w.de) & _meanings(want.de)
            and _meanings(w.en) & _meanings(want.en)
            for w in self._words.values()
        )

    def rate(self, question: Question, rating: int, duration_ms: int) -> None:
        """Record a self-graded answer."""
        with self._db.transaction():
            self._save(question, rating, None, rating > 1, duration_ms)
            self._db.add_word_results(self._clock(), {question.item_id: rating > 1})

    def answer(self, question: Question, typed: str, duration_ms: int) -> Grade:
        """Grade and record a typed answer. The text is stored exactly as typed."""
        self.saved = ()
        result = self._grade(question, typed)
        early = question.early_subject(typed)
        self.late_subject = early.right if early else ""
        if early:
            result = Grade(Result.SMALL_WORD, 2 if early.small else 1)
        asked = question.word.es
        words = {asked: result.result} if early else self._judge(question, typed, result)
        own = question.word.own
        result = by_word(result, [r for es, r in words.items() if not (own and es == asked)])
        # The word can be right in a sentence that is not
        rating = 3 if words[asked].word_known else result.rating
        items = self._db.item_ids()
        with self._db.transaction():
            self._save(question, rating, typed, result.correct, duration_ms)
            now = self._clock()
            self._db.add_word_results(
                now,
                {
                    items[es]: r is Result.EXACT
                    for es, r in words.items()
                    if es in items and (r is Result.EXACT or not r.word_known)
                },
            )
            if result.result is not Result.EXACT and unicodedata.normalize("NFC", typed).strip():
                right = question.nearest(typed)
                have = self._db.started_words() - self._db.refused_words()
                blamed = [
                    (es, category)
                    for es, category in to_blame(words, asked, result.result, question.word.own)
                    if es == asked or es in have or category is Result.FORM
                ]
                for es, category in blamed or [(asked, result.result)] * question.word.own:
                    detail = self._detail(es, category, right)
                    number = self._db.add_error(
                        now, question.kind, category, items[es], right, typed, detail
                    )
                    self.saved = (*self.saved, number)
        self._after(question, result)
        return result

    def _detail(self, es: str, category: Result, right: str) -> dict:
        word = self._lexicon().named(es)
        return aim(word.verb, right) if category is Result.FORM and word and word.verb else {}

    def _grade(self, question: Question, typed: str) -> Grade:
        return grade(question.nearest(typed), typed, strict_accents=self._strict)

    def _judge(self, question: Question, typed: str, result: Grade) -> dict[str, Result]:
        """Deck word -> how it was typed. The word asked for is always among them."""
        asked = question.word.es
        if not (question.phrase or question.word.own) or not typed.strip():
            return {asked: result.result}
        pinned = {} if question.word.own else pins(question.word)
        words = judge_words(question.nearest(typed), typed, self._lexicon(), pinned)
        if question.word.own:
            return {**words, asked: result.result}
        if all(r is Result.EXACT for r in words.values()):  # such as a word too many
            words[asked] = result.result
        words.setdefault(asked, Result.EXACT)
        return words

    def _after(self, question: Question, result: Grade) -> None:
        """For sessions that react to an answer."""

    def _save(
        self, question: Question, rating: int, typed: str | None, correct: bool, duration_ms: int
    ) -> None:
        now = self._clock()
        card_id, state = (
            (question.card.id, question.card.state_json)
            if question.card
            else (None, srs.new_card(now).state_json)
        )
        wrong = (rating == 1) + (
            self._db.times_wrong(question.card.id, HARD_MEMORY - 1) if question.card else 0
        )
        after = srs.review(state, rating, now, hard=wrong >= HARD_MISTAKES)
        if card_id is None:
            card_id = self._db.add_card(
                question.item_id, question.kind, after.state_json, after.due
            )
            if card_id is None:
                raise RuntimeError(tr("{es} already has a card", es=question.word.es))
        elif not (question.extra and rating > 1):
            # Success before the due date says little, so it must not push the card further away.
            self._db.update_card(card_id, after.state_json, after.due)
        self._db.add_review(card_id, now, rating, typed, correct, duration_ms)
        if question.kind == RECOGNISE and rating > 1:
            fresh = srs.new_card(now)  # does nothing if it is already unlocked
            self._db.add_card(question.item_id, PRODUCE, fresh.state_json, fresh.due)
        if question.kind == PRODUCE and rating > 1:
            # Typing it right proves that the meaning is known too, so do not ask for that soon.
            # Extra practice counts only for sure words, and only if the meaning is due shortly:
            # typing a word ten times today must not postpone it for a year.
            sure = self._db.typed_streaks().get(question.item_id, 0) >= SURE_STREAK
            cards = self._db.cards((RECOGNISE,))
            if question.extra:
                soon = now + timedelta(days=1)
                cards = self._db.cards_due(soon, (RECOGNISE,)) if sure else []
            for card in cards:
                if card.item_id == question.item_id:
                    known = srs.review(card.state_json, rating, now)
                    self._db.update_card(card.id, known.state_json, known.due)
        self._since_new = self._since_new + 1 if question.card else 0


class DrillSession(ReviewSession):
    """Typed questions about chosen words, until each was right."""

    more_words = False
    empty = later("All done.")

    def __init__(
        self, db: Database, words: Sequence[Word], items: Sequence[int], **options
    ) -> None:
        super().__init__(db, words, **options)
        self._drill = Drill(items)

    @property
    def todo(self) -> list[int]:
        return self._drill.todo

    def progress(self) -> str:
        return tr("{todo} to go", todo=len(self._drill.todo))

    def _choose(self, recent: list[int]) -> Question | None:
        item_id = self._drill.next(recent)
        if item_id is None:
            return None
        card = next((c for c in self._db.cards((PRODUCE,)) if c.item_id == item_id), None)
        return Question(self._words[item_id], item_id, PRODUCE, card, extra=True)

    def _after(self, question: Question, result: Grade) -> None:
        self._drill.answered(question.item_id, right=result.rating > 2)
