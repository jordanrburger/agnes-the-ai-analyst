"""``DOMAIN_ALIAS`` helpers in ``app.auth.public_url``.

``tests/test_public_url_resolution.py`` covers ``instance_config.get_public_url``
(a different module, a different knob) — this file is the new one for
``alias_hosts()``, ``alias_public_base_url()`` and ``mcp_resource_url()``.

These three make the MCP connector reachable on a configured legacy hostname
after a domain move (see the design doc) while every OTHER surface keeps
treating the alias as a redirect-only address: the OAuth *issuer* never
follows the alias, only the *resource* URL a connector was configured with
does, and only for the one hostname the operator configured — never an
arbitrary ``Host`` header.
"""

from __future__ import annotations

import logging

import pytest
from starlette.requests import Request


def _request(
    host: bytes | None,
    *,
    scheme: str = "https",
    server: tuple[str, int] = ("testserver", 443),
) -> Request:
    """Build a minimal Starlette ``Request`` from a raw ASGI scope.

    Carries only what ``alias_public_base_url`` actually reads: the ``Host``
    header (or its absence) and ``scope["server"]``, the fallback Starlette
    itself uses when the header fails ``_HOST_RE``.
    """
    headers = [(b"host", host)] if host is not None else []
    scope = {
        "type": "http",
        "scheme": scheme,
        "method": "GET",
        "path": "/",
        "raw_path": b"/",
        "query_string": b"",
        "headers": headers,
        "server": server,
        "client": ("testclient", 12345),
        "root_path": "",
    }
    return Request(scope)


@pytest.fixture(autouse=True)
def _clear_alias_parser_cache():
    """The parser cache is keyed on the raw env string — clear it around every
    test so one test's cached warning state can't leak into the next."""
    from app.auth.public_url import _cached_alias_host_and_port

    _cached_alias_host_and_port.cache_clear()
    yield
    _cached_alias_host_and_port.cache_clear()


def _pin_canonical(monkeypatch, base_url: str = "https://agnes.example.com") -> None:
    monkeypatch.setenv("AGNES_BASE_URL", base_url)
    monkeypatch.delenv("SERVER_URL", raising=False)


# ---------------------------------------------------------------------------
# alias_hosts()
# ---------------------------------------------------------------------------


def test_alias_hosts_empty_when_unset(monkeypatch):
    monkeypatch.delenv("DOMAIN_ALIAS", raising=False)
    from app.auth.public_url import alias_hosts

    assert alias_hosts() == frozenset()


def test_alias_hosts_empty_string_is_empty_set(monkeypatch):
    monkeypatch.setenv("DOMAIN_ALIAS", "")
    from app.auth.public_url import alias_hosts

    assert alias_hosts() == frozenset()


def test_alias_hosts_accepts_a_bare_host(monkeypatch):
    monkeypatch.setenv("DOMAIN_ALIAS", "old.example.com")
    from app.auth.public_url import alias_hosts

    assert alias_hosts() == frozenset({"old.example.com"})


def test_alias_hosts_lowercases(monkeypatch):
    monkeypatch.setenv("DOMAIN_ALIAS", "OLD.Example.com")
    from app.auth.public_url import alias_hosts

    assert alias_hosts() == frozenset({"old.example.com"})


def test_alias_hosts_keeps_only_the_host_for_a_host_port_value(monkeypatch):
    monkeypatch.setenv("DOMAIN_ALIAS", "old.example.com:8443")
    from app.auth.public_url import alias_hosts

    assert alias_hosts() == frozenset({"old.example.com"})


@pytest.mark.parametrize("raw", ["https://old.example.com", "http://old.example.com", "old.example.com/"])
def test_alias_hosts_rejects_a_url_shaped_value(monkeypatch, raw):
    """`DOMAIN_ALIAS` is handed to Caddy verbatim as the alias site address, so
    the app must not quietly accept a shape Caddy reads differently: a scheme
    would make Caddy bind `http://…` as a plain-HTTP site while the app kept
    advertising the pinned scheme. The contract is a bare hostname (with an
    optional port), on both sides."""
    monkeypatch.setenv("DOMAIN_ALIAS", raw)
    from app.auth.public_url import alias_hosts

    assert alias_hosts() == frozenset()


