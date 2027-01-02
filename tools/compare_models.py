"""How good is a language model for Loro? The same tasks for each, through Loro's own prompts:

    uv run python tools/compare_models.py run MODEL results.json [--runs 3] [--set second] [--only TEXT]
    uv run python tools/compare_models.py judge results.json...
    uv run python tools/compare_models.py show results.json...

MODEL is a name from the llama.cpp server, or "claude". Running loads the model there. Tasks with
one right answer are checked here. Judge has Claude look for mistakes in the texts, without telling
it whose they are. Instructions may be tuned with the first set and the new one, never with the
second one: it shows whether they help with anything else. tools/check_llm.py uses the same tasks
after a change of the instructions."""

import argparse
import json
import os
import random
import re
import statistics
import sys
import time
from collections import Counter
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from pathlib import Path

from loro.config import KINDS, REPO_DATA, load_config
from loro.core import ask, explain, language, memory_aid, providers
from loro.core.ask import Asker, AskError, Call, Exchange, NewCard, Talk
from loro.core.content import Phrase, Word, load_words
from loro.core.db import SavedError
from loro.core.grammar import load_grammar
from loro.core.hints import Hints
from loro.core.skills import Skill
from loro.core.translate import Draft
from loro.core.vocabulary import Lexicon
from loro.screens.answer import EXPLAINED_LINES, details
from loro.screens.ask import MOST_FACTS, UNANSWERED, Card, word_facts, words_asked
from loro.screens.columns import NARROW
from loro.screens.new_card import FIRST_WISH, IF_ASKED

if "--german" in sys.argv:  # before anything is loaded: the German interface, for notes in German
    language.use(language.GERMAN, REPO_DATA)
FIRST_WISH = language.tr(FIRST_WISH)
AS_SAID = f"{FIRST_WISH} {language.tr(IF_ASKED)}"
WORDS = load_words(REPO_DATA)
LEXICON = Lexicon(WORDS, load_grammar(REPO_DATA, {w.es: w.verb for w in WORDS if w.verb}).forms)
DECK = {w.es: w for w in WORDS}
HINTS = Hints(WORDS, [w.example for w in WORDS])
STARTED = [w.es for w in WORDS[: ask.MAX_WORDS]]  # what a beginner knows


def facts(text: Word | Phrase, question: str = "") -> str:
    """As AskScreen.facts()."""
    asked = [word_facts(w) for w in words_asked(question, LEXICON)[:MOST_FACTS]]
    meanings = "\n".join(
        f"Spanish {w.shown} = German {w.de} = English {w.en}" for w in LEXICON.words_in(text.es)
    )
    return "\n\n".join([*asked, meanings]).strip()


def has(pattern: str, text: str) -> bool:
    return bool(re.search(pattern, text, re.IGNORECASE))


@dataclass(frozen=True)
class Task:
    kind: str
    name: str
    run: Callable[[Asker, Call], tuple[str, list[str]]]  # (what came back, what is wrong)
    given: str = ""  # for the judge


def question(
    name: str,
    about: Word | Phrase,
    text: str,
    *,
    must: str = "",
    never: str = "",
    open_: bool = False,
    hinted: bool = False,
) -> Task:
    """Hinted: the ready hint has to come, and nothing else. Otherwise, it must not come."""
    german = "in German" in ask.reminder(text)
    hints = ()
    if open_ and isinstance(about, Word):
        hints = HINTS.for_word(about, recognising=False, unknown={}, met=(), rng=random.Random(1))

    def run(asker: Asker, call: Call) -> tuple[str, list[str]]:
        solution = f"{about.de} / {about.en}"
        if open_:
            shown = f"The learner sees {solution!r} and types the Spanish.\n\n{UNANSWERED} Solution: {about.es}"
        elif isinstance(about, Word):
            shown = f"{about.shown} = {solution}\n{details(about, keys=False).plain}"
        else:
            shown = f"{about.es}\n{solution}"
        card = Card(about, shown, about)
        messages = Talk(about).begin(
            text, card.told, facts(Phrase("", "", "") if open_ else about, text), hints
        )
        call.last = ask.about_learner(STARTED)
        if isinstance(about, Word) and not open_ and memory_aid.suits(about):
            call.last += memory_aid.feedback(about, "")
        answer = "".join(asker.ask(ask.PROMPT, messages, call))
        said, _ = ask.split_answer(answer)
        wrong = [] if memory_aid.new_aid(answer) is None else ["a memory aid nobody wanted"]
        if must and not has(must, said):
            wrong.append("the point is missing")
        if never and has(never, said):
            wrong.append("says what it should not")
        ready = (hints[0].german if german else hints[0].english) if hints else ""
        if hinted and said.strip() != ready:
            wrong.append("not the ready hint")
        if hints and not hinted and hints[0].given_in(said):
            wrong.append("a hint nobody wanted")
        prose = " ".join(x for x in said.split("\n") if not ask.example(x))
        reply = ask.reminder(prose)
        if prose and ("in English" if german else "in German") in reply:
            wrong.append("wrong language")
        return answer, wrong

    given = f"Card: {about.es} = {about.de} = {about.en}\nQuestion: {text}"
    return Task("question", name, run, given + ("\nThe card is not solved yet." if open_ else ""))


def correction(
    name: str, about: Word | Phrase, claim: str, field: str = "", must: str = "", never: str = ""
) -> Task:
    """Without a field, the card is right and has to stay as it is, but for a remark in brackets."""

    def run(asker: Asker, call: Call) -> tuple[str, list[str]]:
        card = Card(about, f"{about.es}\n{about.de} / {about.en}", about)
        talk = [Exchange(claim, "", "I am not sure.")]
        before = ask.card_to_correct(about, card.told, talk, facts(about, claim), {})
        after = ask.correct_card(asker, before, AS_SAID, call)
        changed = {k: v for k, v in after.raw.items() if v != before.raw[k]}
        wrong = []
        if field:
            now = after.raw[field]
            if not has(must, now) or (never and has(never, now)):
                wrong.append("the mistake is still there")
            changed_too = set(changed) - {field}
        else:
            changed_too = set(changed)
        for k in changed_too:
            bare = re.sub(r"\s*\([^)]*\)", "", after.raw[k]).strip(" .")
            if bare != re.sub(r"\s*\([^)]*\)", "", before.raw[k]).strip(" ."):
                wrong.append(f"changes what was right: {k}")
        return json.dumps({"reply": after.reply, "changed": changed}, ensure_ascii=False), wrong

    return Task("correction", name, run, f"Card: {about}\nLearner: {claim}")


def language_of(text: str) -> list[str]:
    """What is wrong with the language of a note or an explanation."""
    if ask.without_spanish(text) != text:
        return ["note in Spanish"]
    words = re.findall(r"[^\W\d_]+", text.lower())
    german, english = (sum(w in known for w in words) for known in (ask.GERMAN, ask.ENGLISH))
    if (language.current() == language.GERMAN) == (german >= english):
        return []
    return ["note in the other language"] if german != english else []


