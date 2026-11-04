"""V1d Task 6 — the end-to-end proof that agent scope is enforced, not just
computed.

This is the test that closes the reviewer's HIGH finding: it drives a REAL
brokered ``/api/query`` request (ticket -> ``_mint_identity_jwt`` ->
``AgentPrincipal`` -> ``get_accessible_tables`` -> the master-view-name RBAC
denylist), not a unit-level fake. Unlike ``tests/test_agent_scope_seams.py``
(which pins each seam's behaviour against a hand-built ``AgentPrincipal``),
this suite proves the *whole wire* — real tables, real grants, real ticket,
real HTTP dispatch through the broker.

Scenario: owner has real access to two local tables (t1, t2). An agent
scoped to t1 only (``tables_mode='selected'``) is bound to a chat session.
A brokered ``/api/query`` for t2 as the agent must be denied; the SAME query
as the owner directly must succeed — that control is what proves the
restriction is the agent's own, not a broken grant elsewhere. A companion
test proves the default all-``'all'`` agent (every user's lazily-seeded
default) behaves byte-identically to the owner's plain session — the web-chat
regression guard. A final test cross-checks the audit snapshot
(``agent_scope_snapshots``) against the live-enforced intersection.

Verified against the current tree (V1d Tasks 1-5 already landed): every test
below passes. Reverting to pre-Task-3 (``_mint_identity_jwt`` with no agent
branch — the owner's identity JWT minted unconditionally) makes the primary
denial assertion fail: the agent-bound ticket would run under the owner's
full identity and read t2 (200, not 403) — exactly the confused-deputy gap
the design doc describes. This was confirmed by inspecting
``app/api/broker.py`` at ``0facd237^`` (pre-V1d): ``_mint_identity_jwt`` had
only the co-session/plain-owner branches, no ``agent_session`` branch at all.
"""

from __future__ import annotations

import asyncio
import json
import uuid

import httpx
import pytest

from app.auth.jwt import create_access_token
from app.chat.types import Surface
from src.db import get_system_db
from tests.db_pg import conftest as artifact_pg_fixtures

_pg_engine_session = artifact_pg_fixtures._pg_engine_session
_pg_url = artifact_pg_fixtures._pg_url
pg_backend = artifact_pg_fixtures.pg_backend
artifact_pg_engine = artifact_pg_fixtures.pg_engine_at_head


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture(autouse=True)
def _keboola_instance(monkeypatch):
    """``/api/admin/register-table`` refuses ``source_type='keboola'`` on the
    default unconfigured test instance (``get_data_source_type()`` ==
    ``'local'``) — mirrors ``tests/test_journey_sync_query.py``."""
    fake_cfg = {
        "data_source": {
            "type": "keboola",
            "keboola": {
                "stack_url": "https://connection.keboola.com",
                "project_id": "1234",
                "token_env": "KEBOOLA_STORAGE_TOKEN",
            },
        },
    }
    monkeypatch.setattr("app.instance_config.load_instance_config", lambda: fake_cfg, raising=False)
    from app.instance_config import reset_cache

    reset_cache()
    yield
    reset_cache()


def _grant_table_direct(conn, table_id: str, user_id: str, group_name: str) -> None:
    """Direct ``resource_grants(resource_type='table', ...)`` row — the
    no-admin-short-circuit grant primitive ``_allowed_ids_for_user`` (and
    therefore ``resolve_agent_authority``) reads. NOT the stack-gated
    data_package model an owner's own direct table access goes through (see
    ``grant_table_via_package`` in ``tests/conftest.py``) — this is the
    same simplification the co-session intersection
    (``src/grant_intersection.py``) already relies on (mirrors
    ``tests/test_copresence_datapath.py::_grant_table_direct``); V1d reuses
    that exact choke point rather than inventing a new one.
    """
    from src.repositories.resource_grants import ResourceGrantsRepository
    from src.repositories.user_group_members import UserGroupMembersRepository
    from src.repositories.user_groups import UserGroupsRepository

    groups = UserGroupsRepository(conn)
    grp = groups.get_by_name(group_name)
    if not grp:
        grp = groups.create(name=group_name, description="test", created_by="test")
    members = UserGroupMembersRepository(conn)
    if not members.has_membership(user_id, grp["id"]):
        members.add_member(user_id, grp["id"], source="admin", added_by="test")
    grants = ResourceGrantsRepository(conn)
    if not grants.has_grant([grp["id"]], "table", table_id):
        grants.create(
            group_id=grp["id"],
            resource_type="table",
            resource_id=table_id,
            assigned_by="test",
            requirement="required",
        )


