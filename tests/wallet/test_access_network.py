from __future__ import annotations

import asyncio
import base64
import io
import json
import logging
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import quote, quote_plus, urlsplit

import httpx
import httpx2
import pytest

from app.logging_config import _JSONFormatter, _RequestIdFilter
from connectors.mcp import client as mcp_client
from src.wallet.access_network import (
    DestinationRefused,
    PinnedConnection,
    PinnedOriginTransport,
    ResponseTooLarge,
    UpstreamFailure,
    credential_scope,
    install_log_containment,
    is_public_address,
    pinned_get,
    pinned_http_client_factory,
    scrub,
    scrub_value,
)
from tests.wallet.fake_apify import BALANCE_PATH, BALANCE_URL, MCP_ENDPOINT, FakeApify, sse_event
from tests.wallet.streaming_transport import StreamingTransport

TOKEN = "wsa-test-token-Q9xZ7mN2pL4vR8tK3wY6"
REMOVED = "[credential removed]"


def _run(coro, timeout: float = 5):
    return asyncio.run(asyncio.wait_for(coro, timeout))


def _conn(token: str = TOKEN, max_receive_bytes: int = 4 * 1024 * 1024) -> PinnedConnection:
    return PinnedConnection(endpoint=MCP_ENDPOINT, token=token, timeout_s=10.0, max_receive_bytes=max_receive_bytes)


def _asgi(fake: FakeApify) -> httpx2.ASGITransport:
    return httpx2.ASGITransport(app=fake)


def _public_dns(ip: str = "93.184.216.34"):
    def fake(host, *args, **kwargs):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, 443))]

    return fake


def _all_record_text(records: list[logging.LogRecord]) -> str:
    parts = []
    for record in records:
        parts.append(record.getMessage())
        parts.append(repr(record.__dict__))
    return "\n".join(parts)


def test_pinned_transport_refuses_cross_origin_and_redirect():
    fake = FakeApify(token=TOKEN, redirects={"/": "https://evil.example/steal"})
    transport = PinnedOriginTransport("https://mcp.apify.com:443", 1024 * 1024, _asgi(fake))

    async def run():
        async with httpx2.AsyncClient(transport=transport, follow_redirects=False) as client:
            with pytest.raises(DestinationRefused) as cross:
                await client.get("https://evil.example/steal", headers={"Authorization": f"Bearer {TOKEN}"})
            assert cross.value.reason == "origin"
            with pytest.raises(DestinationRefused) as plain:
                await client.get("http://mcp.apify.com/", headers={"Authorization": f"Bearer {TOKEN}"})
            assert plain.value.reason == "origin"

    _run(run())
    assert fake.other_origin_requests == []

    async def call():
        await mcp_client.list_tools_async({}, pinned=_conn(), inner=_asgi(fake))

    with pytest.raises(DestinationRefused) as redirected:
        _run(call())
    assert redirected.value.reason == "redirect"
    assert fake.other_origin_requests == []


def test_pinned_factory_client_never_follows_redirects():
    fake = FakeApify(token=TOKEN)
    factory = pinned_http_client_factory(_conn(), inner=_asgi(fake))
    client = factory(headers={"Authorization": f"Bearer {TOKEN}"})
    assert client.follow_redirects is False
    assert client.headers["accept-encoding"] == "identity"
    _run(client.aclose())