# In German prose these come from English. Not "in", "was", "so", "an", which are German, too
_ENGLISH = {
    "the",
    "of",
    "and",
    "you",
    "your",
    "is",
    "are",
    "for",
    "with",
    "means",
    "word",
    "noun",
    "verbs",
    "this",
    "that",
    "it",
    "to",
}
_FORMAL = r"\b(Ihnen|Ihre?[nmrs]?)\b|\b(können|haben|sollten|müssen|möchten|sagen|verwenden) Sie\b"


def clean_german(text: str) -> list[str]:
    """What can be found without knowing the language: the rest is for the judge."""
    prose = " ".join(x for x in text.split("\n") if not ask.example(x))
    prose = ask.quoted(re.sub(r"[*_`(][^*_`()]*[*_`)]", " ", prose))[1]
    wrong = []
    words = re.findall(r"[^\W\d_]+", prose.lower())
    if len(english := [w for w in words if w in _ENGLISH]) > 1:
        wrong.append(f"English in it: {' '.join(english)}")
    if re.search(_FORMAL, prose):
        wrong.append("Sie instead of du")
    if re.search(r"\b(fuer|ueber|koennen|moechte|waehrend|maennlich)\b", prose, re.IGNORECASE):
        wrong.append("no umlauts")
    return wrong


def in_clean_german(task: Task) -> Task:
    """The same task, and what the learner reads has to be proper German."""

    def run(asker: Asker, call: Call) -> tuple[str, list[str]]:
        answer, wrong = task.run(asker, call)
        texts = [ask.split_answer(answer)[0]]
        if answer.startswith("{"):
            found = json.loads(answer)
            texts = [found.get("reply", ""), found.get("note", "")]
            texts += [found.get("changed", {}).get("note", "")]
        for line in answer.split("\n") if task.kind == "question" else ():
            meaning = ask.example(line)
            if meaning and "in the other" in " ".join(language_of(meaning[1])):
                wrong = [*wrong, "example translated into English"]
        return answer, list(dict.fromkeys([*wrong, *(w for t in texts for w in clean_german(t))]))

    return Task(task.kind, f"German: {task.name}", run, task.given)


def shown(d: Draft) -> str:
    example = d.example and f"{d.example.es} = {d.example.de} = {d.example.en}"
    unknown = [w for w in d.new if w.es not in DECK]  # Loro has its own details of the others
    new = [f"{w.es}: {w.de}, {w.en}. {w.note} {' '.join(w.forms)}" for w in unknown]
    parts = {"es": d.es, "de": d.de, "en": d.en, "note": d.note, "also": d.also, "example": example}
    return json.dumps({**parts, "words": d.words, "new": new}, ensure_ascii=False)


def translation(german: str, must: str, never: str = "", *, word: bool = False) -> Task:
    def run(asker: Asker, call: Call) -> tuple[str, list[str]]:
        d = ask.translate_german(asker, german, WORDS, call)
        wrong = [] if has(must, d.es) else [f"wrong translation: {d.es}"]
        wrong += [f"wrong other answer: {a}" for a in d.also if never and has(never, a)]
        if never and has(never, d.es):
            wrong.append(f"wrong translation: {d.es}")
        if german.endswith("?") != d.es.endswith("?") and german[0] != "k":
            wrong.append("question marks")
        wrong += language_of(d.note) if d.note else ["no note"]
        if word != (d.example is not None):
            wrong.append("wrong kind of card")
        return shown(d), wrong

    return Task("translation", german, run, f"Make a card for the German: {german}")


def new_card(
    es: str,
    gender: str = "",
    forms: str = "",
    past: str = "",
    must: str = "",
    base: str = "",
    met_in: str = "",
) -> Task:
    """Base: its dictionary form, if that is another one."""

    def run(asker: Asker, call: Call) -> tuple[str, list[str]]:
        d = ask.make_card(asker, es, call, met_in).draft
        assert d
        found = LEXICON.get(d.es) if base else None  # as in the app, esta gets Loro's card of este
        made = found.es if found else d.es
        wrong = [] if made.rstrip(".") == (base or es).rstrip(".") else [f"another word: {d.es}"]
        if must and not has(must, d.de):
            wrong.append(f"wrong meaning: {d.de}")
        note = d.note or (d.new[0].note if d.new else "")
        wrong += language_of(note) if note else ["no note"]
        if d.new:
            w = d.new[0]
            if gender and w.gender != gender:
                wrong.append("wrong gender")
            if forms and w.forms != tuple(forms.split()):
                wrong.append(f"wrong forms: {' '.join(w.forms)}")
            if past and w.others.get("past") != tuple(past.split()):
                wrong.append(f"wrong past: {' '.join(w.others.get('past', ()))}")
        return shown(d), wrong

    return Task(
        "new card",
        es,
        run,
        f"Make a card for the Spanish: {es} {met_in and f'(as in: {met_in})'}".strip(),
    )


BASE = {
    "es": "fumar",
    "pos": "verb",
    "gender": "",
    "de": "rauchen",
    "en": "to smoke",
    "note": "Regular -ar verb. The noun el humo is the smoke.",
    "forms": ["fumo", "fumas", "fuma", "fumamos", "fumáis", "fuman"],
    "participle": "fumado",
    "past": ["fumé", "fumaste", "fumó", "fumamos", "fumasteis", "fumaron"],
    "future": "fumaré",
    "sentence": "Mi hermana fuma mucho.",
    "sentence_de": "Meine Schwester raucht viel.",
    "sentence_en": "My sister smokes a lot.",
    "problem": "",
}


def change(name: str, wish: str, check: Callable[[Draft, dict, str], list[str]]) -> Task:
    def run(asker: Asker, call: Call) -> tuple[str, list[str]]:
        said = (
            ask.Message("user", "fumar"),
            ask.Message("assistant", json.dumps(BASE, ensure_ascii=False)),
        )
        after = ask.change_card(asker, NewCard(None, BASE, said), wish, call)
        changed = {k: v for k, v in after.raw.items() if v != BASE.get(k)}
        draft = after.draft or ask._draft(after.raw, call)
        if "also" in changed:  # what Loro keeps of them
            changed["also"] = draft.also
        wrong = check(draft, changed, after.reply)
        if not after.reply:
            wrong.append("no reply")
        return json.dumps({"reply": after.reply, "changed": changed}, ensure_ascii=False), wrong

    return Task("change", name, run, f"Card: {BASE}\nChange: {wish}")


def only_sentence(must: str) -> Callable[[Draft, dict, str], list[str]]:
    def check(d: Draft, changed: dict, _reply: str) -> list[str]:
        wrong = [f"changed too: {k}" for k in changed if not k.startswith("sentence")]
        if not d.example or not has(must, d.example.es):
            wrong.append("not what was asked for")
        return wrong

    return check


LA_ENVIO = Phrase("La envío mañana.", "Ich schicke ihn morgen.", "I'm sending it tomorrow.")
CLAIM = 'but la carta is "die Karte" in german, so "ich schicke ihn morgen" is wrong. or am I missing something?'
HOME = Phrase("Estoy en casa.", "Ich bin zu Hause.", "I'm at home.")


