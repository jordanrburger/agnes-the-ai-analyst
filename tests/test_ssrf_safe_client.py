from __future__ import annotations

import asyncio
import socket

import pytest

from src.net import ssrf_safe_client as guard

PRIVATE_NETWORK_ADDRESSES = ["10.0.0.5", "172.16.3.4", "172.31.255.254", "192.168.1.10", "fd00::5"]
ALWAYS_REFUSED = [
    "127.0.0.1",
    "169.254.169.254",
    "0.0.0.0",
    "224.0.0.1",
    "240.0.0.1",
    "::1",
    "fe80::1",
    "::ffff:10.0.0.5",
    "::ffff:127.0.0.1",
    "::ffff:169.254.169.254",
    "fd00:ec2::254",
    "fd00:ec2::253",
]


def _resolving_to(monkeypatch, *addresses):
    infos = [
        (socket.AF_INET6 if ":" in address else socket.AF_INET, socket.SOCK_STREAM, 0, "", (address, 0))
        for address in addresses
    ]
    monkeypatch.setattr(guard.socket, "getaddrinfo", lambda *a, **k: infos)


@pytest.mark.parametrize("address", PRIVATE_NETWORK_ADDRESSES)
def test_a_private_network_address_is_refused_by_default(monkeypatch, address):
    _resolving_to(monkeypatch, address)
    ok, reason, ip = guard.resolve_safe("https://collector.internal")
    assert not ok and ip == ""
    assert reason == f"address_in_blocked_range: {address}"


@pytest.mark.parametrize("mode", ["allow", "require"])
@pytest.mark.parametrize("address", PRIVATE_NETWORK_ADDRESSES)
def test_a_private_network_address_passes_when_the_mode_admits_it(monkeypatch, address, mode):
    _resolving_to(monkeypatch, address)
    assert guard.resolve_safe("https://collector.internal", private_networks=mode) == (True, "", address)


@pytest.mark.parametrize("mode", ["refuse", "allow", "require"])
@pytest.mark.parametrize("address", ALWAYS_REFUSED)
def test_loopback_link_local_metadata_and_mapped_addresses_stay_refused(monkeypatch, address, mode):
    _resolving_to(monkeypatch, address)
    ok, _, ip = guard.resolve_safe("http://collector.internal", private_networks=mode)
    assert not ok and ip == ""


def test_allow_still_accepts_a_public_address(monkeypatch):
    _resolving_to(monkeypatch, "8.8.8.8")
    assert guard.resolve_safe("https://collector.example", private_networks="allow") == (True, "", "8.8.8.8")


def test_require_refuses_a_public_address(monkeypatch):
    _resolving_to(monkeypatch, "8.8.8.8")
    assert guard.resolve_safe("http://collector.example", private_networks="require") == (
        False,
        "address_not_private: 8.8.8.8",
        "",
    )


def test_require_refuses_a_name_that_also_resolves_publicly(monkeypatch):
    _resolving_to(monkeypatch, "10.0.0.5", "8.8.8.8")
    ok, reason, _ = guard.resolve_safe("http://collector.internal", private_networks="require")
    assert not ok and reason == "address_not_private: 8.8.8.8"


def test_an_unknown_mode_is_refused(monkeypatch):
    _resolving_to(monkeypatch, "8.8.8.8")
    with pytest.raises(ValueError):
        guard.resolve_safe("https://collector.example", private_networks="sometimes")


def test_both_transports_and_builders_carry_the_mode(monkeypatch):
    _resolving_to(monkeypatch, "10.0.0.5")
    url = "http://collector.internal:4318/v1/traces"
    assert guard.SSRFGuardTransport(private_networks="allow")._resolve(url)[0]
    assert guard.SSRFGuardAsyncTransport(private_networks="require")._resolve(url)[0]
    assert not guard.SSRFGuardTransport()._resolve(url)[0]
    with guard.build_client(private_networks="allow") as client:
        assert client._transport._resolve(url)[0]
    with guard.build_client() as client:
        assert not client._transport._resolve(url)[0]

    async def _async_client_resolves():
        async with guard.build_async_client(private_networks="require") as client:
            return client._transport._resolve(url)[0]

    assert asyncio.run(_async_client_resolves())


