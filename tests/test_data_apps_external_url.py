"""The one scheme gate on ``data_apps.external_url`` (src/data_apps/external_url.py).

The column is stored verbatim and rendered as a raw ``href``, so a
``javascript:`` value is stored XSS on every page that lists apps. It has two
writers — the MCP-source ingest reconciler and the operator-facing link create
(#2345) — which is why the check lives in one module rather than inside one
connector's adapter.
"""

from __future__ import annotations

import pytest

from src.data_apps.external_url import MAX_EXTERNAL_URL_LEN, is_safe_external_url, safe_external_url


@pytest.mark.parametrize(
    "url",
    [
        "https://bi.example.com/",
        "http://internal.example.com:8080/dash?tab=1#top",
        "HTTPS://Example.COM/App",  # scheme comparison is case-insensitive
        "https://user@example.com/x",
        "https://[2001:db8::1]/x",
    ],
)
def test_absolute_http_urls_pass(url):
    assert is_safe_external_url(url) is True
    assert safe_external_url(url) == url


@pytest.mark.parametrize(
    "url",
    [
        "javascript:alert(1)",
        "JaVaScRiPt:alert(1)",
        "data:text/html,<script>alert(1)</script>",
        "vbscript:msgbox(1)",
        "file:///etc/passwd",
        "ftp://example.com/x",
        "//example.com/x",  # protocol-relative: no scheme of its own
        "/apps/relative",
        "bi.example.com",  # scheme-less — a browser would resolve it relatively
        "http://",  # a scheme with no host is not somewhere you can go
        "https://",
        "",
        "   ",
    ],
)
def test_everything_else_is_refused(url):
    assert is_safe_external_url(url) is False
    assert safe_external_url(url) == ""


@pytest.mark.parametrize(
    "url",
    [
        "https://@/x",  # userinfo only — netloc "@" is truthy
        "https://user@/x",
        "https://user:pw@/x",
        "https://:443/x",  # port only — netloc ":443" is truthy
        "https://@:443/x",
        "https:///x",  # empty authority
        "http://@/x",
    ],
)
def test_an_authority_that_names_no_host_is_refused(url):
    """The netloc is the WHOLE authority — userinfo and port included — so it
    is truthy for authorities naming no host at all, and each of these passed
    a `bool(netloc)` check and became a live href on every surface that lists
    apps (security review on #2549). `hostname` is the parsed host alone."""
    assert is_safe_external_url(url) is False
    assert safe_external_url(url) == ""


@pytest.mark.parametrize(
    "url",
    ["https://example.com:abc/x", "https://example.com:99999/x", "https://example.com:65536/x"],
)
def test_a_port_that_is_not_a_port_is_refused(url):
    """`.hostname` ignores the port entirely, so these carry a real host and
    would otherwise pass. Non-numeric or outside 0-65535 is not a port."""
    assert is_safe_external_url(url) is False


@pytest.mark.parametrize("url", ["https://example.com:22/x", "https://example.com:0/x"])
def test_a_browser_blocked_port_is_deliberately_allowed(url):
    """Syntax only, on purpose. Browsers refuse ~80 "bad ports" before
    connecting, and vendoring that list here was suggested (Devin Review on
    #2549) — but nothing dials this value; it becomes an href, and a link the
    browser declines to open is inert. A stale copy of a growing list would
    instead refuse a port browsers still allow, locking an operator out of
    cataloguing a real internal app. This pins the choice."""
    assert is_safe_external_url(url) is True


@pytest.mark.parametrize(
    "url",
    [
        "https://user@bi.example.com/",  # userinfo WITH a host stays valid
        "https://example.com:8080/x",
        "https://[2001:db8::1]:8443/x",
    ],
)
def test_a_real_host_survives_the_authority_checks(url):
    """The tightening must not take legitimate authorities with it."""
    assert is_safe_external_url(url) is True


def test_surrounding_whitespace_is_stripped_not_smuggled():
    assert safe_external_url("  https://example.com/x  ") == "https://example.com/x"
    # …and whitespace cannot be used to sneak a scheme past the check
    assert safe_external_url("  javascript:alert(1)  ") == ""


def test_length_is_capped():
    ok = "https://example.com/" + "a" * (MAX_EXTERNAL_URL_LEN - len("https://example.com/"))
    assert len(ok) == MAX_EXTERNAL_URL_LEN
    assert is_safe_external_url(ok) is True
    assert is_safe_external_url(ok + "a") is False


@pytest.mark.parametrize("url", ["https://[not-an-ipv6/x", "https://[::1/x"])
def test_a_malformed_url_is_refused_not_raised(url):
    """`urlparse` raises on an unterminated IPv6 literal rather than returning
    an empty result — a validator that propagates that turns a bad request
    into a 500."""
    assert is_safe_external_url(url) is False


def test_the_keboola_ingest_adapter_uses_this_gate():
    """The adapter used to own the check. If it ever stops delegating, an
    upstream `javascript:` URL is stored again — this is the pin."""
    from src.data_apps.keboola_adapter import map_row

    record = map_row({"id": "a1", "name": "A", "url": "javascript:alert(1)"})
    assert record.external_url == ""
    record = map_row({"id": "a1", "name": "A", "url": "https://example.com/a"})
    assert record.external_url == "https://example.com/a"


# ---------------------------------------------------------------------------
# effective_description — the sibling row-reading rule (Devin Review on #2549)
# ---------------------------------------------------------------------------


class TestEffectiveDescription:
    """`src/data_apps/description.py`: set-ness is IS NOT NULL, not truthiness."""

    def test_no_override_shows_the_rows_own_description(self):
        from src.data_apps.description import effective_description

        assert effective_description({"description": "synced", "description_override": None}) == "synced"

    def test_an_override_wins(self):
        from src.data_apps.description import effective_description

        assert effective_description({"description": "synced", "description_override": "mine"}) == "mine"

    def test_an_empty_override_clears_rather_than_falling_through(self):
        from src.data_apps.description import effective_description

        assert effective_description({"description": "synced", "description_override": ""}) == ""

    def test_missing_keys_and_none_row_are_empty(self):
        from src.data_apps.description import effective_description

        assert effective_description({}) == ""
        assert effective_description(None) == ""
        assert effective_description({"description": None, "description_override": None}) == ""

    def test_both_repositories_delegate_to_it(self):
        """The staticmethods stay for existing callers, but the rule has one
        definition — a repo that reimplemented it could drift silently."""
        from src.repositories.data_apps import DataAppsRepository
        from src.repositories.data_apps_pg import DataAppsPgRepository

        row = {"description": "synced", "description_override": ""}
        assert DataAppsRepository.effective_description(row) == ""
        assert DataAppsPgRepository.effective_description(row) == ""

    def test_the_api_serializer_uses_it(self):
        """`_serialize` used to carry its own `or` chain — the copy is what
        made the three surfaces able to disagree."""
        import app.api.data_apps as data_apps_api

        out = data_apps_api._serialize(
            {
                "slug": "x",
                "repo_mode": "linked",
                "external_url": "https://example.com/x",
                "state": "linked",
                "description": "synced",
                "description_override": "",
            },
            {"subdomain_base": ""},
        )
        assert out["effective_description"] == ""
