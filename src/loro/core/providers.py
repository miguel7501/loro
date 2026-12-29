"""Where the answers of a language model come from: a server on this machine or elsewhere, or Claude
Code. The settings say which ones there are."""

import json
import socket
import subprocess
import tempfile
from collections.abc import Iterable, Iterator, Sequence
from contextlib import suppress
from http.client import HTTPConnection, HTTPException, HTTPResponse, HTTPSConnection
from threading import Lock
from urllib.parse import quote, urlsplit

from loro.config import Provider
from loro.core import tips
from loro.core.ask import Asker, AskError, Call, Message, plain, without_thoughts
from loro.core.language import tr

MAX_TOKENS = 2500  # an answer has 2 to 5 sentences, a sentence with several new words much more
LONGEST_WAIT = 600  # seconds without any sign of life; the user can cancel at any time
CONTEXT = 16384  # tokens. Ollama often takes 4096, and cuts off longer instructions without a word
KEEP = "10m"  # Ollama forgets a model after 5 minutes, which is less than some cards take
TEMPERATURE = 0.1
_HERE = ("localhost", "127.0.0.1", "::1")
_THERE = ("loaded", "sleeping", "loading")


def askers(providers: Sequence[Provider]) -> list[Asker]:
    """In the order of the settings: the first one is used, Ctrl+T goes on to the next."""
    found: list[Asker] = []
    for p in providers:
        if p.kind == "claude":
            found.append(ClaudeCode(p.model))
        elif p.kind == "ollama":
            found.append(Ollama(p.url, p.model))
        elif p.kind == "openai":
            found.append(OpenAi(p.url, p.model, p.key()))
        else:
            found.append(LlamaCpp(p.url, p.model))
            if p.model:
                found.append(ChosenModel(p.url, p.model))
    return found


def next_asker(askers: Sequence[Asker]) -> int:
    """The place of the one that Ctrl+T switches to."""
    for place, asker in enumerate(askers[1:], 1):
        if not isinstance(asker, ChosenModel) or asker.offered():
            return place
    return 0


class Server:
    """What all servers have in common. They answer in lines, piece by piece."""

    kind = ""

    def __init__(self, url: str, model: str, key: str = "") -> None:
        parts = urlsplit(url)
        self._safe = parts.scheme == "https"
        self._host, self._port = parts.hostname or "", parts.port or (443 if self._safe else 80)
        self._base = parts.path.rstrip("/")
        self._shown = f"{self._host}:{self._port}"
        self._chosen = model
        self._key = key
        self.here = self._host in _HERE
        self.name = self._named(self.kind)

    def _named(self, name: str) -> str:
        """Says where the card goes if it leaves this machine."""
        return name if self.here else f"{name} ({self._host})"

    def ask(self, system: str, messages: Sequence[Message], call: Call) -> Iterator[str]:
        try:
            call.small = self.here
            model, loaded = self._model(call)
            shown = self._named(model)
            call.tell(shown if loaded else tr("{model} is being loaded", model=shown))
            talk = self._talk(model, system, messages, call)
            for piece in without_thoughts(self._answer(model, talk, call)):
                call.tell(shown)
                yield piece
        except (OSError, HTTPException) as error:
            if call.stopped:
                return
            if isinstance(error, ConnectionRefusedError):
                why = tr("{kind} is not running at {shown}.", kind=self.kind, shown=self._shown)
            elif isinstance(error, TimeoutError):
                why = tr("{kind} took too long.", kind=self.kind)
            else:
                why = tr("The connection to {kind} broke: {error}.", kind=self.kind, error=error)
            raise AskError(why) from error

    def _talk(self, model: str, system: str, messages: Sequence[Message], call: Call) -> list[dict]:
        own = tips.tips(model, call.job) if call.small else ""
        talk = [{"role": "system", "content": system + own + call.last}]
        return talk + [{"role": m.role, "content": m.text} for m in messages]

    def _model(self, call: Call) -> tuple[str, bool]:
        """Its name, and whether it is there already."""
        raise NotImplementedError

    def _answer(self, model: str, talk: list[dict], call: Call) -> Iterator[str]:
        raise NotImplementedError

    def _list(self, path: str, field: str, call: Call, wait: float = 10) -> list[dict]:
        try:
            return list(json.loads(self._request("GET", path, None, call, wait).read())[field])
        except (ValueError, KeyError, TypeError) as error:
            raise AskError(
                tr("{kind} sent an unexpected list of models.", kind=self.kind)
            ) from error

    def _events(self, response: HTTPResponse, call: Call) -> Iterator[dict]:
        for line in response:
            if call.stopped:
                return
            data = _object(line.removeprefix(b"data:"))
            if "error" in data:
                raise AskError(f"{self.kind}: {_reason(data)}")
            yield data

    def _chat(self, path: str, body: dict, call: Call) -> Iterator[str]:
        """The format of OpenAI, which most servers understand."""
        for data in self._events(self._request("POST", path, body, call, LONGEST_WAIT), call):
            choices = data.get("choices") or [{}]
            if text := (choices[0].get("delta") or {}).get("content"):
                yield text

    def _request(
        self, method: str, path: str, body: object, call: Call, wait: float
    ) -> HTTPResponse:
        kind = HTTPSConnection if self._safe else HTTPConnection
        connection = kind(self._host, self._port, timeout=3 if self.here else 10)
        connection.connect()
        sock = connection.sock
        sock.settimeout(wait)

        def end() -> None:  # wakes a thread that is waiting for data; the server then stops, too
            with suppress(OSError):
                sock.shutdown(socket.SHUT_RDWR)

        call.on_stop(end)
        headers = {"Content-Type": "application/json"}
        if self._key:
            headers["Authorization"] = f"Bearer {self._key}"
        data = None if body is None else json.dumps(body)
        connection.request(method, self._base + path, data, headers)
        response = connection.getresponse()
        if response.status != 200:
            reason = _reason(_object(response.read()), response.status)
            raise Refused(f"{self.kind}: {reason}", response.status)
        return response


