"""Postgres-only tests for the ``agent_prompt_bindings`` repository.

No DuckDB half to parametrize against (PG-first ratchet, A3) — see
``docs/migrations.md`` -> "Adding a PG-only feature". Construction helper
follows ``tests/db_pg/test_graph_ingest_runs_pg.py``.
"""

from __future__ import annotations

from pathlib import Path

from tests.db_pg._schema_replay import migrate_to_head

REPO_ROOT = Path(__file__).resolve().parents[2]


def _make_repo(pg_engine, monkeypatch):
    from alembic.config import Config

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = str(pg_engine.url)
    migrate_to_head(cfg)

    monkeypatch.setenv("DATABASE_URL", str(pg_engine.url))
    import src.db_pg as db_pg

    db_pg.dispose()
    db_pg.get_engine()

    from src.repositories.agent_prompt_bindings_pg import AgentPromptBindingsPgRepository

    return AgentPromptBindingsPgRepository(db_pg.get_engine())


def test_unbound_agent_reports_editor_mode(pg_engine, monkeypatch):
    repo = _make_repo(pg_engine, monkeypatch)
    meta = repo.get("agent-1")
    assert meta["source_mode"] == "editor"
    assert meta["git_path"] is None
    assert meta["base_sha"] is None


def test_bind_then_get_round_trips(pg_engine, monkeypatch):
    repo = _make_repo(pg_engine, monkeypatch)
    repo.bind("agent-1", git_path="agents/revenue.md", base_sha="abc123", updated_by="admin@example.com")
    meta = repo.get("agent-1")
    assert meta["source_mode"] == "git"
    assert meta["git_path"] == "agents/revenue.md"
    assert meta["base_sha"] == "abc123"
    assert meta["updated_by"] == "admin@example.com"


def test_rebind_replaces_path_and_sha(pg_engine, monkeypatch):
    repo = _make_repo(pg_engine, monkeypatch)
    repo.bind("agent-1", git_path="agents/a.md", base_sha="aaa", updated_by="admin@example.com")
    repo.bind("agent-1", git_path="agents/b.md", base_sha="bbb", updated_by="admin@example.com")
    meta = repo.get("agent-1")
    assert (meta["git_path"], meta["base_sha"]) == ("agents/b.md", "bbb")


def test_unbind_returns_to_editor_mode(pg_engine, monkeypatch):
    repo = _make_repo(pg_engine, monkeypatch)
    repo.bind("agent-1", git_path="agents/a.md", base_sha="aaa", updated_by="admin@example.com")
    repo.unbind("agent-1", updated_by="admin@example.com")
    meta = repo.get("agent-1")
    assert meta["source_mode"] == "editor"
    assert meta["git_path"] is None


def test_unbind_is_idempotent_on_unbound_agent(pg_engine, monkeypatch):
    repo = _make_repo(pg_engine, monkeypatch)
    repo.unbind("never-bound", updated_by="admin@example.com")
    assert repo.get("never-bound")["source_mode"] == "editor"


def test_list_bound_returns_only_git_mode_rows(pg_engine, monkeypatch):
    repo = _make_repo(pg_engine, monkeypatch)
    repo.bind("agent-1", git_path="agents/a.md", base_sha="aaa", updated_by="admin@example.com")
    repo.bind("agent-2", git_path="agents/b.md", base_sha="bbb", updated_by="admin@example.com")
    repo.unbind("agent-2", updated_by="admin@example.com")
    bound = repo.list_bound()
    assert [r["agent_id"] for r in bound] == ["agent-1"]
    assert bound[0]["git_path"] == "agents/a.md"


def test_list_bound_ignores_the_sibling_managed_prompts(pg_engine, monkeypatch):
    """``instance_templates`` is shared with claude_md / welcome /
    facts_extraction — a prefix query must not sweep them up."""
    import sqlalchemy as sa

    repo = _make_repo(pg_engine, monkeypatch)
    import src.db_pg as db_pg

    with db_pg.get_engine().begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO instance_templates (key, content, source_mode, git_path) "
                "VALUES ('claude_md', 'x', 'git', 'workspace/CLAUDE.md')"
            )
        )
    assert repo.list_bound() == []


# ---------------------------------------------------------------------------
# HTTP round-trip. Uses ``seeded_app_both`` rather than ``seeded_app``: the
# latter seeds its users into DuckDB, so flipping the backend underneath it
# leaves the admin token authenticating against an empty user table (401
# "User not found"). The parametrized fixture seeds whichever backend is
# active, which also lets ONE test prove both halves of the A3 contract —
# the feature works on Postgres, and fails CLEAN with a typed 501 on DuckDB
# rather than a raw 500.
# ---------------------------------------------------------------------------


def _patch_bind_preconditions(monkeypatch, sha="sha-1"):
    import app.api.prompts as prompts

    monkeypatch.setattr(prompts, "_agent_exists", lambda aid: True)
    monkeypatch.setattr(prompts, "_agent_is_bindable", lambda aid: True)
    monkeypatch.setattr(prompts, "_iwt_is_configured", lambda: True)
    monkeypatch.setattr(prompts, "_git_path_exists", lambda kind, path: True)
    monkeypatch.setattr(prompts, "_blob_sha", lambda path: sha)


