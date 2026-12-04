"""Cross-engine contract tests for the ``mcp_sources`` repository.

Parametrises over [DuckDB impl, Postgres impl]. The same calls go to
both; the same return shapes must come back. Any divergence is a bug in
whichever side is wrong.

Follows the pattern established in ``test_data_packages_contract.py``.
Closes the Devin Review follow-up on PR #474 (cross-engine contract
tests missing for the 3 new repository pairs landed by Cowork + MCP).
"""

from __future__ import annotations

from pathlib import Path

import pytest
from tests._system_db import migrated_system_db

REPO_ROOT = Path(__file__).resolve().parents[2]


# ---------------------------------------------------------------------------
# repo construction helpers — one per backend
# ---------------------------------------------------------------------------


def _make_duckdb_repo(tmp_path):
    # Route through `_open_duckdb` (rather than bare `duckdb.connect`) so
    # the session timezone is pinned to UTC — keeps `tests/db_pg/`'s
    # `test_no_bare_duckdb_connect_in_production_code` regression guard
    # green on new files. (The guard's allowlist intentionally only
    # covers tests that predate the `_open_duckdb` rollout; new ones
    # must funnel through the helper.)
    from src.repositories.mcp_sources import MCPSourceRepository

    conn = migrated_system_db(str(tmp_path / "duck.duckdb"))
    return MCPSourceRepository(conn), conn


def _make_pg_repo(pg_engine_at_head, monkeypatch):
    monkeypatch.setenv("AGNES_DB_URL", str(pg_engine_at_head.url))
    import src.db_pg as db_pg

    db_pg.dispose()
    db_pg.get_engine()

    from src.repositories.mcp_sources_pg import MCPSourcePgRepository

    return MCPSourcePgRepository(db_pg.get_engine()), None


@pytest.fixture(params=["duckdb", "pg"])
def repo(request, tmp_path, monkeypatch):
    """Yields an ``mcp_sources`` repo bound to either DuckDB or PG."""
    backend = request.param
    if backend == "duckdb":
        repo, conn = _make_duckdb_repo(tmp_path)
        yield repo
        if conn is not None:
            conn.close()
    else:
        pg_engine_at_head = request.getfixturevalue("pg_engine_at_head")
        repo, _ = _make_pg_repo(pg_engine_at_head, monkeypatch)
        yield repo


# ---------------------------------------------------------------------------
# contract tests — same calls, same answers from both engines
# ---------------------------------------------------------------------------


def test_upsert_then_get_returns_same_shape(repo):
    repo.upsert(
        id="s1",
        name="filesystem",
        transport="stdio",
        command="npx",
        args=["-y", "@modelcontextprotocol/server-filesystem", "/tmp"],
        enabled=True,
    )
    row = repo.get("s1")
    assert row is not None
    assert row["id"] == "s1"
    assert row["name"] == "filesystem"
    assert row["transport"] == "stdio"
    assert row["command"] == "npx"
    # args is JSON on the wire but the repo returns a list on both backends
    assert row["args"] == ["-y", "@modelcontextprotocol/server-filesystem", "/tmp"]
    assert row["enabled"] is True
    assert row["scope"] == "shared"


def test_update_changes_an_existing_row_and_never_creates_one(repo):
    fields = {"id": "s1", "name": "crm", "transport": "http", "url": "https://a.example.com/mcp"}

    assert repo.update(**fields) is False
    assert repo.get("s1") is None

    repo.upsert(**fields)
    assert repo.update(**{**fields, "url": "https://b.example.com/mcp", "enabled": False}) is True
    row = repo.get("s1")
    assert (row["url"], row["enabled"]) == ("https://b.example.com/mcp", False)

    assert repo.update(**fields, expected_updated_at=row["updated_at"]) is True
    assert repo.update(**fields, enabled=False, expected_updated_at=row["updated_at"]) is False
    assert repo.get("s1")["enabled"] is True


def test_env_round_trips_on_both_backends(repo):
    """Per-source non-secret env survives upsert→get as a dict on both engines."""
    repo.upsert(
        id="s1",
        name="crm",
        transport="stdio",
        command="crm-mcp",
        env={"CRM_API_URL": "https://x"},
        auth_secret_env="CRM_TOKEN",
    )
    row = repo.get("s1")
    assert row is not None
    # env is JSON on the wire but the repo returns a dict on both backends
    assert row["env"] == {"CRM_API_URL": "https://x"}


def test_env_omitted_is_null_for_backward_compat(repo):
    """Omitting env leaves it NULL/None (existing rows behave as before)."""
    repo.upsert(id="s1", name="legacy", transport="stdio", command="legacy-mcp")
    row = repo.get("s1")
    assert row is not None
    assert row.get("env") is None


def test_upsert_replaces_existing_row(repo):
    repo.upsert(id="s1", name="x", transport="http", url="https://a.example/mcp")
    repo.upsert(id="s1", name="x", transport="http", url="https://b.example/mcp", enabled=False)
    row = repo.get("s1")
    assert row is not None
    assert row["url"] == "https://b.example/mcp"
    assert row["enabled"] is False


def test_get_returns_none_for_missing_id(repo):
    assert repo.get("not-here") is None


def test_get_by_name_resolves_and_returns_none_when_missing(repo):
    repo.upsert(id="s1", name="weather", transport="stdio", command="weather-mcp")
    found = repo.get_by_name("weather")
    assert found is not None
    assert found["id"] == "s1"
    assert repo.get_by_name("does-not-exist") is None


