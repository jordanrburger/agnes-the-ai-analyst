"""HTTP/2 on the LLM forward's shared upstream client.

Behind a NAT gateway that admits only a few dozen concurrent new connections
per VM, a burst of calls over HTTP/1.1 needs one connection each and the rest
die as a 15 s ConnectTimeout; over HTTP/2 they are streams on one connection.
Pinned here, against real sockets rather than ``httpx.MockTransport`` (which
never negotiates a protocol):

  * the client the broker builds is HTTP/2-enabled on its direct transport;
  * a plain HTTP/1.1 upstream (a dispatcher over ``http://``) still works
    through it -- the protocol is negotiated, not forced;
  * concurrent calls share ONE connection, and a streamed (SSE) response
    reaches the caller event by event, not buffered;
  * a connection the upstream drops (GOAWAY) fails its in-flight streams with
    an ``httpx.TransportError`` -- which the forward already turns into the
    typed 503 -- and the next call opens a fresh connection;
  * callers queued on a connection whose connect fails all fail together,
    instead of re-dialling one after another behind its lock.

The HTTP/2 server is h2c (prior knowledge, no TLS) built on the same ``h2``
library the client uses; the client side is ``_UpstreamTransport`` with
``http1=False`` so it speaks h2 over plain TCP.
"""

from __future__ import annotations

import asyncio
import time

import h2.config
import h2.connection
import h2.events
import h2.exceptions
import httpcore
import httpx
import pytest

from app.api import broker as broker_mod

_TIMEOUT = httpx.Timeout(5.0)


def _run(coro):
    return asyncio.run(asyncio.wait_for(coro, timeout=20))


# ---------------------------------------------------------------------------
# construction
# ---------------------------------------------------------------------------


def test_the_shared_client_is_http2_on_its_direct_transport():
    async def _check():
        client = broker_mod._upstream_client()
        try:
            transport = client._transport_for_url(httpx.URL("https://api.anthropic.com/v1/messages"))
            assert isinstance(transport, broker_mod._UpstreamTransport)
            pool = transport._pool
            assert isinstance(pool, broker_mod._UpstreamPool)
            assert pool._http2 is True
            # HTTP/1.1 stays on: ALPN falls back per origin.
            assert pool._http1 is True
            assert pool._max_keepalive_connections == broker_mod._UPSTREAM_LIMITS.max_keepalive_connections
            assert pool._keepalive_expiry == broker_mod._UPSTREAM_LIMITS.keepalive_expiry
        finally:
            await broker_mod.close_upstream_clients()

    _run(_check())


# ---------------------------------------------------------------------------
# plain HTTP/1.1 upstream through the same client
# ---------------------------------------------------------------------------


async def _http11_server(body: bytes = b"ok"):
    async def _serve(reader, writer):
        try:
            while True:
                head = await reader.readuntil(b"\r\n\r\n")
                if not head:
                    break
                writer.write(b"HTTP/1.1 200 OK\r\nContent-Length: %d\r\n\r\n%s" % (len(body), body))
                await writer.drain()
        except (asyncio.IncompleteReadError, ConnectionError):
            pass
        finally:
            writer.close()

    server = await asyncio.start_server(_serve, "127.0.0.1", 0)
    return server, server.sockets[0].getsockname()[1]


def test_a_plain_http11_upstream_still_works_through_the_shared_client():
    async def _check():
        server, port = await _http11_server()
        try:
            client = broker_mod._upstream_client()
            resp = await client.post(f"http://127.0.0.1:{port}/v1/messages", content=b"{}")
            assert resp.status_code == 200
            assert resp.text == "ok"
            assert resp.http_version == "HTTP/1.1"
        finally:
            await broker_mod.close_upstream_clients()
            server.close()
            await server.wait_closed()

    _run(_check())


# ---------------------------------------------------------------------------
# a real HTTP/2 upstream (h2c)
# ---------------------------------------------------------------------------


