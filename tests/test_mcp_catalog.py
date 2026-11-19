from __future__ import annotations

import pytest

from src import mcp_catalog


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


def test_endpoints_that_differ_only_by_query_are_different_servers():
    assert mcp_catalog.normalize_endpoint("https://mcp.example.com/mcp?tenant=one") != mcp_catalog.normalize_endpoint(
        "https://mcp.example.com/mcp?tenant=two"
    )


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


_SALESFORCE = {
    "name": "Salesforce",
    "slug": "salesforce",
    "description": "d",
    "category": "c",
    "endpoint": "https://api.salesforce.com/platform/mcp/v1/d/{mydomain}/platform/sobject-reads",
    "endpoint_params": [{"key": "mydomain", "label": "My Domain", "placeholder": "acme", "help": "h"}],
    "transport": "http",
    "auth_type": "oauth",
    "docs_url": "https://example.com/docs",
}


def test_validate_entry_requires_placeholders_to_equal_param_keys():
    mcp_catalog._validate_entry(_SALESFORCE)
    with pytest.raises(ValueError, match="placeholders"):
        mcp_catalog._validate_entry({**_SALESFORCE, "endpoint_params": []})
    with pytest.raises(ValueError, match="placeholders"):
        mcp_catalog._validate_entry({**_SALESFORCE, "endpoint": "https://api.salesforce.com/mcp"})


def test_endpoint_matches_templated_entry():
    for url, matches in [
        ("https://api.salesforce.com/platform/mcp/v1/d/acme/platform/sobject-reads", True),
        ("https://api.salesforce.com/platform/mcp/v1/d/acme/platform/sobject-reads/", True),
        ("https://api.salesforce.com/platform/mcp/v1/d/a/b/platform/sobject-reads", False),
        ("https://api.salesforce.com/platform/mcp/v1/d//platform/sobject-reads", False),
        ("https://evil.example/platform/mcp/v1/d/acme/platform/sobject-reads", False),
        ("https://api.salesforce.com/platform/mcp/v1/d/../platform/sobject-reads", False),
    ]:
        assert mcp_catalog.endpoint_matches(_SALESFORCE, url) is matches, url


def test_match_catalog_entry_finds_shipped_templated_entries():
    sf = mcp_catalog.match_catalog_entry(
        "https://api.salesforce.com/platform/mcp/v1/d/acme/develop/platform/sobject-reads"
    )
    assert sf and sf["slug"] == "salesforce-developer"
    snow = mcp_catalog.match_catalog_entry(
        "https://myorg-acct.snowflakecomputing.com/api/v2/databases/DB/schemas/PUBLIC/mcp-servers/srv"
    )
    assert snow and snow["slug"] == "snowflake"


def test_fill_endpoint_rejects_values_that_are_not_one_segment():
    assert mcp_catalog.fill_endpoint(_SALESFORCE, {"mydomain": "acme"}).endswith("/d/acme/platform/sobject-reads")
    for bad in ("", "a/b", "https://x", "a?b", "a#b", "a@b", "a b", "..", "a%2fb"):
        with pytest.raises(ValueError):
            mcp_catalog.fill_endpoint(_SALESFORCE, {"mydomain": bad})
    databricks = mcp_catalog.catalog_entry_by_slug("databricks-sql")
    assert databricks
    with pytest.raises(ValueError):
        mcp_catalog.fill_endpoint(databricks, {"workspace": "a.evil.example"})


def test_find_catalog_entry_by_text():
    for text, slug in [
        ("connect Notion please", "notion"),
        ("CONNECT NOTION", "notion"),
        ("add google drive", "google-drive"),
        ("nothing known here", None),
    ]:
        entry = mcp_catalog.find_catalog_entry_by_text(text)
        assert (entry["slug"] if entry else None) == slug, text


def test_fold_ignores_accents_and_case():
    assert mcp_catalog._fold("Café  Noir") == mcp_catalog._fold("cafe noir")