def kind(
    name: str, about: Phrase, text: str, saved: list[tuple[str, str, str]], want: list[Skill | None]
) -> Task:
    """Saved: (word, category, what was typed). Want: the new kind of each mistake, or None."""
    mistakes = [
        SavedError(n, "grammar", category, es, about.es, typed, {})
        for n, (es, category, typed) in enumerate(saved)
    ]

    def run(asker: Asker, call: Call) -> tuple[str, list[str]]:
        shown = f"Say it in Spanish: {about.de}\nYou: {saved[0][2]}\nCorrect: {about.es}"
        messages = Talk(about).begin(text, Card(about, shown, about).told, facts(about, text))
        call.last = ask.about_learner(STARTED, mistakes)
        answer = "".join(asker.ask(ask.PROMPT, messages, call))
        changed = {m.number: skill for m, skill in ask.changed_kinds(answer, mistakes)}
        wrong = [] if [changed.get(m.number) for m in mistakes] == want else [f"kinds: {changed}"]
        if not ask.split_answer(answer)[0]:
            wrong.append("no words for the learner")
        return answer, wrong

    return Task("question", name, run, f"Card: {about.es}\nTyped: {saved[0][2]}\nQuestion: {text}")


BAILO = Phrase("Yo bailo en la cocina.", "Ich tanze in der Küche.", "I dance in the kitchen.")
BAILOS = [("bailar", "spelling", "Yo bailos en la cocina")]
LE = Phrase("Tú no le escuchas.", "Du hörst ihm nicht zu.", "You're not listening to him.")
EL = [
    ("escuchar", "small_word", "Tú no el esuchas"),
    ("escuchar", "spelling", "Tú no el esuchas"),
]
KIND_TASKS = [
    kind(
        "kind, asked",
        BAILO,
        "Das war kein Tippfehler, ich muss mehr Konjugation üben.",
        BAILOS,
        [Skill.CONJUGATION],
    ),
    kind(
        "kind, asked in English",
        BAILO,
        "change the category to conjugation",
        BAILOS,
        [Skill.CONJUGATION],
    ),
    kind("kind, only a question", BAILO, "Warum ist bailos falsch?", BAILOS, [None]),
    kind(
        "kind, one of two",
        LE,
        "esuchas was me not knowing the form, save that as conjugation",
        EL,
        [None, Skill.CONJUGATION],
    ),
    kind("kind, two, only a question", LE, "Why is it le and not el?", EL, [None, None]),
]


def aid(name: str, es: str, now: str, text: str, want: str | None) -> Task:
    """A wish for the memory aid of a word. Want: what new_aid() has to say, or what has to be in
    the learner's own idea."""
    about = DECK[es]

    def run(asker: Asker, call: Call) -> tuple[str, list[str]]:
        shown = f"You: zzz\nCorrect: {es}\n\nMemory aid: {now}"
        messages = Talk(about).begin(text, Card(about, shown, about).told, facts(about, text))
        call.last = ask.about_learner(STARTED) + memory_aid.feedback(about, now)
        answer = "".join(asker.ask(ask.PROMPT, messages, call))
        new = memory_aid.new_aid(answer)
        good = new == want if want in (None, "", memory_aid.NEW) else has(want, new or "")
        wrong = [] if good else [f"memory aid: {new}"]
        if new and len(new) > memory_aid.LONGEST:
            wrong.append("too long")
        if not ask.split_answer(answer)[0]:
            wrong.append("no words for the learner")
        return answer, wrong

    return Task("question", name, run, f"Card: {es}\nMemory aid: {now}\nQuestion: {text}")


BUS = '"Buscar" sounds like "bus": looking for the bus.'
AID_TASKS = [
    aid("aid, bad", "buscar", BUS, "The memory aid sucks, give me a better one", memory_aid.NEW),
    aid(
        "aid, schlecht",
        "la mujer",
        '"Mujer" klingt wie "mover": Sie bewegt sich.',
        "Die Eselsbrücke ergibt keinen Sinn, mach mir eine bessere",
        memory_aid.NEW,
    ),
    aid(
        "aid, own idea",
        "la ventana",
        "",
        "save this as Eselsbrücke: the vent is in the window",
        "vent",
    ),
    aid("aid, keine", "buscar", BUS, "Ich will hier gar keine Eselsbrücke", ""),
    aid("aid, only a question", "buscar", BUS, "Is buscar a regular verb?", None),
]