class _H2Server:
    """A minimal h2c server. ``/ok`` answers after a short pause (so calls
    overlap), ``/sse`` sends one event, waits for ``release``, then a second;
    ``/hang`` sends headers and never finishes. ``goaway()`` drops every
    connection the way an upstream restarting its front end does."""

    def __init__(self):
        self.connections = 0
        self.release = asyncio.Event()
        self._live: list[tuple[h2.connection.H2Connection, asyncio.StreamWriter]] = []

    async def start(self) -> int:
        self._server = await asyncio.start_server(self._serve, "127.0.0.1", 0)
        return self._server.sockets[0].getsockname()[1]

    async def stop(self):
        self._server.close()
        for _, writer in self._live:
            writer.close()
        await self._server.wait_closed()

    def goaway(self):
        for conn, writer in self._live:
            conn.close_connection()
            writer.write(conn.data_to_send())
            writer.close()
        self._live.clear()

    async def _serve(self, reader, writer):
        self.connections += 1
        conn = h2.connection.H2Connection(h2.config.H2Configuration(client_side=False))
        conn.initiate_connection()
        writer.write(conn.data_to_send())
        self._live.append((conn, writer))
        try:
            while True:
                data = await reader.read(65535)
                if not data:
                    break
                for event in conn.receive_data(data):
                    if isinstance(event, h2.events.RequestReceived):
                        path = dict(event.headers)[b":path"].decode()
                        asyncio.ensure_future(self._respond(conn, writer, event.stream_id, path))
                    elif isinstance(event, h2.events.DataReceived):
                        conn.acknowledge_received_data(event.flow_controlled_length, event.stream_id)
                writer.write(conn.data_to_send())
        except (ConnectionError, h2.exceptions.ProtocolError):
            pass
        finally:
            writer.close()

    @staticmethod
    def _flush(conn, writer):
        if not writer.is_closing():
            writer.write(conn.data_to_send())

    async def _respond(self, conn, writer, stream_id, path):
        if path == "/sse":
            conn.send_headers(stream_id, [(":status", "200"), ("content-type", "text/event-stream")])
            conn.send_data(stream_id, b"event: first\n\n")
            self._flush(conn, writer)
            await self.release.wait()
            conn.send_data(stream_id, b"event: second\n\n", end_stream=True)
            self._flush(conn, writer)
        elif path == "/hang":
            conn.send_headers(stream_id, [(":status", "200"), ("content-type", "text/event-stream")])
            conn.send_data(stream_id, b"event: started\n\n")
            self._flush(conn, writer)
        else:
            await asyncio.sleep(0.05)
            conn.send_headers(stream_id, [(":status", "200"), ("content-length", "2")])
            conn.send_data(stream_id, b"ok", end_stream=True)
            self._flush(conn, writer)


def _h2c_client() -> httpx.AsyncClient:
    return httpx.AsyncClient(
        timeout=_TIMEOUT,
        transport=broker_mod._UpstreamTransport(limits=broker_mod._UPSTREAM_LIMITS, http1=False),
    )


def test_concurrent_calls_share_one_http2_connection():
    async def _check():
        server = _H2Server()
        port = await server.start()
        try:
            async with _h2c_client() as client:
                resps = await asyncio.gather(*[client.get(f"http://127.0.0.1:{port}/ok") for _ in range(40)])
            assert {r.status_code for r in resps} == {200}
            assert {r.http_version for r in resps} == {"HTTP/2"}
            assert server.connections == 1, "every concurrent call must be a stream on one connection"
        finally:
            await server.stop()

    _run(_check())


def test_a_streamed_response_arrives_event_by_event():
    """An SSE completion must reach the caller as the upstream sends it: the
    first event is readable while the upstream is still holding the second."""

    async def _check():
        server = _H2Server()
        port = await server.start()
        try:
            async with _h2c_client() as client, client.stream("GET", f"http://127.0.0.1:{port}/sse") as resp:
                assert resp.http_version == "HTTP/2"
                chunks = resp.aiter_bytes()
                first = await chunks.__anext__()
                assert first == b"event: first\n\n"
                assert not server.release.is_set(), "the first event arrived before the second was sent"
                server.release.set()
                rest = b"".join([c async for c in chunks])
                assert rest == b"event: second\n\n"
        finally:
            await server.stop()

    _run(_check())


def test_a_dropped_connection_fails_in_flight_streams_and_the_next_call_reconnects():
    async def _check():
        server = _H2Server()
        port = await server.start()
        try:
            async with _h2c_client() as client:
                async with client.stream("GET", f"http://127.0.0.1:{port}/hang") as resp:
                    chunks = resp.aiter_bytes()
                    assert await chunks.__anext__() == b"event: started\n\n"
                    server.goaway()
                    # The class the forward's transport-error path handles
                    # (typed 503 + ledger row) -- never a hang, never a
                    # half-answer passed off as complete.
                    with pytest.raises(httpx.TransportError):
                        async for _ in chunks:
                            pass
                resp = await client.get(f"http://127.0.0.1:{port}/ok")
                assert resp.status_code == 200
                assert server.connections == 2, "the next call opens a fresh connection"
        finally:
            await server.stop()

    _run(_check())


