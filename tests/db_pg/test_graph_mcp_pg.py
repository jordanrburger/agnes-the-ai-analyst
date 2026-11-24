"""MCP-surface RBAC parity for `graph_search`/`graph_neighbors`/`graph_claims`
(build order step 6 of
docs/superpowers/specs/2026-08-27-fact-graph-over-collections-design.md).

Verifies the plumbing ABOVE the repository — token -> `_graph_caller` ->
tool call -> `graph_repo()` — resolves a restricted `AgentPrincipal` the
SAME way the REST layer's `get_current_user` dependency would, and passes
it straight through without ever substituting the owner's full authority.
The repository itself already carries the full S5 acceptance test (spec
§15.1) directly against `GraphPgRepository` in
``tests/db_pg/test_graph_read_pg.py``; this file is S5, one hop further
out, through the MCP tool functions a real agent session actually calls.

PG-only, no DuckDB half to parametrize against (A3 ratchet, `graph_pg.py`
has no DuckDB sibling).
"""

from __future__ import annotations

import asyncio
import uuid
from pathlib import Path

import pytest

pytest.importorskip("mcp", reason="mcp package not installed")

REPO_ROOT = Path(__file__).resolve().parents[2]
CORPUS_A = "col_mcp_a"
CORPUS_B = "col_mcp_b"


@pytest.fixture
def pg_env(tmp_path, monkeypatch, pg_engine_at_head):
    """Alembic-upgraded Postgres wired as the active backend (mirrors
    ``tests/db_pg/test_graph_read_pg.py::pg_env``), with the `facts` flag on
    — the MCP tools call `require_graph_enabled()` themselves, same as the
    REST router-level dependency."""

    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("AGNES_DB_URL", str(pg_engine_at_head.url))
    monkeypatch.setenv("AGNES_GRAPH_ENABLED", "1")
    monkeypatch.setenv("JWT_SECRET_KEY", "test-secret-key-minimum-32-characters!!")
    import src.db_pg as db_pg

    db_pg.dispose()
    db_pg.get_engine()

    from tests.db_pg._parity_sweep_util import _seed_pg_system_groups

    _seed_pg_system_groups(pg_engine_at_head)
    return pg_engine_at_head


@pytest.fixture
def repo(pg_env):
    from src.repositories.graph_pg import GraphPgRepository

    import src.db_pg as db_pg

    return GraphPgRepository(db_pg.get_engine())


@pytest.fixture
def mcp_call(pg_env):
    """`(tool_name, token, **kwargs) -> result` — sets the SSE transport's
    per-request token contextvar and calls the tool function directly (no
    ASGITransport needed: these tools never self-call over HTTP)."""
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


def _seed_corpus_file(*, corpus_id: str, file_id: str, sha256: str = "sha1") -> None:
    import sqlalchemy as sa

    from src.db_pg import get_engine

    with get_engine().begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO corpus_files (id, corpus_id, filename, sha256) "
                "VALUES (:id, :corpus_id, :filename, :sha256)"
            ),
            {"id": file_id, "corpus_id": corpus_id, "filename": f"{file_id}.md", "sha256": sha256},
        )


def _make_owner_with_grants(collection_ids) -> "tuple[str, str]":
    """Owner user granted EVERY collection via a group — the ceiling the
    agent's OWN scope must narrow below (the owner is not restricted)."""
    from src.repositories import resource_grants_repo, user_group_members_repo, user_groups_repo, users_repo

    tag = uuid.uuid4().hex[:8]
    user_id, email = f"facts_mcp_owner_{tag}", f"facts_mcp_owner_{tag}@test.com"
    users_repo().create(id=user_id, email=email, name="Owner")
    grp = user_groups_repo().create(name=f"facts-mcp-grp-{tag}", description="test", created_by="test-fixture")
    user_group_members_repo().add_member(user_id, grp["id"], source="admin", added_by="test-fixture")
    for cid in collection_ids:
        resource_grants_repo().create(grp["id"], "collection", cid, "test-fixture", "required")
    return user_id, email