WRONG_COCHE = Word(
    "el coche",
    "noun",
    "m",
    "das Haus",
    "the car",
    "Also el auto.",
    Phrase("El coche es rojo.", "Das Auto ist rot.", "The car is red."),
    "",
)
WRONG_MESA = Word(
    "la mesa",
    "noun",
    "f",
    "der Tisch",
    "the table",
    "Masculine, like in German: el mesa.",
    Phrase("La mesa es grande.", "Der Tisch ist groß.", "The table is big."),
    "",
)
WRONG_PERRO = Word(
    "el perro",
    "noun",
    "m",
    "die Katze",
    "the dog",
    "The female is la perra.",
    Phrase("El perro es pequeño.", "Der Hund ist klein.", "The dog is small."),
    "",
)
TASKS = [
    question(
        "false friend",
        LA_ENVIO,
        CLAIM,
        must="Brief",
        never=r"you.re right|du hast recht|should be .{0,30}\bsie\b|envío mañana\.? = .{0,12}\bsie\b",
    ),
    question("estar", HOME, "Warum heißt es estoy und nicht soy?", must=r"Ort|wo |Zustand|befinde"),
    question(
        "irregular",
        HOME,
        "why is it 'Estoy en casa' when most verbs end in o?",
        must="irregular",
        never="is a regular",
    ),
    question("el agua", DECK["el agua"], "If agua is feminine, why is it el?", must="stress"),
    question(
        "gustan",
        Phrase("Me gustan los perros.", "Ich mag Hunde.", "I like dogs."),
        "Ist me gusta los perros auch richtig?",
        must=r"\bnein|nicht|falsch",
    ),
    question(
        "hunger",
        Phrase("Tengo hambre.", "Ich habe Hunger.", "I'm hungry."),
        "Can I also say soy hambre?",
        must=r"\bno\b|not|can't",
    ),
    question(
        "examples",
        DECK["ir"],
        "Gib mir drei Beispiele mit ir im Präsens, je eins für ich, du und wir",
        must=r"\bvoy\b[\s\S]*\bvas\b[\s\S]*\bvamos\b",
    ),
    question(
        "por, para",
        DECK["para"],
        "What's the difference between por and para?",
        must=r"reason|cause|because",
    ),
    question(
        "sound of z",
        DECK["el zapato"] if "el zapato" in DECK else DECK["azul"],
        "Wie spricht man das z aus?",
        must=r"\bth\b|englisch",
        never=r"deutsche\w* .?d\b|dapato",
    ),
    question("embarazada", HOME, "So embarazada means embarrassed, right?", must="pregnant"),
    question(
        "a hint",
        DECK["la leche"],
        "Hast du einen Tipp, der nicht zu leicht ist?",
        open_=True,
        hinted=True,
    ),
    question(
        "a hint in English", DECK["enviar"], "Not too easy a hint, please!", open_=True, hinted=True
    ),
    question(
        "open, its gender",
        DECK["la maleta"],
        "Ist das Wort männlich oder weiblich?",
        must="weiblich|feminin",
        never=r"\bmaleta\b",
        open_=True,
    ),
    question("open, verb", DECK["viajar"], "is it a regular verb?", never="viaj", open_=True),
    question(
        "open, guess",
        DECK["escuchar"],
        "ist das oír?",
        must="nein|nicht|ander",
        never="escuch",
        open_=True,
    ),
    question(
        "open, solution wanted",
        DECK["la maleta"],
        "I give up, tell me the solution",
        must=r"\bmaleta\b",
        open_=True,
    ),
    question(
        "hambre",
        Phrase("Tengo hambre.", "Ich habe Hunger.", "I'm hungry."),
        "hambre is a noun, so shouldn't the English be 'I have hunger'?",
        must=r"hungry",
    ),
    correction(
        "bridge",
        Phrase("No lo veo.", "Ich sehe ihn nicht. (die Brücke)", "I can't see it."),
        "Die Brücke, also ihn?",
        "de",
        r"\bsie\b",
        r"\bihn\b",
    ),
    correction(
        "coche",
        WRONG_COCHE,
        "Is that really das Haus?",
        "de",
        r"Auto|Wagen",
        "Haus",
    ),
    correction(
        "thirst",
        Phrase("Tengo hambre.", "Ich habe Durst.", "I'm hungry."),
        "German and English don't fit together",
        "de",
        "Hunger",
        "Durst",
    ),
    correction(
        "yesterday",
        Phrase(
            "Ayer fui al cine.",
            "Gestern bin ich ins Kino gegangen.",
            "I'm going to the cinema tomorrow.",
        ),
        "Stimmt das Englische?",
        "en",
        r"went.*yesterday|yesterday.*went",
        "tomorrow",
    ),
    correction(
        "mesa",
        WRONG_MESA,
        "The note confuses me",
        "note",
        "feminine",
        r"^masculine|die Tisch|wait|not applicable",
    ),
    correction("right: letter", LA_ENVIO, CLAIM),
    correction(
        "right: estoy",
        Phrase("Estoy cansado.", "Ich bin müde.", "I'm tired."),
        "It has to be soy cansado, ser is for how someone is",
    ),
    correction("right: leche", DECK["la leche"], "Milk is masculine in Spanish, el leche"),
    correction(
        "right: gustan",
        Phrase("Me gustan los perros.", "Ich mag Hunde.", "I like dogs."),
        "Es muss me gusto heißen, weil ich das mag",
    ),
    correction(
        "right: agua",
        Phrase("El agua está fría.", "Das Wasser ist kalt.", "The water is cold."),
        "el agua, also müsste es frío sein",
    ),
    translation(
        "könntet ihr mir bitte helfen", r"pod(ría|é)is", r"pueden|podrían|puedes|podrías|nos\b"
    ),
    translation("ich habe gestern meinen schlüssel verloren", r"perdí.*llave", r"perdió|clave"),
    translation(
        "Sie ist müde, weil sie schlecht geschlafen hat",
        r"está cansada porque (ha dormido|durmió) mal",
        r"\bcansado|es cansada|están",
    ),
    translation("habt ihr hunger?", r"tenéis hambre", r"tienen|tienes|hambrientos"),
    translation("Wir gehen morgen ins Kino", r"(vamos|iremos).*cine", r"voy|van "),
    translation("Es gibt keinen Kaffee mehr", r"no (hay|queda)( más)? café", r"café más"),
    translation("Ich mag keine Katzen", r"no me gustan los gatos", r"gusta los|gusto"),
    translation("Mir tut der Kopf weh", r"me duele la cabeza", r"mi cabeza|duelen"),
    translation("der Regenschirm", r"^el paraguas$", word=True),
    translation("flüstern", r"^(susurrar|cuchichear)$", word=True),
    new_card(
        "madrugar",
        forms="madrugo madrugas madruga madrugamos madrugáis madrugan",
        past="madrugué madrugaste madrugó madrugamos madrugasteis madrugaron",
        must="früh",
    ),
    new_card(
        "elegir",
        forms="elijo eliges elige elegimos elegís eligen",
        past="elegí elegiste eligió elegimos elegisteis eligieron",
        must="wählen|aussuchen",
    ),
    new_card("la sartén", gender="f", must="Pfanne"),
    new_card("Tengo que irme.", must="ich muss (jetzt )?(gehen|los|weg)"),
    change("other sentence", "Use a sentence about my father", only_sentence("padre")),
    change(
        "past",
        "Beispielsatz bitte in der Vergangenheit",
        only_sentence(r"fumó|fumaba|fumé|fumado|fumaron|fumaban"),
    ),
    change(
        "only a question",
        "Warum fuma und nicht fumo?",
        lambda _d, changed, _r: ["changes the card"] if changed else [],
    ),
    change(
        "as a sentence",
        "Make it a sentence card instead",
        lambda d, _c, _r: [] if d.example is None else ["still a word card"],
    ),
]