def test_alias_hosts_rereads_the_env_on_every_call(monkeypatch):
    """Same style as ``pinned_public_base_url()`` — no boot-time freeze."""
    from app.auth.public_url import alias_hosts

    monkeypatch.setenv("DOMAIN_ALIAS", "old.example.com")
    assert alias_hosts() == frozenset({"old.example.com"})

    monkeypatch.setenv("DOMAIN_ALIAS", "other.example.com")
    assert alias_hosts() == frozenset({"other.example.com"})

    monkeypatch.delenv("DOMAIN_ALIAS", raising=False)
    assert alias_hosts() == frozenset()


@pytest.mark.parametrize(
    "raw",
    [
        "old.example.com,other.example.com",
        "old example.com",
        "old.example.com/foo",
        "old.example.com?x=1",
        "old.example.com#frag",
        "old.example.com:abc",
        "old.example.com:99999",
        "[::1",
        "old.example.com]",
        "*.example.com",
        "user@old.example.com",
        "user:pw@old.example.com",
        "old.example.com.",
        "-old.example.com",
    ],
)
def test_alias_hosts_rejects_malformed_values(monkeypatch, raw):
    monkeypatch.setenv("DOMAIN_ALIAS", raw)
    from app.auth.public_url import alias_hosts

    assert alias_hosts() == frozenset()


def test_alias_hosts_unset_does_not_warn(monkeypatch, caplog):
    monkeypatch.delenv("DOMAIN_ALIAS", raising=False)
    from app.auth.public_url import alias_hosts

    with caplog.at_level(logging.WARNING, logger="app.auth.public_url"):
        assert alias_hosts() == frozenset()

    assert not [r for r in caplog.records if "DOMAIN_ALIAS" in r.message]


def test_alias_hosts_warns_once_per_distinct_malformed_value(monkeypatch, caplog):
    monkeypatch.setenv("DOMAIN_ALIAS", "old.example.com,other.example.com")
    from app.auth.public_url import alias_hosts

    with caplog.at_level(logging.WARNING, logger="app.auth.public_url"):
        assert alias_hosts() == frozenset()
        assert alias_hosts() == frozenset()
        assert alias_hosts() == frozenset()

    warnings = [r for r in caplog.records if "DOMAIN_ALIAS" in r.message]
    assert len(warnings) == 1, "a repeated identical malformed value must warn exactly once"


def test_alias_hosts_warns_again_for_a_different_malformed_value(monkeypatch, caplog):
    from app.auth.public_url import alias_hosts

    with caplog.at_level(logging.WARNING, logger="app.auth.public_url"):
        monkeypatch.setenv("DOMAIN_ALIAS", "old example.com")
        assert alias_hosts() == frozenset()
        monkeypatch.setenv("DOMAIN_ALIAS", "other bad.com")
        assert alias_hosts() == frozenset()

    warnings = [r for r in caplog.records if "DOMAIN_ALIAS" in r.message]
    assert len(warnings) == 2, "a distinct malformed value must log its own warning"


# ---------------------------------------------------------------------------
# alias_public_base_url()
# ---------------------------------------------------------------------------


def test_alias_public_base_url_matches_pinned_plus_dialled_alias(monkeypatch):
    _pin_canonical(monkeypatch)
    monkeypatch.setenv("DOMAIN_ALIAS", "old.example.com")
    from app.auth.public_url import alias_public_base_url

    assert alias_public_base_url(request=_request(b"old.example.com")) == "https://old.example.com"


def test_alias_public_base_url_keeps_the_configured_port(monkeypatch):
    _pin_canonical(monkeypatch)
    monkeypatch.setenv("DOMAIN_ALIAS", "old.example.com:8443")
    from app.auth.public_url import alias_public_base_url

    assert alias_public_base_url(request=_request(b"old.example.com")) == "https://old.example.com:8443"


def test_alias_public_base_url_rebrackets_an_ipv6_literal(monkeypatch):
    """``urlsplit().hostname`` drops the brackets of an IPv6 literal; the origin
    must put them back or ``AnyHttpUrl`` rejects the protected-resource URL
    (a 500 on the discovery document instead of a served alias)."""
    from pydantic import AnyHttpUrl

    _pin_canonical(monkeypatch)
    monkeypatch.setenv("DOMAIN_ALIAS", "[::1]:8081")
    from app.auth.public_url import alias_public_base_url, mcp_resource_url

    assert alias_public_base_url(request=_request(b"[::1]:8081")) == "https://[::1]:8081"
    resource = mcp_resource_url(request=_request(b"[::1]:8081"))
    assert resource == "https://[::1]:8081/api/mcp/http"
    assert str(AnyHttpUrl(resource)).startswith("https://[::1]:8081/")