def _agent_session_token(owner_user_id: str, owner_email: str, *, scope) -> str:
    """Mint a real, resolvable `agent_session` JWT — mirrors
    `tests/test_agent_scope_mcp.py::_agent_session_token`, narrowed on
    `tables_mode` (the axis `collection` scoping lives under — see
    `TABLES_MODE_EXTRA_TYPES` in `src/agent_scope_intersection.py`)."""
    from app.auth.access import mint_agent_session_jwt
    from app.chat.types import Surface
    from src.repositories import agents_repo, chat_session_repo

    agent_id = str(uuid.uuid4())
    agents_repo().create(
        id=agent_id,
        owner_user_id=owner_user_id,
        name="Scoped Agent",
        slug=f"facts-scoped-agent-{uuid.uuid4().hex[:8]}",
        plugins_mode="all",
        connections_mode="all",
        tables_mode="selected",
        memory_mode="all",
    )
    agents_repo().set_scope(agent_id, list(scope))
    session = chat_session_repo().create_session(user_email=owner_email, surface=Surface.WEB, agent_id=agent_id)
    return mint_agent_session_jwt(session.id)


def _seed_two_collection_fixture():
    owner_id, owner_email = _make_owner_with_grants([CORPUS_A, CORPUS_B])
    _seed_collection(collection_id=CORPUS_A, created_by=owner_id)
    _seed_collection(collection_id=CORPUS_B, created_by=owner_id)
    _seed_corpus_file(corpus_id=CORPUS_A, file_id="cf_a1")
    _seed_corpus_file(corpus_id=CORPUS_B, file_id="cf_b1")
    return owner_id, owner_email


def test_s5_mcp_fact_search_narrows_to_agent_scope(pg_env, repo, mcp_call):
    """S5 (graph_search, MCP hop). The agent can reach only CORPUS_A even
    though its owner can reach both — the narrowing must survive the
    token -> AgentPrincipal -> graph_repo() plumbing, not just the repo
    call site tested directly in test_graph_read_pg.py."""
    owner_id, owner_email = _seed_two_collection_fixture()

    fact_a = repo.create_node(type="engagement")
    fact_b = repo.create_node(type="engagement")
    repo.add_claim(fact_id=fact_a, corpus_file_id="cf_a1", corpus_id=CORPUS_A, file_sha256="sha1", quote="A.")
    repo.add_claim(fact_id=fact_b, corpus_file_id="cf_b1", corpus_id=CORPUS_B, file_sha256="sha1", quote="B.")

    token = _agent_session_token(owner_id, owner_email, scope=[("collection", CORPUS_A)])

    result = mcp_call("graph_search", token, type="engagement")
    ids = {s["id"] for s in result["subjects"]}
    assert ids == {fact_a}


def test_s5_mcp_fact_neighbors_narrows_to_agent_scope(pg_env, repo, mcp_call):
    """S5 (graph_neighbors, MCP hop). An edge whose only claim lives in the
    collection outside the agent's scope must not surface."""
    owner_id, owner_email = _seed_two_collection_fixture()

    fact_a = repo.create_node(type="person")
    fact_b = repo.create_node(type="person")
    repo.add_claim(fact_id=fact_a, corpus_file_id="cf_a1", corpus_id=CORPUS_A, file_sha256="sha1", quote="A.")
    repo.add_claim(fact_id=fact_b, corpus_file_id="cf_a1", corpus_id=CORPUS_A, file_sha256="sha1", quote="B.")
    edge_id = repo.create_edge(src=fact_a, type="knows", dst=fact_b)
    repo.add_claim(edge_id=edge_id, corpus_file_id="cf_b1", corpus_id=CORPUS_B, file_sha256="sha1", quote="A knows B.")

    token = _agent_session_token(owner_id, owner_email, scope=[("collection", CORPUS_A)])

    result = mcp_call("graph_neighbors", token, subject_id=fact_a)
    assert result["edges"] == []