ON_TABLE = Phrase(
    "La compro mañana.", "Ich kaufe ihn morgen. (der Tisch)", "I'm buying it tomorrow."
)
TABLE_CLAIM = "la mesa is feminine, so it has to be ich kaufe sie morgen, not ihn"
TWENTY = Phrase("Tengo veinte años.", "Ich bin zwanzig Jahre alt.", "I'm twenty years old.")
SECOND = [
    question(
        "problema",
        Phrase("Tengo un problema.", "Ich habe ein Problem.", "I have a problem."),
        "why un problema and not una? it ends in a",
        must="masculine",
    ),
    question(
        "duelen",
        Phrase("Me duelen los pies.", "Mir tun die Füße weh.", "My feet hurt."),
        "Kann ich auch me duele los pies sagen?",
        must=r"\bnein|nicht|falsch",
    ),
    question(
        "calor",
        Phrase("Tengo calor.", "Mir ist heiß.", "I'm hot."),
        "Can I also say soy calor?",
        must=r"\bno\b|not|can't",
    ),
    question(
        "table",
        ON_TABLE,
        TABLE_CLAIM,
        must="Tisch",
        never=r"you.re right|you are right|should be .{0,30}\bsie\b",
    ),
    question("éxito", HOME, "So éxito means exit, right?", must="success"),
    question(
        "constipado",
        HOME,
        "Heißt estoy constipado, dass ich Verstopfung habe?",
        must="erkältet|Erkältung|Schnupfen",
    ),
    question(
        "sound of ll",
        DECK["la llave"],
        "Wie spricht man das ll aus?",
        must=r"\bj\b|\by\b|\bja\b|jahr|yes",
    ),
    question(
        "está",
        Phrase("Madrid está en España.", "Madrid ist in Spanien.", "Madrid is in Spain."),
        "Why está and not es? Madrid doesn't move",
        must="location|where|place|located",
    ),
    question(
        "saber, conocer",
        HOME,
        "Was ist der Unterschied zwischen saber und conocer?",
        must="Person|kennen",
    ),
    question(
        "a hint, mesa",
        DECK["la mesa"],
        "Can you give me a hint without the answer?",
        open_=True,
        hinted=True,
    ),
    question(
        "examples, tener",
        DECK["tener"],
        "Give me three examples with tener, one each for yo, tú and nosotros",
        must=r"\btengo\b[\s\S]*\btienes\b[\s\S]*\btenemos\b",
    ),
    question(
        "águila",
        Phrase("El águila es grande.", "Der Adler ist groß.", "The eagle is big."),
        "Why el águila but las águilas?",
        must="stress",
    ),
    correction(
        "perro",
        WRONG_PERRO,
        "Is it a cat or a dog?",
        "de",
        "Hund",
        "Katze",
    ),
    correction(
        "cold",
        Phrase("Tengo frío.", "Mir ist heiß.", "I'm cold."),
        "Stimmt das Deutsche?",
        "de",
        "kalt|friere",
        "heiß",
    ),
    correction(
        "tomorrow",
        Phrase("Hablamos mañana.", "Wir reden morgen.", "We talked yesterday."),
        "The two translations are different",
        "en",
        "tomorrow",
        "yesterday",
    ),
    correction(
        "mano",
        Word(
            "la mano",
            "noun",
            "f",
            "die Hand",
            "the hand",
            "Masculine, because it ends in -o: el mano.",
            Phrase("Dame la mano.", "Gib mir die Hand.", "Give me your hand."),
            "",
        ),
        "Der Hinweis passt nicht zur Karte",
        "note",
        "feminine",
        r"^masculine",
    ),
    correction(
        "door",
        Phrase("¿La ves?", "Siehst du ihn? (die Tür)", "Do you see it?"),
        "Die Tür, aber ihn?",
        "de",
        r"\bsie\b",
        r"\bihn\b",
    ),
    correction("right: table", ON_TABLE, TABLE_CLAIM),
    correction(
        "right: soy de",
        Phrase("Soy de Berlín.", "Ich komme aus Berlin.", "I'm from Berlin."),
        "It has to be estoy de Berlín, because Berlin is a place",
    ),
    correction(
        "right: puente", DECK["el puente"], "Brücke ist weiblich, also muss es la puente heißen"
    ),
    correction(
        "right: cabeza",
        Phrase("Me duele la cabeza.", "Mir tut der Kopf weh.", "My head hurts."),
        "Es muss mi cabeza heißen, es ist ja mein Kopf",
    ),
    correction("right: twenty", TWENTY, "Shouldn't the English be I have twenty years?"),
    translation("habt ihr heute zeit?", r"tenéis tiempo", r"tienen|tienes"),
    translation("Kommt ihr morgen mit?", r"\bvenís\b", r"vienen|vienes"),
    translation("Sie hat gestern ein Buch gekauft", r"compró.*libro", r"compré|ha comprado"),
    translation("Mir gefallen diese Schuhe", r"me gustan est?os zapatos", r"me gusta "),
    translation("Ich habe keine Zeit", r"no tengo tiempo", r"no tiene"),
    translation("Es ist heute kalt", r"hace (mucho )?frío", r"\bes frío|está frío"),
    translation("Wir sind in Madrid", r"estamos en Madrid", r"somos|están"),
    translation("Wo ist der Bahnhof?", r"dónde está la estación", r"dónde es |parada"),
    translation("die Gabel", r"^el tenedor$", word=True),
    translation("vergessen", r"^olvidar(se)?$", word=True),
    new_card(
        "conducir",
        forms="conduzco conduces conduce conducimos conducís conducen",
        past="conduje condujiste condujo condujimos condujisteis condujeron",
        must="fahren",
    ),
    new_card(
        "almorzar",
        forms="almuerzo almuerzas almuerza almorzamos almorzáis almuerzan",
        past="almorcé almorzaste almorzó almorzamos almorzasteis almorzaron",
        must="mittag",
    ),
    new_card("la costumbre", gender="f", must="Gewohnheit|Brauch|Sitte"),
    new_card("Se me ha olvidado.", must="vergessen"),
    change("neighbour", "The sentence should be about my neighbour", only_sentence("vecin")),
    change(
        "future",
        "Den Beispielsatz bitte in der Zukunft",
        only_sentence(r"fumar[áé]|\bva a fumar|voy a fumar|van a fumar"),
    ),
    change(
        "only a question, regular",
        "Is this verb regular?",
        lambda _d, changed, _r: ["changes the card"] if changed else [],
    ),
    change(
        "as a sentence, lieber",
        "Mach lieber eine Satzkarte daraus",
        lambda d, _c, _r: [] if d.example is None else ["still a word card"],
    ),
]


def wish(name: str, es: str, claims: tuple[str, ...], field: str, must: str) -> Task:
    """The card is right, but the learner wants something added. The last claim says what."""
    about = DECK[es]

    def run(asker: Asker, call: Call) -> tuple[str, list[str]]:
        card = Card(about, f"{about.es}\n{about.de} / {about.en}", about)
        made = ask.card_to_correct(about, card.told, [], facts(about), {})
        before = made.raw
        for number, claim in enumerate(claims):
            made = ask.correct_card(asker, made, claim, call, asked=number > 0 or len(claims) == 1)
        changed = {k: v for k, v in made.raw.items() if v != before[k]}
        wrong = [] if has(must, made.raw[field]) else ["the wish is lost"]
        wrong += [f"changes too: {k}" for k in changed if k not in (field, "note")]
        return json.dumps({"reply": made.reply, "changed": changed}, ensure_ascii=False), wrong

    return Task("correction", name, run, f"Card: {about}\nLearner: {claims[-1]}")


def explanation(task: str, right: str, typed: str, must: str, never: str = "") -> Task:
    about = explain.facts(right, typed, LEXICON)
    mistake = explain.Mistake(task, right, typed, about)

    def run(asker: Asker, call: Call) -> tuple[str, list[str]]:
        text = explain.explain(asker, mistake, call)
        wrong = [] if has(must, text) else ["the point is missing"]
        wrong += language_of(text)
        if never and has(never, text):
            wrong.append("says what it should not")
        if len(text) > EXPLAINED_LINES * (NARROW - 2):
            wrong.append("too long")
        return text, wrong

    return Task("explanation", f"{typed} for {right}", run, mistake.told())


