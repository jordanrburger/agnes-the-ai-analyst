"""Postgres-only tests for the ``agent_prompt_bindings`` repository.

No DuckDB half to parametrize against (PG-first ratchet, A3) — see
``docs/migrations.md`` -> "Adding a PG-only feature". Construction helper
follows ``tests/db_pg/test_facts_ingest_runs_pg.py``.
"""

from __future__ import annotations

from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]


def _make_repo(pg_engine, monkeypatch):
    from alembic import command
    from alembic.config import Config

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = str(pg_engine.url)
    command.upgrade(cfg, "head")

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
