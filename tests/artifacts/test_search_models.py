from __future__ import annotations

import dataclasses
import http.server
import json
import socket
import threading
import time

import pytest

from src.artifacts import search_models, search_models_check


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
    ("url", "model", "provider", "extra", "expected"),
    [
        ("", "", "", True, "builtin"),
        ("", "", "", False, None),
        ("http://models.internal/v1/embeddings", "BAAI/bge-m3", "", True, "endpoint"),
        ("http://models.internal/v1/embeddings", "", "", True, None),
        ("", "BAAI/bge-m3", "", True, None),
        ("", "", "removed", True, None),
        ("", "BAAI/bge-m3", "removed", True, None),
    ],
)
def test_the_embedding_source_is_the_endpoint_when_set_else_the_built_in_model(
    monkeypatch, url, model, provider, extra, expected
):
    keys = {("embeddings", "url"): url, ("embeddings", "model"): model, ("embeddings", "provider"): provider}
    monkeypatch.setattr(search_models, "_value", lambda *k: keys.get(k))
    monkeypatch.setattr("src.ingest.embeddings.embedding_extra_installed", lambda: extra)
    monkeypatch.setattr("src.ingest.embeddings.builtin_model_key", lambda: "bge-small")

    config = search_models.embeddings_config()

    if expected is None:
        assert config is None
        assert search_models.half_set("embeddings") is bool(url or model or provider)
        return
    assert config.builtin is (expected == "builtin")
    assert config.dimensions == (384 if expected == "builtin" else 1024)


def test_the_built_in_source_describes_the_active_model(monkeypatch):
    monkeypatch.setattr(search_models, "_value", lambda *k: None)
    monkeypatch.setattr("src.ingest.embeddings.embedding_extra_installed", lambda: True)
    monkeypatch.setattr("src.ingest.embeddings.builtin_model_key", lambda: "bge-m3")

    config = search_models.embeddings_config()

    assert (config.model, config.dimensions) == ("BAAI/bge-m3", 1024)


class _Model:
    def __init__(self, size: int) -> None:
        self.size = size

    def encode(self, texts, **kwargs):
        return [[0.5] * self.size for _ in texts]


@pytest.fixture
def built_in(monkeypatch):
    import src.ingest.embeddings as local

    monkeypatch.setattr(local, "_model", _Model(384))
    monkeypatch.setattr(search_models, "_WARM", threading.Event())
    monkeypatch.setattr(search_models, "_FAILED", threading.Event())
    return local, search_models.EmbeddingsConfig(url="", model="m", dimensions=384, timeout_ms=300, batch=2)


def test_the_built_in_model_embeds_for_indexing_and_for_a_query_and_refuses_a_wrong_size(built_in):
    local, config = built_in

    assert [len(v) for v in search_models.embed(config, ["a", "b", "c"])] == [384, 384, 384]

    with pytest.raises(search_models.SearchModelSkipped):
        search_models.start_query_embedding(config, "q", time.monotonic() + 5)
    _wait_until(search_models._WARM.is_set)
    pending = search_models.start_query_embedding(config, "q", time.monotonic() + 5)
    assert len(pending.result()) == 384
    _wait_until(lambda: _free_slots() == search_models.MODEL_CALL_SLOTS)
    assert _free_slots() == search_models.MODEL_CALL_SLOTS

    local._model = _Model(3)
    with pytest.raises(search_models.SearchModelError):
        search_models.embed(config, ["a"])


def test_a_built_in_model_that_cannot_load_is_reported_as_an_error_not_as_loading(built_in):
    local, config = built_in
    local._model = False

    with pytest.raises(search_models.SearchModelError):
        search_models.embed(config, ["a"])
    with pytest.raises(search_models.SearchModelSkipped):
        search_models.start_query_embedding(config, "q", time.monotonic() + 5)
    _wait_until(search_models._FAILED.is_set)

    with pytest.raises(search_models.SearchModelError) as refused:
        search_models.start_query_embedding(config, "q", time.monotonic() + 5)
    assert not isinstance(refused.value, search_models.SearchModelSkipped)