@pytest.fixture
def scoped_agent_env(e2e_env, mock_extract_factory, shared_app):
    """Owner has real local tables t1 + t2 (registered, extracted, rebuilt
    into analytics.duckdb as real views with real rows) and real access to
    both. An agent owned by them is scoped to t1 only. A second, default
    (all-'all') agent is bound to a sibling session for the regression test.
    """
    from src.db import SYSTEM_ADMIN_GROUP
    from src.repositories.table_registry import TableRegistryRepository
    from src.repositories.user_group_members import UserGroupMembersRepository
    from src.repositories.users import UserRepository
    from fastapi.testclient import TestClient

    conn = get_system_db()
    UserRepository(conn).create(id="admin1", email="admin@test.com", name="Admin")
    UserRepository(conn).create(id="owner1", email="owner@test.com", name="Owner")
    admin_gid = conn.execute("SELECT id FROM user_groups WHERE name = ?", [SYSTEM_ADMIN_GROUP]).fetchone()[0]
    UserGroupMembersRepository(conn).add_member("admin1", admin_gid, source="system_seed")
    conn.close()

    app = shared_app
    client = TestClient(app)
    admin_token = create_access_token("admin1", "admin@test.com")
    owner_jwt = create_access_token("owner1", "owner@test.com")

    for name in ("t1", "t2"):
        r = client.post(
            "/api/admin/register-table",
            json={"name": name, "source_type": "keboola", "query_mode": "local", "description": name},
            headers=_auth(admin_token),
        )
        assert r.status_code == 201, r.text

    mock_extract_factory(
        "keboola",
        [
            {"name": "t1", "data": [{"id": "1", "region": "eu"}]},
            {"name": "t2", "data": [{"id": "1", "region": "secret"}]},
        ],
    )
    from src.orchestrator import SyncOrchestrator

    result = SyncOrchestrator(analytics_db_path=e2e_env["analytics_db"]).rebuild()
    assert set(result.get("keboola", [])) == {"t1", "t2"}

    conn = get_system_db()
    t1_id = TableRegistryRepository(conn).get_by_name("t1")["id"]
    t2_id = TableRegistryRepository(conn).get_by_name("t2")["id"]

    # Owner's REAL access to both tables — stack-gated (data_package) model,
    # exactly how a real admin grants an analyst visibility.
    from tests.conftest import grant_table_via_package

    grant_table_via_package(conn, t1_id, "owner1", group_name="e2e-agent-scope-pkg")
    grant_table_via_package(conn, t2_id, "owner1", group_name="e2e-agent-scope-pkg")

    # The raw resource_grants(resource_type='table') rows the intersection
    # primitive reads (see _grant_table_direct docstring above).
    _grant_table_direct(conn, t1_id, "owner1", "e2e-agent-scope-direct")
    _grant_table_direct(conn, t2_id, "owner1", "e2e-agent-scope-direct")

    from src.repositories import agents_repo, chat_session_repo, ticket_repo

    agent_id = str(uuid.uuid4())
    agents_repo().create(
        id=agent_id,
        owner_user_id="owner1",
        name="Scoped Agent",
        slug="scoped-agent-e2e",
        tables_mode="selected",
        plugins_mode="all",
        connections_mode="all",
        memory_mode="all",
    )
    agents_repo().set_scope(agent_id, [("table", t1_id)])

    session = chat_session_repo().create_session(user_email="owner@test.com", surface=Surface.WEB, agent_id=agent_id)
    tok = ticket_repo().mint(session.id, "main", ttl_seconds=60)

    default_agent = agents_repo().get_or_create_default("owner1")
    default_session = chat_session_repo().create_session(
        user_email="owner@test.com", surface=Surface.WEB, agent_id=default_agent["id"]
    )
    default_tok = ticket_repo().mint(default_session.id, "main", ttl_seconds=60)

    conn.close()

    return {
        "app": app,
        "owner_id": "owner1",
        "owner_jwt": owner_jwt,
        "t1_id": t1_id,
        "t2_id": t2_id,
        "agent_id": agent_id,
        "session_id": session.id,
        "tok": tok,
        "default_agent_id": default_agent["id"],
        "default_session_id": default_session.id,
        "default_tok": default_tok,
    }


def _broker_query(client: httpx.AsyncClient, tok: str, sql: str):
    return client.post(
        "/api/broker/agnes-api",
        headers=_auth(tok),
        json={"method": "POST", "path": "/api/query", "body": {"sql": sql}},
    )


