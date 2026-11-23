from __future__ import annotations

import http.server
import json
import socket
import threading
import time

import pytest

from src.artifacts import search_models


def _free_slots() -> int:
    taken = 0
    while search_models._SLOTS.acquire(blocking=False):
        taken += 1
    for _ in range(taken):
        search_models._SLOTS.release()
    return taken


class _Echo(http.server.BaseHTTPRequestHandler):
    def do_POST(self) -> None:
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        out = json.dumps({"input": body["input"], "accept_encoding": self.headers.get("Accept-Encoding")}).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)

    def log_message(self, *args: object) -> None:
        pass


@pytest.fixture
def model_hosts(monkeypatch):
    monkeypatch.setattr(search_models, "_require_allowed", lambda url: None)
    monkeypatch.setattr(search_models, "_api_key", lambda: None)
    echo = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Echo)
    threading.Thread(target=echo.serve_forever, daemon=True).start()
    stuck = socket.create_server(("127.0.0.1", 0))
    accepted = threading.Event()
    stop = threading.Event()

    def trickle_headers() -> None:
        conn, _ = stuck.accept()
        accepted.set()
        try:
            conn.sendall(b"HTTP/1.1 200 OK\r\n")
            while not stop.wait(0.05):
                conn.sendall(b"X")
        except OSError:
            pass
        finally:
            conn.close()

    threading.Thread(target=trickle_headers, daemon=True).start()
    yield (
        f"http://127.0.0.1:{echo.server_port}/v1/embeddings",
        f"http://127.0.0.1:{stuck.getsockname()[1]}/v1/embeddings",
        accepted,
    )
    stop.set()
    stuck.close()
    echo.shutdown()
    search_models._shutdown()


def _wait_until(condition, seconds=1.0):
    give_up = time.monotonic() + seconds
    while not condition() and time.monotonic() < give_up:
        time.sleep(0.005)


def test_a_model_that_never_finishes_its_headers_leaves_no_slot_taken_after_the_deadline(model_hosts):
    echo_url, stuck_url, accepted = model_hosts
    assert search_models._post(echo_url, {"input": ["warm"]}, time.monotonic() + 10) == {
        "input": ["warm"],
        "accept_encoding": "identity",
    }
    assert _free_slots() == search_models.MODEL_CALL_SLOTS

    started = time.monotonic()
    with pytest.raises(search_models.SearchModelSkipped):
        search_models._post(stuck_url, {"input": ["q"]}, started + 0.3)

    assert time.monotonic() - started < 1.0
    assert accepted.is_set()
    _wait_until(lambda: _free_slots() == search_models.MODEL_CALL_SLOTS)
    assert _free_slots() == search_models.MODEL_CALL_SLOTS
    assert search_models._post(echo_url, {"input": ["after"]}, time.monotonic() + 10)["input"] == ["after"]


class _KeepAlive(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def do_POST(self) -> None:
        json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        out = b'{"ok": true}'
        if self.headers.get("Cookie"):
            self.server.cookies_seen.append(self.headers["Cookie"])
        self.send_response(200)
        self.send_header("Set-Cookie", "session=abc; Path=/")
        self.send_header("Content-Length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)

    def log_message(self, *args: object) -> None:
        pass


def test_sequential_calls_reuse_one_connection_to_the_model(monkeypatch):
    monkeypatch.setattr(search_models, "_require_allowed", lambda url: None)
    monkeypatch.setattr(search_models, "_api_key", lambda: None)
    accepted: list[int] = []

    class Counting(http.server.ThreadingHTTPServer):
        def get_request(self):
            accepted.append(1)
            return super().get_request()

    server = Counting(("127.0.0.1", 0), _KeepAlive)
    server.cookies_seen = []
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_port}/v1/embeddings"
    try:
        for _ in range(3):
            assert search_models._post(url, {"input": ["q"]}, time.monotonic() + 10) == {"ok": True}
        assert len(accepted) == 1
        assert server.cookies_seen == []
    finally:
        server.shutdown()
        search_models._shutdown()


@pytest.mark.parametrize(
    ("url", "model", "extra", "expected"),
    [
        ("", "", True, "builtin"),
        ("", "", False, None),
        ("http://models.internal/v1/embeddings", "BAAI/bge-m3", True, "endpoint"),
        ("http://models.internal/v1/embeddings", "", True, None),
        ("", "BAAI/bge-m3", True, None),
    ],
)
def test_the_embedding_source_is_the_endpoint_when_set_else_the_built_in_model(
    monkeypatch, url, model, extra, expected
):
    keys = {("embeddings", "url"): url, ("embeddings", "model"): model}
    monkeypatch.setattr(search_models, "_value", lambda *k: keys.get(k))
    monkeypatch.setattr("src.ingest.embeddings.embedding_extra_installed", lambda: extra)

    config = search_models.embeddings_config()

    if expected is None:
        assert config is None
        return
    assert config.builtin is (expected == "builtin")
    assert (config.dimensions, config.fingerprint.split("|")[2] == "builtin") == (
        (384, True) if expected == "builtin" else (1024, False)
    )


def test_the_built_in_model_embeds_for_indexing_and_for_a_query_and_refuses_a_wrong_size(monkeypatch):
    monkeypatch.setattr("src.ingest.embeddings.embed_texts", lambda texts: [[0.5] * 384 for _ in texts])
    monkeypatch.setattr(search_models, "_WARM", threading.Event())
    config = search_models.EmbeddingsConfig(url="", model="m", dimensions=384, timeout_ms=300, batch=2)

    assert [len(v) for v in search_models.embed(config, ["a", "b", "c"])] == [384, 384, 384]

    with pytest.raises(search_models.SearchModelSkipped):
        search_models.start_query_embedding(config, "q", time.monotonic() + 5)
    _wait_until(search_models._WARM.is_set)
    pending = search_models.start_query_embedding(config, "q", time.monotonic() + 5)
    assert len(pending.result()) == 384
    _wait_until(lambda: _free_slots() == search_models.MODEL_CALL_SLOTS)
    assert _free_slots() == search_models.MODEL_CALL_SLOTS

    monkeypatch.setattr("src.ingest.embeddings.embed_texts", lambda texts: [[0.5] * 3 for _ in texts])
    with pytest.raises(search_models.SearchModelError):
        search_models.embed(config, ["a"])
    monkeypatch.setattr("src.ingest.embeddings.embed_texts", lambda texts: None)
    with pytest.raises(search_models.SearchModelError):
        search_models.embed(config, ["a"])


def test_a_built_in_model_that_cannot_load_is_reported_as_an_error_not_as_loading(monkeypatch):
    monkeypatch.setattr("src.ingest.embeddings.embed_texts", lambda texts: None)
    monkeypatch.setattr(search_models, "_WARM", threading.Event())
    monkeypatch.setattr(search_models, "_FAILED", threading.Event())
    config = search_models.EmbeddingsConfig(url="", model="m", dimensions=384, timeout_ms=300, batch=2)

    with pytest.raises(search_models.SearchModelSkipped):
        search_models.start_query_embedding(config, "q", time.monotonic() + 5)
    _wait_until(search_models._FAILED.is_set)

    with pytest.raises(search_models.SearchModelError) as refused:
        search_models.start_query_embedding(config, "q", time.monotonic() + 5)
    assert not isinstance(refused.value, search_models.SearchModelSkipped)