def test_dns_rebinding_to_private_address_refused(monkeypatch):
    answers = iter([_public_dns("93.184.216.34"), _public_dns("10.0.0.5")])
    current = {"fn": next(answers)}

    def resolver(host, *args, **kwargs):
        return current["fn"](host, *args, **kwargs)

    sent: list[httpx2.Request] = []

    async def fake_network(self, request):
        sent.append(request)
        return httpx2.Response(200, headers={"content-type": "application/json"}, content=b"{}")

    monkeypatch.setattr(socket, "getaddrinfo", resolver)
    monkeypatch.setattr(httpx2.AsyncHTTPTransport, "handle_async_request", fake_network)

    status, _ = _run(pinned_get(BALANCE_URL, TOKEN, timeout_s=5, max_bytes=1024))
    assert status == 200
    assert len(sent) == 1
    assert sent[0].url.host == "93.184.216.34"
    assert sent[0].headers["host"] == "agi.apify.com"
    assert sent[0].extensions["sni_hostname"] == "agi.apify.com"

    current["fn"] = next(answers)
    with pytest.raises(DestinationRefused) as refused:
        _run(pinned_get(BALANCE_URL, TOKEN, timeout_s=5, max_bytes=1024))
    assert refused.value.reason == "address"
    assert len(sent) == 1

    def mixed(host, *args, **kwargs):
        return _public_dns("93.184.216.34")(host) + _public_dns("10.0.0.5")(host)

    monkeypatch.setattr(socket, "getaddrinfo", mixed)
    with pytest.raises(DestinationRefused):
        _run(pinned_get(BALANCE_URL, TOKEN, timeout_s=5, max_bytes=1024))
    assert len(sent) == 1


def test_allowed_hosts_setting_does_not_relax_pinned_policy(monkeypatch):
    from app import instance_config

    real_get_value = instance_config.get_value

    def permissive(section, *keys, default=None):
        if section == "security" and keys == ("ssrf_allowed_hosts",):
            return ["agi.apify.com", "mcp.apify.com", "10.0.0.5"]
        if section == "mcp":
            return False
        return real_get_value(section, *keys, default=default)

    monkeypatch.setattr(instance_config, "get_value", permissive)
    monkeypatch.setattr(socket, "getaddrinfo", _public_dns("10.0.0.5"))
    sent: list[httpx2.Request] = []

    async def fake_network(self, request):
        sent.append(request)
        return httpx2.Response(200, content=b"{}")

    monkeypatch.setattr(httpx2.AsyncHTTPTransport, "handle_async_request", fake_network)
    with pytest.raises(DestinationRefused) as refused:
        _run(pinned_get(BALANCE_URL, TOKEN, timeout_s=5, max_bytes=1024))
    assert refused.value.reason == "address"

    async def call():
        await mcp_client.list_tools_async({"transport": "http", "url": "https://other.example/"}, pinned=_conn())

    with pytest.raises(DestinationRefused):
        _run(call())
    assert sent == []


def test_compressed_response_refused():
    fake = FakeApify(token=TOKEN, content_encoding={BALANCE_PATH: "gzip"})
    with pytest.raises(DestinationRefused) as refused:
        _run(pinned_get(BALANCE_URL, TOKEN, timeout_s=5, max_bytes=1024 * 1024, inner=_asgi(fake)))
    assert refused.value.reason == "encoding"
    assert fake.requests[0]["headers"]["accept-encoding"] == "identity"

    mcp_fake = FakeApify(token=TOKEN, content_encoding={"/": "gzip"})
    with pytest.raises(DestinationRefused):
        _run(mcp_client.list_tools_async({}, pinned=_conn(), inner=_asgi(mcp_fake)))


def test_pinned_get_reads_balance_within_limits():
    fake = FakeApify(token=TOKEN)
    status, body = _run(pinned_get(BALANCE_URL, TOKEN, timeout_s=5, max_bytes=4096, inner=_asgi(fake)))
    assert status == 200
    assert json.loads(body)["remainingBalanceUsd"] == 1
    assert fake.requests[0]["headers"]["authorization"] == f"Bearer {TOKEN}"


