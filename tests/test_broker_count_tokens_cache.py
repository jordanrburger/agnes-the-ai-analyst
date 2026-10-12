from __future__ import annotations

import asyncio
import json
import logging

import httpx
import pytest
from starlette.requests import ClientDisconnect, Request

from app.api import broker as broker_mod
from app.api import broker_count_tokens_cache as cache_mod
from src.repositories import ticket_repo
from tests.test_broker_rate_limit_retry import _FakeResp, _scripted_client

PATH = "/api/broker/anthropic/v1/messages/count_tokens"
BODY = json.dumps({"model": "claude-sonnet-5", "messages": [{"role": "user", "content": "hi"}]}).encode()
OK = json.dumps({"input_tokens": 12}).encode()


@pytest.fixture(autouse=True)
def _clean_cache():
    cache_mod.clear()
    yield
    cache_mod.clear()


@pytest.fixture
def broker_app(e2e_env, shared_app):
    return shared_app


def _post(app, *, body=BODY, headers=None, ttl=60):
    tok = ticket_repo().mint("chat_count_cache", "main", ttl_seconds=ttl)

    async def _run():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://t") as c:
            return await c.post(PATH, headers={"Authorization": f"Bearer {tok}", **(headers or {})}, content=body)

    return asyncio.run(_run())


def _install(monkeypatch, script):
    calls: list[str] = []
    monkeypatch.setattr(broker_mod.httpx, "AsyncClient", _scripted_client(script, calls))
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-static")
    return calls


def test_identical_body_is_served_from_cache(broker_app, monkeypatch):
    calls = _install(monkeypatch, [_FakeResp(200, content=OK)])
    first = _post(broker_app)
    second = _post(broker_app)
    assert first.status_code == second.status_code == 200
    assert second.content == OK
    assert len(calls) == 1


def test_different_body_or_beta_header_misses(broker_app, monkeypatch):
    calls = _install(monkeypatch, [_FakeResp(200, content=OK)])
    _post(broker_app)
    _post(broker_app, body=BODY.replace(b"hi", b"yo"))
    _post(broker_app, headers={"anthropic-beta": "token-counting-2024-11-01"})
    _post(broker_app, headers={"anthropic-beta": "other-beta"})
    assert len(calls) == 4


def test_a_different_content_type_misses(broker_app, monkeypatch):
    calls = _install(monkeypatch, [_FakeResp(200, content=OK)])
    _post(broker_app, headers={"content-type": "application/json"})
    _post(broker_app, headers={"content-type": "text/plain"})
    assert len(calls) == 2


def test_refused_caller_is_refused_even_when_body_is_cached(broker_app, monkeypatch):
    calls = _install(monkeypatch, [_FakeResp(200, content=OK)])
    assert _post(broker_app).status_code == 200
    refused = _post(broker_app, ttl=-1)
    assert refused.status_code == 401
    assert len(calls) == 1


def test_errors_are_not_cached(broker_app, monkeypatch):
    calls = _install(monkeypatch, [_FakeResp(400, content=b'{"error":{}}'), _FakeResp(200, content=OK)])
    assert _post(broker_app).status_code == 400
    assert _post(broker_app).status_code == 200
    assert _post(broker_app).status_code == 200
    assert len(calls) == 2


def test_entries_expire(broker_app, monkeypatch):
    calls = _install(monkeypatch, [_FakeResp(200, content=OK)])
    _post(broker_app)
    monkeypatch.setattr(cache_mod, "_TTL_SECONDS", -1.0)
    _post(broker_app)
    assert len(calls) == 2


def test_cache_is_bounded(monkeypatch):
    monkeypatch.setattr(cache_mod, "_MAX_ENTRIES", 2)
    for i in range(3):
        cache_mod.put(f"k{i}", 200, b"{}", "application/json")
    assert cache_mod.get("k0") is None
    assert cache_mod.get("k2") is not None


def test_client_disconnect_while_reading_body_is_quiet(broker_app, monkeypatch, caplog):
    async def _boom(self):
        raise ClientDisconnect()

    monkeypatch.setattr(Request, "body", _boom)
    tok = ticket_repo().mint("chat_count_cache", "main", ttl_seconds=60)

    async def _run():
        transport = httpx.ASGITransport(app=broker_app, raise_app_exceptions=False)
        async with httpx.AsyncClient(transport=transport, base_url="http://t") as c:
            return await c.post(PATH, headers={"Authorization": f"Bearer {tok}"}, content=BODY)

    with caplog.at_level(logging.ERROR):
        resp = asyncio.run(_run())
    assert resp.status_code == 499
    assert not [r for r in caplog.records if r.exc_info]