@pytest.fixture
def flaky_model(monkeypatch):
    monkeypatch.setattr(search_models, "_require_allowed", lambda url: None)
    monkeypatch.setattr(search_models, "_api_key", lambda: None)
    search_models._BREAKERS.clear()
    state = {"status": 500, "hits": 0}

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            self.rfile.read(int(self.headers["Content-Length"]))
            state["hits"] += 1
            out = json.dumps({"data": [{"index": 0, "embedding": [0.1, 0.2, 0.3, 0.4]}]}).encode()
            self.send_response(state["status"])
            self.send_header("Content-Length", str(len(out)))
            self.end_headers()
            self.wfile.write(out)

        def log_message(self, *args: object) -> None:
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_port}/v1/embeddings"
    config = search_models.EmbeddingsConfig(url=url, model="m", dimensions=4, timeout_ms=2000, batch=8)
    yield config, state
    server.shutdown()
    search_models._shutdown()
    search_models._BREAKERS.clear()


def _query(config) -> list[float]:
    return search_models.start_query_embedding(config, "q", time.monotonic() + 5).result()


def _trip(config) -> None:
    for _ in range(search_models.BREAKER_FAILURES_DEFAULT):
        with pytest.raises(search_models.SearchModelError):
            _query(config)


def test_a_model_that_keeps_failing_is_paused_for_searches_and_only_an_ok_verdict_closes_the_pause(flaky_model):
    config, state = flaky_model
    for _ in range(search_models.BREAKER_FAILURES_DEFAULT):
        with pytest.raises(search_models.SearchModelError, match="answered 500"):
            _query(config)
    assert search_models.breaker_state(config.url)["paused"]

    hits = state["hits"]
    with pytest.raises(search_models.SearchModelUnavailable, match="answered 500"):
        _query(config)
    assert state["hits"] == hits

    state["status"] = 200
    assert len(search_models.probe_embedding(config, "q", timeout_s=2)) == 4
    assert search_models_check._with_breaker({}, config.url, "slow")["breaker"]["paused"] is True
    assert search_models_check._with_breaker({}, config.url, "ok")["breaker"]["paused"] is False
    assert len(_query(config)) == 4


def test_after_the_pause_one_search_call_tries_the_model_again(flaky_model):
    config, state = flaky_model
    for _ in range(search_models.BREAKER_FAILURES_DEFAULT):
        with pytest.raises(search_models.SearchModelError):
            _query(config)
    breaker = search_models._breaker(config.url)
    breaker._retry_at = time.monotonic() - 1

    hits = state["hits"]
    with pytest.raises(search_models.SearchModelError, match="answered 500"):
        _query(config)
    assert state["hits"] == hits + 1
    with pytest.raises(search_models.SearchModelUnavailable):
        _query(config)
    assert state["hits"] == hits + 1

    breaker._retry_at = time.monotonic() - 1
    state["status"] = 200
    assert len(_query(config)) == 4
    assert search_models.breaker_state(config.url)["failures"] == 0


def test_the_pause_names_only_the_host_and_port_of_an_address_that_carries_credentials():
    search_models._BREAKERS.clear()

    breaker = search_models._breaker("https://user:secret@models.example.com:8443/v1/embeddings?key=abc")

    assert breaker._host == "models.example.com:8443"
    search_models._BREAKERS.clear()


def test_a_busy_worker_pool_does_not_use_up_the_attempt_after_the_pause(flaky_model):
    config, state = flaky_model
    _trip(config)
    search_models._breaker(config.url)._retry_at = time.monotonic() - 1
    held = [search_models._SLOTS.acquire(blocking=False) for _ in range(search_models.MODEL_CALL_SLOTS)]
    try:
        with pytest.raises(search_models.SearchModelSkipped, match="slot is busy"):
            _query(config)
    finally:
        for _ in filter(None, held):
            search_models._SLOTS.release()

    hits = state["hits"]
    state["status"] = 200
    assert len(_query(config)) == 4
    assert state["hits"] == hits + 1


