# Git-bound agent system prompts — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Let an admin bind an agent profile's system prompt to a file in the instance's registered Initial Workspace Template (IWT) Git repo, with the editor lockout and drift detection the `workspace` and `install` prompts already have.

**Architecture:** A binding is one `instance_templates` row keyed `agent:<agent_id>` holding `source_mode` / `git_path` / `base_sha` — columns that already exist on both backends. `agents.system_prompt` keeps its meaning as the editor-mode value *and* the fallback; the binding row is an override pointer, never a second copy. Resolution happens at the single render-time read of `system_prompt`. No migration, no new sync mechanism, no new clone path.

**Tech Stack:** FastAPI, SQLAlchemy Core (`sa.text`), Postgres (PG-only repo under the A3 ratchet), pytest.

**Spec:** [`docs/superpowers/specs/2026-09-21-git-bound-agent-prompts-design.md`](../specs/2026-09-21-git-bound-agent-prompts-design.md)

## Global Constraints

- **A3 PG-first ratchet.** The new repo is Postgres-only: `src/repositories/agent_prompt_bindings_pg.py`, a `_REGISTRY` entry with **only** the `PG` backend, no DuckDB sibling, no `src/db.py` `_vN_to_v(N+1)` step. `SCHEMA_VERSION = 124 == FROZEN_DUCKDB_SCHEMA_VERSION`; it must not move.
- **No Alembic revision either.** `instance_templates` and its `source_mode` / `git_path` / `base_sha` columns already exist (DuckDB v75; Alembic `0022_prompt_source_mode_v75.py`). Adding a row is not a schema change.
- **Reach repos only through the factory** (`agent_prompt_bindings_repo()`), never by direct instantiation, outside the repo's own unit test.
- **Degrade, never crash.** On a DuckDB-backed instance the factory raises `RequiresPostgresBackend`. The *render* path catches it and reads as "no binding" (today's behavior). The *API* path lets it propagate to the app-wide handler in `app/main.py:3777`, which returns a typed `501`.
- **Vendor-agnostic.** No customer names, hostnames, or project ids in code, tests, docs, commit messages, or the PR body.
- **Audit.** Every new mutating action string is registered in `src/audit_events.py::CATALOG`; every new route declares its posture in `src/audit_posture.py`.
- **Test lanes.** `source .venv/bin/activate` first — `.venv/bin/pytest` alone is not enough. Run `--lane impacted` per task; `--lane fast` once before the push.

## Deviation from the spec

The spec calls for a `_PG_ONLY_ROUTE_EXEMPTIONS` entry in the parity sweep. **It is not needed.** The dynamic sweep drives only *parameter-free* routes; all three new routes carry `{agent_id}`, so they are out of its scope by construction (the same reason `app/api/admin_service_accounts.py` documents for its five path-param routes). The typed `501` still applies via the app-wide handler and is asserted directly in Task 3 instead.

## File Structure

| File | Responsibility |
|---|---|
| `src/repositories/agent_prompt_bindings_pg.py` | **Create.** Read/write the `agent:<id>` binding rows. Only file that knows the key format. |
| `src/repositories/__init__.py` | **Modify.** PG-only `_REGISTRY` entry + `agent_prompt_bindings_repo()` factory. |
| `src/initial_workspace.py` | **Modify.** Add `resolve_agent_prompt()` beside `resolve_prompt()` — the only file that reads a bound file off disk. |
| `app/chat/agent_profile.py` | **Modify** (line 726). The single render-time resolution point. |
| `app/api/prompts.py` | **Modify.** Three admin binding routes; the router has no prefix, so they declare full paths. |
| `app/api/agents_admin.py` | **Modify** (update path ~661, `_cascade_delete_agent_resources` ~805). Lockout + delete cleanup. |
| `app/api/initial_workspace.py` | **Modify** (~592). Agent bindings join the existing drift probe. |
| `src/audit_events.py`, `src/audit_posture.py` | **Modify.** Register two actions, declare three postures. |
| `tests/db_pg/test_agent_prompt_bindings_pg.py` | **Create.** Repository unit tests. |
| `tests/test_agent_prompt_resolution.py` | **Create.** Resolver + render fallback tests. |
| `tests/test_agent_prompt_binding_api.py` | **Create.** Route auth, validation, lockout, lifecycle. |
| `docs/initial-workspace-override.md`, `changelog.d/<slug>.md` | **Modify / create.** |

---

### Task 1: The binding repository

**Files:**
- Create: `src/repositories/agent_prompt_bindings_pg.py`
- Modify: `src/repositories/__init__.py` (registry entry + factory)
- Test: `tests/db_pg/test_agent_prompt_bindings_pg.py`

**Interfaces:**
- Consumes: nothing from earlier tasks.
- Produces: `agent_prompt_bindings_repo()` returning an object with
  - `get(agent_id: str) -> dict` → `{"source_mode": str, "git_path": str | None, "base_sha": str | None, "updated_at", "updated_by"}`; `source_mode` is `"editor"` when no row exists.
  - `bind(agent_id: str, *, git_path: str, base_sha: str | None, updated_by: str) -> None`
  - `unbind(agent_id: str, *, updated_by: str) -> None`
  - `list_bound() -> list[dict]` → `[{"agent_id": str, "git_path": str, "base_sha": str | None}]`, git-mode rows only.

- [ ] **Step 1: Write the failing test**

Create `tests/db_pg/test_agent_prompt_bindings_pg.py`. The `_make_repo` helper follows `tests/db_pg/test_facts_ingest_runs_pg.py`.

```python
"""Postgres-only tests for the ``agent_prompt_bindings`` repository.

No DuckDB half to parametrize against (PG-first ratchet, A3) — see
``docs/migrations.md`` -> "Adding a PG-only feature".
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

    monkeypatch.setenv("AGNES_DB_URL", str(pg_engine.url))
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
    """`instance_templates` is shared with claude_md / welcome /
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
```

- [ ] **Step 2: Run the test to verify it fails**

Run: `.venv/bin/pytest tests/db_pg/test_agent_prompt_bindings_pg.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'src.repositories.agent_prompt_bindings_pg'`

- [ ] **Step 3: Write the repository**

Create `src/repositories/agent_prompt_bindings_pg.py`:

```python
"""Postgres-only repository for agent system-prompt git bindings.

Storage is the SHARED ``instance_templates`` table — the same table the
workspace ``CLAUDE.md`` (``key='claude_md'``), the install prompt
(``key='welcome'``) and the fact-extraction prompt
(``key='facts_extraction'``) already live in — under ``key='agent:<id>'``.
The key column is free-form, so this adds rows, not a schema change: no
Alembic revision, no ``src/db.py`` step, nothing to migrate. Same reasoning
as ``facts_prompt_pg``, one step further: that prompt is a fixed-key
singleton, these keys are dynamic.

Unlike its three siblings this repo stores NO content. ``agents.system_prompt``
remains the editor-mode value and the fallback; a row here is an override
POINTER (``source_mode``/``git_path``/``base_sha``) and nothing else. That
is what keeps the prompt from existing in two places at once.

PG-first ratchet (A3): a repo added after the freeze has no DuckDB sibling.
Reach it only through ``src.repositories.agent_prompt_bindings_repo()``; on
a DuckDB-backed instance that factory raises ``RequiresPostgresBackend``.
The render path (``src.initial_workspace.resolve_agent_prompt``) swallows it
as "this instance has no bindings" and uses the editor value; the admin
routes let it surface as a typed 501.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Engine

#: Key prefix for the rows this repository owns. The trailing colon is
#: load-bearing: it is what keeps ``list_bound``'s prefix query off the
#: three fixed-key sibling prompts sharing this table.
_KEY_PREFIX = "agent:"


def _key(agent_id: str) -> str:
    return f"{_KEY_PREFIX}{agent_id}"


class AgentPromptBindingsPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def get(self, agent_id: str) -> dict[str, Any]:
        """The binding for ``agent_id``. A missing row is not an error — it
        is the normal state of an unbound agent, reported as ``editor``."""
        with self._engine.connect() as conn:
            row = conn.execute(
                sa.text(
                    "SELECT source_mode, git_path, base_sha, updated_at, updated_by "
                    "FROM instance_templates WHERE key = :k"
                ),
                {"k": _key(agent_id)},
            ).first()
        if row is None:
            return {
                "source_mode": "editor",
                "git_path": None,
                "base_sha": None,
                "updated_at": None,
                "updated_by": None,
            }
        return {
            "source_mode": row[0] or "editor",
            "git_path": row[1],
            "base_sha": row[2],
            "updated_at": row[3],
            "updated_by": row[4],
        }

    def bind(self, agent_id: str, *, git_path: str, base_sha: str | None, updated_by: str) -> None:
        now = datetime.now(timezone.utc)
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    """INSERT INTO instance_templates
                         (key, source_mode, git_path, base_sha, updated_at, updated_by)
                       VALUES (:k, 'git', :gp, :sha, :now, :ub)
                       ON CONFLICT (key) DO UPDATE SET
                         source_mode = 'git',
                         git_path = EXCLUDED.git_path,
                         base_sha = EXCLUDED.base_sha,
                         updated_at = EXCLUDED.updated_at,
                         updated_by = EXCLUDED.updated_by"""
                ),
                {"k": _key(agent_id), "gp": git_path, "sha": base_sha, "now": now, "ub": updated_by},
            )

    def unbind(self, agent_id: str, *, updated_by: str) -> None:
        """Return the agent to editor mode. Idempotent: unbinding an agent
        that was never bound is a no-op, not an error — the delete cascade
        calls this for every agent without first checking."""
        now = datetime.now(timezone.utc)
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    """UPDATE instance_templates
                         SET source_mode = 'editor',
                             git_path = NULL,
                             base_sha = NULL,
                             updated_at = :now,
                             updated_by = :ub
                       WHERE key = :k"""
                ),
                {"now": now, "ub": updated_by, "k": _key(agent_id)},
            )

    def list_bound(self) -> list[dict[str, Any]]:
        """Every git-bound agent, for the IWT drift probe. Ordered by key so
        the probe's output is stable."""
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT key, git_path, base_sha FROM instance_templates "
                    "WHERE key LIKE :prefix AND source_mode = 'git' AND git_path IS NOT NULL "
                    "ORDER BY key"
                ),
                {"prefix": f"{_KEY_PREFIX}%"},
            ).fetchall()
        return [
            {"agent_id": r[0][len(_KEY_PREFIX) :], "git_path": r[1], "base_sha": r[2]}
            for r in rows
        ]
```

- [ ] **Step 4: Register it in the factory**

In `src/repositories/__init__.py`, add the registry entry next to `facts_prompt` (around line 616):

```python
    # Agent system-prompt git bindings (2026-09-21 git-bound-agent-prompts
    # design). Rows in the shared `instance_templates` table keyed
    # `agent:<id>`, so this adds no schema of its own. PG-only, A3 ratchet.
    "agent_prompt_bindings": {
        PG: ("src.repositories.agent_prompt_bindings_pg", "AgentPromptBindingsPgRepository"),
    },
```

and the factory next to `facts_prompt_repo()` (around line 1189):

```python
def agent_prompt_bindings_repo() -> Any:
    """Git bindings for agent system prompts (shared ``instance_templates``
    table, keys ``agent:<id>``). PG-only — raises
    ``RequiresPostgresBackend`` on a DuckDB-backed instance, which
    ``src.initial_workspace.resolve_agent_prompt`` reads as "no bindings
    here" and answers with the agent's stored prompt."""
    return _build("agent_prompt_bindings")
```

- [ ] **Step 5: Run the tests to verify they pass**

Run: `.venv/bin/pytest tests/db_pg/test_agent_prompt_bindings_pg.py -v`
Expected: 7 passed

- [ ] **Step 6: Verify the ratchet guards still pass**

Run: `.venv/bin/pytest tests/test_repository_registry.py tests/test_repository_registry_pg_first_ratchet.py tests/db_pg/test_repo_module_pg_first_ratchet.py tests/test_db_schema_version_frozen.py -q`
Expected: all pass. A failure here means the entry was registered with a DuckDB backend, or a DuckDB module was created — both forbidden.

- [ ] **Step 7: Commit**

```bash
git add src/repositories/agent_prompt_bindings_pg.py src/repositories/__init__.py tests/db_pg/test_agent_prompt_bindings_pg.py
git commit -m "feat(agents): PG-only repository for agent prompt git bindings"
```

---

### Task 2: Resolve a bound prompt at render time

**Files:**
- Modify: `src/initial_workspace.py` (add `resolve_agent_prompt` after `resolve_prompt`, ~line 662)
- Modify: `app/chat/agent_profile.py:726`
- Test: `tests/test_agent_prompt_resolution.py`

**Interfaces:**
- Consumes: `agent_prompt_bindings_repo()` from Task 1.
- Produces: `src.initial_workspace.resolve_agent_prompt(agent_row: dict) -> str | None` — repo-file content when the agent's prompt is git-bound and readable, `None` in every other case (unbound, editor mode, missing file, escaped path, DuckDB backend). `None` always means "use `agents.system_prompt`".

- [ ] **Step 1: Write the failing test**

Create `tests/test_agent_prompt_resolution.py`:

```python
"""Resolution of a git-bound agent system prompt.

`None` from `resolve_agent_prompt` always means "fall back to
`agents.system_prompt`" — every failure mode funnels there, because an
agent spawned with an empty persona is worse than one spawned with a stale
prompt.
"""

from __future__ import annotations

import pytest


class _FakeBindings:
    def __init__(self, meta):
        self._meta = meta

    def get(self, agent_id):
        return self._meta


def _patch_bindings(monkeypatch, meta_or_exc):
    import src.initial_workspace as iw

    def _factory():
        if isinstance(meta_or_exc, Exception):
            raise meta_or_exc
        return _FakeBindings(meta_or_exc)

    monkeypatch.setattr(iw, "_agent_bindings_repo", _factory, raising=False)


def _editor_meta():
    return {"source_mode": "editor", "git_path": None, "base_sha": None}


def test_unbound_agent_resolves_to_none(monkeypatch):
    from src.initial_workspace import resolve_agent_prompt

    _patch_bindings(monkeypatch, _editor_meta())
    assert resolve_agent_prompt({"id": "a1"}) is None


def test_git_bound_agent_reads_the_repo_file(monkeypatch, tmp_path):
    import src.initial_workspace as iw

    root = tmp_path / "iwt"
    (root / "agents").mkdir(parents=True)
    (root / "agents" / "a.md").write_text("PROMPT FROM REPO", encoding="utf-8")
    monkeypatch.setattr(iw, "_iwt_snapshot", lambda: root)
    _patch_bindings(monkeypatch, {"source_mode": "git", "git_path": "agents/a.md", "base_sha": "x"})

    assert iw.resolve_agent_prompt({"id": "a1"}) == "PROMPT FROM REPO"


def test_missing_bound_file_falls_back(monkeypatch, tmp_path, caplog):
    import src.initial_workspace as iw

    root = tmp_path / "iwt"
    root.mkdir()
    monkeypatch.setattr(iw, "_iwt_snapshot", lambda: root)
    _patch_bindings(monkeypatch, {"source_mode": "git", "git_path": "agents/gone.md", "base_sha": "x"})

    with caplog.at_level("WARNING"):
        assert iw.resolve_agent_prompt({"id": "a1"}) is None
    assert "gone.md" in caplog.text


def test_path_escaping_the_clone_root_is_refused(monkeypatch, tmp_path):
    import src.initial_workspace as iw

    root = tmp_path / "iwt"
    root.mkdir()
    (tmp_path / "secret.md").write_text("SECRET", encoding="utf-8")
    monkeypatch.setattr(iw, "_iwt_snapshot", lambda: root)
    _patch_bindings(monkeypatch, {"source_mode": "git", "git_path": "../secret.md", "base_sha": "x"})

    assert iw.resolve_agent_prompt({"id": "a1"}) is None


def test_no_iwt_clone_falls_back(monkeypatch):
    import src.initial_workspace as iw

    monkeypatch.setattr(iw, "_iwt_snapshot", lambda: None)
    _patch_bindings(monkeypatch, {"source_mode": "git", "git_path": "agents/a.md", "base_sha": "x"})

    assert iw.resolve_agent_prompt({"id": "a1"}) is None


def test_duckdb_backend_degrades_silently(monkeypatch):
    import src.initial_workspace as iw
    from src.repository_errors import RequiresPostgresBackend

    _patch_bindings(monkeypatch, RequiresPostgresBackend("agent_prompt_bindings"))
    assert iw.resolve_agent_prompt({"id": "a1"}) is None


def test_build_profile_prefers_the_bound_prompt(monkeypatch, tmp_path):
    """The render site, end to end: a bound agent's persona is built from
    the repo file, not from the stored `system_prompt`."""
    import src.initial_workspace as iw
    from app.chat.agent_profile import build_profile

    root = tmp_path / "iwt"
    (root / "agents").mkdir(parents=True)
    (root / "agents" / "a.md").write_text("REPO PERSONA", encoding="utf-8")
    monkeypatch.setattr(iw, "_iwt_snapshot", lambda: root)
    _patch_bindings(monkeypatch, {"source_mode": "git", "git_path": "agents/a.md", "base_sha": "x"})

    profile = build_profile({"id": "a1", "slug": "a", "system_prompt": "STORED PERSONA"})
    assert "REPO PERSONA" in profile
    assert "STORED PERSONA" not in profile


def test_build_profile_uses_stored_prompt_when_unbound(monkeypatch):
    from app.chat.agent_profile import build_profile

    _patch_bindings(monkeypatch, _editor_meta())
    profile = build_profile({"id": "a1", "slug": "a", "system_prompt": "STORED PERSONA"})
    assert "STORED PERSONA" in profile


def test_build_profile_still_returns_none_for_an_empty_prompt(monkeypatch):
    """Pre-existing contract: no prompt at all means no profile."""
    from app.chat.agent_profile import build_profile

    _patch_bindings(monkeypatch, _editor_meta())
    assert build_profile({"id": "a1", "slug": "a", "system_prompt": "  "}) is None
```

- [ ] **Step 2: Run the test to verify it fails**

Run: `.venv/bin/pytest tests/test_agent_prompt_resolution.py -v`
Expected: FAIL — `ImportError: cannot import name 'resolve_agent_prompt'`

- [ ] **Step 3: Add the resolver**

In `src/initial_workspace.py`, immediately after `resolve_prompt` (which ends ~line 662), add:

```python
def _agent_bindings_repo():
    """Indirection point so tests can substitute a fake without reaching
    into the registry. Kept module-level (not inlined) for that reason."""
    from src.repositories import agent_prompt_bindings_repo

    return agent_prompt_bindings_repo()


def resolve_agent_prompt(agent_row: dict) -> Optional[str]:
    """Content of the repo file an agent's system prompt is bound to, or
    ``None`` to use ``agents.system_prompt``.

    ``None`` is returned for every non-git outcome — unbound, editor mode,
    no IWT clone, file absent, path escaping the clone, or a DuckDB
    app-state backend with no bindings table to consult. The caller always
    has ``agents.system_prompt`` to fall back to, and an agent spawned with
    a stale prompt beats one spawned with no persona at all.

    The containment check is repeated here rather than trusted from bind
    time: ``git_path`` comes from the database, and bind-time validation is
    not a substitute for a read-time check (same reasoning as
    :func:`resolve_prompt`).
    """
    agent_id = agent_row.get("id")
    if not agent_id:
        return None

    from src.repository_errors import RequiresPostgresBackend

    try:
        meta = _agent_bindings_repo().get(str(agent_id))
    except RequiresPostgresBackend:
        return None
    except Exception:
        logger.exception("resolve_agent_prompt(%s): binding lookup failed", agent_id)
        return None

    if (meta.get("source_mode") or "editor") != "git":
        return None
    rel_path = meta.get("git_path")
    if not rel_path:
        return None

    iwt_root = _iwt_snapshot()
    if iwt_root is None:
        return None
    target = iwt_root / rel_path
    if _is_within(iwt_root, target) and target.is_file():
        return target.read_text(encoding="utf-8")

    logger.warning(
        "resolve_agent_prompt(%s): git-bound to %r but the file is absent from the IWT clone — "
        "falling back to the stored prompt",
        agent_id,
        rel_path,
    )
    return None
```

- [ ] **Step 4: Wire it into the render site**

In `app/chat/agent_profile.py`, replace line 726:

```python
    system_prompt = (agent_row.get("system_prompt") or "").strip()
```

with:

```python
    # A git-bound prompt (2026-09-21 git-bound-agent-prompts design) wins
    # over the stored column; `None` means unbound OR any read failure, and
    # either way the stored prompt is the fallback.
    from src.initial_workspace import resolve_agent_prompt

    system_prompt = (resolve_agent_prompt(agent_row) or agent_row.get("system_prompt") or "").strip()
```

The import is function-local, matching how this module's siblings reach `src.initial_workspace` and keeping `app.chat` free of an import-time dependency on it.

- [ ] **Step 5: Run the tests to verify they pass**

Run: `.venv/bin/pytest tests/test_agent_prompt_resolution.py -v`
Expected: 9 passed

- [ ] **Step 6: Run the impacted lane**

Run: `.venv/bin/pytest tests/ connectors/ --lane impacted --tb=short -n auto -q`
Expected: pass. This lane picks up the existing agent-profile tests — a regression there means the fallback wiring changed behavior for unbound agents, which it must not.

- [ ] **Step 7: Commit**

```bash
git add src/initial_workspace.py app/chat/agent_profile.py tests/test_agent_prompt_resolution.py
git commit -m "feat(agents): resolve a git-bound system prompt at render time"
```

---

### Task 3: Admin binding API

**Files:**
- Modify: `app/api/prompts.py` (three routes; the router has no prefix so paths are declared in full)
- Modify: `src/audit_events.py` (two CATALOG entries)
- Modify: `src/audit_posture.py` (three route postures)
- Test: `tests/test_agent_prompt_binding_api.py`

**Interfaces:**
- Consumes: `agent_prompt_bindings_repo()` (Task 1); `_git_path_exists` and the `blob_sha` / `is_configured` helpers already in `app/api/prompts.py` and `src/initial_workspace.py`.
- Produces: `GET|PUT|DELETE /api/admin/agents/{agent_id}/prompt-binding`. GET/PUT return `{agent_id, source_mode, git_path, base_sha, drifted}`; DELETE returns 204.

Note `_git_path_exists(kind, git_path)` ignores its `kind` argument entirely — it validates via `resolve_seed_file` constrained to the `iwt` tier. Pass `"agent"` and reuse it as-is.

- [ ] **Step 1: Write the failing test**

Create `tests/test_agent_prompt_binding_api.py`:

```python
"""Admin routes for binding an agent's system prompt to an IWT repo file."""

from __future__ import annotations

import pytest

BASE = "/api/admin/agents/{aid}/prompt-binding"


def _auth(token):
    return {"Authorization": f"Bearer {token}"}


class TestAuth:
    def test_get_requires_auth(self, seeded_app):
        resp = seeded_app["client"].get(BASE.format(aid="a1"))
        assert resp.status_code == 401

    def test_get_requires_admin(self, seeded_app):
        resp = seeded_app["client"].get(BASE.format(aid="a1"), headers=_auth(seeded_app["analyst_token"]))
        assert resp.status_code == 403

    def test_put_requires_admin(self, seeded_app):
        resp = seeded_app["client"].put(
            BASE.format(aid="a1"),
            json={"git_path": "agents/a.md"},
            headers=_auth(seeded_app["analyst_token"]),
        )
        assert resp.status_code == 403

    def test_delete_requires_admin(self, seeded_app):
        resp = seeded_app["client"].delete(
            BASE.format(aid="a1"), headers=_auth(seeded_app["analyst_token"])
        )
        assert resp.status_code == 403


class TestBindValidation:
    def test_unknown_agent_404s(self, seeded_app, monkeypatch):
        import app.api.prompts as prompts

        monkeypatch.setattr(prompts, "_agent_exists", lambda aid: False)
        resp = seeded_app["client"].put(
            BASE.format(aid="nope"),
            json={"git_path": "agents/a.md"},
            headers=_auth(seeded_app["admin_token"]),
        )
        assert resp.status_code == 404
        assert resp.json()["detail"]["code"] == "agent_not_found"

    def test_bind_without_iwt_registered_409s(self, seeded_app, monkeypatch):
        import app.api.prompts as prompts

        monkeypatch.setattr(prompts, "_agent_exists", lambda aid: True)
        monkeypatch.setattr(prompts, "_iwt_is_configured", lambda: False)
        resp = seeded_app["client"].put(
            BASE.format(aid="a1"),
            json={"git_path": "agents/a.md"},
            headers=_auth(seeded_app["admin_token"]),
        )
        assert resp.status_code == 409
        assert resp.json()["detail"]["code"] == "iwt_not_configured"

    def test_bind_to_absent_path_400s(self, seeded_app, monkeypatch):
        import app.api.prompts as prompts

        monkeypatch.setattr(prompts, "_agent_exists", lambda aid: True)
        monkeypatch.setattr(prompts, "_iwt_is_configured", lambda: True)
        monkeypatch.setattr(prompts, "_git_path_exists", lambda kind, path: False)
        resp = seeded_app["client"].put(
            BASE.format(aid="a1"),
            json={"git_path": "agents/ghost.md"},
            headers=_auth(seeded_app["admin_token"]),
        )
        assert resp.status_code == 400
        assert resp.json()["detail"]["code"] == "git_path_not_in_iwt"
```

Round-trip coverage (bind → GET reports git mode → DELETE returns to editor) belongs with the Postgres-backed suite, since the repo is PG-only. Add to `tests/db_pg/test_agent_prompt_bindings_pg.py`:

```python
def test_http_round_trip_binds_and_unbinds(pg_engine, monkeypatch, seeded_app):
    """Bind → GET → DELETE through the routes, against a real PG repo."""
    import app.api.prompts as prompts

    _make_repo(pg_engine, monkeypatch)
    monkeypatch.setattr(prompts, "_agent_exists", lambda aid: True)
    monkeypatch.setattr(prompts, "_iwt_is_configured", lambda: True)
    monkeypatch.setattr(prompts, "_git_path_exists", lambda kind, path: True)
    monkeypatch.setattr(prompts, "_blob_sha", lambda path: "sha-1")

    c = seeded_app["client"]
    hdr = {"Authorization": f"Bearer {seeded_app['admin_token']}"}
    url = "/api/admin/agents/a1/prompt-binding"

    assert c.get(url, headers=hdr).json()["source_mode"] == "editor"

    put = c.put(url, json={"git_path": "agents/a.md"}, headers=hdr)
    assert put.status_code == 200
    assert put.json()["source_mode"] == "git"
    assert put.json()["base_sha"] == "sha-1"

    got = c.get(url, headers=hdr).json()
    assert got["git_path"] == "agents/a.md"
    assert got["drifted"] is False

    assert c.delete(url, headers=hdr).status_code == 204
    assert c.get(url, headers=hdr).json()["source_mode"] == "editor"


def test_get_reports_drift_when_the_bound_file_moved(pg_engine, monkeypatch, seeded_app):
    import app.api.prompts as prompts

    _make_repo(pg_engine, monkeypatch)
    monkeypatch.setattr(prompts, "_agent_exists", lambda aid: True)
    monkeypatch.setattr(prompts, "_iwt_is_configured", lambda: True)
    monkeypatch.setattr(prompts, "_git_path_exists", lambda kind, path: True)
    monkeypatch.setattr(prompts, "_blob_sha", lambda path: "sha-1")

    c = seeded_app["client"]
    hdr = {"Authorization": f"Bearer {seeded_app['admin_token']}"}
    url = "/api/admin/agents/a1/prompt-binding"
    c.put(url, json={"git_path": "agents/a.md"}, headers=hdr)

    monkeypatch.setattr(prompts, "_blob_sha", lambda path: "sha-2")
    assert c.get(url, headers=hdr).json()["drifted"] is True
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `.venv/bin/pytest tests/test_agent_prompt_binding_api.py -v`
Expected: FAIL — 404 on every route (not yet registered).

- [ ] **Step 3: Add the routes**

In `app/api/prompts.py`, append:

```python
# ---------------------------------------------------------------------------
# Agent system-prompt bindings (2026-09-21 git-bound-agent-prompts design).
#
# Admin-only, like every other route in this module: an agent is owned by a
# user, but the IWT repo is instance-level configuration only an admin
# registers and syncs, and the binding follows the repo. The agent's OWNER
# sees the consequence as a 409 on their own update route
# (`app/api/agents_admin.py`), never as a binding control here.
#
# Binding-only by design: these routes never read or write prompt CONTENT.
# Content authority stays with the owner on /api/v1/agents; this surface
# only decides WHERE the effective prompt is read from.
# ---------------------------------------------------------------------------


def _agent_exists(agent_id: str) -> bool:
    """Indirection point for tests; also keeps the repo import local."""
    from src.repositories import agents_repo

    try:
        return agents_repo().get(agent_id) is not None
    except Exception:
        return False


def _iwt_is_configured() -> bool:
    from src.initial_workspace import is_configured

    return is_configured()


def _blob_sha(rel_path: str):
    from src.initial_workspace import blob_sha

    return blob_sha(rel_path)


class AgentPromptBindingResponse(BaseModel):
    agent_id: str
    source_mode: str
    git_path: Optional[str]
    base_sha: Optional[str]
    #: True when the bound file's CURRENT blob sha differs from the one
    #: recorded at bind time. What the prompt SERVES is never stale (a
    #: git-mode prompt re-reads the file live) — this answers the different
    #: question of whether the file moved under the operator.
    drifted: bool


class BindAgentPromptRequest(BaseModel):
    git_path: str = Field(..., min_length=1, max_length=512)


def _binding_response(agent_id: str, meta: dict) -> AgentPromptBindingResponse:
    git_path = meta.get("git_path")
    drifted = False
    if (meta.get("source_mode") or "editor") == "git" and git_path:
        drifted = _blob_sha(git_path) != meta.get("base_sha")
    return AgentPromptBindingResponse(
        agent_id=agent_id,
        source_mode=meta.get("source_mode") or "editor",
        git_path=git_path,
        base_sha=meta.get("base_sha"),
        drifted=drifted,
    )


def _agent_bindings():
    from src.repositories import agent_prompt_bindings_repo

    return agent_prompt_bindings_repo()


@router.get(
    "/api/admin/agents/{agent_id}/prompt-binding",
    response_model=AgentPromptBindingResponse,
)
async def get_agent_prompt_binding(agent_id: str, user: dict = Depends(require_admin)):
    """Report an agent's prompt binding. An unbound agent is reported as
    ``editor`` rather than 404 — "no binding" is a normal state, not a
    missing resource. `RequiresPostgresBackend` is deliberately NOT caught:
    the app-wide handler turns it into a typed 501."""
    return _binding_response(agent_id, _agent_bindings().get(agent_id))


@router.put(
    "/api/admin/agents/{agent_id}/prompt-binding",
    response_model=AgentPromptBindingResponse,
)
async def bind_agent_prompt(
    agent_id: str,
    payload: BindAgentPromptRequest,
    user: dict = Depends(require_admin),
):
    if not _agent_exists(agent_id):
        raise HTTPException(
            status_code=404,
            detail={"code": "agent_not_found", "message": f"no agent {agent_id!r}"},
        )
    if not _iwt_is_configured():
        raise HTTPException(
            status_code=409,
            detail={
                "code": "iwt_not_configured",
                "message": "no Initial Workspace Template repo is registered on this instance",
            },
        )
    if not _git_path_exists("agent", payload.git_path):
        raise HTTPException(
            status_code=400,
            detail={
                "code": "git_path_not_in_iwt",
                "message": f"{payload.git_path!r} does not resolve to a file in the template repo",
            },
        )

    _agent_bindings().bind(
        agent_id,
        git_path=payload.git_path,
        base_sha=_blob_sha(payload.git_path),
        updated_by=user["email"],
    )
    _audit_prompt_binding(user, "agent_prompt.bind", agent_id, {"git_path": payload.git_path})
    return _binding_response(agent_id, _agent_bindings().get(agent_id))


@router.delete("/api/admin/agents/{agent_id}/prompt-binding", status_code=204)
async def unbind_agent_prompt(agent_id: str, user: dict = Depends(require_admin)):
    """Return the agent to editor mode. Idempotent — unbinding an unbound
    agent is a 204, not a 404."""
    _agent_bindings().unbind(agent_id, updated_by=user["email"])
    _audit_prompt_binding(user, "agent_prompt.unbind", agent_id, None)
    return Response(status_code=204)


def _audit_prompt_binding(user: dict, action: str, agent_id: str, params: Optional[dict]) -> None:
    from src.audit import log_safe

    log_safe(user_id=user.get("email"), action=action, resource=f"agent:{agent_id}", params=params)
```

`Response`, `HTTPException`, `Field`, `BaseModel` and `require_admin` are already imported at the top of `app/api/prompts.py`. **`Optional` is not** — line 47 reads `from typing import Literal`. Change it to:

```python
from typing import Literal, Optional
```

- [ ] **Step 4: Register the audit actions**

In `src/audit_events.py::CATALOG`, alongside the `prompt.*` entries:

```python
    "agent_prompt.bind": AuditEvent(
        "agent_prompt.bind", "mutation", "An agent's system prompt was bound to a template-repo file."
    ),
    "agent_prompt.unbind": AuditEvent(
        "agent_prompt.unbind", "mutation", "An agent's system-prompt git binding was removed."
    ),
```

In `src/audit_posture.py`, beside the existing `/api/admin/prompts/*` rows:

```python
    "PUT /api/admin/agents/{agent_id}/prompt-binding": "agent_prompt.bind",
    "DELETE /api/admin/agents/{agent_id}/prompt-binding": "agent_prompt.unbind",
```

and in the read-posture map:

```python
    "GET /api/admin/agents/{agent_id}/prompt-binding": "exempt:ui_support",
```

- [ ] **Step 5: Run the tests to verify they pass**

Run: `.venv/bin/pytest tests/test_agent_prompt_binding_api.py tests/db_pg/test_agent_prompt_bindings_pg.py -v`
Expected: all pass

- [ ] **Step 6: Run the audit + route guards**

Run: `.venv/bin/pytest tests/test_audit_catalog.py tests/test_audit_route_posture.py tests/test_audit_read_posture.py -q`
Expected: pass. A failure names the undeclared action or route.

- [ ] **Step 7: Commit**

```bash
git add app/api/prompts.py src/audit_events.py src/audit_posture.py tests/test_agent_prompt_binding_api.py tests/db_pg/test_agent_prompt_bindings_pg.py
git commit -m "feat(agents): admin routes to bind an agent prompt to a template-repo file"
```

---

### Task 4: Editor lockout on a bound agent

**Files:**
- Modify: `app/api/agents_admin.py` (update path, after the `instructions` alias at ~661)
- Test: `tests/test_agent_prompt_binding_api.py` (append a `TestLockout` class)

**Interfaces:**
- Consumes: `agent_prompt_bindings_repo()` (Task 1).
- Produces: `409 {"code": "source_owned", ...}` on a `system_prompt` / `instructions` write to a git-bound agent.

- [ ] **Step 1: Write the failing test**

Append to `tests/test_agent_prompt_binding_api.py`:

There is **no** `make_agent` fixture in this repo — agent tests create one
through the API (`tests/test_agent_scope_write_gate.py:84` is the idiom).
Add this helper at module scope in the test file:

```python
def _create_agent(seeded_app, slug: str, *, system_prompt: str = "original") -> dict:
    resp = seeded_app["client"].post(
        "/api/v1/agents",
        json={"name": slug, "slug": slug, "system_prompt": system_prompt},
        headers=_auth(seeded_app["analyst_token"]),
    )
    assert resp.status_code == 201, resp.text
    return resp.json()
```

```python
class TestLockout:
    """A git-bound prompt is repo-owned: the owner's own update route
    refuses to write it, while every other field stays editable."""

    def _bind(self, monkeypatch, agent_id, git_path="agents/a.md"):
        import app.api.agents_admin as admin

        monkeypatch.setattr(
            admin,
            "_prompt_binding_git_path",
            lambda aid: git_path if aid == agent_id else None,
        )

    def test_prompt_write_on_bound_agent_409s(self, seeded_app, monkeypatch):
        agent = _create_agent(seeded_app, "lockout-1")
        self._bind(monkeypatch, agent["id"])
        resp = seeded_app["client"].put(
            f"/api/v1/agents/{agent['id']}",
            json={"instructions": "rewritten"},
            headers=_auth(seeded_app["analyst_token"]),
        )
        assert resp.status_code == 409
        assert resp.json()["detail"]["code"] == "source_owned"
        assert "agents/a.md" in resp.json()["detail"]["message"]

    def test_system_prompt_field_is_refused_too(self, seeded_app, monkeypatch):
        """`instructions` and `system_prompt` are two names for one column —
        the lockout must not be bypassable by choosing the other name."""
        agent = _create_agent(seeded_app, "lockout-2")
        self._bind(monkeypatch, agent["id"])
        resp = seeded_app["client"].put(
            f"/api/v1/agents/{agent['id']}",
            json={"system_prompt": "rewritten"},
            headers=_auth(seeded_app["analyst_token"]),
        )
        assert resp.status_code == 409

    def test_other_fields_stay_editable_on_a_bound_agent(self, seeded_app, monkeypatch):
        agent = _create_agent(seeded_app, "lockout-3")
        self._bind(monkeypatch, agent["id"])
        resp = seeded_app["client"].put(
            f"/api/v1/agents/{agent['id']}",
            json={"description": "still editable"},
            headers=_auth(seeded_app["analyst_token"]),
        )
        assert resp.status_code == 200

    def test_prompt_write_on_an_unbound_agent_succeeds(self, seeded_app, monkeypatch):
        agent = _create_agent(seeded_app, "lockout-4")
        self._bind(monkeypatch, "some-other-agent")
        resp = seeded_app["client"].put(
            f"/api/v1/agents/{agent['id']}",
            json={"instructions": "rewritten"},
            headers=_auth(seeded_app["analyst_token"]),
        )
        assert resp.status_code == 200
```

If no `make_agent` fixture exists in this suite, create the agent through `POST /api/v1/agents` in a local helper rather than inventing a fixture — check `tests/test_agents_api.py` for the idiom already in use and follow it.

- [ ] **Step 2: Run the test to verify it fails**

Run: `.venv/bin/pytest tests/test_agent_prompt_binding_api.py::TestLockout -v`
Expected: FAIL — the update returns 200 where 409 is expected.

- [ ] **Step 3: Add the lockout**

In `app/api/agents_admin.py`, add the helper near `_err`:

```python
def _prompt_binding_git_path(agent_id: str) -> str | None:
    """Repo path this agent's prompt is bound to, or None when unbound.

    Swallows `RequiresPostgresBackend`: a DuckDB-backed instance has no
    bindings at all, so nothing is ever locked there.
    """
    from src.repositories import RequiresPostgresBackend, agent_prompt_bindings_repo

    try:
        meta = agent_prompt_bindings_repo().get(agent_id)
    except RequiresPostgresBackend:
        return None
    except Exception:
        logger.exception("agent %s: prompt-binding lookup failed", agent_id)
        return None
    if (meta.get("source_mode") or "editor") != "git":
        return None
    return meta.get("git_path")
```

Then in `update_agent`, immediately after the `instructions` → `system_prompt` aliasing block (the three lines ending `updates["system_prompt"] = supplied["instructions"]`), insert:

```python
    # A git-bound prompt is owned by the template repo (2026-09-21
    # git-bound-agent-prompts design). Checked AFTER the `instructions`
    # alias is folded in, so both spellings of the field are covered by one
    # guard. Only the prompt is locked — every other field stays editable.
    if "system_prompt" in updates:
        bound_path = _prompt_binding_git_path(agent_id)
        if bound_path:
            raise _err(
                409,
                "source_owned",
                f"this agent's prompt is bound to {bound_path} in the template repo; "
                "edit it there, or ask an admin to unbind it",
            )
```

- [ ] **Step 4: Run the tests to verify they pass**

Run: `.venv/bin/pytest tests/test_agent_prompt_binding_api.py -v`
Expected: all pass

- [ ] **Step 5: Run the impacted lane**

Run: `.venv/bin/pytest tests/ connectors/ --lane impacted --tb=short -n auto -q`
Expected: pass — especially the existing agent update tests, which must be unaffected for unbound agents.

- [ ] **Step 6: Commit**

```bash
git add app/api/agents_admin.py tests/test_agent_prompt_binding_api.py
git commit -m "feat(agents): refuse a prompt edit on a git-bound agent (409 source_owned)"
```

---

### Task 5: Drift probe and delete cleanup

**Files:**
- Modify: `app/api/initial_workspace.py` (the divergence probe, ~592-607)
- Modify: `app/api/agents_admin.py` (`_cascade_delete_agent_resources`, ~805)
- Test: `tests/test_agent_prompt_binding_api.py` (append `TestSyncDrift`, `TestDeleteCleanup`)

**Interfaces:**
- Consumes: `agent_prompt_bindings_repo().list_bound()` and `.unbind()` (Task 1).
- Produces: bound agents appear in the existing `diverged_prompts` list as `"agent:<agent_id>"`; a deleted agent leaves no binding row.

- [ ] **Step 1: Write the failing test**

Append to `tests/test_agent_prompt_binding_api.py`:

```python
class TestSyncDrift:
    def test_a_moved_agent_file_is_reported_as_diverged(self, monkeypatch):
        """The probe must name the agent whose bound file moved."""
        import app.api.initial_workspace as iw_api

        monkeypatch.setattr(
            iw_api,
            "_bound_agent_prompts",
            lambda: [{"agent_id": "a1", "git_path": "agents/a.md", "base_sha": "old"}],
        )
        monkeypatch.setattr(iw_api, "blob_sha", lambda path: "new", raising=False)

        assert "agent:a1" in iw_api._compute_diverged_prompts()

    def test_an_unmoved_agent_file_is_not_reported(self, monkeypatch):
        import app.api.initial_workspace as iw_api

        monkeypatch.setattr(
            iw_api,
            "_bound_agent_prompts",
            lambda: [{"agent_id": "a1", "git_path": "agents/a.md", "base_sha": "same"}],
        )
        monkeypatch.setattr(iw_api, "blob_sha", lambda path: "same", raising=False)

        assert "agent:a1" not in iw_api._compute_diverged_prompts()

    def test_a_binding_lookup_failure_never_blocks_the_sync(self, monkeypatch):
        """Enumerating bindings is a query; the two fixed repo reads were
        not. The probe's best-effort contract has to survive that."""
        import app.api.initial_workspace as iw_api

        def _boom():
            raise RuntimeError("database is down")

        monkeypatch.setattr(iw_api, "_bound_agent_prompts", _boom)
        assert iw_api._compute_diverged_prompts() == []


class TestDeleteCleanup:
    def test_deleting_an_agent_removes_its_binding(self, seeded_app, monkeypatch):
        calls = []
        import app.api.agents_admin as admin

        monkeypatch.setattr(admin, "_unbind_agent_prompt", lambda aid: calls.append(aid))
        agent = _create_agent(seeded_app, "delete-me")
        seeded_app["client"].delete(
            f"/api/v1/agents/{agent['id']}", headers=_auth(seeded_app["analyst_token"])
        )
        assert calls == [agent["id"]]
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `.venv/bin/pytest tests/test_agent_prompt_binding_api.py::TestSyncDrift tests/test_agent_prompt_binding_api.py::TestDeleteCleanup -v`
Expected: FAIL — `_compute_diverged_prompts` and `_unbind_agent_prompt` do not exist.

- [ ] **Step 3: Extract and extend the drift probe**

In `app/api/initial_workspace.py`, lift the inline probe (lines ~592-607) into a named function so it is testable, and extend it with agent bindings:

```python
def _bound_agent_prompts() -> list[dict]:
    """Indirection point for tests; also keeps the repo import local."""
    from src.repositories import agent_prompt_bindings_repo

    return agent_prompt_bindings_repo().list_bound()


def _compute_diverged_prompts() -> list[str]:
    """Which bound prompts the incoming commit moved.

    Git-mode prompts re-read the repo file live, so what they SERVE is never
    stale — but their stored base_sha baseline drifts, and the operator wants
    to know the bound file moved under them.

    Best-effort in TWO independent blocks: enumerating agent bindings is a
    database query where the two fixed repo reads were not, so a bindings
    outage must not cost the operator the fixed-prompt report — nor block
    the sync, which is what the callers rely on.
    """
    from src.repositories import claude_md_template_repo, welcome_template_repo

    diverged: list[str] = []

    try:
        for kind, repo in (
            ("install", welcome_template_repo()),
            ("workspace", claude_md_template_repo()),
        ):
            m = repo.get_meta()
            gp = m.get("git_path")
            if m.get("source_mode") == "git" and gp:
                if blob_sha(gp) != m.get("base_sha"):
                    diverged.append(kind)
    except Exception:
        logger.exception("initial-workspace: divergence probe (managed prompts) failed")

    try:
        for row in _bound_agent_prompts():
            if blob_sha(row["git_path"]) != row.get("base_sha"):
                diverged.append(f"agent:{row['agent_id']}")
    except Exception:
        logger.exception("initial-workspace: divergence probe (agent prompts) failed")

    return diverged
```

Replace the inline block at the call site with:

```python
    diverged_prompts = _compute_diverged_prompts()
```

`blob_sha` must be module-scope for the tests above to monkeypatch it on `app.api.initial_workspace`. Today it is imported function-locally at line 594. `app/api/initial_workspace.py` already has a module-scope `from src.initial_workspace import (...)` block at line 43 — **add `blob_sha` to that block** and delete the function-local import, then drop the `from src.initial_workspace import blob_sha` line from `_compute_diverged_prompts` above (keep the `claude_md_template_repo` / `welcome_template_repo` import local, as it is today).

- [ ] **Step 4: Add the delete cleanup**

In `app/api/agents_admin.py`, add beside the other cascade helpers:

```python
def _unbind_agent_prompt(agent_id: str) -> None:
    """Drop a deleted agent's prompt binding.

    `instance_templates.key` has no foreign key to `agents`, so nothing
    reaps this row on its own. An orphan is inert — only a live agent's
    render path resolves a binding — so this is hygiene, and best-effort
    like the rest of the cascade.
    """
    from src.repositories import RequiresPostgresBackend, agent_prompt_bindings_repo

    try:
        agent_prompt_bindings_repo().unbind(agent_id, updated_by="system:agent-delete")
    except RequiresPostgresBackend:
        return
    except Exception:
        logger.exception("agent %s: prompt-binding cleanup failed", agent_id)
```

and call it inside `_cascade_delete_agent_resources(agent_id)`:

```python
    _unbind_agent_prompt(agent_id)
```

- [ ] **Step 5: Run the tests to verify they pass**

Run: `.venv/bin/pytest tests/test_agent_prompt_binding_api.py -v`
Expected: all pass

- [ ] **Step 6: Run the impacted lane**

Run: `.venv/bin/pytest tests/ connectors/ --lane impacted --tb=short -n auto -q`
Expected: pass — the existing initial-workspace sync tests must still pass, since the probe was refactored, not just extended.

- [ ] **Step 7: Commit**

```bash
git add app/api/initial_workspace.py app/api/agents_admin.py tests/test_agent_prompt_binding_api.py
git commit -m "feat(agents): report bound-agent drift on IWT sync; clean bindings on delete"
```

---

### Task 6: Documentation and changelog

**Files:**
- Modify: `docs/initial-workspace-override.md`
- Create: `changelog.d/git-bound-agent-prompts.md`

- [ ] **Step 1: Document the `agents/` directory**

In `docs/initial-workspace-override.md`, after the section describing what `workspace/` ships, add:

```markdown
## `agents/` — agent system prompts

An admin can bind an agent profile's system prompt to a file in this repo,
the same way the `workspace` and `install` prompts bind. Put the prompt in
a plain markdown file:

```
agents/
  revenue-analyst.md
  support-triage.md
```

`agents/` sits **outside** `workspace/`, so like `install-prompt/` its
contents never reach an analyst workspace — only the server reads them.

Bind it from the admin API:

```
PUT /api/admin/agents/{agent_id}/prompt-binding
{"git_path": "agents/revenue-analyst.md"}
```

While an agent is bound its prompt is read from this repo on every spawn,
and its owner cannot edit the prompt through `/api/v1/agents` — that write
returns `409 source_owned` naming the bound path. Every other field on the
agent stays editable. `DELETE` on the same route returns the agent to
editor mode.

If the bound file is deleted from the repo, the agent falls back to its
last stored prompt and the server logs a warning; it is never spawned
without a persona. After a sync, a bound file whose content changed is
reported as `agent:<agent_id>` in the sync response's `diverged_prompts`.

Requires the Postgres app-state backend. On a DuckDB-backed instance the
binding routes answer `501` and agents use their stored prompts.
```

- [ ] **Step 2: Add the changelog fragment**

Create `changelog.d/git-bound-agent-prompts.md`:

```markdown
### Added

- Agent system prompts can be bound to a file in the instance's Initial Workspace Template repo, so they are edited and reviewed in Git rather than only in the `/agents` builder. While bound, the prompt is read from the repo on every spawn and the agent's owner gets `409 source_owned` on a prompt edit; other fields stay editable. Bind with `PUT /api/admin/agents/{agent_id}/prompt-binding`, unbind with `DELETE`. Requires the Postgres app-state backend.
```

- [ ] **Step 3: Verify the docs guards**

Run: `python3 scripts/verify_syncmap.py && .venv/bin/pytest tests/test_changelog_integrity.py tests/test_document_links.py -q`
Expected: pass

- [ ] **Step 4: Commit**

```bash
git add docs/initial-workspace-override.md changelog.d/git-bound-agent-prompts.md
git commit -m "docs(agents): document git-bound agent prompts"
```

---

## Final verification

- [ ] `source .venv/bin/activate`
- [ ] `python3 scripts/verify_syncmap.py`
- [ ] `.venv/bin/pytest tests/ connectors/ --lane fast --tb=short -n auto -q`
- [ ] `/agnes-review` on the accumulated diff
- [ ] Push and open a PR that closes [#2682](https://github.com/keboola/agnes-the-ai-analyst/issues/2682); make it ready (not draft) and arm auto-merge

## Out of scope

Tracked in #2682 as related work, deliberately not in this plan:

1. Binding the `workspace` / `install` prompts — already supported; a config task, not code.
2. Making `facts-extraction` git-bindable.
3. Git-driving the server-config overlay via CI calling `agnes admin config apply`.

Also deferred, from the spec's open question: having the bind-git **picker
suggest** `agents/<slug>.md` the way `PROMPT_SEED_PATHS` supplies
`suggested[kind]` for the other two prompts. `PUT` accepts any path that
resolves in the `iwt` tier and that stays true either way — a suggestion is
UI affordance, not contract, and it is cheaper to add once the API exists
and a real repo layout has settled.