def test_oversized_json_and_sse_stream_cut_at_receive_limit():
    limit = 4 * 1024 * 1024
    chunk = 64 * 1024
    total = 50 * 1024 * 1024

    json_stream = StreamingTransport(total_bytes=total, chunk_bytes=chunk, prefix=b'{"pad":"')
    with pytest.raises(ResponseTooLarge):
        _run(pinned_get(BALANCE_URL, TOKEN, timeout_s=5, max_bytes=limit, inner=json_stream))
    assert json_stream.pulled <= limit + chunk

    prefix = b'event: message\ndata: {"jsonrpc":"2.0","id":0,"result":{"pad":"'
    sse_stream = StreamingTransport(
        total_bytes=total, chunk_bytes=chunk, content_type="text/event-stream", prefix=prefix
    )
    with pytest.raises(ResponseTooLarge):
        _run(mcp_client.list_tools_async({}, pinned=_conn(max_receive_bytes=limit), inner=sse_stream))
    assert sse_stream.pulled <= limit + chunk + len(prefix)

    mcp_json = StreamingTransport(total_bytes=total, chunk_bytes=chunk, prefix=b'{"jsonrpc":"2.0","id":0,"result":"')
    with pytest.raises(ResponseTooLarge):
        _run(mcp_client.list_tools_async({}, pinned=_conn(max_receive_bytes=limit), inner=mcp_json))
    assert mcp_json.pulled <= limit + chunk


def test_scrub_removes_raw_urlencoded_json_escaped_base64_forms_and_dict_keys():
    secret = 'Tk/9+x"Q\\z=Lm42pRw&s'
    basic = base64.b64encode(b"user:" + secret.encode() + b"!").decode()
    urlsafe = base64.urlsafe_b64encode(b"ab" + secret.encode()).decode()
    samples = [
        f"raw {secret} end",
        f"url ?t={quote(secret, safe='')}&x",
        f"plus {quote_plus(secret)}",
        json.dumps({"token": secret}),
        f"b64 {base64.b64encode(secret.encode()).decode()}",
        f"b64nopad {base64.b64encode(secret.encode()).decode().rstrip('=')}",
        f"Authorization: Basic {basic}",
        f"urlsafe {urlsafe}",
    ]
    for sample in samples:
        cleaned = scrub(sample, [secret])
        assert secret not in cleaned
        assert REMOVED in cleaned, sample
    assert scrub("nothing here", [secret]) == "nothing here"
    assert scrub(f"x {secret}", []) == f"x {secret}"

    value = {
        secret: [f"a {secret}", (secret.encode(), 3)],
        "nested": {"k": quote(secret, safe="")},
        "raw": b"\xff\xfe" + secret.encode(),
    }
    cleaned = scrub_value(value, [secret])
    assert secret not in repr(cleaned)
    assert quote(secret, safe="") not in repr(cleaned)
    assert cleaned["nested"]["k"] == REMOVED
    assert 3 in cleaned[REMOVED][1]
    assert secret.encode() not in cleaned["raw"]


def test_sdk_logs_are_scrubbed_inside_credential_scope(caplog):
    caplog.set_level(logging.DEBUG)
    session_fake = FakeApify(token=TOKEN, session_id=f"sess-{TOKEN}")
    tools = _run(mcp_client.list_tools_async({}, pinned=_conn(), inner=_asgi(session_fake)))
    assert tools

    malformed = FakeApify(token=TOKEN, init_result={"protocolVersion": 7, "leak": TOKEN})
    with pytest.raises(UpstreamFailure):
        _run(mcp_client.list_tools_async({}, pinned=_conn(), inner=_asgi(malformed)))

    sse_error = FakeApify(token=TOKEN, raw_sse={"tools/list": sse_event(f"not-json {TOKEN}")})

    async def broken():
        await asyncio.wait_for(mcp_client.list_tools_async({}, pinned=_conn(), inner=_asgi(sse_error)), timeout=1)

    with pytest.raises(UpstreamFailure):
        _run(broken())

    with credential_scope([TOKEN]):
        logging.getLogger("mcp.client.streamable_http").debug("SSE message: %s", {"token": TOKEN})
        logging.getLogger("mcp.client.streamable_http").warning("raw %s", TOKEN)
        try:
            raise ValueError(f"upstream said {TOKEN}")
        except ValueError:
            logging.getLogger("connectors.mcp.client").exception("call failed for %s", TOKEN)
        logging.getLogger("app.api.wallet").error("failed", extra={"secret_field": TOKEN, "access_id": "acc-1"})

    inside = _all_record_text(caplog.records)
    assert TOKEN not in inside
    assert TOKEN not in caplog.text
    assert any("acc-1" == getattr(r, "access_id", None) for r in caplog.records)
    assert any(REMOVED in r.getMessage() for r in caplog.records)
    assert not any(r.name.startswith("mcp") and r.levelno == logging.DEBUG for r in caplog.records)

    caplog.clear()
    logging.getLogger("app.api.wallet").warning("outside %s", TOKEN)
    assert TOKEN in caplog.text


