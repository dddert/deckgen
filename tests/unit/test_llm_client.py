"""Подключение к OpenAI-совместимому инференсу: доп. заголовки (Project-ID), .env, проверка доступности."""
from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from deckgen.llm.client import LLMClient, headers_of
from deckgen.settings import ModelEndpoint, Settings, load_dotenv


class _Fake(BaseHTTPRequestHandler):
    """Сервер-заглушка: запоминает заголовки, /models отвечает статусом models_status."""
    seen: list[dict] = []
    models_status = 200

    def _send(self, code: int, body: dict) -> None:
        data = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):  # noqa: N802
        type(self).seen.append(dict(self.headers))
        code = type(self).models_status
        self._send(code, {"object": "list", "data": []} if code == 200 else {"error": {"message": "nope"}})

    def do_POST(self):  # noqa: N802
        self.rfile.read(int(self.headers.get("Content-Length", 0)))
        type(self).seen.append(dict(self.headers))
        self._send(200, {"id": "x", "object": "chat.completion", "created": 0, "model": "m",
                         "choices": [{"index": 0, "finish_reason": "stop",
                                      "message": {"role": "assistant", "content": "ok"}}]})

    def log_message(self, *a):  # тишина в выводе тестов
        pass


@pytest.fixture
def server():
    _Fake.seen, _Fake.models_status = [], 200
    srv = HTTPServer(("127.0.0.1", 0), _Fake)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}/v1"
    srv.shutdown()


def test_project_id_header_sent(server):
    from deckgen.llm.client import ChatMessage
    c = LLMClient(ModelEndpoint(base_url=server, extra_headers={"Project-ID": "p-42"}))
    assert c.alive()
    assert c.complete([ChatMessage("user", "hi")]) == "ok"
    assert all({k.lower(): v for k, v in h.items()}.get("project-id") == "p-42" for h in _Fake.seen)
    assert len(_Fake.seen) == 2


def test_empty_header_not_sent():
    assert headers_of(ModelEndpoint(extra_headers={"Project-ID": "", "X-Num": 7, "X-None": None})) == {"X-Num": "7"}


@pytest.mark.parametrize("status,alive", [(404, True), (405, True), (401, False), (403, False), (500, False)])
def test_alive_by_models_status(server, status, alive):
    _Fake.models_status = status
    c = LLMClient(ModelEndpoint(base_url=server))
    assert c.alive() is alive
    if status in (401, 403):
        assert "Project-ID" in (c.last_error or "")


def test_alive_connection_error():
    c = LLMClient(ModelEndpoint(base_url="http://127.0.0.1:9/v1"))
    assert not c.alive()
    assert c.last_error


def test_dotenv_feeds_config(tmp_path, monkeypatch):
    for k in ("LLM_PROJECT_ID", "VLM_PROJECT_ID", "LLM_API_KEY"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("LLM_API_KEY", "from-env")
    env = tmp_path / ".env"
    env.write_text("# комментарий\nLLM_PROJECT_ID=proj-1  # ид проекта\nexport VLM_PROJECT_ID=\"proj 2\"\n"
                   "LLM_API_KEY=from-file\nDECKGEN_T_EMPTY=     # пусто\nDECKGEN_T_HASH=a#b\n", encoding="utf-8")
    monkeypatch.setenv("DECKGEN_ENV_FILE", str(env))
    import os
    from pathlib import Path
    try:
        s = Settings.load(Path(__file__).resolve().parents[2] / "config.yaml")
        empty, hashed = os.environ.get("DECKGEN_T_EMPTY"), os.environ.get("DECKGEN_T_HASH")
    finally:
        for k in ("LLM_PROJECT_ID", "VLM_PROJECT_ID", "DECKGEN_T_EMPTY", "DECKGEN_T_HASH"):
            os.environ.pop(k, None)                       # load_dotenv пишет в os.environ мимо monkeypatch
    assert (empty, hashed) == ("", "a#b")
    assert headers_of(s.llm) == {"Project-ID": "proj-1"}
    assert headers_of(s.vlm) == {"Project-ID": "proj 2"}
    assert s.llm.api_key == "from-env"                    # окружение главнее файла


def test_empty_env_takes_default(monkeypatch):
    from deckgen.settings import _expand
    monkeypatch.setenv("LLM_BASE_URL", "")
    assert _expand("${LLM_BASE_URL:-http://x/v1}") == "http://x/v1"


def test_dotenv_disabled(monkeypatch):
    monkeypatch.setenv("DECKGEN_ENV_FILE", "")
    assert load_dotenv() == []
