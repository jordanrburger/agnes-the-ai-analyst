"""MCP output-budget disclosure for the fact-graph tools (`graph_edges`,
`graph_neighbors`, `graph_claims`) — measured on a production instance
(2026-09): a well-connected node's edges/claims/quotes routinely blew the
agent sandbox's tool output cap even WITH an explicit `limit` — `limit`
bounds COUNT, not serialized SIZE.

Mirrors the fixtures in `tests/db_pg/test_graph_mcp_pg.py` (pg_env / repo /
mcp_call) — PG-only, no DuckDB half to parametrize against (`graph_pg.py`
has no DuckDB sibling, A3 ratchet).
"""

from __future__ import annotations

import asyncio
import uuid
from pathlib import Path

import pytest

pytest.importorskip("mcp", reason="mcp package not installed")

REPO_ROOT = Path(__file__).resolve().parents[2]
CORPUS_A = "col_budget_a"


@pytest.fixture
def pg_env(tmp_path, monkeypatch, pg_engine_at_head):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("AGNES_DB_URL", str(pg_engine_at_head.url))
    monkeypatch.setenv("AGNES_GRAPH_ENABLED", "1")
    monkeypatch.setenv("JWT_SECRET_KEY", "test-secret-key-minimum-32-characters!!")
    from src import db_pg

    db_pg.dispose()
    db_pg.get_engine()

    from tests.db_pg._parity_sweep_util import _seed_pg_system_groups

    _seed_pg_system_groups(pg_engine_at_head)
    return pg_engine_at_head


@pytest.fixture
def repo(pg_env):
    from src import db_pg
    from src.repositories.graph_pg import GraphPgRepository

    return GraphPgRepository(db_pg.get_engine())


@pytest.fixture
def mcp_call(pg_env):
    import app.api.mcp_http as mcp_mod

    def call(name: str, token: str, **kwargs):
        tok = mcp_mod._current_token.set(token)
        try:
            fn = getattr(mcp_mod, name)
            return asyncio.run(fn(**kwargs))
        finally:
            mcp_mod._current_token.reset(tok)

    return call


def _seed_collection(*, collection_id: str, created_by: str) -> str:
    import sqlalchemy as sa

    from src.db_pg import get_engine

    with get_engine().begin() as conn:
        conn.execute(
            sa.text("INSERT INTO file_corpora (id, slug, name, created_by) VALUES (:id, :slug, :name, :by)"),
            {"id": collection_id, "slug": collection_id, "name": collection_id, "by": created_by},
        )
    return collection_id


def _seed_corpus_file(*, corpus_id: str, file_id: str) -> None:
    import sqlalchemy as sa

    from src.db_pg import get_engine

    with get_engine().begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO corpus_files (id, corpus_id, filename, sha256) "
                "VALUES (:id, :corpus_id, :filename, :sha256)"
            ),
            {"id": file_id, "corpus_id": corpus_id, "filename": f"{file_id}.md", "sha256": "sha1"},
        )


def _make_owner_with_grant(collection_id: str) -> tuple[str, str]:
    from src.repositories import resource_grants_repo, user_group_members_repo, user_groups_repo, users_repo

    tag = uuid.uuid4().hex[:8]
    user_id, email = f"facts_budget_owner_{tag}", f"facts_budget_owner_{tag}@test.com"
    users_repo().create(id=user_id, email=email, name="Owner")
    grp = user_groups_repo().create(name=f"facts-budget-grp-{tag}", description="test", created_by="test-fixture")
    user_group_members_repo().add_member(user_id, grp["id"], source="admin", added_by="test-fixture")
    resource_grants_repo().create(grp["id"], "collection", collection_id, "test-fixture", "required")
    return user_id, email


def _token(owner_id: str, owner_email: str) -> str:
    from app.auth.jwt import create_access_token

    return create_access_token(user_id=owner_id, email=owner_email)


def _seed_many_edges(repo, *, n: int, quote_len: int = 0) -> str:
    """One collection, ``n`` distinct ``knows`` edges between fresh fact
    pairs, each backed by a readable claim — optionally a long one, to make
    ``include_claims=1`` blow the output budget on its own."""
    owner_id, owner_email = _make_owner_with_grant(CORPUS_A)
    _seed_collection(collection_id=CORPUS_A, created_by=owner_id)
    _seed_corpus_file(corpus_id=CORPUS_A, file_id="cf_budget_a")

    for i in range(n):
        src = repo.create_node(type="person")
        dst = repo.create_node(type="person")
        edge_id = repo.create_edge(src=src, type="knows", dst=dst)
        repo.add_claim(
            edge_id=edge_id,
            corpus_file_id="cf_budget_a",
            corpus_id=CORPUS_A,
            file_sha256="sha1",
            quote=f"edge {i} connects them.",
        )
        if quote_len:
            repo.add_claim(
                edge_id=edge_id,
                corpus_file_id="cf_budget_a",
                corpus_id=CORPUS_A,
                file_sha256="sha1",
                quote=("Evidence text for this relationship. " * 200)[:quote_len],
            )
    return _token(owner_id, owner_email)


