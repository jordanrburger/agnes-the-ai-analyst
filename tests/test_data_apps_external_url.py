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


def test_surrounding_whitespace_is_stripped_not_smuggled():
    assert safe_external_url("  https://example.com/x  ") == "https://example.com/x"
    # …and whitespace cannot be used to sneak a scheme past the check
    assert safe_external_url("  javascript:alert(1)  ") == ""


def test_length_is_capped():
    ok = "https://example.com/" + "a" * (MAX_EXTERNAL_URL_LEN - len("https://example.com/"))
    assert len(ok) == MAX_EXTERNAL_URL_LEN
    assert is_safe_external_url(ok) is True
    assert is_safe_external_url(ok + "a") is False


def test_a_malformed_url_is_refused_not_raised():
    """`urlparse` raises on some inputs (a bad IPv6 literal) rather than
    returning an empty result — a validator that propagates that turns a bad
    request into a 500."""
    assert is_safe_external_url("https://[not-an-ipv6/x") is False


def test_the_keboola_ingest_adapter_uses_this_gate():
    """The adapter used to own the check. If it ever stops delegating, an
    upstream `javascript:` URL is stored again — this is the pin."""
    from src.data_apps.keboola_adapter import map_row

    record = map_row({"id": "a1", "name": "A", "url": "javascript:alert(1)"})
    assert record.external_url == ""
    record = map_row({"id": "a1", "name": "A", "url": "https://example.com/a"})
    assert record.external_url == "https://example.com/a"
