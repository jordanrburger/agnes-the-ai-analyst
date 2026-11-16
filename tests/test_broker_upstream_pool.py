"""The LLM forward's shared keep-alive client, connect re-dial and 4xx logging.

The forward used to build a fresh ``httpx.AsyncClient`` per request, so every
completion opened a new TCP + TLS connection and took a new egress-NAT source
port. Behind a NAT gateway with a small per-VM port allocation, a turn's burst
of ~20 parallel calls exhausted the ports and a fifth of the calls died as a
15 s ``ConnectTimeout``. Pinned here:

  * one client (one connection pool) serves every forward on a loop, built
    with the keep-alive limits, and nothing on a request path closes it —
    not a 429 retry, not a transport error, not a broken stream;
  * a failed CONNECT is re-dialled exactly once, and nothing that failed
    after the connect is ever replayed;
  * a provider 4xx logs the provider's error type and message, truncated,
    and never the request.

The real ``httpx.AsyncClient`` runs throughout; only its transport is swapped
for an ``httpx.MockTransport`` playing the upstream.
"""

from __future__ import annotations

import asyncio
import json
import logging

import httpx
import pytest

from app.api import broker as broker_mod
from src.repositories import ticket_repo


@pytest.fixture
def broker_app(e2e_env, shared_app):
    return shared_app


@pytest.fixture(autouse=True)
def _no_redial_wait(monkeypatch):
    monkeypatch.setattr(broker_mod, "_connect_retry_delay", lambda: 0.0)
    monkeypatch.setattr(broker_mod, "_retry_after_seconds", lambda resp, attempt: 0.0)


class _Upstream:
    """Swaps the transport of every client the broker builds for its outbound
    leg (built without ``transport=``; its ``_UpstreamTransport`` mount is
    dropped) and records what happened to them."""

    def __init__(self, monkeypatch, handler):
        self.handler = handler
        self.created: list[httpx.AsyncClient] = []
        self.closed: list[httpx.AsyncClient] = []
        self.limits: list[object] = []
        self.http2: list[object] = []
        self.mounts: list[object] = []
        self.sends = 0
        real_cls = httpx.AsyncClient
        upstream = self

        class _Client(real_cls):  # type: ignore[misc, valid-type]
            def __init__(self, *a, **k):
                if "transport" not in k:
                    upstream.limits.append(k.get("limits"))
                    upstream.http2.append(k.get("http2"))
                    upstream.mounts.append(k.pop("mounts", None))
                    k["transport"] = httpx.MockTransport(upstream._handle)
                    upstream.created.append(self)
                super().__init__(*a, **k)

            async def aclose(self):
                if self in upstream.created:
                    upstream.closed.append(self)
                await super().aclose()

        monkeypatch.setattr(broker_mod.httpx, "AsyncClient", _Client)

    async def _handle(self, request: httpx.Request) -> httpx.Response:
        self.sends += 1
        return await self.handler(request, self.sends)


def _ok_json() -> httpx.Response:
    return httpx.Response(200, json={"type": "message", "content": [], "usage": {"input_tokens": 1}})


def _forward_n(broker_app, n: int, body: bytes = b'{"model":"x"}') -> list[httpx.Response]:
    """``n`` forwards, one after another, on ONE event loop — the way a
    running server sees them."""
    tok = ticket_repo().mint("chat_pool", "main", ttl_seconds=60)

    async def _run():
        out = []
        transport = httpx.ASGITransport(app=broker_app)
        async with httpx.AsyncClient(transport=transport, base_url="http://t") as c:
            for _ in range(n):
                out.append(
                    await c.post(
                        "/api/broker/anthropic/v1/messages",
                        headers={"Authorization": f"Bearer {tok}"},
                        content=body,
                    )
                )
        return out

    return asyncio.run(_run())


# ---------------------------------------------------------------------------
# one shared pool
# ---------------------------------------------------------------------------