def _direct_query(client: httpx.AsyncClient, jwt: str, sql: str):
    return client.post("/api/query", json={"sql": sql}, headers=_auth(jwt))


# ---------------------------------------------------------------------------
# The finding-closing proof
# ---------------------------------------------------------------------------


def test_scoped_agent_cannot_query_a_table_outside_its_scope(scoped_agent_env):
    """The reviewer's HIGH finding, closed: a 'selected'-scoped agent's
    brokered request is authorized against (owner grants ∩ agent scope), not
    the owner's full grants.

    - brokered /api/query for t2 (outside the agent's scope) -> 403
    - the SAME query as the owner directly -> 200 (the control: t2 is a
      real, granted table — the denial above is the agent's own
      restriction, not a broken/missing grant).
    - brokered /api/query for t1 (inside the agent's scope) -> 200 (the
      agent is restricted, not fully locked out).
    """
    env = scoped_agent_env

    async def _run():
        transport = httpx.ASGITransport(app=env["app"])
        async with httpx.AsyncClient(transport=transport, base_url="http://t") as c:
            agent_t2 = await _broker_query(c, env["tok"], "SELECT * FROM t2")
            agent_t1 = await _broker_query(c, env["tok"], "SELECT * FROM t1")
            owner_t2 = await _direct_query(c, env["owner_jwt"], "SELECT * FROM t2")
            schema_t2 = await _broker_call(c, env["tok"], "GET", f"/api/v2/schema/{env['t2_id']}")
            return agent_t2, agent_t1, owner_t2, schema_t2

    agent_t2, agent_t1, owner_t2, schema_t2 = asyncio.run(_run())

    for refusal in (agent_t2, schema_t2):
        assert refusal.status_code == 403, refusal.text
        assert "agent 'Scoped Agent'" in refusal.text and "not attached" in refusal.text, refusal.text
        assert "Retrying" in refusal.text
        assert "agnes pull" not in refusal.text

    assert agent_t1.status_code == 200, agent_t1.text
    assert agent_t1.json()["row_count"] == 1

    assert owner_t2.status_code == 200, owner_t2.text
    assert owner_t2.json()["row_count"] == 1


def test_owner_directly_retains_full_access_to_both_tables(scoped_agent_env):
    """Second half of the control, isolated: the owner (no agent in the
    picture at all) can read both t1 and t2 — the grants themselves are
    fine; only the scoped agent is restricted."""
    env = scoped_agent_env

    async def _run():
        transport = httpx.ASGITransport(app=env["app"])
        async with httpx.AsyncClient(transport=transport, base_url="http://t") as c:
            r1 = await _direct_query(c, env["owner_jwt"], "SELECT * FROM t1")
            r2 = await _direct_query(c, env["owner_jwt"], "SELECT * FROM t2")
            return r1, r2

    r1, r2 = asyncio.run(_run())
    assert r1.status_code == 200, r1.text
    assert r2.status_code == 200, r2.text


# ---------------------------------------------------------------------------
# Web-chat regression: the default all-'all' agent changes nothing
# ---------------------------------------------------------------------------


def test_default_all_agent_matches_owner_directly(scoped_agent_env):
    """Every user's lazily-seeded default agent has every mode at 'all' —
    it must not narrow anything. The broker's default-agent carve-out keeps
    it on the plain owner-identity JWT path (never mints an AgentPrincipal),
    so a brokered request under the default agent must be byte-identical to
    the owner's own direct request — including for t2, which the scoped
    agent above was denied."""
    env = scoped_agent_env

    async def _run():
        transport = httpx.ASGITransport(app=env["app"])
        async with httpx.AsyncClient(transport=transport, base_url="http://t") as c:
            replayed = await _broker_query(c, env["default_tok"], "SELECT * FROM t2")
            direct = await _direct_query(c, env["owner_jwt"], "SELECT * FROM t2")
            return replayed, direct

    replayed, direct = asyncio.run(_run())
    assert replayed.status_code == 200, replayed.text
    assert direct.status_code == 200, direct.text
    assert replayed.json() == direct.json()


# ---------------------------------------------------------------------------
# Audit snapshot now matches what is enforced
# ---------------------------------------------------------------------------