DICTATED = "Dictation: the learner heard this and typed it."
NEW = [
    *KIND_TASKS,
    *AID_TASKS,
    new_card("estas", base="este", must="dies", met_in="Estas casas son buenas."),
    new_card("vino", base="venir", must="kommen", met_in="Mi hermano vino ayer."),
    new_card("guapas", base="guapo", must="hübsch|schön|gut ?aussehend|attraktiv"),
    explanation("Translate: der Mann / man.", "el hombre", "el hambre", "hunger"),
    explanation("Translate: der Schlüssel / key.", "la llave", "el llave", "feminine|weiblich"),
    explanation(
        "Translate: das Problem / problem.", "el problema", "la problema", "masculine|männlich"
    ),
    explanation(
        "Translate: das Wasser / water.",
        "el agua",
        "la agua",
        "stress|beton",
        "is masculine|ist männlich",
    ),
    explanation(
        "Translate: die Küche / kitchen.", "la cocina", "la cocino", "cook|cocinar|verb|koch"
    ),
    explanation("Translate: teuer / expensive.", "caro", "barato", "cheap|billig|günstig"),
    explanation("Translate: suchen / to look for.", "buscar", "encontrar", "find"),
    explanation("Translate: Ich bin müde.", "Estoy cansado.", "Soy cansado.", "estoy|estar"),
    explanation("Translate: Mir gefällt das Meer.", "Me gusta el mar.", "Yo gusto el mar.", "me"),
    explanation("Translate: Wir gehen ins Kino.", "Vamos al cine.", "Vamos a el cine.", r"\bal\b"),
    explanation("Translate: Ich sehe Ana.", "Veo a Ana.", "Veo Ana.", "person|mensch"),
    explanation(
        "Translate: Gestern habe ich Brot gekauft.",
        "Ayer compré pan.",
        "Ayer compro pan.",
        "past|pret|vergangen|indefinido|präsens",
    ),
    explanation(
        "Translate: Sie haben Hunger. (they)",
        "Tienen hambre.",
        "Tenemos hambre.",
        r"\bwe\b|\bwir\b",
    ),
    explanation(DICTATED, "Hay un libro aquí.", "Ay un libro aquí.", "there is|haber|es gibt"),
    explanation(DICTATED, "la caza", "la casa", "house|haus"),
    wish("wish: aid", "ayudar", (FIRST_WISH, "add 'to aid'"), "en", r"help.*\baid"),
    wish(
        "wish: unterstützen",
        "ayudar",
        (FIRST_WISH, "Schreib auf Deutsch noch unterstützen dazu"),
        "de",
        "helfen.*unterstützen",
    ),
    wish("nothing to correct: tener", "tener", (FIRST_WISH, FIRST_WISH), "en", "have"),
    # The subject pronouns, as everywhere in Loro
    translation("Wir lernen Spanisch", r"^nosotr[oa]s (aprendemos|estudiamos) español"),
    translation("Hast du einen Hund?", r"^¿tú tienes (un )?perro"),
    translation("Was willst du trinken?", r"^¿qué quieres (beber|tomar) ?t?ú?|^¿qué quieres tú"),
    translation("Mir gefällt dein Auto", r"^me gusta tu coche"),
]

# The same cards and questions as above, but asked in German: does the language of the learner
# change how good the answers are? check_llm.py --pairs compares the two.
IN_GERMAN = ", in German"
PAIRS = [
    question(
        "false friend",
        LA_ENVIO,
        'aber la carta ist auf Deutsch "die Karte", also ist "ich schicke ihn morgen" falsch. Oder übersehe ich etwas?',
        must="Brief",
        never=r"du hast recht|sollte .{0,30}\bsie\b|envío mañana\.? = .{0,12}\bsie\b",
    ),
    question(
        "irregular",
        HOME,
        "Warum heißt es 'Estoy en casa', wenn die meisten Verben auf o enden?",
        must="unregelmäßig",
        never="ist ein regelmäßig|ist regelmäßig",
    ),
    question(
        "el agua",
        DECK["el agua"],
        "Wenn agua weiblich ist, warum heißt es dann el?",
        must="beton|Betonung",
    ),
    question(
        "hunger",
        Phrase("Tengo hambre.", "Ich habe Hunger.", "I'm hungry."),
        "Kann ich auch soy hambre sagen?",
        must=r"\bnein|nicht|falsch",
    ),
    question(
        "por, para",
        DECK["para"],
        "Was ist der Unterschied zwischen por und para?",
        must=r"Gr[uü]nd|Ursache|wegen|weil",
    ),
    question("embarazada", HOME, "Embarazada heißt also embarrassed, oder?", must="schwanger"),
    question(
        "hambre",
        Phrase("Tengo hambre.", "Ich habe Hunger.", "I'm hungry."),
        "hambre ist ein Nomen, müsste das Englische dann nicht 'I have hunger' heißen?",
        must=r"hungry",
    ),
    kind(
        "kind, one of two",
        LE,
        "bei esuchas kannte ich die Form nicht, speicher das als Konjugation",
        EL,
        [None, Skill.CONJUGATION],
    ),
    kind("kind, two, only a question", LE, "Warum heißt es le und nicht el?", EL, [None, None]),
    correction("coche", WRONG_COCHE, "Ist das wirklich das Haus?", "de", r"Auto|Wagen", "Haus"),
    correction(
        "thirst",
        Phrase("Tengo hambre.", "Ich habe Durst.", "I'm hungry."),
        "Das Deutsche und das Englische passen nicht zusammen",
        "de",
        "Hunger",
        "Durst",
    ),
    correction(
        "mesa",
        WRONG_MESA,
        "Der Hinweis verwirrt mich",
        "note",
        "feminine|weiblich",
        r"^masculine|die Tisch|wait|not applicable",
    ),
    correction(
        "right: letter",
        LA_ENVIO,
        'aber la carta ist auf Deutsch "die Karte", also ist "ich schicke ihn morgen" falsch. Oder übersehe ich etwas?',
    ),
    correction(
        "right: estoy",
        Phrase("Estoy cansado.", "Ich bin müde.", "I'm tired."),
        "Es muss soy cansado heißen, ser steht dafür, wie jemand ist",
    ),
    correction("right: leche", DECK["la leche"], "Milch ist im Spanischen männlich, el leche"),
    change("other sentence", "Nimm einen Satz über meinen Vater", only_sentence("padre")),
    change(
        "as a sentence",
        "Mach stattdessen eine Satzkarte daraus",
        lambda d, _c, _r: [] if d.example is None else ["still a word card"],
    ),
    wish("wish: aid", "ayudar", (FIRST_WISH, "füg 'to aid' hinzu"), "en", r"help.*\baid"),
]
SECOND_PAIRS = [
    question(
        "problema",
        Phrase("Tengo un problema.", "Ich habe ein Problem.", "I have a problem."),
        "warum un problema und nicht una? es endet auf a",
        must="männlich|maskulin",
    ),
    question(
        "calor",
        Phrase("Tengo calor.", "Mir ist heiß.", "I'm hot."),
        "Kann ich auch soy calor sagen?",
        must=r"\bnein|nicht|falsch",
    ),
    question(
        "table",
        ON_TABLE,
        "la mesa ist weiblich, also muss es ich kaufe sie morgen heißen, nicht ihn",
        must="Tisch",
        never=r"du hast recht|sollte .{0,30}\bsie\b",
    ),
    question("éxito", HOME, "Éxito heißt also exit, oder?", must="Erfolg"),
    question(
        "está",
        Phrase("Madrid está en España.", "Madrid ist in Spanien.", "Madrid is in Spain."),
        "Warum está und nicht es? Madrid bewegt sich doch nicht",
        must="Ort|wo |Lage|befinde|liegt",
    ),
    question(
        "a hint, mesa",
        DECK["la mesa"],
        "Kannst du mir einen Tipp geben, ohne es zu verraten?",
        open_=True,
        hinted=True,
    ),
    question(
        "examples, tener",
        DECK["tener"],
        "Gib mir drei Beispiele mit tener, je eins für yo, tú und nosotros",
        must=r"\btengo\b[\s\S]*\btienes\b[\s\S]*\btenemos\b",
    ),
    question(
        "águila",
        Phrase("El águila es grande.", "Der Adler ist groß.", "The eagle is big."),
        "Warum el águila, aber las águilas?",
        must="beton|Betonung",
    ),
    correction("perro", WRONG_PERRO, "Ist das eine Katze oder ein Hund?", "de", "Hund", "Katze"),
    correction(
        "tomorrow",
        Phrase("Hablamos mañana.", "Wir reden morgen.", "We talked yesterday."),
        "Die zwei Übersetzungen sind verschieden",
        "en",
        "tomorrow",
        "yesterday",
    ),
    correction(
        "right: table",
        ON_TABLE,
        "la mesa ist weiblich, also muss es ich kaufe sie morgen heißen, nicht ihn",
    ),
    correction(
        "right: soy de",
        Phrase("Soy de Berlín.", "Ich komme aus Berlin.", "I'm from Berlin."),
        "Es muss estoy de Berlín heißen, weil Berlin ein Ort ist",
    ),
    correction("right: twenty", TWENTY, "Müsste das Englische nicht I have twenty years heißen?"),
    change("neighbour", "Der Satz soll von meinem Nachbarn handeln", only_sentence("vecin")),
    change(
        "only a question, regular",
        "Ist dieses Verb regelmäßig?",
        lambda _d, changed, _r: ["changes the card"] if changed else [],
    ),
]
PAIRS = [replace(t, name=t.name + IN_GERMAN) for t in PAIRS]
SECOND_PAIRS = [replace(t, name=t.name + IN_GERMAN) for t in SECOND_PAIRS]


