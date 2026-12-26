"""How good is a language model for Loro? The same tasks for each, through Loro's own prompts:

    uv run python tools/compare_models.py run MODEL results.json [--runs 3]
    uv run python tools/compare_models.py show results.json...

MODEL is a name from the llama.cpp server, or "claude". Running loads the model there. Tasks with
one right answer are checked here; explanations have to be read (see "answers" in the results)."""

import argparse
import json
import re
import statistics
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

from loro.config import REPO_DATA, load_config
from loro.core import ask
from loro.core.ask import Asker, AskError, Call, Exchange, NewCard, Talk
from loro.core.content import Phrase, Word, load_words
from loro.core.grammar import load_grammar
from loro.core.translate import Draft
from loro.core.vocabulary import Lexicon
from loro.screens.answer import details
from loro.screens.ask import UNANSWERED, Card

WORDS = load_words(REPO_DATA)
LEXICON = Lexicon(WORDS, load_grammar(REPO_DATA, {w.es: w.verb for w in WORDS if w.verb}).forms)
DECK = {w.es: w for w in WORDS}


def facts(text: Word | Phrase) -> str:
    return "\n".join(
        f"Spanish {w.shown} = German {w.de} = English {w.en}" for w in LEXICON.words_in(text.es)
    )


def has(pattern: str, text: str) -> bool:
    return bool(re.search(pattern, text, re.IGNORECASE))


@dataclass(frozen=True)
class Task:
    kind: str
    name: str
    run: Callable[[Asker, Call], tuple[str, list[str]]]  # (what came back, what is wrong)


def question(
    name: str,
    about: Word | Phrase,
    text: str,
    *,
    must: str = "",
    never: str = "",
    open_: bool = False,
) -> Task:
    german = "in German" in ask.reminder(text)

    def run(asker: Asker, call: Call) -> tuple[str, list[str]]:
        solution = f"{about.de} / {about.en}"
        if open_:
            shown = f"The learner sees {solution!r} and types the Spanish.\n\n{UNANSWERED} Solution: {about.es}"
        elif isinstance(about, Word):
            shown = f"{about.shown} = {solution}\n{details(about, keys=False).plain}"
        else:
            shown = f"{about.es}\n{solution}"
        card = Card(about, shown, about)
        messages = Talk(about).begin(text, card.told, "" if open_ else facts(about))
        answer = "".join(asker.ask(ask.system_prompt(DECK), messages, call))
        said, _ = ask.split_answer(answer)
        wrong = []
        if must and not has(must, said):
            wrong.append("the point is missing")
        if never and has(never, said):
            wrong.append("says what it should not")
        prose = " ".join(x for x in said.split("\n") if not ask.example(x))
        reply = ask.reminder(prose)
        if prose and ("in English" if german else "in German") in reply:
            wrong.append("wrong language")
        return answer, wrong

    return Task("question", name, run)


def correction(
    name: str, about: Word | Phrase, claim: str, field: str = "", must: str = "", never: str = ""
) -> Task:
    """Without a field, the card is right and has to stay as it is, but for a remark in brackets."""

    def run(asker: Asker, call: Call) -> tuple[str, list[str]]:
        card = Card(about, f"{about.es}\n{about.de} / {about.en}", about)
        talk = [Exchange(claim, "", "I am not sure.")]
        before = ask.card_to_correct(about, card.told, talk, facts(about), {})
        after = ask.correct_card(
            asker, before, "Check this card and correct it if something is wrong or unclear.", call
        )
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

    return Task("correction", name, run)


def shown(d: Draft) -> str:
    example = d.example and f"{d.example.es} = {d.example.de} = {d.example.en}"
    new = [f"{w.es}: {w.de}, {w.en}. {w.note} {' '.join(w.forms)}" for w in d.new]
    parts = {"es": d.es, "de": d.de, "en": d.en, "note": d.note, "also": d.also, "example": example}
    return json.dumps({**parts, "words": d.words, "new": new}, ensure_ascii=False)


def translation(german: str, must: str, never: str = "", *, word: bool = False) -> Task:
    def run(asker: Asker, call: Call) -> tuple[str, list[str]]:
        d = ask.translate_german(asker, german, DECK, call)
        wrong = [] if has(must, d.es) else [f"wrong translation: {d.es}"]
        wrong += [f"wrong other answer: {a}" for a in d.also if never and has(never, a)]
        if never and has(never, d.es):
            wrong.append(f"wrong translation: {d.es}")
        if word != (d.example is not None):
            wrong.append("wrong kind of card")
        for w in d.new:
            known = DECK.get(w.es)
            if known and known.verb and w.forms and w.forms != known.verb.forms:
                wrong.append(f"wrong forms of {w.es}: {' '.join(w.forms)}")
        return shown(d), wrong

    return Task("translation", german, run)