def test_audit_snapshot_matches_enforced_intersection(scoped_agent_env):
    """`agent_scope_snapshots` (written at spawn time by
    `app.chat.agent_profile.record_snapshot`) must describe exactly what
    `resolve_agent_authority` enforces at request time — the audit trail
    and the live seam can never disagree.

    REQUIRED (c) — snapshot parity, cutover-safety flavor: this fixture's
    scope row predates C2.2 (backfilled `granted_by := owner_user_id`), so
    the self-granted-by-owner path applies and this must equal EXACTLY what
    the old owner-intersection produced — the plan's named cutover-safety
    property, pinned end to end through a real spawn + real DB rows rather
    than mocked internals (see `tests/test_agent_scope_intersection.py` for
    the admin-granted-diverges-from-owner-intersection half of D-C2, which
    needs a real Postgres backend to observe — `tests/db_pg/
    test_resolve_agent_authority_pg.py`)."""
    from src.agent_scope_intersection import resolve_agent_authority
    from app.chat import agent_profile
    from src.repositories import agents_repo

    env = scoped_agent_env
    agent_row = agents_repo().get_by_id(env["agent_id"])

    agent_profile.record_snapshot(env["session_id"], agent_row)

    snapshots = agents_repo().list_scope_snapshots(env["session_id"])
    assert len(snapshots) == 1
    effective = json.loads(snapshots[0]["effective_scope"])
    assert effective["tables"] == [env["t1_id"]]

    enforced = resolve_agent_authority(env["agent_id"])
    assert enforced.get("table") == frozenset({env["t1_id"]})
    assert set(effective["tables"]) == enforced["table"]
    assert env["t2_id"] not in enforced.get("table", frozenset())


# ---------------------------------------------------------------------------
# The v2 read endpoints under an AgentPrincipal
# ---------------------------------------------------------------------------


def _broker_call(client: httpx.AsyncClient, tok: str, method: str, path: str, body=None):
    payload = {"method": method, "path": path}
    if body is not None:
        payload["body"] = body
    return client.post("/api/broker/agnes-api", headers=_auth(tok), json=payload)


def _audit_user_ids(action: str) -> list:
    conn = get_system_db()
    try:
        return [
            r[0]
            for r in conn.execute(
                "SELECT user_id FROM audit_log WHERE action = ? AND result = 'success' ORDER BY timestamp",
                [action],
            ).fetchall()
        ]
    finally:
        conn.close()


def test_agent_reads_an_in_scope_table_through_the_v2_endpoints(scoped_agent_env):
    """An AgentPrincipal is a frozen dataclass with no ``.get``. Every one of
    these handlers writes an audit row keyed off the caller identity, and the
    write sits inside a `try/except Exception` that swallows failures — so a
    `.get` on the principal either 500'd the request (``/api/v2/scan``, whose
    quota-key derivation is outside every `except`) or silently dropped the
    row. Only denial paths were covered before, and a denial never reaches
    these call sites. Assert the ALLOWED path end to end, plus the audit row
    attributed to the owner (an agent runs on its owner's behalf)."""
    env = scoped_agent_env
    t1 = env["t1_id"]

    async def _run():
        transport = httpx.ASGITransport(app=env["app"])
        async with httpx.AsyncClient(transport=transport, base_url="http://t") as c:
            return (
                await _broker_call(c, env["tok"], "GET", f"/api/v2/sample/{t1}"),
                await _broker_call(c, env["tok"], "GET", f"/api/v2/schema/{t1}"),
                await _broker_call(c, env["tok"], "POST", "/api/v2/scan/estimate", {"table_id": t1}),
                await _broker_call(c, env["tok"], "GET", f"/api/data/{t1}/check-access"),
            )

    sample, schema, estimate, access = asyncio.run(_run())

    assert sample.status_code == 200, sample.text
    assert schema.status_code == 200, schema.text
    assert estimate.status_code == 200, estimate.text
    assert access.status_code in (200, 204), access.text

    for action in ("catalog.sample", "catalog.schema", "snapshot.estimate", "data.access_check"):
        ids = _audit_user_ids(action)
        assert ids, f"no successful audit_log row for {action}"
        assert ids[-1] == env["owner_id"], (action, ids[-1])