@pytest.mark.parametrize(
    ("url", "address", "host_header", "sni"),
    [
        ("http://[fd00::5]:4318/v1/traces", "fd00::5", "[fd00::5]:4318", "fd00::5"),
        ("http://collector.internal:4318/v1/traces", "10.0.0.5", "collector.internal:4318", "collector.internal"),
        ("https://collector.example/v1/traces", "8.8.8.8", "collector.example", "collector.example"),
    ],
)
def test_the_pinned_connection_keeps_the_original_authority_as_host(monkeypatch, url, address, host_header, sni):
    import httpx

    _resolving_to(monkeypatch, address)
    seen = []

    def _sync_parent(self, request):
        seen.append(request)
        return httpx.Response(200, request=request)

    async def _async_parent(self, request):
        seen.append(request)
        return httpx.Response(200, request=request)

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", _sync_parent)
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", _async_parent)
    guard.SSRFGuardTransport(private_networks="allow").handle_request(httpx.Request("POST", url))
    asyncio.run(
        guard.SSRFGuardAsyncTransport(private_networks="allow").handle_async_request(httpx.Request("POST", url))
    )
    for request in seen:
        assert request.url.host == address
        assert request.headers["Host"] == host_header
        assert request.extensions["sni_hostname"] == sni
    assert len(seen) == 2


@pytest.mark.parametrize("address", ["100.64.0.1", "100.127.255.254"])
def test_shared_address_space_passes_by_default_and_is_refused_when_a_global_address_is_required(monkeypatch, address):
    _resolving_to(monkeypatch, address)
    assert guard.resolve_safe("https://collector.example") == (True, "", address)
    assert guard.resolve_safe("https://collector.example", require_global=True) == (
        False,
        f"address_not_global: {address}",
        "",
    )


def test_require_global_accepts_a_public_address_and_the_transport_carries_the_option(monkeypatch):
    _resolving_to(monkeypatch, "8.8.8.8")
    assert guard.resolve_safe("https://collector.example", require_global=True) == (True, "", "8.8.8.8")
    transport = guard.SSRFGuardTransport(https_only=True, require_global=True)
    _resolving_to(monkeypatch, "100.64.0.1")
    assert transport._resolve("https://collector.example")[0] is False


@pytest.mark.parametrize("address", ["fec0::1", "feff::1"])
def test_site_local_ipv6_is_refused_when_a_global_address_is_required(monkeypatch, address):
    _resolving_to(monkeypatch, address)
    ok, reason, _ = guard.resolve_safe("https://collector.example", require_global=True)
    assert not ok and reason == f"address_not_global: {address}"
    assert guard.resolve_safe("https://collector.example")[0] is True


def _hosts_resolving_to(monkeypatch, table):
    def _getaddrinfo(host, *a, **k):
        address = table[host]
        family = socket.AF_INET6 if ":" in address else socket.AF_INET
        return [(family, socket.SOCK_STREAM, 0, "", (address, 0))]

    monkeypatch.setattr(guard.socket, "getaddrinfo", _getaddrinfo)


def test_a_listed_host_reaches_a_private_address_and_a_redirect_to_an_unlisted_one_is_refused(monkeypatch):
    import httpx

    _hosts_resolving_to(
        monkeypatch,
        {"mcp.corp.example": "10.0.0.5", "other.corp.example": "10.0.0.6", "evil.corp.example": "127.0.0.1"},
    )
    redirect_to = {}

    async def _parent(self, request):
        target = redirect_to.get(request.headers["Host"])
        if target and not request.url.path.startswith(target):
            return httpx.Response(302, headers={"Location": target}, request=request)
        return httpx.Response(200, request=request)

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", _parent)
    allowed = frozenset({"mcp.corp.example", "evil.corp.example"})

    async def _get(url, allowed_private_hosts):
        async with guard.build_async_client(https_only=True, allowed_private_hosts=allowed_private_hosts) as client:
            return (await client.get(url)).status_code

    assert asyncio.run(_get("https://mcp.corp.example/.well-known/x", allowed)) == 200
    with pytest.raises(guard.SSRFRejected):
        asyncio.run(_get("https://mcp.corp.example/.well-known/x", frozenset()))
    with pytest.raises(guard.SSRFRejected):
        asyncio.run(_get("https://evil.corp.example/", allowed))
    redirect_to["mcp.corp.example"] = "/metadata"
    assert asyncio.run(_get("https://mcp.corp.example/.well-known/x", allowed)) == 200
    redirect_to["mcp.corp.example"] = "https://other.corp.example/token"
    with pytest.raises(guard.SSRFRejected):
        asyncio.run(_get("https://mcp.corp.example/.well-known/x", allowed))