class TestFactEdgesOutputBudget:
    def test_oversized_result_is_compacted_with_disclosure(self, repo, mcp_call, monkeypatch):
        from src.mcp_tooling import DEFAULT_SEARCH_MAX_CHARS, wire_size

        token = _seed_many_edges(repo, n=80, quote_len=1_800)

        # Confirm the fixture actually reproduces an oversized result — the
        # tool compacts by DEFAULT (`AGNES_MCP_SEARCH_MAX_CHARS` unset still
        # applies DEFAULT_SEARCH_MAX_CHARS), so measure the raw size with
        # compaction disabled first.
        monkeypatch.setenv("AGNES_MCP_SEARCH_MAX_CHARS", "0")
        raw = mcp_call("graph_edges", token, edge_type="knows", limit=80, include_claims=1)
        assert wire_size(raw) > DEFAULT_SEARCH_MAX_CHARS
        assert "output" not in raw["truncated"] or raw["truncated"].get("output") is not True

        monkeypatch.setenv("AGNES_MCP_SEARCH_MAX_CHARS", str(DEFAULT_SEARCH_MAX_CHARS))
        out = mcp_call("graph_edges", token, edge_type="knows", limit=80, include_claims=1)
        assert wire_size(out) <= DEFAULT_SEARCH_MAX_CHARS
        assert out["truncated"]["output"] is True
        assert "truncated_note" in out
        # The pre-existing structured flags are never replaced by a bare bool.
        assert out["truncated"]["result"] is False

    def test_nodes_never_dangle_after_edges_are_dropped(self, repo, mcp_call, monkeypatch):
        token = _seed_many_edges(repo, n=100, quote_len=2_500)
        monkeypatch.setenv("AGNES_MCP_SEARCH_MAX_CHARS", "4000")
        out = mcp_call("graph_edges", token, edge_type="knows", limit=100, include_claims=1)
        referenced = {e["src"] for e in out["edges"]} | {e["dst"] for e in out["edges"]}
        assert {n["id"] for n in out["nodes"]} == referenced

    def test_small_result_is_untouched(self, repo, mcp_call):
        token = _seed_many_edges(repo, n=1)
        out = mcp_call("graph_edges", token, edge_type="knows", limit=10)
        assert "output" not in out["truncated"] or out["truncated"].get("output") is not True


class TestFactNeighborsOutputBudget:
    def test_oversized_traversal_is_compacted_with_disclosure(self, repo, mcp_call, monkeypatch):
        """`graph_neighbors` fans out from ONE root, so seed a hub connected
        to many distinct people, each edge carrying a long inline claim."""
        owner_id, owner_email = _make_owner_with_grant(CORPUS_A)
        _seed_collection(collection_id=CORPUS_A, created_by=owner_id)
        _seed_corpus_file(corpus_id=CORPUS_A, file_id="cf_budget_a")
        token = _token(owner_id, owner_email)

        hub = repo.create_node(type="person")
        repo.add_claim(fact_id=hub, corpus_file_id="cf_budget_a", corpus_id=CORPUS_A, file_sha256="sha1", quote="hub.")
        for i in range(80):
            leaf = repo.create_node(type="person")
            repo.add_claim(
                fact_id=leaf, corpus_file_id="cf_budget_a", corpus_id=CORPUS_A, file_sha256="sha1", quote=f"leaf {i}."
            )
            edge_id = repo.create_edge(src=hub, type="knows", dst=leaf)
            repo.add_claim(
                edge_id=edge_id,
                corpus_file_id="cf_budget_a",
                corpus_id=CORPUS_A,
                file_sha256="sha1",
                quote=("Evidence text for this relationship. " * 200)[:1_800],
            )

        from src.mcp_tooling import DEFAULT_SEARCH_MAX_CHARS, wire_size

        monkeypatch.setenv("AGNES_MCP_SEARCH_MAX_CHARS", str(DEFAULT_SEARCH_MAX_CHARS))
        out = mcp_call("graph_neighbors", token, subject_id=hub, limit=500, fanout=100, include_claims=1)
        assert wire_size(out) <= DEFAULT_SEARCH_MAX_CHARS
        assert out["truncated"]["output"] is True
        assert isinstance(out["truncated"], dict)
        assert "depth" in out["truncated"] and "fanout" in out["truncated"]

    def test_root_survives_when_output_budget_drops_every_edge(self, repo, mcp_call, monkeypatch):
        """A budget small enough that EVERY edge gets dropped for size must
        still return the queried root as its own node — `neighbors()`
        always seeds `nodes` with the root, and deriving kept nodes purely
        from surviving edge endpoints would drop it once no edge survives
        (the caller asked about exactly this fact and got an empty graph
        back — Devin review on #2426)."""
        owner_id, owner_email = _make_owner_with_grant(CORPUS_A)
        _seed_collection(collection_id=CORPUS_A, created_by=owner_id)
        _seed_corpus_file(corpus_id=CORPUS_A, file_id="cf_budget_a")
        token = _token(owner_id, owner_email)

        hub = repo.create_node(type="person")
        repo.add_claim(fact_id=hub, corpus_file_id="cf_budget_a", corpus_id=CORPUS_A, file_sha256="sha1", quote="hub.")
        for i in range(20):
            leaf = repo.create_node(type="person")
            repo.add_claim(
                fact_id=leaf, corpus_file_id="cf_budget_a", corpus_id=CORPUS_A, file_sha256="sha1", quote=f"leaf {i}."
            )
            edge_id = repo.create_edge(src=hub, type="knows", dst=leaf)
            repo.add_claim(
                edge_id=edge_id,
                corpus_file_id="cf_budget_a",
                corpus_id=CORPUS_A,
                file_sha256="sha1",
                quote=("Evidence text for this relationship. " * 200)[:1_800],
            )

        monkeypatch.setenv("AGNES_MCP_SEARCH_MAX_CHARS", "300")
        out = mcp_call("graph_neighbors", token, subject_id=hub, limit=500, fanout=100, include_claims=1)
        assert out["edges"] == []
        assert [n["id"] for n in out["nodes"]] == [hub]