@pytest.fixture
def shared_agent_env(scoped_agent_env):
    from src.repositories import agents_repo, chat_session_repo, ticket_repo, users_repo
    from tests.conftest import grant_table_via_package

    env = scoped_agent_env
    users_repo().create(id="caller1", email="caller@test.com", name="Caller")
    conn = get_system_db()
    grant_table_via_package(conn, env["t1_id"], "caller1", group_name="e2e-shared-agent-caller-pkg")
    _grant_table_direct(conn, env["t1_id"], "caller1", "e2e-shared-agent-caller-direct")
    conn.close()

    shared_id = str(uuid.uuid4())
    agents_repo().create(
        id=shared_id,
        owner_user_id="owner1",
        name="Shared Agent",
        slug="shared-agent-e2e",
        tables_mode="all",
        plugins_mode="all",
        connections_mode="all",
        memory_mode="all",
    )
    caller_session = chat_session_repo().create_session(
        user_email="caller@test.com", surface=Surface.WEB, agent_id=shared_id
    )
    owner_session = chat_session_repo().create_session(
        user_email="owner@test.com", surface=Surface.WEB, agent_id=shared_id
    )
    return {
        **env,
        "shared_agent_id": shared_id,
        "caller_session_id": caller_session.id,
        "owner_shared_session_id": owner_session.id,
        "caller_tok": ticket_repo().mint(caller_session.id, "main", ttl_seconds=60),
        "owner_shared_tok": ticket_repo().mint(owner_session.id, "main", ttl_seconds=60),
    }


def test_shared_agent_never_reads_a_table_its_caller_cannot(shared_agent_env):
    env = shared_agent_env

    async def _run():
        transport = httpx.ASGITransport(app=env["app"])
        async with httpx.AsyncClient(transport=transport, base_url="http://t") as c:
            return (
                await _broker_query(c, env["caller_tok"], "SELECT * FROM t2"),
                await _broker_query(c, env["caller_tok"], "SELECT * FROM t1"),
                await _broker_query(c, env["owner_shared_tok"], "SELECT * FROM t2"),
            )

    caller_t2, caller_t1, owner_t2 = asyncio.run(_run())

    assert caller_t2.status_code == 403, caller_t2.text
    assert "agent 'Shared Agent'" in caller_t2.text and "who is running this shared agent" in caller_t2.text, caller_t2.text
    assert caller_t1.status_code == 200, caller_t1.text
    assert caller_t1.json()["row_count"] == 1
    assert owner_t2.status_code == 200, owner_t2.text
    assert owner_t2.json()["row_count"] == 1


def test_audit_snapshot_matches_enforced_authority_for_a_shared_caller(shared_agent_env):
    from app.chat import agent_profile
    from app.chat.session_identity import content_principal
    from src.repositories import agents_repo, chat_session_repo, users_repo

    env = shared_agent_env
    agent_row = agents_repo().get_by_id(env["shared_agent_id"])

    agent_profile.record_snapshot(env["caller_session_id"], agent_row, "caller@test.com")
    agent_profile.record_snapshot(env["owner_shared_session_id"], agent_row, "owner@test.com")

    caller_snapshot = json.loads(agents_repo().list_scope_snapshots(env["caller_session_id"])[0]["effective_scope"])
    principal = content_principal(
        chat_session_repo().get_session(env["caller_session_id"]), users_repo().get_by_id("caller1")
    )
    assert caller_snapshot["tables"] == "all"
    assert caller_snapshot["caller_user_id"] == "caller1"
    assert caller_snapshot["caller_authority"] == {rt: sorted(ids) for rt, ids in principal.intersection.items()}
    assert env["t1_id"] in caller_snapshot["caller_authority"]["table"]
    assert env["t2_id"] not in caller_snapshot["caller_authority"]["table"]

    owner_snapshot = json.loads(
        agents_repo().list_scope_snapshots(env["owner_shared_session_id"])[0]["effective_scope"]
    )
    assert owner_snapshot["caller_user_id"] == "owner1"
    assert "caller_authority" not in owner_snapshot


class _SlackRepo:
    def __init__(self):
        from src.repositories import chat_session_repo

        self._repo = chat_session_repo()
        self._conn = get_system_db()

    def get_slack_thread_session(self, channel, thread_ts, user_email=None):
        return self._repo.get_slack_thread_session(channel, thread_ts, user_email)


class _SlackMgr:
    def __init__(self):
        from app.chat.config import ChatConfig

        self._config = ChatConfig(enabled=True)
        self.sessions = []

    def list_live(self):
        return []

    async def create_session(self, **kw):
        from app.chat.manager import resolve_or_create_slack_session
        from src.repositories import chat_session_repo

        session = resolve_or_create_slack_session(chat_session_repo(), self._config, **kw)
        self.sessions.append(session)
        return session

    async def attach(self, chat_id, sink):
        return None

    async def wait_until_live(self, chat_id, *, timeout=30.0):
        return True

    async def send_user_message(self, chat_id, text, **kw):
        return None


