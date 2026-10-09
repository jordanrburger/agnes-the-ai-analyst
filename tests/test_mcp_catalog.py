
from __future__ import annotations

import pytest

from src import mcp_catalog


def test_load_catalog_has_no_duplicate_slugs():
    slugs = [e["slug"] for e in mcp_catalog.load_catalog()]
    assert len(slugs) == len(set(slugs))


def test_load_catalog_entries_have_required_fields():
    for entry in mcp_catalog.load_catalog():
        for field in ("name", "slug", "description", "category", "endpoint", "transport", "auth_type", "docs_url"):
            assert entry.get(field), f"{entry.get('slug')} missing {field}"
        assert entry["transport"] in ("http", "sse")
        assert entry["auth_type"] in ("none", "bearer", "oauth")


def test_every_catalog_docs_url_is_https():
    for entry in mcp_catalog.load_catalog():
        assert entry["docs_url"].startswith("https://"), entry["slug"]


@pytest.mark.parametrize("docs_url", ["http://example.com/docs", "javascript:alert(1)", "//example.com/docs"])
def test_validate_entry_rejects_a_docs_url_that_is_not_https(docs_url):
    entry = {
        "name": "X",
        "slug": "x",
        "description": "d",
        "category": "c",
        "endpoint": "https://example.com/mcp",
        "transport": "http",
        "auth_type": "none",
        "docs_url": docs_url,
    }
    with pytest.raises(ValueError, match="docs_url"):
        mcp_catalog._validate_entry(entry)


@pytest.mark.parametrize(
    "url,expected",
    [
        ("https://api.githubcopilot.com/mcp/", "https://api.githubcopilot.com/mcp"),
        ("https://API.githubcopilot.com/mcp", "https://api.githubcopilot.com/mcp"),
        ("https://api.githubcopilot.com:443/mcp", "https://api.githubcopilot.com/mcp"),
        ("http://example.com:80/mcp", "http://example.com/mcp"),
        ("https://example.com/mcp?foo=bar#frag", "https://example.com/mcp?foo=bar"),
        ("https://example.com/mcp/#frag", "https://example.com/mcp"),
        ("https://example.com:99999/mcp", ""),
        ("https://example.com:abc/mcp", ""),
        ("https://:443/mcp", ""),
        (None, ""),
        ("", ""),
        ("not-a-url", ""),
        ("stdio-command", ""),
    ],
)
def test_normalize_endpoint(url, expected):
    assert mcp_catalog.normalize_endpoint(url) == expected


def test_match_catalog_entry_ignores_trailing_slash_and_case():
    entry = mcp_catalog.match_catalog_entry("HTTPS://API.githubcopilot.com/mcp")
    assert entry is not None
    assert entry["slug"] == "github"


def test_endpoints_that_differ_only_by_query_are_different_servers():
    assert mcp_catalog.normalize_endpoint("https://mcp.example.com/mcp?tenant=one") != mcp_catalog.normalize_endpoint(
        "https://mcp.example.com/mcp?tenant=two"
    )


def test_match_catalog_entry_returns_none_for_unrelated_url():
    assert mcp_catalog.match_catalog_entry("https://not-in-the-catalog.example.com/mcp") is None


def test_match_catalog_entry_returns_none_for_blank_or_stdio():
    assert mcp_catalog.match_catalog_entry(None) is None
    assert mcp_catalog.match_catalog_entry("") is None


@pytest.mark.parametrize(
    "slug,endpoint",
    [("slack", "https://mcp.slack.com/mcp"), ("bigquery", "https://bigquery.googleapis.com/mcp")],
)
def test_slack_and_bigquery_are_catalogued_with_a_well_formed_logo(slug, endpoint):
    from pathlib import Path
    from xml.etree import ElementTree

    entry = mcp_catalog.match_catalog_entry(endpoint)
    assert entry is not None and entry["slug"] == slug
    logo = Path(__file__).resolve().parents[1] / "app" / "web" / "static" / "icons" / "mcp" / f"{slug}.svg"
    root = ElementTree.parse(logo).getroot()
    assert root.get("viewBox") == "0 0 24 24"