class Refused(AskError):
    def __init__(self, text: str, status: int) -> None:
        super().__init__(text)
        self.status = status


def _temperature(call: Call) -> float:
    return TEMPERATURE if call.temperature is None else call.temperature


def _format(schema: dict) -> dict:
    return {"type": "json_schema", "json_schema": {"name": "answer", "schema": schema}}


class LlamaCpp(Server):
    """The model that is loaded, so that a question never pushes out one that is in use."""

    kind = "llama.cpp"

    def __init__(self, url: str, model: str, key: str = "") -> None:
        super().__init__(url, model, key)
        self._reading = Lock()

    def ask(self, system: str, messages: Sequence[Message], call: Call) -> Iterator[str]:
        with self._reading:  # what is read ahead is read once, not twice at the same time
            pass
        if not call.stopped:
            yield from super().ask(system, messages, call)

    def read_ahead(self, system: str, messages: Sequence[Message], call: Call) -> None:
        """Slow. The server keeps what it has read, so that the answer starts sooner once the
        question is there. Loads no model, and trouble shows up with the question."""
        call.ahead, call.small = True, self.here
        with self._reading, suppress(AskError, OSError, HTTPException):
            if not call.stopped:
                model, _ = self._model(call)
                if self._states(call, wait=10).get(model) in _THERE:
                    list(self._answer(model, self._talk(model, system, messages, call), call))

    def _states(self, call: Call, wait: float) -> dict[str, str]:
        """All models of the server: loaded, sleeping, loading or unloaded."""
        models = self._list("/v1/models", "data", call, wait)
        try:
            return {m["id"]: (m.get("status") or {}).get("value", "loaded") for m in models}
        except (KeyError, TypeError, AttributeError) as error:
            raise AskError(
                tr("{kind} sent an unexpected list of models.", kind=self.kind)
            ) from error

    def _model(self, call: Call) -> tuple[str, bool]:
        states = self._states(call, wait=10)
        for wanted in _THERE:
            for model, state in states.items():
                if state == wanted:
                    return model, state == "loaded"
        if not self._chosen:
            raise AskError(tr("No model is loaded, and the settings name none."))
        if self._chosen not in states:
            raise AskError(
                tr("No model is loaded, and llama.cpp has no {fallback}.", fallback=self._chosen)
            )
        return self._chosen, False

    def _answer(self, model: str, talk: list[dict], call: Call) -> Iterator[str]:
        body = {
            "model": model,
            "stream": True,
            "max_tokens": 1 if call.ahead else call.most_tokens or MAX_TOKENS,
            "temperature": _temperature(call),
            "chat_template_kwargs": {"enable_thinking": False},
            "reasoning_format": "none",  # some models think anyway: keep the tags to see where
            "messages": talk,
        }
        if call.schema:
            body["response_format"] = _format(call.schema)
        yield from self._chat(f"/v1/chat/completions?model={quote(model)}", body, call)


class ChosenModel(LlamaCpp):
    """The model of the settings, also if another one is loaded, which the server then unloads."""

    def __init__(self, url: str, model: str) -> None:
        super().__init__(url, model)
        self.name = self._named(model)

    def _model(self, call: Call) -> tuple[str, bool]:
        states = self._states(call, wait=10)
        if self._chosen not in states:
            raise AskError(tr("llama.cpp has no {fallback}.", fallback=self._chosen))
        return self._chosen, states[self._chosen] == "loaded"

    def offered(self) -> bool:
        """Only if another model is in its place: otherwise LlamaCpp takes this one anyway."""
        try:
            states = self._states(Call(), wait=1)
        except (OSError, HTTPException, AskError):
            return False
        there = [m for m, state in states.items() if state in _THERE]
        return self._chosen in states and bool(there) and self._chosen not in there