def test_list_all_orders_and_filters_enabled_only(repo):
    repo.upsert(id="s1", name="a", transport="stdio", command="a-mcp", enabled=True)
    repo.upsert(id="s2", name="b", transport="stdio", command="b-mcp", enabled=False)
    repo.upsert(id="s3", name="c", transport="stdio", command="c-mcp", enabled=True)

    # Both backends must return the same set when enabled_only=False
    all_ids = {r["id"] for r in repo.list_all(enabled_only=False)}
    assert all_ids == {"s1", "s2", "s3"}

    # And the same filtered set when enabled_only=True
    enabled_ids = {r["id"] for r in repo.list_all(enabled_only=True)}
    assert enabled_ids == {"s1", "s3"}


def test_delete_removes_row(repo):
    repo.upsert(id="s1", name="x", transport="stdio", command="x-mcp")
    assert repo.get("s1") is not None
    repo.delete("s1")
    assert repo.get("s1") is None


def test_delete_missing_id_is_idempotent(repo):
    """Both backends must treat delete-of-nonexistent as a no-op (no raise)."""
    repo.delete("never-existed")
    # And a real row alongside it still works
    repo.upsert(id="s1", name="x", transport="stdio", command="x-mcp")
    repo.delete("s1")
    assert repo.get("s1") is None


@pytest.mark.parametrize(
    "kwargs",
    [
        pytest.param({"transport": "grpc", "command": "x"}, id="bad_transport"),
        pytest.param({"transport": "stdio", "command": "x", "scope": "weird-scope"}, id="bad_scope"),
        pytest.param({"transport": "stdio"}, id="stdio_no_command"),
        pytest.param({"transport": "http"}, id="http_no_url"),
        pytest.param(
            {"transport": "http", "url": "https://x.example/mcp", "auth_method": "oauth", "scope": "shared"},
            id="oauth_shared_scope",
        ),
        pytest.param(
            {"transport": "stdio", "command": "x-mcp", "auth_method": "oauth", "scope": "per_user"},
            id="oauth_stdio",
        ),
    ],
)
def test_invalid_upsert_is_rejected(repo, kwargs):
    with pytest.raises(ValueError):
        repo.upsert(id="s1", name="x", **kwargs)


def test_connect_hint_round_trips_on_both_backends(repo):
    repo.upsert(
        id="s1",
        name="crm",
        transport="stdio",
        command="crm-mcp",
        scope="per_user",
        connect_hint="Generate a token in Settings → API.",
    )
    row = repo.get("s1")
    assert row is not None
    assert row["connect_hint"] == "Generate a token in Settings → API."


def test_connect_hint_omitted_is_null_on_both_backends(repo):
    repo.upsert(id="s1", name="legacy", transport="stdio", command="legacy-mcp")
    row = repo.get("s1")
    assert row is not None
    assert row.get("connect_hint") is None


# ---------------------------------------------------------------------------
# auth_method='oauth' <-> scope='per_user' coupling (2026-07-30 spec §1)
# ---------------------------------------------------------------------------


def test_oauth_auth_method_accepted_with_http_and_per_user_scope(repo):
    repo.upsert(
        id="s1",
        name="x",
        transport="http",
        url="https://x.example/mcp",
        auth_method="oauth",
        scope="per_user",
    )
    row = repo.get("s1")
    assert row is not None
    assert row["auth_method"] == "oauth"
    assert row["scope"] == "per_user"


def test_oauth_auth_method_accepted_with_sse_and_per_user_scope(repo):
    repo.upsert(
        id="s1",
        name="x",
        transport="sse",
        url="https://x.example/mcp",
        auth_method="oauth",
        scope="per_user",
    )
    row = repo.get("s1")
    assert row is not None
    assert row["auth_method"] == "oauth"
    assert row["scope"] == "per_user"


@pytest.mark.parametrize("spelling", ["OAuth", "OAUTH", " oauth ", "OAuth "])
def test_oauth_coupling_guard_is_case_and_whitespace_insensitive(repo, spelling):
    """The repository is documented as the ONE enforcement point the per-user
    fail-closed paths rely on, but every consumer normalizes before comparing
    (`_require_oauth_source`, `enforce_per_user_credential`,
    `_resolve_http_headers_async`). A verbatim comparison here let an 'OAuth'
    row through with scope='shared' while the call seam still routed it down
    the OAuth branch — a shared-credential OAuth source with the safeguard
    silently off (Devin Review on #1124). Both backends must agree.
    """
    with pytest.raises(ValueError):
        repo.upsert(
            id="s_case",
            name="x",
            transport="http",
            url="https://x.example/mcp",
            auth_method=spelling,
            scope="shared",
        )
    with pytest.raises(ValueError):
        repo.upsert(
            id="s_case2",
            name="x",
            transport="stdio",
            command="x-mcp",
            auth_method=spelling,
            scope="per_user",
        )


def test_pg_display_name_kept_when_omitted_and_cleared_by_explicit_none(pg_engine_at_head, monkeypatch):
    repo, _ = _make_pg_repo(pg_engine_at_head, monkeypatch)
    repo.upsert(
        id="s_dn", name="keboola_crm", transport="http", url="https://x.example/mcp", display_name="Keboola CRM"
    )
    repo.upsert(id="s_dn", name="keboola_crm", transport="http", url="https://y.example/mcp")
    row = repo.get("s_dn")
    assert (row["name"], row["display_name"], row["url"]) == ("keboola_crm", "Keboola CRM", "https://y.example/mcp")
    repo.upsert(id="s_dn", name="keboola_crm", transport="http", url="https://y.example/mcp", display_name="CRM")
    assert repo.get("s_dn")["display_name"] == "CRM"
    repo.upsert(id="s_dn", name="keboola_crm", transport="http", url="https://y.example/mcp", display_name=None)
    assert repo.get("s_dn")["display_name"] is None