@pytest.mark.parametrize(("before", "paused", "failures"), [(0, True, 5), (2, False, 3)])
def test_a_late_answer_ends_a_pause_only_when_fewer_failures_than_the_threshold_followed_it(
    flaky_model, before, paused, failures
):
    config, state = flaky_model
    for _ in range(before):
        with pytest.raises(search_models.SearchModelError):
            _query(config)
    state["status"] = 200
    early = search_models.start_query_embedding(config, "q", time.monotonic() + 5)
    _wait_until(lambda: early.elapsed_ms is not None, 3)
    state["status"] = 500
    _trip(config)
    assert search_models.breaker_state(config.url)["paused"] is True

    assert len(early.result()) == 4
    breaker = search_models.breaker_state(config.url)
    assert (breaker["paused"], breaker["failures"]) == (paused, failures)


def test_a_completed_answer_ends_only_the_failures_before_it(flaky_model):
    config, state = flaky_model
    for _ in range(3):
        with pytest.raises(search_models.SearchModelError):
            _query(config)
    state["status"] = 200
    early = search_models.start_query_embedding(config, "q", time.monotonic() + 5)
    _wait_until(lambda: early.elapsed_ms is not None, 3)
    state["status"] = 500
    with pytest.raises(search_models.SearchModelError):
        _query(config)

    assert len(early.result()) == 4
    assert search_models.breaker_state(config.url) | {"last_error": "", "retry_in_seconds": 0} == {
        "paused": False,
        "failures": 1,
        "last_error": "",
        "retry_in_seconds": 0,
    }


def _model_calls(endpoint: str, result: str) -> float:
    from app.observability.metrics import REGISTRY

    return sum(
        sample.value
        for family in REGISTRY.collect()
        if family.name == "agnes_search_model_calls"
        for sample in family.samples
        if sample.name == "agnes_search_model_calls_total"
        and sample.labels["endpoint"] == endpoint
        and sample.labels["result"] == result
    )


def test_search_model_calls_are_counted_by_result_and_a_paused_model_counts_as_paused(flaky_model):
    config, state = flaky_model
    failed, paused, ok = (_model_calls("embeddings", r) for r in ("error", "paused", "ok"))

    _trip(config)
    with pytest.raises(search_models.SearchModelUnavailable):
        _query(config)
    search_models.breaker_close(config.url)
    state["status"] = 200
    _query(config)
    with pytest.raises(search_models.SearchModelError, match="wrong dimensions"):
        _query(dataclasses.replace(config, dimensions=3))

    assert _model_calls("embeddings", "error") - failed == search_models.BREAKER_FAILURES_DEFAULT + 1
    assert _model_calls("embeddings", "paused") - paused == 1
    assert _model_calls("embeddings", "ok") - ok == 1


def test_a_timeout_clipped_by_the_search_deadline_is_counted_but_does_not_hide_the_same_calls_later_failure(
    flaky_model,
):
    config, _ = flaky_model
    guard = search_models._Guard(search_models._breaker(config.url), "embeddings", 5, 30.0, False, True, None)
    call = search_models._Call(guard)
    timeouts, errors = (_model_calls("embeddings", r) for r in ("timeout", "error"))

    call.failed("timed out", timeout=True)
    assert search_models.breaker_state(config.url)["failures"] == 0
    call.failed("answered 500")
    call.failed("answered 500 again")

    assert search_models.breaker_state(config.url)["failures"] == 1
    assert _model_calls("embeddings", "timeout") - timeouts == 1
    assert _model_calls("embeddings", "error") - errors == 0


def test_the_fingerprint_follows_the_model_and_revision_not_where_it_runs():
    def fingerprint(**changes):
        base = dict(
            url="https://gpu.example:10000/embed", model="BAAI/bge-m3", dimensions=1024, timeout_ms=300, batch=32
        )
        return search_models.EmbeddingsConfig(**{**base, **changes}).fingerprint

    endpoint = fingerprint()
    assert endpoint == fingerprint(url="") == fingerprint(url="https://other.example/embed")
    assert (
        len(
            {
                endpoint,
                fingerprint(model="BAAI/bge-small-en-v1.5"),
                fingerprint(dimensions=384),
                fingerprint(revision="r2"),
            }
        )
        == 4
    )