@pytest.fixture
def slack_bound_agent_env(scoped_agent_env, monkeypatch):
    import services.slack_bot.events as ev
    from src.repositories import agents_repo, resource_grants_repo, user_group_members_repo, user_groups_repo
    from src.repositories import users_repo
    from tests.conftest import grant_table_via_package

    async def _quiet(*a, **k):
        return None

    monkeypatch.setattr(ev, "send_ephemeral_to_user", _quiet)
    monkeypatch.setattr(ev, "add_reaction", _quiet)
    monkeypatch.setattr(ev, "send_thread_reply", _quiet)

    env = scoped_agent_env
    users = users_repo()
    users.create(id="mentioner1", email="mentioner@test.com", name="Mentioner")
    users.create(id="holder1", email="holder@test.com", name="Holder")
    conn = get_system_db()
    for uid, slack_id in (("owner1", "U_OWNER"), ("mentioner1", "U_MENTIONER"), ("holder1", "U_HOLDER")):
        conn.execute("UPDATE users SET slack_user_id = ? WHERE id = ?", [slack_id, uid])
    grant_table_via_package(conn, env["t1_id"], "mentioner1", group_name="e2e-slack-mentioner-pkg")
    _grant_table_direct(conn, env["t1_id"], "mentioner1", "e2e-slack-mentioner-direct")
    for t in (env["t1_id"], env["t2_id"]):
        grant_table_via_package(conn, t, "holder1", group_name="e2e-slack-holder-pkg")
        _grant_table_direct(conn, t, "holder1", "e2e-slack-holder-direct")
    conn.close()

    everyone = user_groups_repo().get_by_name("Everyone")
    for uid in ("owner1", "mentioner1", "holder1"):
        if not user_group_members_repo().has_membership(uid, everyone["id"]):
            user_group_members_repo().add_member(uid, everyone["id"], source="admin", added_by="test")
    for rtype, rid in (("chat", "chat"), ("slack_channel", "C_BOUND")):
        resource_grants_repo().create(group_id=everyone["id"], resource_type=rtype, resource_id=rid, assigned_by="test")

    agent_id = str(uuid.uuid4())
    agents_repo().create(
        id=agent_id,
        owner_user_id="owner1",
        name="Channel Agent",
        slug="channel-agent-e2e",
        tables_mode="all",
        plugins_mode="selected",
        connections_mode="selected",
        memory_mode="selected",
    )
    agents_repo().set_scope(agent_id, [("slack_channel", "C_BOUND")])

    class _App:
        class state:
            pass

    app = _App()
    app.state.chat_repo = _SlackRepo()
    app.state.chat_manager = _SlackMgr()
    app.state.slack_bot_user_id = "U_BOT"
    app.state.public_url = "https://example.com"
    return {**env, "slack_app": app, "bound_agent_id": agent_id}


def _mention(app, slack_user_id: str, ts: str, thread_ts: str = "100.1"):
    import services.slack_bot.events as ev

    event = {"channel": "C_BOUND", "ts": ts, "thread_ts": thread_ts, "user": slack_user_id, "text": "<@U_BOT> hi"}
    asyncio.run(ev._handle_mention(app, event))
    return app.state.chat_manager.sessions[-1]


def test_slack_bound_agent_answers_each_mentioner_with_their_own_access(slack_bound_agent_env):
    from src.repositories import ticket_repo

    env = slack_bound_agent_env
    app = env["slack_app"]
    mentioner_session = _mention(app, "U_MENTIONER", "100.1")
    holder_session = _mention(app, "U_HOLDER", "100.2")
    owner_session = _mention(app, "U_OWNER", "100.3")

    assert {mentioner_session.id, holder_session.id, owner_session.id} == {
        s.id for s in app.state.chat_manager.sessions
    }
    assert len({mentioner_session.id, holder_session.id, owner_session.id}) == 3
    assert mentioner_session.user_email == "mentioner@test.com"
    assert mentioner_session.agent_id == env["bound_agent_id"]

    async def _run():
        transport = httpx.ASGITransport(app=env["app"])
        async with httpx.AsyncClient(transport=transport, base_url="http://t") as c:
            out = {}
            for who, session in (("mentioner", mentioner_session), ("holder", holder_session), ("owner", owner_session)):
                for table in ("t1", "t2"):
                    tok = ticket_repo().mint(session.id, "main", ttl_seconds=60)
                    out[(who, table)] = await _broker_query(c, tok, f"SELECT * FROM {table}")
            return out

    r = asyncio.run(_run())

    assert r[("mentioner", "t2")].status_code == 403, r[("mentioner", "t2")].text
    assert r[("mentioner", "t1")].status_code == 200, r[("mentioner", "t1")].text
    assert r[("holder", "t2")].status_code == 200, r[("holder", "t2")].text
    assert r[("owner", "t2")].status_code == 200, r[("owner", "t2")].text