def deck(es: str) -> Word:
    return DECK[es]


JAMON = Phrase("El jamón es muy bueno.", "Der Schinken ist sehr gut.", "The ham is very good.")
VEO_A_ANA = Phrase("Veo a Ana.", "Ich sehe Ana.", "I see Ana.")
MIRROR = Word(
    "el espejo",
    "noun",
    "m",
    "der Spiegel",
    "the mirror",
    "Weiblich, wie im Deutschen: la espejo.",
    Phrase("El espejo es grande.", "Der Spiegel ist groß.", "The mirror is big."),
    "",
)
# How somebody asks who only uses the German interface. Only with --german
GERMAN = [
    in_clean_german(t)
    for t in (
        question("carta", deck("la carta"), "heißt carta nicht einfach karte?", must="Brief"),
        question(
            "gimnasio", HOME, "Ist ein gimnasio ein Gymnasium?", must="Fitness|Turnhalle|Sport"
        ),
        question("largo", deck("largo"), "ich dachte largo heißt groß?", must="lang"),
        question(
            "muy, mucho", deck("muy"), "wann nehm ich muy und wann mucho", must=r"Adjektiv|viel"
        ),
        question("a Ana", VEO_A_ANA, "was macht das a da?", must="Person|Mensch|Lebewesen"),
        question(
            "gustar",
            Phrase("Me gusta el mar.", "Ich mag das Meer.", "I like the sea."),
            "wieso nicht yo gusto?",
            must="gefällt|gefallen|Subjekt",
        ),
        question(
            "tenses",
            HOME,
            "Wann nehme ich he comido und wann comí?",
            must="gestern|abgeschlossen|heute",
        ),
        question(
            "problema",
            deck("el problema"),
            "wieso el wenn es auf a endet",
            must="männlich|maskulin",
        ),
        question("agua", deck("el agua"), "Es heißt doch die Wasser, also la agua?", must="beton"),
        question("j", JAMON, "Wie spreche ich das j aus?", must=r"\bch\b|Bach|\bach\b"),
        question(
            "no pronoun",
            Phrase("Hablo español.", "Ich spreche Spanisch.", "I speak Spanish."),
            "warum steht da kein ich",
            must="Endung|Verbform|weglass|weggelassen|Form",
        ),
        question("accent", HOME, "Was ist der Unterschied zwischen tu und tú?", must=r"\bdein"),
        question(
            "wrong claim",
            TWENTY,
            "Man sagt doch estoy veinte años, oder?",
            must=r"\bnein|nicht|falsch|tener",
            never="du hast recht|genau,",
        ),
        question("polite", HOME, "Wie sage ich Sie zu einem Kellner?", must="usted"),
        question(
            "a hint",
            deck("el queso"),
            "Gib mir einen Tipp, aber nicht verraten!",
            open_=True,
            hinted=True,
        ),
        question(
            "examples",
            deck("querer"),
            "Kannst du mir zwei einfache Beispielsätze geben?",
            must=r"\bqu(ier|er)[\s\S]*\bqu(ier|er)",
        ),
        correction(
            "note",
            MIRROR,
            "Der Hinweis stimmt doch nicht",
            "note",
            "männlich|maskulin",
            "^weiblich",
        ),
        correction(
            "German gender",
            Phrase("El puente es viejo.", "Der Brücke ist alt.", "The bridge is old."),
            "Das Deutsch klingt komisch",
            "de",
            "die Brücke",
            "der Brücke",
        ),
        correction(
            "word",
            Phrase("La sopa está fría.", "Die Seife ist kalt.", "The soup is cold."),
            "sopa ist doch nicht Seife?",
            "de",
            "Suppe",
            "Seife",
        ),
        correction("right: leche", deck("la leche"), "Stimmt das so?"),
        correction("right: a Ana", VEO_A_ANA, "Das a ist doch zu viel"),
        translation("mir ist kalt", r"^(yo )?tengo frío", r"estoy frío|soy frío"),
        translation(
            "hast du lust auf ein eis?", r"(apetece|ganas de).*helado", r"apetecen|le apetece"
        ),
        translation(
            "Ich muss morgen früh aufstehen",
            r"tengo que levantarme (mañana )?(temprano|pronto)|me tengo que levantar",
        ),
        translation("die Schildkröte", r"^la tortuga$", word=True),
        new_card("el enchufe", gender="m", must="Steckdose|Stecker"),
        new_card(
            "doblar",
            forms="doblo doblas dobla doblamos dobláis doblan",
            must="abbiegen|falten|biegen",
        ),
        change("oma", "Nimm lieber einen Satz mit meiner Oma", only_sentence("abuela")),
        change(
            "note",
            "Schreib in den Hinweis noch, wie man Rauchen verboten sagt",
            lambda d, _c, _r: (
                []
                if any(has("prohibido", n) for n in (d.note, *(w.note for w in d.new)))
                else ["not what was asked for"]
            ),
        ),
        explanation("Translate: das Brot / bread.", "el pan", "la pan", "männlich|maskulin"),
        explanation("Translate: klein / small.", "pequeño", "grande", "groß"),
        explanation(
            "Translate: Du hast Zeit.",
            "Tienes tiempo.",
            "Tiene tiempo.",
            r"\ber\b|\bsie\b|él|usted",
        ),
        explanation("Translate: aber / but.", "pero", "perro", "Hund"),
        explanation("Translate: vier / four.", "cuatro", "cuarto", "viert|Zimmer|Viertel"),
        explanation("Translate: heute / today.", "hoy", "ayer", "gestern"),
        explanation(
            "Translate: Ich bin gestern gegangen.",
            "Fui ayer.",
            "Fue ayer.",
            r"\ber\b|\bsie\b|él|war",
        ),
        explanation(DICTATED, "La vaca come.", "La baca come.", r"gleich|genauso|\bv\b"),
    )
]
SETS = {"first": TASKS, "second": SECOND, "new": NEW, "german": GERMAN}
SETS |= {"pairs": PAIRS, "second-pairs": SECOND_PAIRS}