class Ollama(Server):
    """Through its own API: the one like OpenAI's can not set the size of the context."""

    kind = "Ollama"

    def __init__(self, url: str, model: str) -> None:
        super().__init__(url, model)
        self.name = self._named(f"{model}, Ollama")

    def _model(self, call: Call) -> tuple[str, bool]:
        full = self._chosen if ":" in self._chosen else f"{self._chosen}:latest"
        there = [str(m.get("name")) for m in self._list("/api/tags", "models", call)]
        if full not in there:
            raise AskError(
                tr(
                    "Ollama has no {model}. It has: {there}.",
                    model=self._chosen,
                    there=", ".join(there) or tr("no models"),
                )
            )
        loaded = [m.get("name") for m in self._list("/api/ps", "models", call)]
        return full, full in loaded

    def _answer(self, model: str, talk: list[dict], call: Call) -> Iterator[str]:
        options = {
            "num_ctx": CONTEXT,
            "num_predict": call.most_tokens or MAX_TOKENS,
            "temperature": _temperature(call),
        }
        body = {"model": model, "think": False, "keep_alive": KEEP, "options": options}
        body["messages"] = talk
        if call.schema:
            body["format"] = call.schema
        response = self._request("POST", "/api/chat", body, call, LONGEST_WAIT)
        for data in self._events(response, call):
            if text := (data.get("message") or {}).get("content"):
                yield text


class OpenAi(Server):
    """Any other server or service with the format of OpenAI, such as LM Studio."""

    kind = "OpenAI API"

    def __init__(self, url: str, model: str, key: str = "") -> None:
        super().__init__(url, model, key)
        self.name = self._named(model)
        self._simple = False

    def _model(self, call: Call) -> tuple[str, bool]:
        return self._chosen, True

    def _answer(self, model: str, talk: list[dict], call: Call) -> Iterator[str]:
        body = {"model": model, "stream": True, "messages": talk}
        extra: dict = {
            "max_tokens": call.most_tokens or MAX_TOKENS,
            "temperature": _temperature(call),
        }
        if call.schema:
            extra["response_format"] = _format(call.schema)
        path = "/chat/completions"
        if not self._simple:
            try:
                yield from self._chat(path, body | extra, call)
                return
            except Refused as error:  # before the first piece. Not all of them know these fields
                if error.status not in (400, 422):
                    raise
        yield from self._chat(path, body, call)
        self._simple = True


class ClaudeCode:
    """Runs the claude command without tools, saved sessions or the user's own settings, so that
    nothing but the card, the questions and the prompt above is sent."""

    name = "Claude"

    def __init__(self, model: str = "sonnet") -> None:
        self._model = model

    def ask(self, system: str, messages: Sequence[Message], call: Call) -> Iterator[str]:
        command = [
            *("claude", "--print", "--safe-mode", "--strict-mcp-config", "--tools", ""),
            *(
                "--no-session-persistence",
                "--model",
                self._model,
                "--system-prompt",
                system + call.last,
            ),
            *("--output-format", "stream-json", "--verbose", "--include-partial-messages"),
        ]
        call.tell(f"{self.name} {self._model}")
        with tempfile.TemporaryDirectory(prefix="loro-") as empty:
            try:
                process = subprocess.Popen(
                    command,
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                    text=True,
                    cwd=empty,
                )
            except FileNotFoundError as error:
                raise AskError(tr("Claude Code is not installed: no claude command.")) from error
            call.on_stop(process.kill)
            assert process.stdin
            assert process.stdout
            try:
                with suppress(BrokenPipeError):
                    process.stdin.write(_conversation(messages))
                    process.stdin.close()
                yield from self._pieces(process.stdout, call)
            finally:
                process.kill()
                process.wait()
                process.stdout.close()

    def _pieces(self, lines: Iterable[str], call: Call) -> Iterator[str]:
        came = False
        for line in lines:
            data = _object(line)
            delta = (data.get("event") or {}).get("delta") or {}
            if text := delta.get("text"):
                came = True
                yield text
            elif data.get("type") == "result":
                result = str(data.get("result") or tr("no answer"))
                if data.get("is_error"):
                    raise AskError(tr("Claude Code failed: {plain}", plain=plain(result)[:200]))
                if not came:
                    yield result
                return
        if not call.stopped:
            raise AskError(tr("Claude Code ended without an answer."))


def _conversation(messages: Sequence[Message]) -> str:
    """Claude Code takes one text, so earlier questions and answers become part of it."""
    *before, last = messages
    if not before:
        return last.text
    who = {"user": "Learner", "assistant": "You"}
    earlier = "\n\n".join(f"{who[m.role]}: {m.text}" for m in before)
    return f"Our conversation so far:\n\n{earlier}\n\nAnswer this now:\n\n{last.text}"


def _object(text: str | bytes) -> dict:
    with suppress(ValueError):
        data = json.loads(text)
        if isinstance(data, dict):
            return data
    return {}


def _reason(data: dict, status: int = 0) -> str:
    error = data.get("error")
    message = error.get("message") if isinstance(error, dict) else error
    return plain(str(message or f"error {status}"))[:200]


def is_claude(asker: Asker) -> bool:
    return asker.name == ClaudeCode.name