@pytest.mark.parametrize("client_module", [httpx, httpx2], ids=["httpx", "httpx2"])
def test_purchase_containment_before_token_known(caplog, client_module):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            body = b'{"ok": true}'
            self.send_response(200)
            self.send_header("X-Echo-Token", TOKEN)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            return None

    server = HTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    url = f"http://127.0.0.1:{server.server_address[1]}/"
    caplog.set_level(logging.DEBUG)
    caplog.set_level(logging.DEBUG, logger=client_module.__name__)
    caplog.set_level(logging.DEBUG, logger=client_module.__name__.replace("httpx", "httpcore"))

    async def fetch():
        async with client_module.AsyncClient() as client:
            return await client.get(url)

    try:
        with credential_scope():
            _run(fetch())
        assert TOKEN not in caplog.text
        assert TOKEN not in _all_record_text(caplog.records)

        caplog.clear()
        _run(fetch())
        assert TOKEN in caplog.text
    finally:
        server.shutdown()
        server.server_close()


def test_production_json_formatter_contained():
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(_JSONFormatter(service="app"))
    handler.addFilter(_RequestIdFilter())
    root = logging.getLogger()
    root.addHandler(handler)
    previous = root.level
    root.setLevel(logging.DEBUG)
    try:
        install_log_containment()
        with credential_scope() as scope:
            scope.add(TOKEN)
            try:
                json.loads(f'{{"token": "{TOKEN}"')
            except json.JSONDecodeError:
                logging.getLogger("src.wallet.provisioning").exception(
                    "extraction failed",
                    extra={"auth": f"Bearer {TOKEN}", "credential_id": "cred-1", "body": {"token": TOKEN}},
                    stack_info=True,
                )
        logging.getLogger("src.wallet.provisioning").info("outside", extra={"credential_id": "cred-2"})
    finally:
        root.removeHandler(handler)
        root.setLevel(previous)
    lines = [json.loads(line) for line in stream.getvalue().splitlines()]
    assert TOKEN not in stream.getvalue()
    contained = lines[0]
    assert contained["credential_id"] == "cred-1"
    assert "auth" not in contained and "body" not in contained and "exc" not in contained
    assert "JSONDecodeError" in contained["message"]
    assert lines[1]["credential_id"] == "cred-2"


def test_install_log_containment_is_idempotent():
    install_log_containment()
    install_log_containment()
    root = logging.getLogger()
    for handler in root.handlers:
        names = [type(f).__name__ for f in handler.filters]
        assert names.count("_ContainmentFilter") <= 1


def test_credential_scope_is_task_local(caplog):
    caplog.set_level(logging.INFO)

    async def inside():
        with credential_scope([TOKEN]):
            await asyncio.sleep(0.01)
            logging.getLogger("app.inside").warning("inside %s", TOKEN)

    async def outside():
        await asyncio.sleep(0.005)
        logging.getLogger("app.outside").warning("outside %s", TOKEN)

    async def both():
        await asyncio.gather(inside(), outside())

    _run(both())
    messages = {r.name: r.getMessage() for r in caplog.records}
    assert TOKEN not in messages["app.inside"]
    assert TOKEN in messages["app.outside"]


