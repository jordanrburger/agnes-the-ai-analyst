"""Cross-engine contract tests for the agent_artifacts repository."""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.db_pg._schema_replay import migrate_to_head

REPO_ROOT = Path(__file__).resolve().parents[2]


def _make_duckdb_repo(tmp_path):
    from src.db import _ensure_schema
    from src.duckdb_conn import _open_duckdb
    from src.repositories.agent_artifacts import AgentArtifactsRepository

    conn = _open_duckdb(str(tmp_path / "duck.duckdb"))
    _ensure_schema(conn)
    return AgentArtifactsRepository(conn), conn


def _make_pg_repo(pg_engine, monkeypatch):
    from alembic.config import Config

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = str(pg_engine.url)
    migrate_to_head(cfg)

    monkeypatch.setenv("AGNES_DB_URL", str(pg_engine.url))
    from src import db_pg

    db_pg.dispose()
    db_pg.get_engine()

    from src.repositories.agent_artifacts_pg import AgentArtifactsPgRepository

    return AgentArtifactsPgRepository(db_pg.get_engine()), None


@pytest.fixture(params=["duckdb", "pg"])
def repo(request, tmp_path, pg_engine, monkeypatch):
    if request.param == "duckdb":
        r, conn = _make_duckdb_repo(tmp_path)
        yield r
        conn.close()
    else:
        r, _ = _make_pg_repo(pg_engine, monkeypatch)
        yield r


def test_create_and_list_for_session(repo):
    repo.create(
        id="ar1",
        session_id="c1",
        agent_id="a1",
        owner_user_id="u1",
        filename="report.csv",
        object_key="artifacts/c1/report.csv",
        size_bytes=1234,
        content_type="text/csv",
        md5="abc",
    )
    rows = repo.list_for_session("c1")
    assert len(rows) == 1 and rows[0]["filename"] == "report.csv"
    assert repo.get("ar1")["object_key"] == "artifacts/c1/report.csv"


def test_get_missing_returns_none(repo):
    assert repo.get("missing") is None


def test_list_for_session_isolated_by_session(repo):
    repo.create(
        id="ar1",
        session_id="c1",
        agent_id="a1",
        owner_user_id="u1",
        filename="a.csv",
        object_key="artifacts/c1/a.csv",
        size_bytes=1,
        content_type="text/csv",
        md5="a",
    )
    repo.create(
        id="ar2",
        session_id="c2",
        agent_id="a1",
        owner_user_id="u1",
        filename="b.csv",
        object_key="artifacts/c2/b.csv",
        size_bytes=2,
        content_type="text/csv",
        md5="b",
    )
    rows = repo.list_for_session("c1")
    assert len(rows) == 1 and rows[0]["id"] == "ar1"


def test_list_for_agent_and_delete_for_agent(repo):
    repo.create(
        id="ar1",
        session_id="c1",
        agent_id="a1",
        owner_user_id="u1",
        filename="a.csv",
        object_key="agent-artifacts/c1/a.csv",
        size_bytes=1,
        content_type="text/csv",
        md5="a",
    )
    repo.create(
        id="ar2",
        session_id="c2",
        agent_id="a1",
        owner_user_id="u1",
        filename="b.csv",
        object_key="agent-artifacts/c2/b.csv",
        size_bytes=2,
        content_type="text/csv",
        md5="b",
    )
    repo.create(
        id="ar3",
        session_id="c3",
        agent_id="a2",
        owner_user_id="u1",
        filename="c.csv",
        object_key="agent-artifacts/c3/c.csv",
        size_bytes=3,
        content_type="text/csv",
        md5="c",
    )
    rows = repo.list_for_agent("a1")
    assert {r["id"] for r in rows} == {"ar1", "ar2"}

    repo.delete_for_agent("a1")
    assert repo.list_for_agent("a1") == []
    # a different agent's artifacts are untouched
    assert len(repo.list_for_agent("a2")) == 1


def test_delete_for_agent_with_no_rows_is_a_noop(repo):
    repo.delete_for_agent("no-such-agent")
    assert repo.list_for_agent("no-such-agent") == []


def test_create_allows_null_agent_id(repo):
    repo.create(
        id="ar1",
        session_id="c1",
        agent_id=None,
        owner_user_id="u1",
        filename="report.csv",
        object_key="artifacts/c1/report.csv",
        size_bytes=1234,
        content_type="text/csv",
        md5="abc",
    )
    row = repo.get("ar1")
    assert row["agent_id"] is None