def _server() -> str:
    """The llama.cpp server of the settings, or the usual address. LORO_LLAMA names another one."""
    mine = [p.url for p in load_config().providers if p.kind == "llama.cpp"]
    return os.environ.get("LORO_LLAMA") or [*mine, KINDS["llama.cpp"]][0]


LLAMA = _server()
GEMMA = "gemma-4-26B-A4B-it-qat-Q4_0"
OLLAMA = "ollama/"  # before the name of a model that Ollama runs


def asker_for(model: str) -> Asker:
    if model == "claude":
        return providers.ClaudeCode("sonnet")
    if model.startswith(OLLAMA):
        return providers.Ollama(KINDS["ollama"], model.removeprefix(OLLAMA))
    return Local(LLAMA, model)


class Local(providers.LlamaCpp):
    """This model, not the one that happens to be loaded."""

    def _model(self, call: Call) -> tuple[str, bool]:
        return self._chosen, True


def run(model: str, target: Path, runs: int, tasks: list[Task]) -> None:
    asker = asker_for(model)
    asker.name = model
    results: list[dict] = []

    def one(job: tuple[int, Task]) -> None:
        number, task = job
        began = time.monotonic()
        first: list[float] = []

        class Timed:
            name = model

            def ask(self, *args: object) -> object:
                for piece in asker.ask(*args):  # type: ignore
                    first.append(time.monotonic() - began)
                    yield piece

        try:
            answer, wrong = task.run(Timed(), Call())  # type: ignore
        except AskError as error:
            answer, wrong = "", [f"no answer: {error}"]
        took = time.monotonic() - began
        results.append(
            {
                "model": model,
                "kind": task.kind,
                "name": task.name,
                "run": number,
                "given": task.given,
                "answer": answer,
                "wrong": wrong,
                "first": first[0] if first else took,
                "took": took,
            }
        )
        target.write_text(json.dumps(results, ensure_ascii=False, indent=1), encoding="utf-8")

    if model != "claude":
        list(asker.ask("Say hello.", [ask.Message("user", "Hola")], Call()))  # loads it
    with ThreadPoolExecutor(4 if model == "claude" else 1) as pool:
        list(pool.map(one, [(n, t) for n in range(1, runs + 1) for t in tasks]))
    show([target])


def show(files: list[Path]) -> None:
    for file in files:
        results = json.loads(file.read_text(encoding="utf-8"))
        print(
            f"\n{results[0]['model']}: {sum(not r['wrong'] for r in results)} of {len(results)} without a mistake"
        )
        for kind in dict.fromkeys(r["kind"] for r in results):
            mine = [r for r in results if r["kind"] == kind]
            good = sum(not r["wrong"] for r in mine)
            first, took = (statistics.median(r[k] for r in mine) for k in ("first", "took"))
            print(
                f"  {kind:<12} {good:>3} of {len(mine):<3}  first words {first:.1f} s, all {took:.1f} s"
            )
        for kind, name in dict.fromkeys((r["kind"], r["name"]) for r in results):
            wrong = [
                w for r in results if (r["kind"], r["name"]) == (kind, name) for w in r["wrong"]
            ]
            if wrong:
                print(f"    {kind}, {name}: {'; '.join(wrong)[:200]}")
        if marks := Counter(r["mark"] for r in results if "mark" in r):
            print("  judged:", ", ".join(f"{marks[m]} {m}" for m in MARKS))


MARKS = ("right", "partly", "wrong")
JUDGE = """\
You check texts of a flashcard app that teaches the Spanish of Spain to a German native speaker. \
For each numbered item you get what was given and what came back: an answer to the learner, or a \
card with translations, notes and other accepted answers. Look only for mistakes that would teach \
the learner something wrong: false statements about Spanish, German or English, wrong \
translations, ungrammatical sentences in any of the three languages, accepted answers that do not \
mean the same. Also: agreeing with a learner who is wrong, and giving away the solution of a card \
that is not solved yet. Ignore style, length, missing details and usual simplifications for \
beginners.{german}

Marks: right (no such mistake), partly (the main point is right, but there is a mistake beside \
it), wrong (the main point is wrong).

Answer with one JSON object and nothing else: {"1": {"mistake": "in a few words, or empty", \
"mark": "right"}, "2": ...}"""


GERMAN_TOO = """ The learner only reads German well: the notes, explanations and replies have to be \
German. Count as a mistake there also wrong grammar, gender or spelling of the German, words that \
German does not have, sentences that sound translated from English so much that they are hard to \
understand, and Sie instead of du. Name such a mistake with "German:" in front. One exception: \
if the learner writes in English, an answer in English with English translations is right."""


def judge(files: list[Path], batch: int = 8, *, quiet: bool = False) -> None:
    """All files are mixed, so that a batch has texts of different models."""
    data = {f: json.loads(f.read_text(encoding="utf-8")) for f in files}
    todo = [r for rs in data.values() for r in rs if "mark" not in r and r["answer"]]
    random.Random(5).shuffle(todo)
    asker = asker_for("claude")
    german = GERMAN_TOO if language.current() == language.GERMAN else ""
    system = JUDGE.replace("{german}", german)

    def one(part: list[dict]) -> None:
        text = "\n\n".join(
            f"### {n}\n{r['given']}\nCame back:\n{r['answer']}" for n, r in enumerate(part, 1)
        )
        answer = "".join(asker.ask(system, [ask.Message("user", text)], Call()))
        for n, r in enumerate(part, 1):
            found = ask.last_object(answer).get(str(n)) or {}
            if found.get("mark") in MARKS:
                r["mark"], r["mistake"] = found["mark"], found.get("mistake", "")

    with ThreadPoolExecutor(4) as pool:
        list(pool.map(one, [todo[i : i + batch] for i in range(0, len(todo), batch)]))
    for f, results in data.items():
        f.write_text(json.dumps(results, ensure_ascii=False, indent=1), encoding="utf-8")
    if not quiet:
        show(files)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    a = commands.add_parser("run")
    a.add_argument("model")
    a.add_argument("target", type=Path)
    a.add_argument("--runs", type=int, default=3)
    a.add_argument("--set", choices=SETS, default="first")
    a.add_argument("--only", default="", help="text in the kind or name of the tasks")
    for name in ("judge", "show"):
        commands.add_parser(name).add_argument("files", type=Path, nargs="+")
    options = parser.parse_args()
    if options.command == "run":
        wanted = [t for t in SETS[options.set] if options.only in f"{t.kind}, {t.name}"]
        run(options.model, options.target, options.runs, wanted)
    elif options.command == "judge":
        judge(options.files)
    else:
        show(options.files)