def test_s5_mcp_fact_claims_narrows_to_agent_scope(pg_env, repo, mcp_call):
    """S5 (graph_claims, MCP hop). A subject visible only through a claim
    outside the agent's scope raises the SAME 404-shaped error as a
    nonexistent id — surfaced as a `ValueError` carrying the shared hint,
    never a bare empty/partial list."""
    owner_id, owner_email = _seed_two_collection_fixture()

    fact_id = repo.create_node(type="engagement")
    repo.add_claim(fact_id=fact_id, corpus_file_id="cf_b1", corpus_id=CORPUS_B, file_sha256="sha1", quote="B.")

    token = _agent_session_token(owner_id, owner_email, scope=[("collection", CORPUS_A)])

    with pytest.raises(ValueError) as excinfo:
        mcp_call("graph_claims", token, subject_id=fact_id)
    assert "the id is wrong" in str(excinfo.value)


def test_owner_direct_call_sees_the_full_grant(pg_env, repo, mcp_call):
    """Positive control: the OWNER's own session token (a plain dict user,
    not a restricted principal) sees both collections — the narrowing
    above is the agent's scope, not a blanket lockout."""
    from app.auth.jwt import create_access_token

    owner_id, owner_email = _seed_two_collection_fixture()

    fact_a = repo.create_node(type="engagement")
    fact_b = repo.create_node(type="engagement")
    repo.add_claim(fact_id=fact_a, corpus_file_id="cf_a1", corpus_id=CORPUS_A, file_sha256="sha1", quote="A.")
    repo.add_claim(fact_id=fact_b, corpus_file_id="cf_b1", corpus_id=CORPUS_B, file_sha256="sha1", quote="B.")

    token = create_access_token(user_id=owner_id, email=owner_email)
    result = mcp_call("graph_search", token, type="engagement")
    ids = {s["id"] for s in result["subjects"]}
    assert ids == {fact_a, fact_b}

    from src.repositories import audit_repo

    rows, _ = audit_repo().query(action="graph.search", limit=5)
    assert [(r["user_id"], r["params"]["result_count"]) for r in rows] == [(owner_id, 2)]


def test_fact_search_q_reaches_the_repository(pg_env, repo, mcp_call):
    """`q` on the `graph_search` MCP tool reaches `GraphPgRepository.search`
    (not silently dropped) -- the same free-text alias lookup as
    `POST /api/graph/search` and `agnes graph search <type> [QUERY]`."""
    from app.auth.jwt import create_access_token

    owner_id, owner_email = _seed_two_collection_fixture()

    parts_authority = repo.create_node(type="organization")
    repo.add_alias(
        fact_id=parts_authority, type="organization", natural_key="organization:parts-authority", corpus_id=CORPUS_A
    )
    repo.add_claim(fact_id=parts_authority, corpus_file_id="cf_a1", corpus_id=CORPUS_A, file_sha256="sha1", quote="PA.")
    other = repo.create_node(type="organization")
    repo.add_alias(fact_id=other, type="organization", natural_key="organization:zephyr-corp", corpus_id=CORPUS_A)
    repo.add_claim(fact_id=other, corpus_file_id="cf_a1", corpus_id=CORPUS_A, file_sha256="sha1", quote="Zephyr.")

    token = create_access_token(user_id=owner_id, email=owner_email)
    result = mcp_call("graph_search", token, type="organization", q="Parts Authority")
    ids = [s["id"] for s in result["subjects"]]
    assert ids == [parts_authority]