class TestFactClaimsOutputBudget:
    def test_oversized_claims_are_shortened_then_dropped_with_disclosure(self, repo, mcp_call, monkeypatch):
        from src.mcp_tooling import DEFAULT_SEARCH_MAX_CHARS, wire_size

        owner_id, owner_email = _make_owner_with_grant(CORPUS_A)
        _seed_collection(collection_id=CORPUS_A, created_by=owner_id)
        _seed_corpus_file(corpus_id=CORPUS_A, file_id="cf_budget_a")
        token = _token(owner_id, owner_email)

        subject = repo.create_node(type="engagement")
        for i in range(120):
            repo.add_claim(
                fact_id=subject,
                corpus_file_id="cf_budget_a",
                corpus_id=CORPUS_A,
                file_sha256="sha1",
                quote=(f"claim {i}: " + "evidence text. " * 100),
            )

        monkeypatch.setenv("AGNES_MCP_SEARCH_MAX_CHARS", str(DEFAULT_SEARCH_MAX_CHARS))
        out = mcp_call("graph_claims", token, subject_id=subject, limit=120)
        assert wire_size(out) <= DEFAULT_SEARCH_MAX_CHARS
        assert out["truncated"] is True
        assert "limit=" in out["truncated_note"]

    def test_small_result_is_untouched(self, repo, mcp_call):
        owner_id, owner_email = _make_owner_with_grant(CORPUS_A)
        _seed_collection(collection_id=CORPUS_A, created_by=owner_id)
        _seed_corpus_file(corpus_id=CORPUS_A, file_id="cf_budget_a")
        token = _token(owner_id, owner_email)
        subject = repo.create_node(type="engagement")
        repo.add_claim(fact_id=subject, corpus_file_id="cf_budget_a", corpus_id=CORPUS_A, file_sha256="sha1", quote="x")

        out = mcp_call("graph_claims", token, subject_id=subject)
        assert "truncated" not in out


def test_graph_aggregate_number_survives_the_limit(repo, mcp_call, monkeypatch):
    from src.mcp_tooling import DEFAULT_SEARCH_MAX_CHARS, wire_size
    from src.sharepoint_access import graph_aggregate

    monkeypatch.setattr(graph_aggregate, "enabled", lambda: True)
    _seed_collection(collection_id=CORPUS_A, created_by="seed")
    _seed_corpus_file(corpus_id=CORPUS_A, file_id="cf_budget")
    owner_id, owner_email = _make_owner_with_grant(CORPUS_A)
    for index in range(100):
        node_id = repo.create_node(type="client")
        repo.add_alias(
            fact_id=node_id, type="client", natural_key=f"client:{index:03d}-{'x' * 400}", corpus_id=CORPUS_A
        )
        repo.add_claim(
            fact_id=node_id,
            corpus_file_id="cf_budget",
            corpus_id=CORPUS_A,
            file_sha256="sha1",
            quote=f"quote {index}",
            attrs={"revenue": index, "industry": f"industry-{index}-{'y' * 300}"},
        )
    token = _token(owner_id, owner_email)

    seen = []
    after = None
    while True:
        answer = mcp_call("graph_aggregate", token, metric="sum", type="client", attribute="revenue", rows_after=after)
        assert wire_size(answer) <= DEFAULT_SEARCH_MAX_CHARS
        assert (answer["value"], answer["counted"], answer["conflicted"]) == (4950, 100, 0)
        assert answer["exact_over"] == "caller_readable"
        assert answer["untrusted"] is True
        seen.extend(row["id"] for row in answer["rows"])
        if not answer["rows_truncated"]:
            break
        assert answer["rows"], "a page must make progress"
        after = answer["next_rows_after"]
    assert len(seen) == len(set(seen)) == 100

    grouped = mcp_call(
        "graph_aggregate", token, metric="count", type="client", group_by={"attribute": "industry"}, limit=100
    )
    assert wire_size(grouped) <= DEFAULT_SEARCH_MAX_CHARS
    assert (grouped["value"], grouped["group_count"]) == (100, 100)
    assert grouped["groups_truncated"] is True and grouped["next_groups_after"]
    assert grouped["groups"][0]["group"].startswith("<<<") or "UNTRUSTED" in grouped["groups"][0]["group"]


