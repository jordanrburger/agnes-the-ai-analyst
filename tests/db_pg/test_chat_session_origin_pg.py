from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest
import sqlalchemy as sa

from app.chat.types import Surface
from src.duckdb_conn import _open_duckdb

pytestmark = pytest.mark.pg_only

REPO_ROOT = Path(__file__).resolve().parents[2]


def _upgrade(pg_engine, target: str = "head") -> None:
    from alembic import command
    from alembic.config import Config

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = str(pg_engine.url)
    command.upgrade(cfg, target)


@pytest.fixture
def chat_repo(pg_engine, monkeypatch):
    _upgrade(pg_engine)
    monkeypatch.setenv("DATABASE_URL", str(pg_engine.url))
    from app.chat.persistence import ChatRepository

    repo = ChatRepository(_open_duckdb(":memory:"))
    assert repo._sessions_pg is not None, "the repository fell back to DuckDB — this test proves nothing"
    return repo


def test_the_origin_round_trips(chat_repo):
    pat = chat_repo.create_session(user_email="u@x", surface=Surface.API, agent_id="a1", origin="agent_pat")
    web = chat_repo.create_session(user_email="u@x", surface=Surface.WEB, origin="session")
    plain = chat_repo.create_session(user_email="u@x", surface=Surface.WEB)

    assert chat_repo.get_session(pat.id).origin == "agent_pat"
    assert chat_repo.get_session(web.id).origin == "session"
    assert chat_repo.get_session(plain.id).origin is None


def test_the_gateway_reads_the_stored_origin(chat_repo, monkeypatch):
    from src.source_access import session_origin as so
    from src.source_access.refusals import SourceAccessRefusal

    monkeypatch.setattr(so, "_get_session", chat_repo.get_session)
    pat = chat_repo.create_session(user_email="u@x", surface=Surface.API, agent_id="a1", origin="agent_pat")
    person = chat_repo.create_session(user_email="u@x", surface=Surface.API, agent_id="a1", origin="user_pat")

    def _req(session_id):
        return SimpleNamespace(state=SimpleNamespace(token_payload={"chat_session_id": session_id}))

    so.assert_session_reads_as_person(_req(person.id), {"id": "u1"})
    with pytest.raises(SourceAccessRefusal) as exc:
        so.assert_session_reads_as_person(_req(pat.id), {"id": "u1"})
    assert exc.value.reason == "principal_unresolvable"


def test_existing_rows_stay_unknown(pg_engine):
    _upgrade(pg_engine, "0184_source_user_credentials")
    with pg_engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO chat_sessions (id, user_email, surface, agent_id) VALUES "
                "('s_web', 'u@x', 'web', NULL), ('s_agent', 'u@x', 'api', 'a1')"
            )
        )
    _upgrade(pg_engine)
    with pg_engine.connect() as conn:
        origins = dict(conn.execute(sa.text("SELECT id, origin FROM chat_sessions")).all())
    assert origins == {"s_web": None, "s_agent": None}


@pytest.mark.parametrize(
    ("start", "expected", "wrote"),
    [
        ("session", "agent_pat", True),
        (None, "agent_pat", True),
        ("user_pat", "agent_pat", True),
        ("agent_pat", "agent_pat", False),
        ("slack_routed", "slack_routed", False),
        ("foreign_driver", "foreign_driver", False),
    ],
)
def test_escalate_origin_only_moves_toward_refused(chat_repo, start, expected, wrote):
    from src.source_access.session_origin import REFUSED_ORIGINS

    s = chat_repo.create_session(user_email="u@x", surface=Surface.API, agent_id="a1", origin=start)
    assert chat_repo.escalate_origin(s.id, "agent_pat", keep=tuple(REFUSED_ORIGINS)) is wrote
    assert chat_repo.get_session(s.id).origin == expected


