"""Ollama and other servers, against a small real one."""

import json
import socket
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread

import pytest

from loro.core.ask import AskError, Call, Message
from loro.core.providers import CONTEXT, Ollama, OpenAi

CONNECT, LOOK_UP = socket.socket.connect, socket.getaddrinfo  # before conftest.py blocks them
QUESTION = [Message("user", "Warum?")]


class Fake(ThreadingHTTPServer):
    def __init__(self) -> None:
        super().__init__(("127.0.0.1", 0), Handler)
        self.pages: dict[str, dict] = {}
        self.answers: list[tuple[int, str]] = []
        self.got: list[tuple[str, dict, str | None]] = []
        self.url = f"http://127.0.0.1:{self.server_port}"


class Handler(BaseHTTPRequestHandler):
    server: Fake  # type: ignore

    def reply(self, status: int, text: str) -> None:
        self.send_response(status)
        self.end_headers()
        self.wfile.write(text.encode())

    def do_GET(self) -> None:
        self.reply(200, json.dumps(self.server.pages[self.path]))

    def do_POST(self) -> None:
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.got.append((self.path, body, self.headers["Authorization"]))
        self.reply(*self.server.answers.pop(0))

    def log_message(self, *_args: object) -> None: ...


@pytest.fixture
def server(monkeypatch: pytest.MonkeyPatch) -> Iterator[Fake]:
    def connect(sock: socket.socket, address: tuple) -> None:
        assert address[0] == "127.0.0.1"
        CONNECT(sock, address)

    monkeypatch.setattr(socket.socket, "connect", connect)
    monkeypatch.setattr(socket, "getaddrinfo", LOOK_UP)
    with Fake() as fake:
        Thread(target=fake.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
        yield fake
        fake.shutdown()


def models(*names: str) -> dict:
    return {"models": [{"name": n} for n in names]}


def test_ollama(server: Fake) -> None:
    server.pages = {"/api/tags": models("gemma4:26b", "qwen:latest"), "/api/ps": models()}
    pieces = [{"message": {"content": "Por"}}, {"message": {"content": "que."}}, {"done": True}]
    text = "".join(json.dumps(p) + "\n" for p in pieces)
    server.answers = [(200, text), (200, text)]
    told: list[str] = []
    call = Call(told.append)
    call.schema = {"type": "object"}
    assert "".join(Ollama(server.url, "qwen").ask("system", QUESTION, call)) == "Porque."
    path, body, _ = server.got[0]
    assert (path, body["model"], body["think"]) == ("/api/chat", "qwen:latest", False)
    assert body["options"]["num_ctx"] == CONTEXT  # otherwise it cuts off the instructions
    assert body["format"] == {"type": "object"}
    assert body["messages"][0]["content"].startswith("system")
    assert "CHECK:" in body["messages"][0]["content"]
    assert told[0] == "qwen:latest is being loaded"
    assert told[-1] == "qwen:latest"
    server.pages["/api/ps"] = models("gemma4:26b")
    told.clear()
    list(Ollama(server.url, "gemma4:26b").ask("system", QUESTION, call))
    assert set(told) == {"gemma4:26b"}


def test_ollama_problems_are_explained(server: Fake) -> None:
    server.pages = {"/api/tags": models("gemma4:26b"), "/api/ps": models()}
    with pytest.raises(AskError, match="Ollama has no gemma4. It has: gemma4:26b"):
        list(Ollama(server.url, "gemma4").ask("", QUESTION, Call()))
    server.answers = [(200, '{"error": "out of memory"}\n')]
    with pytest.raises(AskError, match="Ollama: out of memory"):
        list(Ollama(server.url, "gemma4:26b").ask("", QUESTION, Call()))
    server.shutdown()
    server.server_close()
    with pytest.raises(AskError, match="Ollama is not running at 127"):
        list(Ollama(server.url, "gemma4:26b").ask("", QUESTION, Call()))


def test_other_servers(server: Fake) -> None:
    good = 'data: {"choices": [{"delta": {"content": "Sí."}}]}\n\ndata: [DONE]\n\n'
    refused = (400, '{"error": {"message": "max_tokens is not supported"}}')
    server.answers = [refused, (200, good), (200, good)]
    asker = OpenAi(f"{server.url}/v1", "m", "secret")
    assert list(asker.ask("system", QUESTION, Call())) == ["Sí."]
    assert [set(body) - {"model", "stream", "messages"} for _, body, _ in server.got] == [
        {"max_tokens", "temperature"},
        set(),
    ]
    assert list(asker.ask("system", QUESTION, Call())) == ["Sí."]  # knows it now
    assert len(server.got) == 3
    assert {(path, key) for path, _, key in server.got} == {
        ("/v1/chat/completions", "Bearer secret")
    }
    server.answers = [(401, '{"error": {"message": "wrong key"}}')]
    with pytest.raises(AskError, match="wrong key"):
        list(OpenAi(f"{server.url}/v1", "m").ask("", QUESTION, Call()))


def test_a_server_elsewhere_is_named() -> None:
    assert Ollama("http://192.168.1.5:11434", "gemma4").name == "gemma4, Ollama (192.168.1.5)"
    assert OpenAi("https://example.com/v1", "m").name == "m (example.com)"