def test_graph_aggregate_says_up_front_when_a_list_is_too_long_to_read_here():
    from src.mcp_tooling import compact_aggregate_result

    rows = [{"id": f"f_{index}", "group": "g"} for index in range(50)]
    base = {"value": 11982, "counted": 11982, "rows_truncated": True, "next_rows_after": "x"}

    long_list = compact_aggregate_result({**base, "rows": rows}, next_step="next")
    assert "240 calls" in long_list["rows_note"]

    short_list = compact_aggregate_result({**base, "counted": 120, "rows": rows}, next_step="next")
    assert "rows_note" not in short_list


def test_a_first_page_full_of_groups_still_carries_a_row_and_its_cursor():
    from src.mcp_tooling import compact_aggregate_result
    from src.sharepoint_access.graph_aggregate import row_cursor

    rows = [{"id": f"f_{index:03d}", "group": f"g_{index}"} for index in range(50)]
    groups = [{"group": f"g_{index}-{'w' * 600}", "value": 1, "counted": 1} for index in range(200)]
    payload = {"value": 50, "counted": 50, "rows": rows, "rows_truncated": False, "groups": groups, "rows_after": None}

    page = compact_aggregate_result(payload, next_step="next", budget=20_000)

    assert page["rows"] == rows[:1]
    assert page["rows_truncated"] is True and page["next_rows_after"] == row_cursor(rows[0])
    assert page["groups_truncated"] is True and page["next_groups_after"]


def test_the_number_survives_the_limit_with_a_second_hop(repo, mcp_call, monkeypatch):
    from src.mcp_tooling import DEFAULT_SEARCH_MAX_CHARS, wire_size
    from src.sharepoint_access import graph_aggregate

    monkeypatch.setattr(graph_aggregate, "enabled", lambda: True)
    _seed_collection(collection_id=CORPUS_A, created_by="seed")
    _seed_corpus_file(corpus_id=CORPUS_A, file_id="cf_budget")
    owner_id, owner_email = _make_owner_with_grant(CORPUS_A)

    def claimed(**ids):
        repo.add_claim(corpus_file_id="cf_budget", corpus_id=CORPUS_A, file_sha256="sha1", quote="q", **ids)

    tool = repo.create_node(type="tool")
    claimed(fact_id=tool)
    industries = [repo.create_node(type="industry") for _ in range(3)]
    for industry in industries:
        claimed(fact_id=industry)
    for index in range(80):
        client = repo.create_node(type="client")
        repo.add_claim(
            fact_id=client,
            corpus_file_id="cf_budget",
            corpus_id=CORPUS_A,
            file_sha256="sha1",
            quote=f"quote {index}",
            attrs={"note": f"note-{index}-{'z' * 400}"},
        )
        claimed(edge_id=repo.create_edge(src=client, type="uses", dst=tool))
        if index % 10:
            claimed(edge_id=repo.create_edge(src=client, type="in_industry", dst=industries[index % 3]))
    token = _token(owner_id, owner_email)

    answer = mcp_call(
        "graph_aggregate",
        token,
        metric="count",
        edge_type="uses",
        dst_id=tool,
        of="src",
        via={"edge_type": "in_industry", "from": "src"},
        group_by={"node": "far"},
        row_attributes=["note"],
        limit=100,
    )
    assert wire_size(answer) <= DEFAULT_SEARCH_MAX_CHARS
    assert (answer["value"], answer["counted"], answer["no_via"], answer["groups_overlap"]) == (72, 72, 8, True)
    assert answer["rows_truncated"] is True and answer["next_rows_after"]
    assert "z" * 400 in answer["rows"][0]["attributes"]["note"]
    assert "UNTRUSTED" in answer["rows"][0]["attributes"]["note"] or answer["rows"][0]["attributes"]["note"].startswith(
        "<<<"
    )
