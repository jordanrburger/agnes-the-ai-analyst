"""Fields `agnes artifact create/update` (and the MCP tools, which call the
same routes) send must take effect, never be silently dropped."""

from __future__ import annotations

import pytest

from tests.artifacts.fakes import FakeObjectStore

pytestmark = pytest.mark.pg_only


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture(autouse=True)
def _artifacts_env(monkeypatch):
    store = FakeObjectStore()
    monkeypatch.setattr("src.artifacts.store.artifacts_object_store", lambda: store)
    monkeypatch.setenv("AGNES_ARTIFACTS_ENABLED", "1")
    monkeypatch.setenv("AGNES_ARTIFACTS_HOST", "hub.agnes.example.com")
    monkeypatch.setenv("AGNES_ARTIFACTS_EXTERNAL_ACCESS", "allow")


def _pg(state_backend) -> None:
    if state_backend != "pg":
        pytest.skip("Artifacts tables are Postgres-only (A3 ratchet)")


def test_create_with_visibility_public_is_public(state_backend, seeded_app_both):
    _pg(state_backend)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    r = c.post("/api/artifacts", json={"html": "<h1>Hi</h1>", "visibility": "public"}, headers=tok)
    assert r.status_code == 201, r.text
    assert r.json()["visibility"] == "public"
    assert c.get(f"/api/artifacts/{r.json()['id']}", headers=tok).json()["visibility"] == "public"


def test_update_with_title_renames_artifact(state_backend, seeded_app_both):
    _pg(state_backend)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    pub = c.post("/api/artifacts", json={"html": "<h1>Hi</h1>", "title": "Old"}, headers=tok).json()
    r = c.post(
        f"/api/artifacts/{pub['id']}/versions",
        json={"html": "<h1>Hi 2</h1>", "base_version": 1, "title": "New"},
        headers=tok,
    )
    assert r.status_code == 201, r.text
    assert c.get(f"/api/artifacts/{pub['id']}", headers=tok).json()["title"] == "New"


def test_update_title_does_not_rename_when_the_version_is_not_the_head(state_backend, seeded_app_both):
    """A pinned head keeps serving v1, so v2's title must not relabel it."""
    _pg(state_backend)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    pub = c.post("/api/artifacts", json={"html": "<h1>Hi</h1>", "title": "Old"}, headers=tok).json()
    pin = c.put(f"/api/artifacts/{pub['id']}/head", json={"mode": "pinned", "number": 1}, headers=tok)
    assert pin.status_code == 200, pin.text
    r = c.post(
        f"/api/artifacts/{pub['id']}/versions",
        json={"html": "<h1>Hi 2</h1>", "base_version": 1, "title": "New"},
        headers=tok,
    )
    assert r.status_code == 201, r.text
    got = c.get(f"/api/artifacts/{pub['id']}", headers=tok).json()
    assert got["head_version"] == 1 and got["title"] == "Old"


def test_update_without_title_keeps_the_artifact_name(state_backend, seeded_app_both):
    """A title derived from the new version's own <h1> never renames it."""
    _pg(state_backend)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    pub = c.post("/api/artifacts", json={"markdown": "# Body", "title": "Chosen"}, headers=tok).json()
    r = c.post(
        f"/api/artifacts/{pub['id']}/versions", json={"markdown": "# Other heading", "base_version": 1}, headers=tok
    )
    assert r.status_code == 201, r.text
    assert c.get(f"/api/artifacts/{pub['id']}", headers=tok).json()["title"] == "Chosen"


def test_cli_create_with_visibility_public_reaches_the_server(state_backend, seeded_app_both, monkeypatch, tmp_path):
    """End to end through `agnes artifact create` — the CLI's own body shape."""
    _pg(state_backend)
    import cli.commands.artifact as artifact_mod
    from cli.main import app
    from tests._cli import CliRunner

    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    monkeypatch.setattr(artifact_mod, "api_post", lambda path, **kw: c.post(path, headers=tok, **kw))
    f = tmp_path / "f.html"
    f.write_text("<h1>Hi</h1>")
    md = tmp_path / "f.md"
    md.write_text("# Hi")
    result = CliRunner().invoke(
        app,
        [
            "artifact",
            "create",
            "--html",
            str(f),
            "--markdown-source",
            str(md),
            "--visibility",
            "public",
            "--title",
            "T",
            "--json",
        ],
    )
    assert result.exit_code == 0, result.output
    import json

    row = json.loads(result.output)
    assert row["visibility"] == "public"
    assert c.get(f"/api/artifacts/{row['id']}", headers=tok).json()["visibility"] == "public"


@pytest.mark.parametrize("argv", [["show", "{id}", "--version", "1"], ["knowledge", "{id}"]])
def test_cli_version_line_shows_when_it_was_published(state_backend, seeded_app_both, monkeypatch, argv):
    _pg(state_backend)
    import cli.commands.artifact as artifact_mod
    from app import switches
    from cli.main import app
    from tests._cli import CliRunner

    real = switches.switch_value
    monkeypatch.setattr(
        switches, "switch_value", lambda name: True if name == "artifact_knowledge_spaces" else real(name)
    )
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    monkeypatch.setattr(artifact_mod, "api_get", lambda path, **kw: c.get(path, headers=tok, **kw))
    pub = c.post("/api/artifacts", json={"html": "<h1>Hi</h1>", "title": "T"}, headers=tok).json()
    published = c.get(f"/api/artifacts/{pub['id']}/versions/1", headers=tok).json()["finalized_at"]
    result = CliRunner().invoke(app, ["artifact", *[a.format(id=pub["id"]) for a in argv]])
    assert result.exit_code == 0, result.output
    line = next(row for row in result.output.splitlines() if row.lstrip().startswith("v1"))
    assert published and published in line
    assert "None" not in line
