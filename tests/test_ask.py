"""Questions to language models, with a fake server and a fake claude command."""

import io
import json
import os
from pathlib import Path

import pytest

from loro.config import REPO_DATA
from loro.core import ask, providers
from loro.core.ask import (
    AskError,
    Call,
    Message,
    NewCard,
    Talk,
    about_learner,
    plain,
    split_answer,
)
from loro.core.content import Phrase, load_words
from loro.core.grading import Result
from loro.core.providers import ChosenModel, ClaudeCode, LlamaCpp, next_asker
from loro.core.tips import tips
from loro.core.translate import Draft
from loro.core.vocabulary import Lexicon, is_form_of, judge_words

QUESTION = [Message("user", "¿Por qué?")]


class Response(io.BytesIO):
    def __init__(self, body: bytes, status: int = 200) -> None:
        super().__init__(body)
        self.status = status


class Server:
    """Stands in for HTTPConnection."""

    def __init__(self) -> None:
        self.models: list[dict] = []
        self.sent: dict = {}
        self.answer = Response(b"")
        self.closed = False
        self.error: Exception | None = None

    def __call__(self, host: str, port: int, timeout: float) -> "Server":
        assert (host, port) == ("127.0.0.1", 8080)
        return self

    def connect(self) -> None:
        if self.error:
            raise self.error

    @property
    def sock(self) -> "Server":
        return self

    def settimeout(self, _seconds: float) -> None: ...

    def shutdown(self, _how: int) -> None:
        self.closed = True

    def request(self, _method: str, path: str, body: str | None, _headers: dict) -> None:
        self.path = path
        if body:
            self.sent = json.loads(body)

    def getresponse(self) -> Response:
        if self.path == "/v1/models":
            return Response(json.dumps({"data": self.models}).encode())
        return self.answer


def lines(*deltas: dict) -> Response:
    data = [json.dumps({"choices": [{"delta": d}]}) for d in deltas]
    return Response("".join(f"data: {d}\n\n" for d in [*data, "[DONE]"]).encode())


@pytest.fixture
def server(monkeypatch: pytest.MonkeyPatch) -> Server:
    fake = Server()
    monkeypatch.setattr(providers, "HTTPConnection", fake)
    return fake


def model(name: str, state: str) -> dict:
    return {"id": name, "status": {"value": state}}


LLAMA = LlamaCpp("http://127.0.0.1:8080", "fallback")


@pytest.mark.parametrize(
    ("states", "expected"),
    [
        (("unloaded", "sleeping", "loaded"), "c"),
        (("unloaded", "sleeping", "unloaded"), "b"),
        (("loading", "unloaded", "unloaded"), "a"),
        (("unloaded", "unloaded", "unloaded"), "fallback"),
    ],
)
def test_takes_the_model_that_is_there(
    server: Server, states: tuple[str, ...], expected: str
) -> None:
    server.models = [model(n, s) for n, s in zip("abc", states, strict=True)]
    server.models.append(model("fallback", "unloaded"))
    server.answer = lines({"role": "assistant"}, {"content": "Por"}, {"content": "que."})
    told: list[str] = []
    assert list(LLAMA.ask("system", QUESTION, Call(told.append))) == ["Por", "que."]
    assert server.sent["model"] == expected
    first = server.sent["messages"][0]
    assert first == {"role": "system", "content": f"system{tips(expected, 'question')}"}
    assert "CHECK:" in first["content"]
    assert server.sent["chat_template_kwargs"] == {"enable_thinking": False}
    assert told[0] == (expected if "loaded" in states else f"{expected} is being loaded")
    assert told[-1] == expected


def test_a_server_with_a_single_model(server: Server) -> None:
    server.models = [{"id": "only"}]  # says nothing about its state
    server.answer = lines({"content": "Sí."})
    assert list(LLAMA.ask("", QUESTION, Call())) == ["Sí."]
    assert server.sent["model"] == "only"


