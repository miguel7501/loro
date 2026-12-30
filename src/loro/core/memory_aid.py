"""Memory aids for words (Eselsbrücken): a model on this machine has three ideas, Loro leaves out those
that do not sound like the word, and the model picks the best of the rest or none."""

import re
import unicodedata
from collections.abc import Collection, Sequence
from difflib import SequenceMatcher

from loro.core import tips
from loro.core.ask import Asker, Call, Message, plain
from loro.core.content import Word
from loro.core.grading import Result
from loro.core.language import GERMAN, current

TRIES = 2
ALIKE = 0.6  # from 0 to 1. Below that, the learner would not notice that it sounds similar
LONGEST = 200  # characters
MOST_OLD = 6  # rejected ones that the model is told about
CREATIVE = 0.6  # the temperature
HELPED = (Result.WRONG_WORD, Result.SPELLING)  # mistakes against which it helps

PROMPT = """\
You write memory aids for a German native speaker with very good English who is a beginner in \
Castilian Spanish. You get a Spanish word with its meaning. Tie its sound or spelling to a German \
or English word that they know, and lead from there to the meaning.

First look for a related German or English word, also a foreign word or a name. If there is none, \
take a German or English word or phrase that sounds similar, and one small, funny picture in which \
it meets the meaning.

- Give three different ideas, the best one first, one per line, each with another German or English \
word.
- The similarity must be there: most of the letters or sounds of the Spanish word, at least its \
beginning. Other Spanish words do not help.
- The meaning of the Spanish word must be in the text, and it must be clear what the picture has to \
do with it. Never invent an origin.
- Each idea is one or two short {language} sentences, at most 20 words. The Spanish word and the \
German or English word are in quotation marks. No numbers, no Markdown.

Examples of single ideas:
{examples}"""
EXAMPLES = """\
pato (duck): "Pato" sounds like "pot": the duck ends up in the pot.
mano (hand): "Mano" is related to "manuell": done by hand.
dormir (to sleep): "Dormir" is related to "dormitory", a room for sleeping.
mariposa (butterfly): "Mariposa" sounds like "Maria posiert": Maria poses like a butterfly with \
open wings."""
GERMAN_EXAMPLES = """\
pato (Ente): "Pato" klingt wie das englische "pot": Die Ente landet im Topf.
mano (Hand): "Mano" ist verwandt mit "manuell": mit der Hand gemacht.
dormir (schlafen): "Dormir" ist verwandt mit dem englischen "dormitory", dem Schlafsaal.
mariposa (Schmetterling): "Mariposa" klingt wie "Maria posiert": Maria posiert wie ein \
Schmetterling mit offenen Flügeln."""

PICK = """\
A German native speaker with very good English learns Spanish words with memory aids. Which of these \
is best? A good one uses a real German or English word that clearly looks or sounds like the Spanish \
word or is related to it, and leads to the meaning in a way that makes sense at once. Answer with its \
number only, or 0 if none of them would help."""

# After the word, if the learner asked for another one in the ask window
WISH = """


The learner wrote this in the chat about the memory aid:
"{wish}"
If it names something that should be in it, such as a person, a film, a thing or a word, that is the \
most important rule: each of the three ideas has to mention it by name. If it only says what is bad, \
avoid that."""
PICK_WISH = """ The learner wrote: "{wish}" If that names something that should be in it, an idea with \
it is better than the others."""

# For the ask window, after the words that the learner knows
FEEDBACK = """


The card can have a memory aid (Eselsbrücke). It ties the Spanish word to a German or English word \
that sounds like it or is related to it. The one for "{word}" now: {aid}

You can change it with one more line at the end of your answer, but only if the learner wants that:
- They ask for one, or do not like this one: "AID: new". Another one is then looked for, \
with what they said in mind. Say that you are looking, and do not write one yourself.
- They have an own idea for one: "AID:" and their idea as one or two short {language} sentences, \
with the Spanish word and the word that it is tied to.
- They want none at all: "AID: none".
Before that line comes one short sentence without examples. For all other questions, never write \
such a line.

Examples:
Card: el pato. Memory aid now: "Pato" sounds like "party".
{examples}"""
_ENGLISH_CASES = """\
Question: The memory aid is bad, what does a party have to do with it?
Answer: I'm looking for another one.
AID: new
Question: I think of a duck in a pot
Answer: Saved.
AID: "Pato" sounds like "pot": the duck ends up in the pot."""
_GERMAN_CASES = """\
Question: Die Eselsbrücke ist schlecht, was hat eine Party damit zu tun?
Answer: Ich suche eine andere.
AID: new
Question: Ich denke an eine Ente im Topf, also pot
Answer: Gespeichert.
AID: "Pato" klingt wie das englische "pot": Die Ente landet im Topf."""

NEW = "new"  # another one is to be looked for
_AID = re.compile(r"^\W*(?:MEMORY )?AID\W*:(.*)$", re.MULTILINE)
_QUOTED = re.compile(r"[\"“”„«]([^\"“”„«»]+)[\"“”»]")
_NEW = (NEW, "neu", "neue")
_NONE = ("none", "keine", "kein", "-", "")