def test_a_person_session_driven_by_an_agent_pat_is_refused_from_then_on(chat_repo, monkeypatch):
    from src.source_access import session_origin as so
    from src.source_access.refusals import SourceAccessRefusal

    monkeypatch.setattr(so, "_get_session", chat_repo.get_session)
    monkeypatch.setattr("src.repositories.chat_session_repo", lambda: chat_repo)
    s = chat_repo.create_session(user_email="u@x", surface=Surface.API, agent_id="a1", origin="session")
    request = SimpleNamespace(state=SimpleNamespace(token_payload={"chat_session_id": s.id}))
    so.assert_session_reads_as_person(request, {"id": "u1"})

    so.mark_driven_by_agent_pat(s.id)

    for _ in range(2):
        with pytest.raises(SourceAccessRefusal) as exc:
            so.assert_session_reads_as_person(request, {"id": "u1"})
        assert exc.value.reason == "principal_unresolvable"


class _OriginKeepingManager:
    def __init__(self):
        self.sent: list[str] = []

    async def create_session(self, *, user_email, surface, agent_id=None, origin=None, **kwargs):
        from src.repositories import chat_session_repo

        return chat_session_repo().create_session(
            user_email=user_email, surface=surface, agent_id=agent_id, origin=origin
        )

    async def attach(self, chat_id, sink, is_primary: bool = True) -> None:
        await sink.send_json({"type": "done", "id": f"{chat_id}:1", "seq": 1})

    async def send_user_message(self, chat_id, text, **kwargs):
        self.sent.append(chat_id)

    async def detach_sink(self, chat_id, sink) -> None:
        return None


def test_the_agent_owner_driving_a_grantees_session_refuses_its_reads(state_backend, seeded_app_both, monkeypatch):
    if state_backend != "pg":
        pytest.skip("chat_sessions.origin is Postgres-only (A3)")
    import uuid

    from app.api import agent_sessions
    from app.auth.jwt import create_access_token
    from src.repositories import (
        agents_repo,
        resource_grants_repo,
        user_group_members_repo,
        user_groups_repo,
        users_repo,
    )
    from src.source_access import session_origin as so
    from src.source_access.refusals import SourceAccessRefusal

    users_repo().create(id="alice", email="alice@test.com", name="Alice")
    everyone = user_groups_repo().get_by_name("Everyone")
    for uid in ("alice", "analyst1"):
        user_group_members_repo().add_member(uid, everyone["id"], source="system_seed")
    resource_grants_repo().create(everyone["id"], "chat", "chat")
    agent_id = str(uuid.uuid4())
    agents_repo().create(id=agent_id, owner_user_id="alice", name="Shared", slug="shared")
    group = user_groups_repo().create(name="shared-runners", created_by="alice")
    user_group_members_repo().add_member("analyst1", group["id"], source="admin", added_by="alice")
    resource_grants_repo().create(group["id"], "agent", agent_id, assigned_by="alice")

    manager = _OriginKeepingManager()
    monkeypatch.setattr(agent_sessions, "get_current_chat_manager", lambda: manager)
    client = seeded_app_both["client"]
    bob = {"Authorization": f"Bearer {seeded_app_both['analyst_token']}"}
    alice = {"Authorization": f"Bearer {create_access_token('alice', 'alice@test.com')}"}

    def _start():
        r = client.post(f"/api/v1/agents/{agent_id}/sessions", json={}, headers=bob)
        assert r.status_code == 201, r.text
        return r.json()["session_id"]

    def _read(session_id):
        request = SimpleNamespace(state=SimpleNamespace(token_payload={"scope": "chat", "chat_session_id": session_id}))
        so.assert_session_reads_as_person(request, {"id": "analyst1", "email": "analyst@test.com"})

    own, driven = _start(), _start()
    for session_id, headers in ((own, bob), (driven, bob), (driven, alice)):
        r = client.post(f"/api/v1/sessions/{session_id}/messages", json={"input": "hi"}, headers=headers)
        assert r.status_code == 200, r.text

    _read(own)
    with pytest.raises(SourceAccessRefusal) as exc:
        _read(driven)
    assert exc.value.reason == "principal_unresolvable"
    assert exc.value.extra["session_origin"] == "foreign_driver"
    assert manager.sent == [own, driven, driven]