def test_every_forward_on_a_loop_shares_one_client(broker_app, monkeypatch):
    async def handler(request, n):
        return _ok_json()

    up = _Upstream(monkeypatch, handler)
    responses = _forward_n(broker_app, 3)

    assert [r.status_code for r in responses] == [200, 200, 200]
    assert up.sends == 3
    assert len(up.created) == 1, "one keep-alive pool, not a new connection per call"
    assert up.closed == [], "a request path must never close the shared client"
    assert up.limits == [broker_mod._UPSTREAM_LIMITS]
    assert up.http2 == [True]
    assert [type(m["all://"]) for m in up.mounts] == [broker_mod._UpstreamTransport]
    # Must outlive the ~2 min a NAT holds a closed connection's port, or the
    # pool gives connections up while their ports are still reserved.
    assert broker_mod._UPSTREAM_LIMITS.keepalive_expiry > 120


def test_a_429_retry_keeps_the_shared_client(broker_app, monkeypatch):
    async def handler(request, n):
        return httpx.Response(429, headers={"retry-after": "1"}, json={}) if n == 1 else _ok_json()

    up = _Upstream(monkeypatch, handler)
    (r,) = _forward_n(broker_app, 1)

    assert r.status_code == 200
    assert up.sends == 2
    assert len(up.created) == 1 and up.closed == []