def test_slack_bound_agent_refuses_an_unlinked_mentioner(slack_bound_agent_env):
    import services.slack_bot.events as ev

    app = slack_bound_agent_env["slack_app"]
    event = {"channel": "C_BOUND", "ts": "200.1", "user": "U_NOBODY", "text": "<@U_BOT> hi"}
    asyncio.run(ev._handle_mention(app, event))
    assert app.state.chat_manager.sessions == []


def test_artifact_content_grant_is_enforced_through_the_agent_session_resolver(
    e2e_env, artifact_pg_engine, shared_app, monkeypatch
):
    import hashlib
    from pathlib import Path

    import sqlalchemy as sa

    import src.db_pg
    from app.instance_config import artifacts_config
    from src.repositories import agents_repo, chat_session_repo, design_systems_repo, ticket_repo, users_repo
    from tests.artifacts.fakes import FakeObjectStore

    monkeypatch.setenv("AGNES_DB_URL", artifact_pg_engine.url.render_as_string(hide_password=False))
    monkeypatch.setattr(src.db_pg, "get_engine", lambda: artifact_pg_engine)
    monkeypatch.setenv("AGNES_ARTIFACTS_ENABLED", "1")
    monkeypatch.setenv("AGNES_ARTIFACTS_HOST", "hub.agnes.example.com")
    monkeypatch.setenv("AGNES_ARTIFACTS_EXTERNAL_ACCESS", "allow")
    monkeypatch.setattr("app.api.artifacts.artifacts_config", artifacts_config)
    monkeypatch.setattr("app.artifacts.knowledge.enabled", lambda: True)
    monkeypatch.setattr("src.agent_scope_intersection._artifact_reach_enabled", lambda: True)
    store = FakeObjectStore()
    monkeypatch.setattr("src.artifacts.store.artifacts_object_store", lambda: store)
    with artifact_pg_engine.begin() as conn:
        for name in ("Admin", "Everyone"):
            conn.execute(
                sa.text(
                    "INSERT INTO user_groups (id, name, is_system, created_by) "
                    "VALUES (:id, :name, TRUE, 'system:seed') ON CONFLICT (name) DO NOTHING"
                ),
                {"id": str(uuid.uuid4()), "name": name},
            )
    owner_id = str(uuid.uuid4())
    owner_email = f"artifact-owner-{owner_id}@test.com"
    users_repo().create(id=owner_id, email=owner_email, name="Artifact owner")
    agent_id = str(uuid.uuid4())
    agents_repo().create(
        id=agent_id,
        owner_user_id=owner_id,
        name="Artifact writer",
        slug=f"artifact-writer-{agent_id}",
        tables_mode="selected",
        plugins_mode="selected",
        connections_mode="selected",
        memory_mode="selected",
    )
    session = chat_session_repo().create_session(user_email=owner_email, surface=Surface.API, agent_id=agent_id)
    ticket = ticket_repo().mint(session.id, "main", ttl_seconds=300)
    owner_headers = _auth(create_access_token(owner_id, owner_email))
    monkeypatch.setattr("src.artifacts.service.ArtifactsService._web_editor_on", staticmethod(lambda: True))
    designs = design_systems_repo()
    design = designs.create(
        slug="content-grant-design", name="Content grant design", description=None, owner_user_id=owner_id
    )
    bundle_path = Path(__file__).resolve().parents[1] / "docs/examples/design-systems/exec-report.json"
    bundle = json.dumps(json.loads(bundle_path.read_text())["bundle"]).encode()
    for version in (1, 2):
        key = f"design-systems/{design['id']}/v{version}/bundle.json"
        store.put_bytes(key, bundle, hashlib.md5(bundle).hexdigest())
        with designs.engine.begin() as conn:
            number = designs.allocate_version_number(conn, design["id"])
            designs.add_version(
                conn,
                design["id"],
                number,
                bundle_key=key,
                bundle_sha256=hashlib.sha256(bundle).hexdigest(),
                bundle_bytes=len(bundle),
                author_user_id=owner_id,
            )
    design_ref = f"{design['id']}@1"
    design_header = f"---\nagnes:\n  design_system: {design_ref}\n---\n"

    async def run():
        transport = httpx.ASGITransport(app=shared_app)
        async with httpx.AsyncClient(transport=transport, base_url="http://t") as client:
            created = await client.post(
                "/api/artifacts",
                headers=owner_headers,
                json={"title": "Shared notes", "markdown": design_header + "# Home\nOriginal"},
            )
            assert created.status_code == 201, created.text
            artifact_id = created.json()["id"]
            path = f"/api/artifacts/{artifact_id}"
            grant_path = f"{path}/agent-content-grants/{agent_id}"
            page_body = {"title": "Research", "markdown": "Agent research"}
            denied = await _broker_call(client, ticket, "POST", f"{path}/pages", page_body)
            assert denied.status_code == 403, denied.text
            grant = await client.put(grant_path, headers=owner_headers)
            assert grant.status_code == 204, grant.text
            page = await _broker_call(client, ticket, "POST", f"{path}/pages", page_body)
            assert page.status_code == 201, page.text
            page_id = page.json()["id"]
            page_path = f"{path}/pages/{page_id}"
            published = await _broker_call(
                client, ticket, "POST", f"{page_path}/versions", {"markdown": "Revised research", "base_version": 1}
            )
            assert published.status_code == 201, published.text
            home = await _broker_call(
                client,
                ticket,
                "POST",
                f"{path}/versions",
                {"markdown": design_header + "# Home\nAgent revision", "base_version": 1},
            )
            assert home.status_code == 201, home.text
            assert home.json()["design_system_ref"] == design_ref
            for header_value in ("null", f"{design['id']}@2"):
                for target in (f"{path}/versions", f"{path}/pages/home/versions"):
                    refusal = await _broker_call(
                        client,
                        ticket,
                        "POST",
                        target,
                        {"markdown": f"---\nagnes:\n  design_system: {header_value}\n---\n# Bypass", "base_version": 2},
                    )
                    assert refusal.status_code == 403, refusal.text
            versions = await client.get(f"{path}/versions", headers=owner_headers)
            assert versions.status_code == 200, versions.text
            assert len(versions.json()["data"]) == 2
            for method, denied_path, body in (
                ("PATCH", path, {"title": "Unauthorized rename"}),
                ("PUT", grant_path, None),
                ("POST", f"{path}/versions", {"markdown": "Altered", "base_version": 2, "actions": []}),
                ("POST", f"{path}/versions", {"markdown": "Altered", "base_version": 2, "content_system": None}),
                ("POST", f"{path}/versions", {"markdown": "Altered", "base_version": 2, "writing_style": None}),
                ("POST", f"{path}/versions", {"markdown": "Old base", "base_version": 1, "require_head": False}),
            ):
                refusal = await _broker_call(client, ticket, method, denied_path, body)
                assert refusal.status_code == 403, refusal.text
            readback = await client.get(f"{page_path}/content", headers=owner_headers)
            assert readback.status_code == 200, readback.text
            assert readback.json()["content"] == "Revised research"
            home_readback = await client.get(f"{path}/content", headers=owner_headers)
            assert home_readback.status_code == 200, home_readback.text
            assert "Agent revision" in home_readback.json()["content"]
            history = await client.get(f"{page_path}/versions", headers=owner_headers)
            assert history.status_code == 200, history.text
            assert len(history.json()["data"]) == 2
            assert all(row["author_agent_id"] == agent_id for row in history.json()["data"])
            assert all(row["author_user_id"] == owner_id for row in history.json()["data"])
            assert home.json()["author_agent_id"] == agent_id
            assert home.json()["author_user_id"] == owner_id
            revoked = await client.delete(grant_path, headers=owner_headers)
            assert revoked.status_code == 204, revoked.text
            for target in (f"{page_path}/versions", f"{path}/versions"):
                refusal = await _broker_call(
                    client, ticket, "POST", target, {"markdown": "After revoke", "base_version": 2}
                )
                assert refusal.status_code == 403, refusal.text
            unchanged = await client.get(f"{page_path}/content", headers=owner_headers)
            assert unchanged.json()["content"] == "Revised research"
            owner_clear = await client.post(
                f"{path}/versions",
                headers=owner_headers,
                json={"markdown": "---\nagnes:\n  design_system: null\n---\n# Owner cleared", "base_version": 2},
            )
            assert owner_clear.status_code == 201, owner_clear.text
            assert owner_clear.json().get("design_system_ref") is None

    asyncio.run(run())
