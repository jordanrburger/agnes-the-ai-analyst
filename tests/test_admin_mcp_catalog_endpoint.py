from __future__ import annotations

from src.db import get_system_db
from src.repositories.mcp_sources import MCPSourceRepository


def _hdr(seeded_app):
    return {"Authorization": f"Bearer {seeded_app['admin_token']}"}


def _register(source_id: str, name: str, url: str) -> None:
    conn = get_system_db()
    MCPSourceRepository(conn).upsert(id=source_id, name=name, transport="http", url=url)
    conn.close()


def test_catalog_entries_start_unconnected(seeded_app):
    client = seeded_app["client"]
    r = client.get("/api/admin/mcp-catalog", headers=_hdr(seeded_app))
    assert r.status_code == 200, r.text
    entries = r.json()["entries"]
    assert entries, "catalog is empty"
    github = next(e for e in entries if e["slug"] == "github")
    assert github["connected"] is False
    assert github["connected_source_id"] is None
    assert "endpoint" in github and "auth_type" in github and "category" in github


def test_catalog_entries_say_whether_a_logo_exists(seeded_app):
    from pathlib import Path

    r = seeded_app["client"].get("/api/admin/mcp-catalog", headers=_hdr(seeded_app))
    icon_dir = Path(__file__).resolve().parents[1] / "app" / "web" / "static" / "icons" / "mcp"
    for entry in r.json()["entries"]:
        assert entry["has_icon"] is (icon_dir / f"{entry['slug']}.svg").is_file(), entry["slug"]
    assert any(e["has_icon"] for e in r.json()["entries"])
    assert any(not e["has_icon"] for e in r.json()["entries"])


def test_registering_a_catalog_endpoint_marks_it_connected(seeded_app):
    _register("cat_gh", "My GitHub connection", "https://api.githubcopilot.com/mcp/")
    client = seeded_app["client"]

    r = client.get("/api/admin/mcp-catalog", headers=_hdr(seeded_app))
    github = next(e for e in r.json()["entries"] if e["slug"] == "github")
    assert github["connected"] is True
    assert github["connected_source_id"] == "cat_gh"
    assert github["connected_enabled"] is True


def test_a_stdio_source_url_does_not_mark_a_catalog_entry_connected(seeded_app):
    conn = get_system_db()
    MCPSourceRepository(conn).upsert(
        id="cat_stdio",
        name="local gh",
        transport="stdio",
        command="gh-mcp",
        url="https://api.githubcopilot.com/mcp/",
    )
    conn.close()

    r = seeded_app["client"].get("/api/admin/mcp-catalog", headers=_hdr(seeded_app))
    github = next(e for e in r.json()["entries"] if e["slug"] == "github")
    assert github["connected"] is False
    assert github["connected_source_id"] is None


def test_url_variant_still_matches_the_catalog_entry(seeded_app):
    _register("cat_gh2", "gh", "HTTPS://API.githubcopilot.com/mcp")
    client = seeded_app["client"]

    r = client.get("/api/admin/mcp-catalog", headers=_hdr(seeded_app))
    github = next(e for e in r.json()["entries"] if e["slug"] == "github")
    assert github["connected"] is True
    assert github["connected_source_id"] == "cat_gh2"


def test_list_sources_flags_same_endpoint_rows_as_possible_duplicates(seeded_app):
    _register("dup_a", "Github", "https://api.githubcopilot.com/mcp/")
    _register("dup_b", "github", "https://api.githubcopilot.com/mcp")
    _register("dup_c", "Slack", "https://mcp.slack.com/mcp")
    client = seeded_app["client"]

    r = client.get("/api/admin/mcp-sources", headers=_hdr(seeded_app))
    assert r.status_code == 200, r.text
    by_id = {row["id"]: row for row in r.json()}

    assert by_id["dup_a"]["possible_duplicate"] is True
    assert by_id["dup_b"]["possible_duplicate"] is True
    assert by_id["dup_c"]["possible_duplicate"] is False


def test_sources_that_differ_only_by_query_are_not_duplicates(seeded_app):
    _register("tenant_one", "Tenant one", "https://mcp.example.com/mcp?tenant=one")
    _register("tenant_two", "Tenant two", "https://mcp.example.com/mcp?tenant=two")
    client = seeded_app["client"]

    r = client.get("/api/admin/mcp-sources", headers=_hdr(seeded_app))
    assert r.status_code == 200, r.text
    by_id = {row["id"]: row for row in r.json()}

    assert by_id["tenant_one"]["possible_duplicate"] is False
    assert by_id["tenant_two"]["possible_duplicate"] is False


def test_a_source_with_an_out_of_range_port_does_not_break_the_list(seeded_app):
    _register("bad_port", "Bad port", "https://mcp.example.com:99999/mcp")
    client = seeded_app["client"]

    r = client.get("/api/admin/mcp-sources", headers=_hdr(seeded_app))
    assert r.status_code == 200, r.text
    row = next(row for row in r.json() if row["id"] == "bad_port")
    assert row["possible_duplicate"] is False


def test_list_sources_carries_the_catalog_match_for_icon_display(seeded_app):
    _register("icon_src", "our github", "https://api.githubcopilot.com/mcp/")
    client = seeded_app["client"]

    r = client.get("/api/admin/mcp-sources", headers=_hdr(seeded_app))
    row = next(x for x in r.json() if x["id"] == "icon_src")
    assert row["catalog_slug"] == "github"


def test_list_sources_no_catalog_match_for_unrelated_url(seeded_app):
    _register("plain_src", "internal tool", "https://internal.example.com/mcp")
    client = seeded_app["client"]

    r = client.get("/api/admin/mcp-sources", headers=_hdr(seeded_app))
    row = next(x for x in r.json() if x["id"] == "plain_src")
    assert row["catalog_slug"] is None
    assert row["possible_duplicate"] is False


def test_catalog_endpoint_requires_admin(seeded_app):
    client = seeded_app["client"]
    r = client.get("/api/admin/mcp-catalog", headers={"Authorization": f"Bearer {seeded_app['analyst_token']}"})
    assert r.status_code == 403


def test_detail_carries_the_catalog_match_for_icon_display(seeded_app):
    _register("detail_icon_src", "our github", "https://api.githubcopilot.com/mcp/")
    client = seeded_app["client"]

    r = client.get("/api/admin/mcp-sources/detail_icon_src", headers=_hdr(seeded_app))
    assert r.status_code == 200, r.text
    assert r.json()["catalog_slug"] == "github"


def test_detail_no_catalog_match_for_unrelated_url(seeded_app):
    _register("detail_plain_src", "internal tool", "https://internal.example.com/mcp")
    client = seeded_app["client"]

    r = client.get("/api/admin/mcp-sources/detail_plain_src", headers=_hdr(seeded_app))
    row = r.json()
    assert row["catalog_slug"] is None
    assert row["possible_duplicate"] is False


def test_detail_flags_a_same_endpoint_sibling_as_possible_duplicate(seeded_app):
    _register("detail_dup_a", "Github", "https://api.githubcopilot.com/mcp/")
    _register("detail_dup_b", "github", "https://api.githubcopilot.com/mcp")
    client = seeded_app["client"]

    r = client.get("/api/admin/mcp-sources/detail_dup_a", headers=_hdr(seeded_app))
    assert r.json()["possible_duplicate"] is True

    r = client.get("/api/admin/mcp-sources/detail_dup_b", headers=_hdr(seeded_app))
    assert r.json()["possible_duplicate"] is True