def test_a_429_body_is_drained_before_the_retry(broker_app, monkeypatch):
    """httpcore returns a connection to the pool only once its response was
    read in full; a 429 closed unread would cost a new connection (and a new
    NAT port) on every rate-limit retry."""
    drained: list[bool] = []

    class _Body(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield b'{"type":"error","error":{"type":"rate_limit_error","message":"slow down"}}'
            drained.append(True)

    async def handler(request, n):
        if n == 1:
            return httpx.Response(429, headers={"retry-after": "1", "content-type": "application/json"}, stream=_Body())
        return _ok_json()

    _Upstream(monkeypatch, handler)
    (r,) = _forward_n(broker_app, 1)

    assert r.status_code == 200
    assert drained == [True], "the 429 body must be read to the end before the retry"


def test_a_429_cancelled_mid_drain_still_releases_its_connection(broker_app, monkeypatch):
    """The drain is a cancellation point: a caller walking away while the
    429 body is still arriving must not leave the response -- and its pooled
    connection -- open."""
    closed: list[bool] = []

    class _StallingBody(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield b'{"type":"error",'
            raise asyncio.CancelledError

        async def aclose(self):
            closed.append(True)

    async def handler(request, n):
        return httpx.Response(429, headers={"retry-after": "1"}, stream=_StallingBody())

    _Upstream(monkeypatch, handler)
    with pytest.raises((asyncio.CancelledError, RuntimeError)):
        _forward_n(broker_app, 1)

    assert closed, "the 429 response must be closed even when its drain is cancelled"


def test_a_transport_error_does_not_close_the_shared_client(broker_app, monkeypatch):
    """The typed 503 used to ``aclose()`` the per-request client; on a shared
    one that would fail every other call in flight. The next forward on the
    same loop must reuse the same, still-open client."""

    async def handler(request, n):
        if n == 1:
            raise httpx.ReadError("upstream dropped", request=request)
        return _ok_json()

    up = _Upstream(monkeypatch, handler)
    first, second = _forward_n(broker_app, 2)

    assert first.status_code == 503
    assert first.json()["detail"]["code"] == "llm_upstream_unreachable"
    assert second.status_code == 200
    assert len(up.created) == 1 and up.closed == []


def test_upstream_client_is_rebuilt_after_close_and_per_loop():
    async def _one_loop():
        a = broker_mod._upstream_client()
        assert broker_mod._upstream_client() is a
        await broker_mod.close_upstream_clients()
        assert a.is_closed
        b = broker_mod._upstream_client()
        assert b is not a and not b.is_closed
        await broker_mod.close_upstream_clients()
        return a

    first = asyncio.run(_one_loop())
    second = asyncio.run(_one_loop())
    assert first is not second, "a pool is bound to the loop that opened it"


def test_a_finished_loops_client_is_dropped_not_kept_forever():
    """A pooled connection references its loop, so a weak-keyed map would
    never release a short-lived loop's pool. Closed loops are pruned on the
    next lookup instead."""

    async def _leave_open():
        return broker_mod._upstream_client()

    stale = asyncio.run(_leave_open())
    assert stale in broker_mod._upstream_clients.values()

    async def _next_loop():
        return broker_mod._upstream_client()

    fresh = asyncio.run(_next_loop())
    assert stale not in broker_mod._upstream_clients.values()
    assert fresh is not stale
    broker_mod._upstream_clients.clear()


# ---------------------------------------------------------------------------
# connect re-dial
# ---------------------------------------------------------------------------


def test_one_connect_timeout_is_redialled_and_succeeds(broker_app, monkeypatch):
    async def handler(request, n):
        if n == 1:
            raise httpx.ConnectTimeout("SYN dropped", request=request)
        return _ok_json()

    up = _Upstream(monkeypatch, handler)
    (r,) = _forward_n(broker_app, 1)

    assert r.status_code == 200, r.text
    assert up.sends == 2


def test_connect_error_is_redialled_only_once(broker_app, monkeypatch):
    async def handler(request, n):
        raise httpx.ConnectError("refused", request=request)

    up = _Upstream(monkeypatch, handler)
    (r,) = _forward_n(broker_app, 1)

    assert r.status_code == 503
    assert up.sends == 1 + broker_mod._MAX_CONNECT_RETRIES == 2


@pytest.mark.parametrize(
    "exc_cls",
    [httpx.ReadTimeout, httpx.WriteError, httpx.RemoteProtocolError, httpx.ReadError],
)
def test_a_failure_after_the_connect_is_never_replayed(broker_app, monkeypatch, exc_cls):
    """Past the connect the upstream may already be processing — and billing —
    the request, so a replay could run it twice."""

    async def handler(request, n):
        raise exc_cls("mid-request", request=request)

    up = _Upstream(monkeypatch, handler)
    (r,) = _forward_n(broker_app, 1)

    assert r.status_code == 503
    assert up.sends == 1


# ---------------------------------------------------------------------------
# 4xx body logging
# ---------------------------------------------------------------------------


def test_upstream_4xx_logs_the_provider_error_truncated_and_never_the_request(broker_app, monkeypatch, caplog):
    long_message = "messages.3: tool_result block without a matching tool_use " + "x" * 2000

    async def handler(request, n):
        return httpx.Response(
            400,
            headers={"request-id": "req_123"},
            json={"type": "error", "error": {"type": "invalid_request_error", "message": long_message}},
        )

    _Upstream(monkeypatch, handler)
    body = json.dumps({"model": "x", "messages": [{"role": "user", "content": "PROMPT-CANARY"}]}).encode()
    with caplog.at_level(logging.WARNING, logger=broker_mod.logger.name):
        (r,) = _forward_n(broker_app, 1, body=body)

    assert r.status_code == 400
    (record,) = [rec for rec in caplog.records if "refused" in rec.getMessage()]
    text = record.getMessage()
    assert "invalid_request_error" in text and "tool_result block without" in text
    assert "req_123" in text
    assert "x" * (broker_mod._UPSTREAM_ERROR_LOG_MAX_CHARS + 1) not in text, "message must be truncated"
    assert "PROMPT-CANARY" not in caplog.text, "the request carries the conversation; never log it"


def test_upstream_4xx_log_redacts_what_the_provider_quoted_back(broker_app, monkeypatch, caplog):
    """A provider may echo part of the request in its error message; quoted
    spans are redacted so only the provider's own wording is logged."""

    async def handler(request, n):
        return httpx.Response(
            400,
            json={
                "type": "error",
                "error": {
                    "type": "invalid_request_error",
                    "message": "messages.0.content: value \"ECHOED-CANARY\" is invalid; also `ECHOED-2` and 'ECHOED-3'",
                },
            },
        )

    _Upstream(monkeypatch, handler)
    with caplog.at_level(logging.WARNING, logger=broker_mod.logger.name):
        (r,) = _forward_n(broker_app, 1)

    assert r.status_code == 400
    assert "ECHOED" not in caplog.text
    (record,) = [rec for rec in caplog.records if "refused" in rec.getMessage()]
    assert "messages.0.content: value <redacted> is invalid" in record.getMessage()


def test_upstream_2xx_logs_nothing(broker_app, monkeypatch, caplog):
    async def handler(request, n):
        return _ok_json()

    _Upstream(monkeypatch, handler)
    with caplog.at_level(logging.WARNING, logger=broker_mod.logger.name):
        (r,) = _forward_n(broker_app, 1)

    assert r.status_code == 200
    assert not [rec for rec in caplog.records if "refused" in rec.getMessage()]