def test_http_round_trip_binds_and_unbinds(seeded_app_both, monkeypatch):
    _patch_bind_preconditions(monkeypatch)
    c = seeded_app_both["client"]
    hdr = {"Authorization": f"Bearer {seeded_app_both['admin_token']}"}
    url = "/api/admin/agents/a1/prompt-binding"

    if seeded_app_both["backend"] == "duckdb":
        resp = c.get(url, headers=hdr)
        assert resp.status_code == 501
        assert resp.json()["error"] == "requires_postgres_backend"
        put = c.put(url, json={"git_path": "agents/a.md"}, headers=hdr)
        assert put.status_code == 501
        assert put.json()["error"] == "requires_postgres_backend"
        return

    assert c.get(url, headers=hdr).json()["source_mode"] == "editor"

    put = c.put(url, json={"git_path": "agents/a.md"}, headers=hdr)
    assert put.status_code == 200, put.text
    assert put.json()["source_mode"] == "git"
    assert put.json()["base_sha"] == "sha-1"

    got = c.get(url, headers=hdr).json()
    assert got["git_path"] == "agents/a.md"
    assert got["drifted"] is False

    assert c.delete(url, headers=hdr).status_code == 204
    assert c.get(url, headers=hdr).json()["source_mode"] == "editor"


def test_get_reports_drift_when_the_bound_file_moved(seeded_app_both, monkeypatch):
    if seeded_app_both["backend"] == "duckdb":
        return  # covered by the 501 assertions above

    import app.api.prompts as prompts

    _patch_bind_preconditions(monkeypatch)
    c = seeded_app_both["client"]
    hdr = {"Authorization": f"Bearer {seeded_app_both['admin_token']}"}
    url = "/api/admin/agents/a1/prompt-binding"
    c.put(url, json={"git_path": "agents/a.md"}, headers=hdr)

    monkeypatch.setattr(prompts, "_blob_sha", lambda path: "sha-2")
    assert c.get(url, headers=hdr).json()["drifted"] is True


def test_delete_removes_the_row_entirely(pg_engine, monkeypatch):
    """``delete`` (agent gone) vs ``unbind`` (agent alive): the former must
    leave nothing behind, since the key has no FK to reap it."""
    import sqlalchemy as sa

    repo = _make_repo(pg_engine, monkeypatch)
    repo.bind("agent-1", git_path="agents/a.md", base_sha="aaa", updated_by="admin@example.com")
    repo.delete("agent-1")

    import src.db_pg as db_pg

    with db_pg.get_engine().connect() as conn:
        row = conn.execute(
            sa.text("SELECT 1 FROM instance_templates WHERE key = 'agent:agent-1'")
        ).first()
    assert row is None

    repo.bind("agent-2", git_path="agents/b.md", base_sha="bbb", updated_by="admin@example.com")
    repo.unbind("agent-2", updated_by="admin@example.com")
    with db_pg.get_engine().connect() as conn:
        row = conn.execute(
            sa.text("SELECT 1 FROM instance_templates WHERE key = 'agent:agent-2'")
        ).first()
    assert row is not None, "unbind keeps the row for a live agent (audit breadcrumb)"


# ---------------------------------------------------------------------------
# Regression: the real `_agent_exists`.
#
# Every other route test patches `_agent_exists`, which is precisely how the
# original version — calling a method neither repository has — shipped a bind
# path that answered 404 for EVERY agent. These tests must never patch it.
# ---------------------------------------------------------------------------


def _create_agent_via_api(app, slug: str) -> dict:
    resp = app["client"].post(
        "/api/v1/agents",
        json={"name": slug, "slug": slug, "system_prompt": "stored"},
        headers={"Authorization": f"Bearer {app['analyst_token']}"},
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


def test_binding_a_real_live_agent_succeeds(seeded_app_both, monkeypatch):
    if seeded_app_both["backend"] == "duckdb":
        return  # bindings are PG-only; the 501 path is covered elsewhere

    import app.api.prompts as prompts

    # NOTE: `_agent_exists` is deliberately NOT patched.
    monkeypatch.setattr(prompts, "_iwt_is_configured", lambda: True)
    monkeypatch.setattr(prompts, "_git_path_exists", lambda kind, path: True)
    monkeypatch.setattr(prompts, "_blob_sha", lambda path: "sha-1")

    agent = _create_agent_via_api(seeded_app_both, "real-bind")
    resp = seeded_app_both["client"].put(
        f"/api/admin/agents/{agent['id']}/prompt-binding",
        json={"git_path": "agents/a.md"},
        headers={"Authorization": f"Bearer {seeded_app_both['admin_token']}"},
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["source_mode"] == "git"


def test_binding_a_soft_deleted_agent_404s(seeded_app_both, monkeypatch):
    """`get_by_id` includes tombstones, so the deleted_at check is what stops
    a binding being stranded on a dead agent."""
    if seeded_app_both["backend"] == "duckdb":
        return

    import app.api.prompts as prompts

    monkeypatch.setattr(prompts, "_iwt_is_configured", lambda: True)
    monkeypatch.setattr(prompts, "_git_path_exists", lambda kind, path: True)
    monkeypatch.setattr(prompts, "_blob_sha", lambda path: "sha-1")

    agent = _create_agent_via_api(seeded_app_both, "dead-bind")
    assert (
        seeded_app_both["client"]
        .delete(
            f"/api/v1/agents/{agent['id']}",
            headers={"Authorization": f"Bearer {seeded_app_both['analyst_token']}"},
        )
        .status_code
        == 204
    )

    resp = seeded_app_both["client"].put(
        f"/api/admin/agents/{agent['id']}/prompt-binding",
        json={"git_path": "agents/a.md"},
        headers={"Authorization": f"Bearer {seeded_app_both['admin_token']}"},
    )
    assert resp.status_code == 404, resp.text
    assert resp.json()["detail"]["code"] == "agent_not_found"