def test_before_call_abort_sends_no_tools_call():
    fake = FakeApify(token=TOKEN)

    class Revoked(Exception):
        pass

    async def revoke():
        raise Revoked("revoked")

    with pytest.raises(Revoked):
        _run(
            mcp_client.call_tool_async(
                {}, "search-actors", {"keywords": "maps"}, pinned=_conn(), inner=_asgi(fake), before_call=revoke
            )
        )
    assert "initialize" in fake.rpc_methods()
    assert "tools/call" not in fake.rpc_methods()

    calls: list[str] = []

    async def allow():
        calls.append("checked")

    result = _run(
        mcp_client.call_tool_async(
            {},
            "get-dataset-items",
            {"datasetId": "K0TrSAW4D74wbFrc5"},
            pinned=_conn(),
            inner=_asgi(fake),
            before_call=allow,
        )
    )
    assert calls == ["checked"]
    assert fake.rpc_methods().count("tools/call") == 1
    assert result is not None


def test_pinned_session_sends_only_given_bearer(monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("generic credential path used")

    monkeypatch.setattr(mcp_client, "resolve_source_credential", forbidden)
    monkeypatch.setattr(mcp_client, "_lookup_secret_for_source", forbidden)
    monkeypatch.setattr(mcp_client, "_resolve_http_headers_async", forbidden)
    monkeypatch.setattr(mcp_client, "_build_http_headers", forbidden)
    fake = FakeApify(token=TOKEN)
    source = {
        "id": "src-1",
        "transport": "stdio",
        "command": "never-run",
        "url": "https://other.example/",
        "auth_method": "bearer",
        "auth_secret_env": "SHOULD_NOT_BE_READ",
    }
    tools = _run(
        mcp_client.list_tools_async(
            source, caller_user_id="u1", caller_agent_id="a1", pinned=_conn(), inner=_asgi(fake)
        )
    )
    assert {t.name for t in tools} >= {"search-actors", "call-actor"}
    assert fake.requests
    for request in fake.requests:
        assert request["host"] == "mcp.apify.com"
        assert request["headers"]["authorization"] == f"Bearer {TOKEN}"
        assert request["headers"]["accept-encoding"] == "identity"
    assert fake.requests[0]["query"] == urlsplit(MCP_ENDPOINT).query
    assert fake.other_origin_requests == []


NON_PUBLIC_ADDRESSES = [
    "127.0.0.1",
    "::1",
    "0.0.0.0",
    "::",
    "10.0.0.5",
    "172.16.0.1",
    "192.168.1.1",
    "169.254.169.254",
    "fe80::1",
    "fc00::1",
    "fd00:ec2::254",
    "fec0::1",
    "::ffff:10.0.0.5",
    "::ffff:127.0.0.1",
    "::ffff:169.254.169.254",
    "::ffff:100.64.0.1",
    "::10.0.0.5",
    "224.0.0.1",
    "ff02::1",
    "ff0e::1",
    "100.64.0.1",
    "100.100.100.200",
    "198.18.0.1",
    "192.0.0.1",
    "2002:a00:5::1",
    "2001:0:4136:e378:8000:63bf:f5ff:fffa",
    "64:ff9b::a00:5",
]


def _answer(ip: str):
    family = socket.AF_INET6 if ":" in ip else socket.AF_INET

    def fake(host, *args, **kwargs):
        return [(family, socket.SOCK_STREAM, 6, "", (ip, 443))]

    return fake


@pytest.mark.parametrize("ip", NON_PUBLIC_ADDRESSES)
def test_every_non_public_address_class_refused(monkeypatch, ip):
    assert is_public_address(ip) is False
    sent: list[httpx2.Request] = []

    async def fake_network(self, request):
        sent.append(request)
        return httpx2.Response(200, content=b"{}")

    monkeypatch.setattr(httpx2.AsyncHTTPTransport, "handle_async_request", fake_network)
    monkeypatch.setattr(socket, "getaddrinfo", _answer(ip))
    with pytest.raises(DestinationRefused) as refused:
        _run(pinned_get(BALANCE_URL, TOKEN, timeout_s=5, max_bytes=1024))
    assert refused.value.reason == "address"

    with pytest.raises(DestinationRefused):
        _run(mcp_client.list_tools_async({}, pinned=_conn()))
    assert sent == []


@pytest.mark.parametrize("ip", ["93.184.216.34", "2606:4700:4700::1111", "::ffff:8.8.8.8", "64:ff9b::808:808"])
def test_public_addresses_allowed(ip):
    assert is_public_address(ip) is True


def test_upstream_failure_carries_no_upstream_text():
    tail = TOKEN[-12:]
    malformed = FakeApify(token=TOKEN, init_result={"protocolVersion": 7, "leak": TOKEN})
    with pytest.raises(UpstreamFailure) as first:
        _run(mcp_client.list_tools_async({}, pinned=_conn(), inner=_asgi(malformed)))
    assert tail not in str(first.value) and tail not in repr(first.value)
    assert first.value.__cause__ is None and first.value.__context__ is None

    error_reply = sse_event({"jsonrpc": "2.0", "id": 1, "error": {"code": -32000, "message": f"bad {TOKEN}"}})
    rpc_error = FakeApify(token=TOKEN, raw_sse={"tools/list": error_reply})
    with pytest.raises(UpstreamFailure) as second:
        _run(mcp_client.list_tools_async({}, pinned=_conn(), inner=_asgi(rpc_error)))
    assert second.value.kind == "MCPError"
    assert tail not in str(second.value) and tail not in repr(second.value)
    assert second.value.__context__ is None


def test_pinned_get_has_an_overall_deadline():
    drip = StreamingTransport(total_bytes=10 * 1024 * 1024, chunk_bytes=16, delay_s=0.2)
    started = time.monotonic()
    with pytest.raises(TimeoutError):
        _run(pinned_get(BALANCE_URL, TOKEN, timeout_s=5, max_bytes=1024 * 1024, inner=drip, deadline_s=0.5))
    assert time.monotonic() - started < 2


def test_pinned_deadlines_read_from_config_per_call(monkeypatch):
    from src.wallet import access_adapters

    asked: list[str] = []

    def setting(key):
        asked.append(key)
        return 1

    monkeypatch.setattr(access_adapters, "access_setting", setting)
    slow = FakeApify(token=TOKEN, delay_s=3)
    started = time.monotonic()
    with pytest.raises(TimeoutError):
        _run(mcp_client.list_tools_async({}, pinned=_conn(), inner=_asgi(slow)))
    assert time.monotonic() - started < 2.5
    assert "access_call_timeout_seconds" in asked

    drip = StreamingTransport(total_bytes=10 * 1024 * 1024, chunk_bytes=16, delay_s=0.2)
    with pytest.raises(TimeoutError):
        _run(pinned_get(BALANCE_URL, TOKEN, timeout_s=5, max_bytes=1024 * 1024, inner=drip))
    assert "access_provision_timeout_seconds" in asked


def test_nested_scope_sees_secret_added_to_outer_later(caplog):
    caplog.set_level(logging.INFO)
    with credential_scope() as outer, credential_scope():
        outer.add(TOKEN)
        logging.getLogger("app.nested").warning("inner %s", TOKEN)
    assert TOKEN not in caplog.text


def test_last_resort_handler_contained():
    install_log_containment()
    assert logging.lastResort is not None
    assert "_ContainmentFilter" in [type(f).__name__ for f in logging.lastResort.filters]


def test_outer_cancellation_wins_over_recorded_refusal():
    async def check():
        cancelled = asyncio.CancelledError()
        assert mcp_client._contained_outcome(cancelled, DestinationRefused("origin")) is cancelled
        interrupted = KeyboardInterrupt()
        assert mcp_client._contained_outcome(interrupted, ResponseTooLarge()) is interrupted

    _run(check())