def test_graph_facets_without_types_follow_the_ontology_and_skip_empty_types(pg_env, repo, mcp_call):
    import json

    from app.auth.jwt import create_access_token
    from src.repositories import semantic_model_repo
    from src.repositories.graph_resolution_pg import clear_identity_cache

    owner_id, owner_email = _seed_two_collection_fixture()
    org = repo.create_node(type="organization")
    repo.add_alias(fact_id=org, type="organization", natural_key="organization:parts-authority", corpus_id=CORPUS_A)
    repo.add_claim(fact_id=org, corpus_file_id="cf_a1", corpus_id=CORPUS_A, file_sha256="sha1", quote="PA.")
    undeclared = repo.create_node(type="ticket")
    repo.add_alias(fact_id=undeclared, type="ticket", natural_key="ticket:t-100", corpus_id=CORPUS_A)
    repo.add_claim(fact_id=undeclared, corpus_file_id="cf_a1", corpus_id=CORPUS_A, file_sha256="sha1", quote="T-100.")
    document = {
        "version": "0.1.0",
        "semantic_model": [
            {
                "name": "o",
                "datasets": [
                    {"name": "organization", "source": "ontology_node_type:organization", "fields": []},
                    {"name": "product", "source": "ontology_node_type:product", "fields": []},
                ],
            }
        ],
    }
    semantic_model_repo().upsert(
        id="sm_mcp_facets",
        slug="mcp-facets",
        name="o",
        description="ontology",
        document=json.dumps(document),
        document_json=document,
        spec_version="0.1.0",
        content_hash="hash-mcp-facets",
        source="upload",
        source_ref=None,
        status="valid",
        validation_errors=None,
        validated_at=None,
    )
    clear_identity_cache()

    token = create_access_token(user_id=owner_id, email=owner_email)
    result = mcp_call("graph_facets", token)

    assert list(result["facets"]) == ["organization"]
    clear_identity_cache()


def test_fact_search_statement_timeout_is_a_hinted_tool_error(pg_env, repo, mcp_call, monkeypatch):
    """Live finding (2026-09): `graph_search` answered a statement timeout
    with the raw `(psycopg.errors.QueryCanceled) canceling statement due to
    statement timeout` — nothing the model could act on, and 8 of 35 calls
    in the sampled sessions failed that way. The tool must surface the
    repository's typed error as a `ValueError` whose message IS the next
    step (command-ux.md: an error hints forward), the same shape the
    not-found path already uses. Deterministic slow statement: a second
    connection holds an ACCESS EXCLUSIVE lock on `facts` so the search
    blocks until its own (shortened) statement timeout cancels it."""
    import sqlalchemy as sa

    import src.repositories.graph_pg as graph_pg
    from app.auth.jwt import create_access_token

    owner_id, owner_email = _seed_two_collection_fixture()
    token = create_access_token(user_id=owner_id, email=owner_email)
    monkeypatch.setattr(graph_pg, "_STATEMENT_TIMEOUT_MS", 200)

    blocker = pg_env.connect()
    try:
        blocker.execute(sa.text("LOCK TABLE facts IN ACCESS EXCLUSIVE MODE"))
        with pytest.raises(ValueError) as excinfo:
            mcp_call("graph_search", token, type="organization", q="anything")
    finally:
        blocker.rollback()
        blocker.close()

    message = str(excinfo.value)
    assert "narrow" in message.lower() and "`q`" in message, message
    assert "psycopg" not in message and "canceling statement" not in message, message


def test_fact_search_passes_the_candidate_cap_disclosure_through(pg_env, repo, mcp_call, monkeypatch):
    """`candidates_capped` reaches the model unchanged — the tool returns
    the repository's dict as-is, and this pins that no transport-side
    reshaping drops the one field that tells the model to narrow `q`."""
    from app.auth.jwt import create_access_token
    from src.repositories import graph_repo

    owner_id, owner_email = _seed_two_collection_fixture()
    token = create_access_token(user_id=owner_id, email=owner_email)

    real_search = graph_repo().search

    def capped_search(caller, **kwargs):
        result = real_search(caller, **kwargs)
        result["candidates_capped"] = True
        return result

    monkeypatch.setattr(type(graph_repo()), "search", lambda self, caller, **kw: capped_search(caller, **kw))

    result = mcp_call("graph_search", token, type="organization", q="widget")
    assert result["candidates_capped"] is True