def test_llama_problems_are_explained(server: Server) -> None:
    server.models = [model("a", "unloaded")]
    with pytest.raises(AskError, match="has no fallback"):
        list(LLAMA.ask("", QUESTION, Call()))
    server.models = [model("a", "loaded")]
    server.answer = Response(b'{"error": {"message": "too long"}}', 400)
    with pytest.raises(AskError, match="too long"):
        list(LLAMA.ask("", QUESTION, Call()))
    server.error = ConnectionRefusedError()
    with pytest.raises(AskError, match=r"not running at 127\.0\.0\.1:8080"):
        list(LLAMA.ask("", QUESTION, Call()))


def test_stopping_closes_the_connection(server: Server) -> None:
    server.models = [model("a", "loaded")]
    server.answer = lines({"content": "Uno"}, {"content": "dos"})
    call = Call()
    pieces = LLAMA.ask("", QUESTION, call)
    assert next(pieces) == "Uno"
    call.stop()
    assert server.closed
    assert list(pieces) == []


def fake_claude(folder: Path, monkeypatch: pytest.MonkeyPatch, script: str) -> None:
    command = folder / "claude"
    command.write_text(f"#!/bin/sh\ncat > '{folder}/input'\n{script}\n")
    command.chmod(0o755)
    monkeypatch.setenv("PATH", f"{folder}{os.pathsep}{os.environ['PATH']}")