def test_page_for_session_walks_the_keyset_on_both_backends(repo):
    """Devin review round 4: the listing route pages in the QUERY now, not by
    slicing a materialized list, so both backends must agree on the keyset —
    same order, same page boundaries, same `has_more`, and rows sharing a
    `created_at` (one harvest writes several at once) must not be skipped or
    repeated across pages."""
    for i in range(5):
        repo.create(
            id=f"ar{i}",
            session_id="c1",
            agent_id="a1",
            owner_user_id="u1",
            filename=f"f{i}.csv",
            object_key=f"artifacts/c1/f{i}.csv",
            size_bytes=i,
            content_type="text/csv",
            md5=f"m{i}",
        )
    repo.create(
        id="other",
        session_id="c2",
        agent_id="a1",
        owner_user_id="u1",
        filename="other.csv",
        object_key="artifacts/c2/other.csv",
        size_bytes=9,
        content_type="text/csv",
        md5="o",
    )

    expected = [r["id"] for r in repo.list_for_session("c1")]
    assert len(expected) == 5

    seen: list[str] = []
    after = None
    pages = 0
    while True:
        page, has_more = repo.page_for_session("c1", limit=2, after=after)
        assert len(page) <= 2, "the limit is not being applied by the query"
        seen.extend(r["id"] for r in page)
        pages += 1
        assert pages <= 10, "the keyset never terminated"
        if not has_more:
            break
        after = (page[-1]["created_at"], page[-1]["id"])

    assert seen == expected, "paging disagreed with the full listing's order"
    assert len(set(seen)) == 5

    # A key from a row that no longer exists still resumes correctly — the
    # keyset orders by the key itself, it does not look the row up.
    first_page, _ = repo.page_for_session("c1", limit=1)
    ghost_key = (first_page[0]["created_at"], first_page[0]["id"])
    resumed, _ = repo.page_for_session("c1", limit=10, after=ghost_key)
    assert [r["id"] for r in resumed] == expected[1:]


# ---------------------------------------------------------------------------
# turn_id — PG-only column on this frozen pre-A3 pair (migration
# 0180_agent_artifacts_turn_id): which chat turn produced the file, so a
# reload can re-attach a file chip to the message that produced it. Unlike
# `agent_schedules.response_format`, an unsupported value here is accepted
# and dropped rather than refused — a background harvest must not fail an
# otherwise-successful file save just because the active backend cannot
# record which turn made it.
# ---------------------------------------------------------------------------


def _is_duckdb(repo) -> bool:
    from src.repositories.agent_artifacts import AgentArtifactsRepository

    return isinstance(repo, AgentArtifactsRepository)


def test_create_with_turn_id_round_trips_on_pg_and_is_dropped_on_duckdb(repo):
    repo.create(
        id="ar1",
        session_id="c1",
        agent_id="a1",
        owner_user_id="u1",
        filename="report.csv",
        object_key="artifacts/c1/report.csv",
        size_bytes=1,
        content_type="text/csv",
        md5="abc",
        turn_id="t1",
    )
    row = repo.get("ar1")
    if _is_duckdb(repo):
        assert row.get("turn_id") is None
    else:
        assert row["turn_id"] == "t1"
    rows = repo.list_for_session("c1")
    assert rows[0].get("turn_id") == (None if _is_duckdb(repo) else "t1")


def test_create_without_turn_id_defaults_to_none_on_both_backends(repo):
    repo.create(
        id="ar1",
        session_id="c1",
        agent_id="a1",
        owner_user_id="u1",
        filename="report.csv",
        object_key="artifacts/c1/report.csv",
        size_bytes=1,
        content_type="text/csv",
        md5="abc",
    )
    assert repo.get("ar1").get("turn_id") is None


def test_page_for_session_is_isolated_by_session(repo):
    repo.create(
        id="ar1",
        session_id="c1",
        agent_id="a1",
        owner_user_id="u1",
        filename="a.csv",
        object_key="artifacts/c1/a.csv",
        size_bytes=1,
        content_type="text/csv",
        md5="a",
    )
    repo.create(
        id="ar2",
        session_id="c2",
        agent_id="a1",
        owner_user_id="u1",
        filename="b.csv",
        object_key="artifacts/c2/b.csv",
        size_bytes=2,
        content_type="text/csv",
        md5="b",
    )
    page, has_more = repo.page_for_session("c1", limit=10)
    assert [r["id"] for r in page] == ["ar1"]
    assert has_more is False
