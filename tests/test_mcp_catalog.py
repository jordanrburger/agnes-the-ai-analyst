"""``src/mcp_catalog.py`` — the one-click MCP catalog loader (#2828)."""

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


@pytest.mark.parametrize(
    "url,expected",
    [
        ("https://api.githubcopilot.com/mcp/", "https://api.githubcopilot.com/mcp"),
        ("https://API.githubcopilot.com/mcp", "https://api.githubcopilot.com/mcp"),
        ("https://api.githubcopilot.com:443/mcp", "https://api.githubcopilot.com/mcp"),
        ("http://example.com:80/mcp", "http://example.com/mcp"),
        ("https://example.com/mcp?foo=bar#frag", "https://example.com/mcp"),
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


def test_match_catalog_entry_returns_none_for_unrelated_url():
    assert mcp_catalog.match_catalog_entry("https://not-in-the-catalog.example.com/mcp") is None


def test_match_catalog_entry_returns_none_for_blank_or_stdio():
    assert mcp_catalog.match_catalog_entry(None) is None
    assert mcp_catalog.match_catalog_entry("") is None


def test_find_by_slug():
    assert mcp_catalog.find_by_slug("github")["name"] == "GitHub"
    assert mcp_catalog.find_by_slug("does-not-exist") is None