def test_alias_public_base_url_matches_on_hostname_not_netloc(monkeypatch):
    """A dialled ``Host`` carrying its own port must still match — only the
    ALIAS's configured port (if any) ends up in the returned origin, never
    whatever port the client happened to dial."""
    _pin_canonical(monkeypatch)
    monkeypatch.setenv("DOMAIN_ALIAS", "old.example.com")
    from app.auth.public_url import alias_public_base_url

    assert alias_public_base_url(request=_request(b"old.example.com:9999")) == "https://old.example.com"


def test_alias_public_base_url_none_for_canonical_host(monkeypatch):
    _pin_canonical(monkeypatch)
    monkeypatch.setenv("DOMAIN_ALIAS", "old.example.com")
    from app.auth.public_url import alias_public_base_url

    assert alias_public_base_url(request=_request(b"agnes.example.com")) is None


def test_alias_public_base_url_none_for_unknown_host(monkeypatch):
    _pin_canonical(monkeypatch)
    monkeypatch.setenv("DOMAIN_ALIAS", "old.example.com")
    from app.auth.public_url import alias_public_base_url

    assert alias_public_base_url(request=_request(b"evil.example.com")) is None


def test_alias_public_base_url_none_when_unpinned(monkeypatch):
    monkeypatch.delenv("AGNES_BASE_URL", raising=False)
    monkeypatch.delenv("SERVER_URL", raising=False)
    monkeypatch.setenv("DOMAIN_ALIAS", "old.example.com")
    from app.auth.public_url import alias_public_base_url

    assert alias_public_base_url(request=_request(b"old.example.com")) is None


def test_alias_public_base_url_none_when_domain_alias_unset(monkeypatch):
    _pin_canonical(monkeypatch)
    monkeypatch.delenv("DOMAIN_ALIAS", raising=False)
    from app.auth.public_url import alias_public_base_url

    assert alias_public_base_url(request=_request(b"old.example.com")) is None


def test_alias_public_base_url_none_when_alias_equals_canonical_host(monkeypatch):
    """An alias configured to the canonical hostname is a no-op, not a second
    identity — a misconfiguration that must not do anything."""
    _pin_canonical(monkeypatch, base_url="https://agnes.example.com")
    monkeypatch.setenv("DOMAIN_ALIAS", "agnes.example.com")
    from app.auth.public_url import alias_public_base_url

    assert alias_public_base_url(request=_request(b"agnes.example.com")) is None


def test_alias_public_base_url_malformed_host_header_falls_back_to_scope_server(monkeypatch):
    """A ``Host`` header that fails Starlette's ``_HOST_RE`` (here: it carries
    a ``/``) makes Starlette fall back to ``scope["server"]`` for
    ``request.url.hostname`` — so it can never be used to spoof a match
    against the configured alias, even if the header's own value contains the
    alias hostname somewhere in it."""
    _pin_canonical(monkeypatch)
    monkeypatch.setenv("DOMAIN_ALIAS", "old.example.com")
    from app.auth.public_url import alias_public_base_url

    request = _request(b"old.example.com/evil", server=("internal-app", 8000))
    assert request.url.hostname == "internal-app", "sanity: Starlette fell back to scope['server']"
    assert alias_public_base_url(request=request) is None


# ---------------------------------------------------------------------------
# mcp_resource_url()
# ---------------------------------------------------------------------------


def test_mcp_resource_url_uses_the_alias_origin_when_dialled_there(monkeypatch):
    _pin_canonical(monkeypatch)
    monkeypatch.setenv("DOMAIN_ALIAS", "old.example.com")
    from app.auth.public_url import mcp_resource_url

    assert mcp_resource_url(request=_request(b"old.example.com")) == "https://old.example.com/api/mcp/http"


def test_mcp_resource_url_falls_back_to_the_issuer_for_the_canonical_host(monkeypatch):
    _pin_canonical(monkeypatch)
    monkeypatch.setenv("DOMAIN_ALIAS", "old.example.com")
    from app.auth.public_url import mcp_issuer_url, mcp_resource_url

    request = _request(b"agnes.example.com")
    assert (
        mcp_resource_url(request=request) == mcp_issuer_url(request=request) == "https://agnes.example.com/api/mcp/http"
    )