def test_claude(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    events = [
        {"type": "system"},
        {"type": "stream_event", "event": {"delta": {"type": "text_delta", "text": "Por"}}},
        {"type": "stream_event", "event": {"delta": {"type": "text_delta", "text": "que."}}},
        {"type": "assistant"},
        {"type": "result", "is_error": False, "result": "Porque."},
    ]
    (tmp_path / "events").write_text("".join(json.dumps(e) + "\n" for e in events))
    fake_claude(tmp_path, monkeypatch, f"cat '{tmp_path}/events'")
    talk = [Message("user", "Eins?"), Message("assistant", "Uno."), Message("user", "Zwei?")]
    assert list(ClaudeCode().ask("system", talk, Call())) == ["Por", "que."]
    sent = (tmp_path / "input").read_text()
    assert "Learner: Eins?\n\nYou: Uno." in sent
    assert sent.endswith("Zwei?")


def test_claude_problems_are_explained(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    result = json.dumps({"type": "result", "is_error": True, "result": "Limit reached"})
    fake_claude(tmp_path, monkeypatch, f"echo '{result}'")
    with pytest.raises(AskError, match="Limit reached"):
        list(ClaudeCode().ask("", QUESTION, Call()))
    fake_claude(tmp_path, monkeypatch, "exit 1")
    with pytest.raises(AskError, match="without an answer"):
        list(ClaudeCode().ask("", QUESTION, Call()))
    monkeypatch.setenv("PATH", "")
    with pytest.raises(AskError, match="not installed"):
        list(ClaudeCode().ask("", QUESTION, Call()))


def test_the_card_is_sent_when_it_is_new() -> None:
    talk = Talk(object())
    (first,) = talk.begin("Uno?", "card 1")
    assert first.text == (
        f"The card:\n<card>\ncard 1\n</card>\n\nMy question: Uno?\n\n{ask.reminder('Uno?')}"
    )
    talk.exchanges[-1].answer = "Sí."
    talk.end()
    assert [m.text for m in talk.begin("Dos?", "card 1")] == [
        first.text,
        "Sí.",
        f"Dos?\n\n{ask.reminder('Dos?')}",
    ]
    talk.end()  # no answer came, so it never happened
    assert len(talk.exchanges) == 1
    assert "card 1" in talk.begin("Tres?", "card 1")[-1].text


def test_plain_text() -> None:
    assert (
        plain("## Ser\n**Soy** `alto`, *no* 2 * 3 * 4\x1b[1m") == "Ser\nSoy alto, no 2 * 3 * 4 [1m"
    )
    assert plain("* uno\n- dos\n\n\n\nfin ") == "· uno\n· dos\n\nfin"
    assert about_learner({"b", "a"}).endswith("knows: a, b")


def test_a_suggested_word_is_split_off() -> None:
    assert split_answer("Es irregular.\nADD: estar") == ("Es irregular.", "estar")
    assert split_answer("Ja.\n\n**ADD: la llave.**") == ("Ja.", "la llave.")
    assert split_answer("Ja.\nADD: ") == ("Ja.", "")
    assert split_answer("Ja.\nAD") == ("Ja.", "")  # still on its way
    assert split_answer("Ja.\nADD: a; b = c") == ("Ja.", "")
    assert split_answer("Ja.\nADD: ¿Eres de aquí?") == ("Ja.", "¿Eres de aquí?")
    assert split_answer("Add an a.") == ("Add an a.", "")


class Scripted:
    name = "x"

    def __init__(self, answer: str) -> None:
        self.answer = answer

    def ask(self, _system: str, messages: list[Message], _call: Call) -> list[str]:
        assert len(messages) == 1  # no second try
        return [self.answer]


CARD = {
    "es": "fumar",
    "pos": "verb",
    "gender": "",
    "de": "rauchen",
    "en": "to smoke",
    "note": "Regular.",
    "forms": ["fumo", "fumas", "fuma", "fumamos", "fumáis", "fuman"],
    "sentence": "Fuma mucho.",
    "sentence_de": "Er raucht viel.",
    "problem": "",
    "sentence_en": "He smokes a lot.",
}


def test_a_card_for_an_unknown_word() -> None:
    def make(**changes: object) -> Draft:
        answer = f"```json\n{json.dumps({**CARD, **changes})}\n```"
        es = str(changes.get("es", "fumar"))
        return ask.make_card(Scripted(answer), es, Call()).draft  # type: ignore

    draft = make()
    assert (draft.es, draft.de) == ("fumar", "rauchen")
    assert draft.example == Phrase("Fuma mucho.", "Er raucht viel.", "He smokes a lot.")
    assert draft.new[0].forms[0] == "fumo"
    past = ["fui", "fuiste", "fue", "fuimos", "fuisteis", "fueron"]
    going = ["voy", "vas", "va", "vamos", "vais", "van"]
    assert make(es="ir", forms=going, past=past, participle="ido", future="iré", sentence="Fui yo.")
    leave = [f"{p} {f}" for p, f in zip(["me", "te", "se", "nos", "os", "se"], going, strict=True)]
    assert make(es="irse", forms=leave, sentence="Tengo que irme.")
    assert make(es="el humo", pos="noun", gender="m", forms=[], sentence="Veo humo.").words
    for changes, problem in (
        ({"sentence": "Come mucho."}, "without fumar"),
        ({"forms": ["fumo"]}, "incomplete"),
        ({"sentence_de": ""}, "incomplete"),
        ({"problem": "No such word."}, "No such word"),
    ):
        with pytest.raises(AskError, match=problem):
            make(**changes)
    with pytest.raises(AskError):
        ask.make_card(Scripted("Sorry."), "fumar", Call())  # type: ignore


ESTAR = {
    **CARD,
    "es": "estar",
    "de": "sein",
    "en": "to be",
    "forms": ["estoy", "estás", "está", "estamos", "estáis", "están"],
    "sentence": "Yo estoy en casa.",
}
ESTE = {**CARD, "es": "este", "pos": "det", "de": "dieser", "en": "this", "forms": []}
ESTE["sentence"] = "Este libro es bueno."


def test_a_card_for_another_word_is_asked_for_again() -> None:
    def make(es: str, *cards: dict, met_in: str = "") -> tuple[NewCard, list[list[Message]]]:
        asked: list[list[Message]] = []

        class InTurn(Scripted):
            def ask(self, _system: str, messages: list[Message], _call: Call) -> list[str]:
                asked.append(list(messages))
                return [json.dumps(cards[len(asked) - 1])]

        return ask.make_card(InTurn(""), es, Call(), met_in), asked  # type: ignore

    met_in = "Estas casas son buenas."
    card, asked = make("estas", ESTAR, ESTE, met_in=met_in)
    assert card.draft
    assert card.draft.es == "este"
    assert met_in in asked[0][0].text
    assert "estas is not a form of estar" in asked[1][-1].text
    assert len(card.messages) == 2  # the wrong card is not part of the conversation
    with pytest.raises(AskError, match="came back for estar, which is not the word estas"):
        make("estas", ESTAR, ESTAR)
    assert len(make("estás", ESTAR)[1]) == 1
    pretty = {**ESTE, "es": "guapo", "pos": "adj", "gender": "m", "sentence": "Es guapo."}
    assert len(make("guapas", pretty)[1]) == 1  # the needless gender does no harm
    phone = {**CARD, "es": "el teléfono", "pos": "noun", "gender": "m", "forms": []}
    phone["sentence"] = "El teléfono es nuevo."
    assert len(make("telefono", phone, phone)[1]) == 2  # only misspelled, so it is accepted


def test_forms_that_are_in_no_table_are_accepted() -> None:
    present = ["hablo", "hablas", "habla", "hablamos", "habláis", "hablan"]
    others = ["hablado", "hablé", "hablaré"]
    for form in ("hablas", "hable", "hablando", "Hablé", "hablara"):
        assert is_form_of(form, "hablar", present, others)
    assert is_form_of("lápices", "el lápiz", [], [])
    assert is_form_of("irme", "irse", ["me voy"], [])
    assert not is_form_of("casa", "el perro", [], [])


def test_the_forms_of_this_and_that() -> None:
    lexicon = Lexicon(load_words(REPO_DATA), {})
    for es, forms in (
        ("este", "este esta estos estas esto"),
        ("ese", "ese esa esos esas eso"),
        ("aquel", "aquel aquella aquellos aquellas aquello"),
        ("estar", "estoy estás está están"),
    ):
        assert {w.es for f in forms.split() if (w := lexicon.get(f))} == {es}
    said = "Estas casas son buenas."
    small = judge_words(said, "Las casas son buenas.", lexicon, {})
    ending = judge_words(said, "Estos casas son buenas.", lexicon, {})
    assert (small["este"], ending["este"]) == (Result.SMALL_WORD, Result.AGREEMENT)


def test_the_language_of_the_question() -> None:
    english = "why is it 'Estoy en casa' when most verbs conjugate with o at the end?"
    assert "in English" in ask.reminder(english)
    assert "in German" in ask.reminder("Warum heißt es „Estoy en casa“?")
    assert "in German" in ask.reminder("Gib mir bitte einen Tipp")
    assert ask.reminder("¿Por qué?") == ask.REMINDER.format("")
    assert ask.quoted(english)[0] == "Estoy en casa"
    assert ask.quoted("don't and can't")[0] == ""
    assert ask.quoted('Is "soy" or ‘estoy’ right?')[0] == "soy estoy"


def test_examples_are_found_in_a_list() -> None:
    answer = """Drei Formen:
- **Yo soy** bueno. = Ich bin gut.
* tú: ¿Eres de aquí? – Bist du von hier?
3. Son amigos. (Sie sind Freunde.)
- Nur eine Regel ohne Beispiel"""
    lines = split_answer(answer)[0].split("\n")
    assert [ask.example(line) for line in lines] == [
        None,
        ("Yo soy bueno.", "Ich bin gut."),
        ("¿Eres de aquí?", "Bist du von hier?"),
        ("Son amigos.", "Sie sind Freunde."),
        None,
    ]


def test_words_and_sentences_are_told_apart() -> None:
    for es in ("estar", "la llave", "la llave.", "por favor", "tener que"):
        assert not ask.is_sentence(es)
    for es in ("¿Fumas?", "Soy yo.", "Soy de Alemania", "No quiero ir a casa"):
        assert ask.is_sentence(es)


def test_a_sentence_gets_a_sentence_card() -> None:
    raw = {"spanish": "Fumar.", "german": "Rauchen.", "english": "Smoking.", "also": ["El fumar."]}
    draft = ask.make_card(ScriptedSentence(json.dumps(raw)), "Soy yo.", Call()).draft  # type: ignore
    assert draft
    assert (draft.example, draft.also, draft.new) == (None, ("El fumar.",), ())


class ScriptedSentence(Scripted):
    def ask(self, system: str, _messages: list[Message], _call: Call) -> list[str]:
        assert "is a Spanish sentence" in system
        return [self.answer]


def test_a_model_that_thinks_aloud() -> None:
    def shown(text: str) -> str:
        return "".join(ask.without_thoughts(text[i : i + 5] for i in range(0, len(text), 5)))

    answer = "Both mean to be, but they differ."
    assert shown(answer) == answer
    assert shown(f"<think></think>{answer}") == answer
    assert shown(f"<think>Hm, what now?</think>\n\n{answer}") == answer
    assert shown(f"<think></think>The user wants to know this.</think>{answer}") == answer
    assert shown("The user is not a word of Spanish.") == "The user is not a word of Spanish."
    assert shown("Ja.") == "Ja."
    assert shown("") == ""


def test_a_new_card_can_be_changed() -> None:
    asked: list[list[Message]] = []

    class Changing(Scripted):
        def ask(self, _system: str, messages: list[Message], _call: Call) -> list[str]:
            asked.append(list(messages))
            return [self.answer]

    def change(card: NewCard, **answer: object) -> NewCard:
        return ask.change_card(Changing(json.dumps(answer)), card, "Anders", Call())  # type: ignore

    first = ask.make_card(Changing(json.dumps(CARD)), "fumar", Call())  # type: ignore
    second = change(first, reply="**Neuer** Satz.", sentence="Mi padre fuma.")
    assert second.draft
    assert second.draft.example == Phrase("Mi padre fuma.", "Er raucht viel.", "He smokes a lot.")
    assert (second.draft.de, second.reply) == ("rauchen", "Neuer Satz.")  # the rest stays
    question = change(second, reply="Ja.")
    assert (question.draft, question.reply) == (second.draft, "Ja.")
    raw = {"spanish": "No fumo.", "german": "Ich rauche nicht.", "english": "I don't smoke."}
    third = change(question, **raw)
    assert third.draft
    assert (third.draft.es, third.draft.example, third.reply) == ("No fumo.", None, "")
    assert [m.role for m in asked[-1]] == ["user", "assistant"] * 3 + ["user"]
    assert "Fuma mucho." in asked[-1][1].text  # so that it can be undone
    for bad in ({"sentence": "Come mucho."}, {"es": ""}, {}):
        with pytest.raises(AskError):
            change(first, **bad)


def test_a_card_of_the_deck_can_become_a_sentence() -> None:
    word = next(w for w in load_words(REPO_DATA) if w.es == "estar")
    card = ask.deck_card(word)
    assert card.draft is None
    raw = {"spanish": "Estoy aquí.", "german": "Ich bin hier.", "english": "I'm here."}
    changed = ask.change_card(ScriptedChange(json.dumps(raw)), card, "Als Satz", Call())  # type: ignore
    assert changed.draft
    assert changed.draft.es == "Estoy aquí."


class ScriptedChange(Scripted):
    def ask(self, _system: str, messages: list[Message], _call: Call) -> list[str]:
        assert "estoy" in messages[1].text
        return [self.answer]


def test_the_last_object_in_an_answer_counts() -> None:
    answer = 'Hm {no}. {"de": "a"} Better:\n```json\n{"de": "b", "x": {"y": 1}}\n```'
    assert ask.last_object(answer) == {"de": "b", "x": {"y": 1}}
    assert ask.last_object('{"de": "a') == {}


def test_a_card_is_corrected() -> None:
    word = next(w for w in load_words(REPO_DATA) if w.es == "la carta")
    talk = [ask.Exchange("Not die Karte?", "", "No.")]
    card = ask.card_to_correct(word, "The card", talk, "", {"de": "der Brief"})
    text = card.messages[0].text
    assert "Learner: Not die Karte?" in text
    assert "Corrected before" in text
    answer = {"check": "x", "reply": "Fixed.", "de": " der  Brief ", "es": "el carta", "en": 3}

    class Correcting(Scripted):
        def ask(self, _system: str, messages: list[Message], _call: Call) -> list[str]:
            assert messages[0].text.startswith("The card:")
            return [self.answer]

    fixed = ask.correct_card(Correcting(json.dumps(answer)), card, "Check it", Call())  # type: ignore
    assert fixed.raw == {**card.raw, "de": "der Brief"}  # the Spanish stays
    assert fixed.reply == "Fixed."
    assert [m.role for m in fixed.messages] == ["user", "assistant"]
    with pytest.raises(AskError):
        ask.correct_card(Correcting("Sorry."), card, "Check it", Call())  # type: ignore


def test_a_change_that_was_only_claimed() -> None:
    word = next(w for w in load_words(REPO_DATA) if w.es == "ayudar")
    card = ask.card_to_correct(word, "The card", [], "", {})
    assert not ask.was_discussed(card)
    assert ask.was_discussed(ask.card_to_correct(word, "", [ask.Exchange("a", "", "b")], "", {}))

    class Claiming(Scripted):
        def ask(self, _system: str, _messages: list[Message], call: Call) -> list[str]:
            verdicts = [f["properties"]["card"]["enum"] for f in (call.schema or {})["anyOf"]]
            assert ("wish" in verdicts[1]) is asked
            return [json.dumps(answers.pop(0))]

    claim = {"check": "x", "card": "right", "reply": "I have added 'to aid'."}
    done = {**claim, "card": "wish", "en": "to help, to aid"}
    asked = True
    answers = [claim, done]
    made = ask.correct_card(Claiming(""), card, "add to aid", Call())  # type: ignore
    assert made.raw["en"] == "to help, to aid"
    answers = [claim, claim]
    made = ask.correct_card(Claiming(""), card, "add to aid", Call())  # type: ignore
    assert made.raw == card.raw
    assert "could not" in made.reply
    asked = False
    answers = [{**claim, "reply": "The card is right."}]
    made = ask.correct_card(Claiming(""), card, "Check", Call(), asked=False)  # type: ignore
    assert made.reply == "The card is right."


def test_the_check_of_a_small_model_is_not_shown() -> None:
    def shown(text: str) -> str:
        return "".join(ask.without_thoughts(text[i : i + 5] for i in range(0, len(text), 5)))

    assert shown("CHECK: la carta is der Brief. NO\n\nDie Karte stimmt.") == "Die Karte stimmt."
    assert shown("<|channel>thought\n<channel|>CHECK: YES\nJa.") == "Ja."
    assert shown("<|channel>thought\n<channel|>Nein.") == "Nein."
    assert shown("Checking in is facturar.") == "Checking in is facturar."


def test_spanish_words_in_a_question_are_found() -> None:
    lexicon = Lexicon(load_words(REPO_DATA), {})

    def found(question: str) -> list[str]:
        return [w.es for w in lexicon.asked_about(question, ask.GERMAN | ask.ENGLISH)]

    assert found('but la carta is "die Karte" in german') == ["la carta"]
    assert found("Warum heißt es estoy und nicht soy?") == ["estar"]
    assert found("Why is that so?") == []


def test_the_chosen_model_is_offered_if_another_one_is_loaded(server: Server) -> None:
    url = "http://127.0.0.1:8080"
    loaded, chosen, claude = LlamaCpp(url, "gemma"), ChosenModel(url, "gemma"), ClaudeCode()
    askers = [loaded, chosen, claude]
    server.models = [model("qwen", "loaded"), model("gemma", "unloaded")]
    assert next_asker(askers) == 1
    server.answer = lines({"content": "Sí."})
    told: list[str] = []
    assert list(chosen.ask("system", QUESTION, Call(told.append))) == ["Sí."]
    assert server.sent["model"] == "gemma"
    assert told[0] == "gemma is being loaded"

    server.models = [model("qwen", "unloaded"), model("gemma", "loaded")]
    assert next_asker(askers) == 2  # loaded takes it already
    server.models = [model("qwen", "unloaded"), model("gemma", "unloaded")]
    assert next_asker(askers) == 2  # and here, too
    server.models = [model("qwen", "loaded")]
    assert next_asker(askers) == 2
    assert next_asker([loaded]) == 0


def test_reading_ahead(server: Server) -> None:
    def read(state: str) -> dict:
        server.sent = {}
        server.models = [{"id": "gemma", "status": {"value": state}}]
        call = Call()
        call.last = "\nKnown: ser"
        LlamaCpp("http://127.0.0.1:8080", "gemma").read_ahead("Instructions", [], call)
        return server.sent

    assert read("unloaded") == {}  # nobody has asked yet, so nothing is loaded
    sent = read("loaded")
    assert sent["max_tokens"] == 1
    system = sent["messages"][0]["content"]
    assert system.startswith("Instructions")
    assert system.endswith("Known: ser")  # behind the tips, which stay the same
    server.error = OSError("down")
    read("loaded")  # trouble shows up with the question