def bare(es: str) -> str:
    return re.sub(r"^(el|la|los|las) ", "", es.lower())


def suits(word: Word) -> bool:
    """Not a sentence or expression, nor a word as short as de."""
    return not word.own and word.pos != "phrase" and len(bare(word.es)) > 2


def _sound(text: str) -> str:
    """Letters that sound alike to a German become the same one."""
    marked = unicodedata.normalize("NFD", text.lower())
    text = "".join(c for c in marked if c.isalpha() and not unicodedata.combining(c))
    for letters, sound in (
        *(("sch", "s"), ("ch", "#"), ("qu", "k"), ("ce", "se"), ("ci", "si"), ("c", "k")),
        *(("#", "ch"), ("z", "s"), ("v", "b"), ("w", "b"), ("y", "i"), ("j", "h"), ("ph", "f")),
    ):
        text = text.replace(letters, sound)
    return re.sub(r"(.)\1+", r"\1", text)


def alike(es: str, link: str) -> float:
    """From 0 to 1. A link that is only like the beginning counts nearly as much."""
    word, other = _sound(bare(es)), _sound(link)
    if not other:
        return 0
    whole = SequenceMatcher(None, word, other).ratio()
    return max(whole, SequenceMatcher(None, word[: len(other)], other).ratio() * 0.9)


def _is_spanish(link: str, es: str, spanish: Collection[str]) -> bool:
    """The word itself, one of the vocabulary, or one of its family: trabajador for trabajar."""
    word, link = bare(es), bare(link)
    family = len(word) > 5 and link.startswith(word[:-2])
    return link == word or link in spanish or (family and re.search(r"([aeií][rn]|or)$", link))  # type: ignore


def fits(es: str, idea: str, spanish: Collection[str], wish: str = "") -> bool:
    """It names a word that sounds like the Spanish one, or that the learner wished for."""
    links = [q.strip(" .,:!?") for q in _QUOTED.findall(idea)]
    return len(idea) <= LONGEST and any(
        not _is_spanish(link, es, spanish) and (alike(es, link) >= ALIKE or _wished(link, wish))
        for link in links
    )


def _wished(link: str, wish: str) -> bool:
    return (
        bool(link)
        and re.search(rf"(?<!\w){re.escape(link)}(?!\w)", wish, re.IGNORECASE) is not None
    )


def _ideas(answer: str) -> list[str]:
    # Without a number, and without the word as in the examples: pato (duck):
    start = re.compile(r"^(?:· |\d[.)] *)?(?:[^\"“„(:]*\([^)]*\): *)?")
    lines = (start.sub("", line).strip() for line in plain(answer).split("\n"))
    return list(dict.fromkeys(line for line in lines if line))


def find(
    asker: Asker,
    word: Word,
    old: Sequence[str],
    spanish: Collection[str],
    call: Call,
    *,
    pick: bool = True,
    wish: str = "",
) -> str:
    """Slow. A new one, or nothing if none was good, also at the second try. Old: those that the
    learner had before. Without pick, the first idea that fits is taken. Wish: what they said in the ask window.
    Raises AskError."""
    german = current() == GERMAN
    prompt = PROMPT.format(
        language="German" if german else "English",
        examples=GERMAN_EXAMPLES if german else EXAMPLES,
    )
    task = f"{bare(word.es)} ({word.de}, {word.en})"
    rejected, call.job = list(old), tips.MEMORY
    for _ in range(TRIES):
        told = task
        if rejected:
            listed = "\n".join(f"- {r}" for r in rejected[-MOST_OLD:])
            told += f"\n\nThese were not good enough. Take other German or English words:\n{listed}"
        if wish:
            told += WISH.format(wish=wish)
        call.temperature, call.most_tokens = CREATIVE, 250
        ideas = _ideas("".join(asker.ask(prompt, [Message("user", told)], call)))
        good = [i for i in ideas if i not in rejected and fits(word.es, i, spanish, wish)]
        if good and not pick:
            return good[0]
        if good and not call.stopped:
            listed = "\n".join(f"{n}. {i}" for n, i in enumerate(good, 1))
            call.temperature, call.most_tokens = 0.0, 5
            system = PICK + (PICK_WISH.format(wish=wish) if wish else "")
            answer = "".join(asker.ask(system, [Message("user", f"{task}\n{listed}")], call))
            number = re.search(r"\d+", answer)
            if number and 0 < int(number[0]) <= len(good):
                return good[int(number[0]) - 1]
        if call.stopped:
            break
        rejected += ideas[:3]
    return ""


def feedback(word: Word, aid: str) -> str:
    """What the ask window tells the model about it."""
    german = current() == GERMAN
    return FEEDBACK.format(
        word=bare(word.es),
        aid=aid or "none",
        language="German" if german else "English",
        examples=_GERMAN_CASES if german else _ENGLISH_CASES,
    )


def new_aid(answer: str) -> str | None:
    """What an answer in the ask window wants to have saved. "" if the learner wants none, NEW if
    another one is to be looked for."""
    found = _AID.findall(answer)
    if not found:
        return None
    text = " ".join(plain(found[-1]).split())
    short = text.lower().strip(' ."')
    return "" if short in _NONE else NEW if short in _NEW else text