class _KeyedModel(http.server.BaseHTTPRequestHandler):
    def do_POST(self) -> None:
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.calls.append((self.path, self.headers.get("Authorization")))
        if "documents" in body:
            answer = {"results": [{"index": i, "relevance_score": 0.5} for i, _ in enumerate(body["documents"])]}
        else:
            answer = {"data": [{"index": i, "embedding": [1.0, 0.0]} for i, _ in enumerate(body["input"])]}
        out = json.dumps(answer).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)

    def log_message(self, *args: object) -> None:
        pass


def test_a_picked_provider_serves_search_with_its_own_key_only_and_keeps_the_stored_vectors(seeded_app, monkeypatch):
    from cryptography.fernet import Fernet

    from src.ingest.embeddings import endpoint_vector_key

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _KeyedModel)
    server.calls = []
    threading.Thread(target=server.serve_forever, daemon=True).start()
    host = f"127.0.0.1:{server.server_port}"
    monkeypatch.setenv("AGNES_VAULT_KEY", Fernet.generate_key().decode("ascii"))
    monkeypatch.setenv("AGNES_LLM_BASE_URL_HOST_ALLOWLIST", host)
    client, auth = seeded_app["client"], {"Authorization": f"Bearer {seeded_app['admin_token']}"}

    def save(sections: dict) -> None:
        body = {"sections": sections, "acknowledge_subprocessor": True}
        saved = client.post("/api/admin/server-config", json=body, headers=auth)
        assert saved.status_code == 200, saved.text

    def calls(embeddings, reranker) -> list[tuple[str, str | None]]:
        server.calls.clear()
        search_models.embed(embeddings, ["a"], timeout_s=10)
        search_models.probe_embedding(embeddings, "a", timeout_s=10)
        search_models.start_query_embedding(
            dataclasses.replace(embeddings, timeout_ms=10_000), "a", time.monotonic() + 10
        ).result()
        search_models.rerank(reranker, "q", ["d"], time.monotonic() + 10, probe=True)
        return list(server.calls)

    try:
        typed_url = {"embeddings": f"http://{host}/v1/embeddings", "reranker": f"http://{host}/v1/rerank"}
        save({"search": {part: {"url": url, "model": "m"} for part, url in typed_url.items()}})
        save({"search": {"embeddings": {"dimensions": 2}, "reranker": {"timeout_ms": 10_000}}})
        assert client.put("/api/admin/search/api-key", json={"value": "sk-search"}, headers=auth).status_code == 200
        typed = search_models.embeddings_config()

        gpu = {"provider": "openai_compat", "base_url": f"http://{host}/v1/", "models": []}
        save({"ai": {"providers": {"gpu": gpu}}})
        save({"search": {part: {"url": "", "provider": "gpu"} for part in typed_url}})
        picked, reranker = search_models.embeddings_config(), search_models.reranker_config()

        assert (picked.url, reranker.url) == (typed_url["embeddings"], typed_url["reranker"])
        assert (picked.fingerprint, endpoint_vector_key(picked)) == (typed.fingerprint, endpoint_vector_key(typed))
        paths = ["/v1/embeddings", "/v1/embeddings", "/v1/embeddings", "/v1/rerank"]
        assert calls(picked, reranker) == [(path, None) for path in paths]
        stored = client.put("/api/admin/ai/providers/gpu/key", json={"value": "sk-gpu"}, headers=auth)
        assert stored.status_code == 204, stored.text
        assert calls(picked, reranker) == [(path, "Bearer sk-gpu") for path in paths]

        save({"search": {part: {"url": url} for part, url in typed_url.items()}})
        overridden = calls(search_models.embeddings_config(), search_models.reranker_config())
        assert overridden == [(path, "Bearer sk-search") for path in paths]
    finally:
        server.shutdown()
        search_models._shutdown()