def test_graph_tools_fence_document_text_and_stay_in_budget(pg_env, repo, mcp_call, monkeypatch):
    """A poisoned document reaches an agent's tool result as marked data on
    every graph tool, and a budget cut never leaves a fence open."""
    import sqlalchemy as sa

    from app.auth.jwt import create_access_token
    from src.db_pg import get_engine
    from src.mcp_tooling import wire_size
    from tests.test_document_read_fence_guard import _FENCED, PLANTED, _unfenced

    owner_id, owner_email = _seed_two_collection_fixture()
    token = create_access_token(user_id=owner_id, email=owner_email)
    with get_engine().begin() as conn:
        conn.execute(sa.text("UPDATE corpus_files SET filename = :name WHERE id = 'cf_a1'"), {"name": PLANTED})

    poisoned = {"quote": PLANTED, "attrs": {"status": PLANTED, PLANTED: "active"}}
    evidence = {"corpus_file_id": "cf_a1", "corpus_id": CORPUS_A, "file_sha256": "sha1"}
    client = repo.create_node(type="client", natural_key=PLANTED, corpus_id=CORPUS_A)
    other = repo.create_node(type="client", natural_key="other", corpus_id=CORPUS_A)
    edge = repo.create_edge(src=client, type="knows", dst=other)
    repo.add_claim(fact_id=client, **evidence, **poisoned)
    repo.add_claim(fact_id=other, **evidence, **poisoned)
    repo.add_claim(edge_id=edge, **evidence, **poisoned)

    calls = {
        "graph_search": {"type": "client", "include_claims": 1},
        "graph_neighbors": {"subject_id": client, "include_claims": 1},
        "graph_edges": {"edge_type": "knows", "include_claims": 1},
        "graph_claims": {"subject_id": client},
        "graph_facets": {"types": ["client"]},
        "graph_type_map": {},
    }
    for tool, kwargs in calls.items():
        result = mcp_call(tool, token, **kwargs)
        assert result["untrusted"] is True, tool
        assert result["notice"], tool
        assert not _unfenced(result), f"{tool} returned document text outside the untrusted fence"
        if tool != "graph_type_map":
            assert PLANTED in str(result), tool
    claim = mcp_call("graph_claims", token, subject_id=client)["claims"][0]
    assert _FENCED.fullmatch(claim["quote"]) and _FENCED.fullmatch(claim["document"]["name"])

    for i in range(40):
        repo.add_claim(fact_id=client, **evidence, quote=f"{PLANTED} {i} " + "evidence text. " * 80)
    budget = 3_000
    monkeypatch.setenv("AGNES_MCP_SEARCH_MAX_CHARS", str(budget))
    cut = mcp_call("graph_claims", token, subject_id=client, limit=40)
    assert wire_size(cut) <= budget
    assert cut["truncated"] is True and cut["untrusted"] is True
    assert cut["claims"] and all(_FENCED.fullmatch(c["quote"]) for c in cut["claims"])


def test_fact_type_map_reports_both_node_and_edge_types(pg_env, repo, mcp_call):
    """`graph_type_map` (build order step 6 discovery tool) surfaces edge
    types alongside node types -- the cheap primer a session should read
    BEFORE calling `graph_neighbors(edge_types=[...])` on a well-connected
    node, instead of pulling every relationship type off it to find out
    which one it wanted."""
    from app.auth.jwt import create_access_token

    owner_id, owner_email = _seed_two_collection_fixture()

    client_id = repo.create_node(type="client")
    industry_id = repo.create_node(type="industry")
    repo.add_claim(fact_id=client_id, corpus_file_id="cf_a1", corpus_id=CORPUS_A, file_sha256="sha1", quote="Client.")
    repo.add_claim(
        fact_id=industry_id, corpus_file_id="cf_a1", corpus_id=CORPUS_A, file_sha256="sha1", quote="Industry."
    )
    edge_id = repo.create_edge(src=client_id, type="in_industry", dst=industry_id)
    repo.add_claim(
        edge_id=edge_id, corpus_file_id="cf_a1", corpus_id=CORPUS_A, file_sha256="sha1", quote="Client is in it."
    )

    token = create_access_token(user_id=owner_id, email=owner_email)
    result = mcp_call("graph_type_map", token)
    edge_types = {t["type"]: t["count"] for t in result["edge_types"]}
    assert edge_types == {"in_industry": 1}
    node_types = {t["type"] for t in result["types"]}
    assert {"client", "industry"} <= node_types