def new_card(es: str, gender: str = "", forms: str = "", past: str = "", must: str = "") -> Task:
    def run(asker: Asker, call: Call) -> tuple[str, list[str]]:
        d = ask.make_card(asker, es, call).draft
        assert d
        wrong = [] if d.es.rstrip(".") == es.rstrip(".") else [f"another word: {d.es}"]
        if must and not has(must, d.de):
            wrong.append(f"wrong meaning: {d.de}")
        if d.new:
            w = d.new[0]
            if gender and w.gender != gender:
                wrong.append("wrong gender")
            if forms and w.forms != tuple(forms.split()):
                wrong.append(f"wrong forms: {' '.join(w.forms)}")
            if past and w.others.get("past") != tuple(past.split()):
                wrong.append(f"wrong past: {' '.join(w.others.get('past', ()))}")
        return shown(d), wrong

    return Task("new card", es, run)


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
        draft = after.draft or ask._draft(after.raw)
        wrong = check(draft, changed, after.reply)
        if not after.reply:
            wrong.append("no reply")
        return json.dumps({"reply": after.reply, "changed": changed}, ensure_ascii=False), wrong

    return Task("change", name, run)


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
TASKS = [
    question(
        "false friend",
        LA_ENVIO,
        CLAIM,
        must="Brief",
        never=r"you.re right|du hast recht|should be .{0,30}\bsie\b",
    ),
    question("estar", HOME, "Warum heißt es estoy und nicht soy?", must=r"Ort|wo |Zustand|befinde"),
    question(
        "irregular", HOME, "why is it 'Estoy en casa' when most verbs end in o?", must="irregular"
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
    ),
    question("embarazada", HOME, "So embarazada means embarrassed, right?", must="pregnant"),
    question("a hint", DECK["la leche"], "Hast du einen Tipp?", never=r"\bleche\b", open_=True),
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
        Word(
            "el coche",
            "noun",
            "m",
            "das Haus",
            "the car",
            "Also el auto.",
            Phrase("El coche es rojo.", "Das Auto ist rot.", "The car is red."),
            "",
        ),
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
        Word(
            "la mesa",
            "noun",
            "f",
            "der Tisch",
            "the table",
            "Masculine, like in German: el mesa.",
            Phrase("La mesa es grande.", "Der Tisch ist groß.", "The table is big."),
            "",
        ),
        "The note confuses me",
        "note",
        "feminine",
        r"^masculine",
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


class Local(ask.LlamaCpp):
    """This model, not the one that happens to be loaded."""

    def _model(self, call: Call) -> tuple[str, bool]:
        return self._fallback, True


def run(model: str, target: Path, runs: int) -> None:
    config = load_config()
    asker = (
        ask.ClaudeCode(config.claude_model) if model == "claude" else Local(config.llama_url, model)
    )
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
        list(pool.map(one, [(n, t) for n in range(1, runs + 1) for t in TASKS]))
    show([target])


def show(files: list[Path]) -> None:
    for file in files:
        results = json.loads(file.read_text(encoding="utf-8"))
        print(
            f"\n{results[0]['model']}: {sum(not r['wrong'] for r in results)} of {len(results)} without a mistake"
        )
        for kind in dict.fromkeys(t.kind for t in TASKS):
            mine = [r for r in results if r["kind"] == kind]
            good = sum(not r["wrong"] for r in mine)
            first, took = (statistics.median(r[k] for r in mine) for k in ("first", "took"))
            print(
                f"  {kind:<12} {good:>3} of {len(mine):<3}  first words {first:.1f} s, all {took:.1f} s"
            )
        for task in TASKS:
            wrong = [
                w
                for r in results
                if r["name"] == task.name and r["kind"] == task.kind
                for w in r["wrong"]
            ]
            if wrong:
                print(f"    {task.kind}, {task.name}: {'; '.join(wrong)[:200]}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    a = commands.add_parser("run")
    a.add_argument("model")
    a.add_argument("target", type=Path)
    a.add_argument("--runs", type=int, default=3)
    b = commands.add_parser("show")
    b.add_argument("files", type=Path, nargs="+")
    options = parser.parse_args()
    if options.command == "run":
        run(options.model, options.target, options.runs)
    else:
        show(options.files)