# ---------------------------------------------------------------------------
# a failed connect fails every call queued on it, once
# ---------------------------------------------------------------------------


class _BlackholeBackend(httpcore.AsyncNetworkBackend):
    """Every connect stalls briefly and times out, like a SYN a NAT dropped."""

    def __init__(self):
        self.connects = 0

    async def connect_tcp(self, host, port, timeout=None, local_address=None, socket_options=None):
        self.connects += 1
        await asyncio.sleep(0.2)
        raise httpcore.ConnectTimeout("SYN dropped")

    async def sleep(self, seconds):
        await asyncio.sleep(seconds)


def test_calls_queued_on_a_failed_connect_fail_together_not_one_by_one():
    """httpcore queues every call on the first, still-dialling HTTP/2
    connection and, when its connect fails, lets each queued call re-dial in
    turn under the connection's lock: N calls took N connect timeouts. They
    must all fail with the first call's error, after one connect."""

    async def _check():
        backend = _BlackholeBackend()
        transport = broker_mod._UpstreamTransport(limits=broker_mod._UPSTREAM_LIMITS, network_backend=backend)
        async with httpx.AsyncClient(timeout=_TIMEOUT, transport=transport) as client:

            async def _one():
                with pytest.raises(httpx.ConnectTimeout):
                    await client.get("https://upstream.invalid/v1/messages")

            started = time.monotonic()
            await asyncio.gather(*[_one() for _ in range(8)])
            elapsed = time.monotonic() - started
            assert backend.connects == 1
            assert elapsed < 1.0, f"8 queued calls took {elapsed:.1f}s; they re-dialled one by one"

            # The failed connection is not reused: the next call dials anew.
            await _one()
            assert backend.connects == 2

    _run(_check())


async def _silent_proxy():
    """A proxy that accepts TCP and never answers the CONNECT -- the stall a
    dead egress proxy produces. Counts the connections it was asked for."""
    seen = {"connections": 0}
    held: list[asyncio.StreamWriter] = []

    async def _serve(reader, writer):
        seen["connections"] += 1
        held.append(writer)
        try:
            await reader.read()  # until the client gives up and closes
        except ConnectionError:
            pass

    server = await asyncio.start_server(_serve, "127.0.0.1", 0)
    return server, server.sockets[0].getsockname()[1], seen, held


def test_calls_through_an_unresponsive_proxy_fail_together(monkeypatch):
    """A proxy from the environment is the client's own transport, not
    ``_UpstreamTransport``. httpcore opens one tunnel per call there and never
    queues calls on one still being dialled, so a stalled proxy fails a burst
    together, after one timeout, without ``_FailTogetherConnection``. Pinned so
    an httpcore upgrade that starts sharing a pending tunnel is caught."""

    async def _check():
        server, port, seen, held = await _silent_proxy()
        monkeypatch.setenv("HTTPS_PROXY", f"http://127.0.0.1:{port}")
        monkeypatch.setattr(broker_mod, "_ANTHROPIC_TIMEOUT", httpx.Timeout(0.5))
        try:
            client = broker_mod._upstream_client()
            proxied = client._transport_for_url(httpx.URL("https://api.anthropic.com/v1/messages"))
            assert not isinstance(proxied, broker_mod._UpstreamTransport), "the proxy transport wins"

            async def _one():
                with pytest.raises(httpx.TimeoutException):
                    await client.post("https://api.anthropic.com/v1/messages", content=b"{}")

            started = time.monotonic()
            await asyncio.gather(*[_one() for _ in range(6)])
            elapsed = time.monotonic() - started
            assert elapsed < 1.5, f"6 calls through a stalled proxy took {elapsed:.1f}s; they queued one by one"
            assert seen["connections"] == 6, "each call dials its own tunnel"
        finally:
            await broker_mod.close_upstream_clients()
            for writer in held:
                writer.close()
            server.close()
            await server.wait_closed()

    _run(_check())