def _fork_env(chat_repo, monkeypatch):
    from src.source_access import session_origin as so

    monkeypatch.setattr(so, "_get_session", chat_repo.get_session)
    return so


def test_a_co_session_forked_from_an_escalated_session_inherits_the_refusal(chat_repo, monkeypatch):
    so = _fork_env(chat_repo, monkeypatch)
    source = chat_repo.create_session(user_email="u@x", surface=Surface.WEB, origin="foreign_driver")
    co = chat_repo.fork_session_as_co_session(
        source.id,
        owner_email="u@x",
        owner_user_id="u1",
        invitee_email="v@x",
        invitee_user_id="v1",
        origin=so.inherited_origin(source.id),
    )
    assert chat_repo.get_session(co.id).origin == "foreign_driver"
    private = chat_repo.fork_co_session_to_private(
        source_session_id=co.id, owner_email="v@x", origin=so.inherited_origin(co.id)
    )
    assert chat_repo.get_session(private).origin == "foreign_driver"
    from src.source_access.refusals import SourceAccessRefusal

    with pytest.raises(SourceAccessRefusal):
        so.assert_session_id_reads_as_person(private, {"id": "v1"})


def test_the_fork_routes_write_the_inherited_origin(monkeypatch):
    from app.api import chat_copresence

    calls: list[dict] = []

    class _Repo:
        def get_session_participants(self, sid):
            return [SimpleNamespace(user_email="v@x", left_at=None)]

        def get_session(self, sid):
            return SimpleNamespace(user_email="v@x", private_since=None)

        def fork_co_session_to_private(self, **kw):
            calls.append(kw)
            return "new"

    monkeypatch.setattr(chat_copresence, "_get_repo", lambda request: _Repo())
    monkeypatch.setattr(chat_copresence, "_engine_session_id", lambda request: None)
    monkeypatch.setattr(chat_copresence, "inherited_origin", lambda sid: f"inherited:{sid}")
    out = chat_copresence.fork("co_1", SimpleNamespace(), user={"id": "v1", "email": "v@x"}, conn=None)
    assert out == {"session_id": "new"}
    assert calls[0]["origin"] == "inherited:co_1"


@pytest.mark.parametrize("spelling", ["analyst@test.com", "Analyst@Test.COM"])
def test_inviting_yourself_is_refused_and_leaves_the_chat_unshared(state_backend, seeded_app_both, spelling):
    if state_backend != "pg":
        pytest.skip("chat_sessions.origin is Postgres-only (A3)")
    from app.chat.persistence import ChatRepository
    from src.repositories import resource_grants_repo, user_group_members_repo, user_groups_repo

    everyone = user_groups_repo().get_by_name("Everyone")
    user_group_members_repo().add_member("analyst1", everyone["id"], source="system_seed")
    resource_grants_repo().create(everyone["id"], "chat", "chat")
    client = seeded_app_both["client"]
    repo = ChatRepository(_open_duckdb(":memory:"))
    assert repo._participants_pg is not None
    client.app.state.chat_repo = repo
    chat = repo.create_session(user_email="analyst@test.com", surface=Surface.WEB)
    before = repo.get_session(chat.id).origin

    r = client.post(
        f"/api/chat/{chat.id}/invite",
        json={"invitee_email": spelling},
        headers={"Authorization": f"Bearer {seeded_app_both['analyst_token']}"},
    )

    assert r.status_code == 422, r.text
    assert r.json()["detail"]["error"] == "invitee_is_you"
    assert repo.get_session(chat.id).origin == before