def test_mcp_resource_url_falls_back_to_the_issuer_when_unpinned(monkeypatch):
    monkeypatch.delenv("AGNES_BASE_URL", raising=False)
    monkeypatch.delenv("SERVER_URL", raising=False)
    monkeypatch.setenv("DOMAIN_ALIAS", "old.example.com")
    from app.auth.public_url import mcp_issuer_url, mcp_resource_url

    request = _request(b"agnes.example.com")
    assert mcp_resource_url(request=request) == mcp_issuer_url(request=request)


# --- canonical_mcp_resource --------------------------------------------------


@pytest.mark.parametrize(
    "value",
    [
        None,
        "https://agnes.example.com/api/mcp/http",
        "https://agnes.example.com/api/mcp/http/",
        "https://agnes.example.com/api/mcp/http/mcp",
        "https://agnes.example.com",
        "https://agnes.example.com/",
        "HTTPS://AGNES.example.com:443/api/mcp/http",
        "https://old.example.com/api/mcp/http",
        "https://old.example.com/api/mcp/http/mcp",
        "https://old.example.com",
    ],
)
def test_canonical_mcp_resource_maps_this_servers_indicators_onto_the_canonical_url(monkeypatch, value):
    """Every RFC 8707 indicator that names THIS server — canonical or alias
    origin, connector path or a sub-path, bare origin, trailing slash, default
    port spelled out, and "no indicator" — maps onto the one canonical URL the
    SDK compares bearer tokens against."""
    _pin_canonical(monkeypatch)
    monkeypatch.setenv("DOMAIN_ALIAS", "old.example.com")
    from app.auth.public_url import canonical_mcp_resource

    assert canonical_mcp_resource(value) == "https://agnes.example.com/api/mcp/http"


@pytest.mark.parametrize(
    "value",
    [
        "https://evil.example.com/api/mcp/http",
        "https://agnes.example.com:8443/api/mcp/http",
        "https://agnes.example.com:0/api/mcp/http",
        "http://agnes.example.com/api/mcp/http",
        "https://agnes.example.com/api/mcp",
        "https://agnes.example.com/api/mcp/httpx",
        "https://agnes.example.com/api/mcp/http?x=1",
        "https://agnes.example.com/api/mcp/http#frag",
        "ftp://agnes.example.com/api/mcp/http",
        "not a url",
        "https://agnes.example.com:abc/api/mcp/http",
        "",
    ],
)
def test_canonical_mcp_resource_refuses_anything_else(monkeypatch, value):
    _pin_canonical(monkeypatch)
    monkeypatch.setenv("DOMAIN_ALIAS", "old.example.com")
    from app.auth.public_url import canonical_mcp_resource

    assert canonical_mcp_resource(value) is None


def test_canonical_mcp_resource_ignores_the_alias_when_none_is_configured(monkeypatch):
    _pin_canonical(monkeypatch)
    monkeypatch.delenv("DOMAIN_ALIAS", raising=False)
    from app.auth.public_url import canonical_mcp_resource

    assert canonical_mcp_resource("https://old.example.com/api/mcp/http") is None
    assert canonical_mcp_resource("https://agnes.example.com/api/mcp/http") == "https://agnes.example.com/api/mcp/http"


def test_canonical_mcp_resource_honours_an_alias_port(monkeypatch):
    _pin_canonical(monkeypatch)
    monkeypatch.setenv("DOMAIN_ALIAS", "old.example.com:8443")
    from app.auth.public_url import canonical_mcp_resource

    assert (
        canonical_mcp_resource("https://old.example.com:8443/api/mcp/http") == "https://agnes.example.com/api/mcp/http"
    )
    assert canonical_mcp_resource("https://old.example.com/api/mcp/http") is None


def test_canonical_mcp_resource_checks_only_the_path_when_unpinned(monkeypatch):
    """Without a pinned public origin there is nothing to compare an origin
    against, so any host at the connector path maps onto the (localhost)
    canonical URL the SDK was built with — and a foreign path still does not."""
    monkeypatch.delenv("AGNES_BASE_URL", raising=False)
    monkeypatch.delenv("SERVER_URL", raising=False)
    monkeypatch.delenv("DOMAIN_ALIAS", raising=False)
    from app.auth.public_url import canonical_mcp_resource, mcp_issuer_url

    assert canonical_mcp_resource("https://anything.example.com/api/mcp/http") == mcp_issuer_url()
    assert canonical_mcp_resource(None) == mcp_issuer_url()
    assert canonical_mcp_resource("https://anything.example.com/api/other") is None
