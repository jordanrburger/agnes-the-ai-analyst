from __future__ import annotations

from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock

import pytest

from tests.test_artifacts_companion_context import PIN_FP, PIN_ID, _agent, _AgentsRepo, _ArtifactsRepo, _pub

READER = {"id": "pgreader1", "email": "pg-reader@test.com", "is_admin": False}


@pytest.fixture
def engine(pg_engine):
    from pathlib import Path

    from alembic.config import Config

    from tests.db_pg._schema_replay import migrate_to_head

    root = Path(__file__).resolve().parents[2]
    cfg = Config(str(root / "alembic.ini"))
    cfg.set_main_option("script_location", str(root / "migrations"))
    cfg.attributes["sqlalchemy.url"] = str(pg_engine.url)
    migrate_to_head(cfg)
    return pg_engine


@pytest.fixture
def api(engine, monkeypatch):
    from fastapi import Depends, FastAPI
    from fastapi.testclient import TestClient

    from app.api.chat import require_chat_access
    from app.api.chat import router as chat_router
    from app.auth.dependencies import get_current_user
    from app.chat.config import ChatConfig
    from app.chat.manager import ChatManager
    from app.chat.persistence import ChatRepository
    from app.chat.workdir import WorkdirManager
    from src.duckdb_conn import _open_duckdb

    monkeypatch.setenv("DATABASE_URL", str(engine.url))
    repo = ChatRepository(_open_duckdb(":memory:"))
    assert repo._sessions_pg is not None

    provider = MagicMock()
    provider.spawn = AsyncMock()
    workdirs = MagicMock(spec=WorkdirManager)
    workdirs.ensure_user_workdir = MagicMock()
    workdirs.prepare_session_dir = MagicMock(return_value="/tmp/fake")

    app = FastAPI()
    app.include_router(chat_router)
    app.state.chat_repo = repo
    app.state.chat_manager = ChatManager(
        provider=provider, workdir_mgr=workdirs, repo=repo, config=ChatConfig(enabled=True, concurrency_per_user=3)
    )

    async def _granted(u: dict = Depends(get_current_user)) -> dict:
        return u

    app.dependency_overrides[get_current_user] = lambda: READER
    app.dependency_overrides[require_chat_access] = _granted

    state = {
        "artifacts": _ArtifactsRepo(_pub()),
        "agents": _AgentsRepo([_agent()]),
        "switch": True,
        "level": "read",
        "audits": [],
        "default_agent": "reader-default-agent",
    }
    monkeypatch.setattr("src.repositories.artifacts_repo", lambda: state["artifacts"])
    monkeypatch.setattr("src.repositories.agents_repo", lambda: state["agents"])
    monkeypatch.setattr("app.artifacts.access.effective_level", lambda user, pub: state["level"])
    monkeypatch.setattr("app.instance_config.artifact_chat_enabled", lambda: state["switch"])
    monkeypatch.setattr("app.instance_config.artifacts_config", lambda: {"host": "artifacts.example.com"})
    monkeypatch.setattr("src.initial_workspace.resolve_agent_prompt", lambda row: None)
    import app.api.chat as chat_mod

    monkeypatch.setattr(chat_mod, "_default_agent_id", lambda owner_user_id: state["default_agent"])
    monkeypatch.setattr(chat_mod, "log_safe", lambda **kw: state["audits"].append(kw))
    return {"client": TestClient(app), "repo": repo, "state": state}


class _Seeded:
    status_code = 201

    def __init__(self, session_id: str) -> None:
        self._id = session_id
        self.text = session_id

    def json(self) -> dict:
        return {"id": self._id}


def _post(api, context):
    from app.auth.dependencies import get_current_user
    from app.chat.artifact_companion import resolve_for_creation
    from app.chat.types import Surface

    user = api["client"].app.dependency_overrides[get_current_user]()
    resolution = resolve_for_creation(context, user)
    row = api["repo"].create_session(
        user_email=user["email"],
        surface=Surface.WEB,
        agent_id=api["state"]["default_agent"],
        profile="artifact-companion",
        profile_subject_id=str(context["artifact_id"]),
        profile_context=resolution.binding.as_dict(),
    )
    return _Seeded(row.id)


def test_a_new_companion_session_is_refused_on_postgres_too(api):
    resp = api["client"].post(
        "/api/chat/sessions",
        json={"surface": "web", "profile": "artifact-companion", "profile_context": {"artifact_id": "shr_cur"}},
    )
    assert resp.status_code == 410, resp.text
    assert resp.json()["detail"]["kind"] == "profile_retired"
    assert api["repo"].list_sessions(READER["email"], include_profiled=True) == []


def test_a_legacy_companion_session_is_listed_in_the_rail(api):
    resp = _post(api, {"artifact_id": "shr_cur", "version": "latest"})
    listed = api["client"].get("/api/chat/sessions")
    assert listed.status_code == 200, listed.text
    row = next(r for r in listed.json() if r["id"] == resp.json()["id"])
    assert row["artifact_chat"]["bound"] is True
    assert row["profile_context"] == {"version": 3}


def test_two_readers_keep_their_own_companion_sessions(api):
    """Non-exclusive subject: reader B opening a companion on the same
    artifact must not archive reader A's conversation."""
    first = _post(api, {"artifact_id": "shr_cur", "version": "latest"})
    assert first.status_code == 201
    other = {"id": "pgreader2", "email": "pg-reader2@test.com", "is_admin": False}
    app = api["client"].app
    from app.auth.dependencies import get_current_user

    app.dependency_overrides[get_current_user] = lambda: other
    second = _post(api, {"artifact_id": "shr_cur", "version": "latest"})
    assert second.status_code == 201, second.text
    assert api["repo"].get_session(first.json()["id"]).archived is False


# ---------------------------------------------------------------------------
# Continue the conversation: the listing projects the bound version (C3)
# ---------------------------------------------------------------------------


def test_the_companion_listing_projects_the_bound_version_and_nothing_else_of_the_binding(api):
    """The companion page adopts its earlier session only when the row says
    which version it is bound to. The listing projects exactly that —
    never the pin. (The subject line's version is PR B's concern.)"""
    resp = _post(api, {"artifact_id": "shr_cur", "version": 2})
    assert resp.status_code == 201, resp.text
    listed = api["client"].get("/api/chat/sessions?profile=artifact-companion&subject=shr_cur")
    assert listed.status_code == 200, listed.text
    rows = listed.json()
    assert [r["id"] for r in rows] == [resp.json()["id"]]
    assert rows[0]["profile_context"] == {"version": 2}
    assert "agent_id" not in rows[0]["profile_context"] and "artifact_id" not in rows[0]["profile_context"]


def test_a_plain_session_row_carries_no_profile_context(api):
    created = api["client"].post("/api/chat/sessions", json={"surface": "web"})
    assert created.status_code == 201, created.text
    rows = api["client"].get("/api/chat/sessions").json()
    row = next(r for r in rows if r["id"] == created.json()["id"])
    assert "profile_context" not in row


# ---------------------------------------------------------------------------
# "Open in full chat" (spec §11 P3)
# ---------------------------------------------------------------------------


def _open_full(api, chat_id: str):
    return api["client"].post(f"/api/chat/sessions/{chat_id}/open-in-full-chat")


def _seed_transcript(api, chat_id: str) -> list[tuple[str, str]]:
    # Ends on an answer: a trailing unanswered user row is a turn in flight
    # to the persisted-tail rule (see the busy tests below).
    rows = [
        ("user", "Selection from the document — verified …\nquote: grew 12 %\n\nWhy did it grow?"),
        ("assistant", "Because enterprise deals closed in Q3."),
        ("user", "And the EU?"),
        ("assistant", "Flat."),
    ]
    for role, content in rows:
        api["repo"].append_message(session_id=chat_id, role=role, content=content, sender_email=READER["email"])
    return rows


def test_open_in_full_chat_copies_the_whole_transcript_into_a_new_discuss_session(api):
    created = _post(api, {"artifact_id": "shr_cur", "version": 2})
    assert created.status_code == 201, created.text
    companion_id = created.json()["id"]
    rows = _seed_transcript(api, companion_id)

    resp = _open_full(api, companion_id)
    assert resp.status_code == 201, resp.text
    body = resp.json()
    new_id = body["id"]
    assert new_id != companion_id
    assert body["url"] == f"/chat?session={new_id}"
    assert body["messages_copied"] == 4

    new_row = api["repo"].get_session(new_id)
    assert new_row is not None and new_row.user_email == READER["email"]
    # A NEW full-policy session on the same artifact ref, as the reader's
    # default agent, with no companion binding of its own.
    assert new_row.profile == "artifact-discuss"
    assert new_row.profile_subject_id == "shr_cur"
    assert new_row.agent_id == "reader-default-agent"
    assert new_row.profile_context is None
    assert new_row.surface.value == "web"
    copied = api["repo"].list_messages(new_id)
    assert [(m.role, m.content) for m in copied] == rows
    assert all(m.sender_email == READER["email"] for m in copied)
    assert new_row.message_count == 4
    # The companion is never upgraded in place: untouched, still a companion.
    old_row = api["repo"].get_session(companion_id)
    assert old_row.profile == "artifact-companion" and old_row.archived is False
    assert {k: old_row.profile_context[k] for k in ("artifact_id", "version", "agent_id")} == {
        "artifact_id": "shr_cur",
        "version": 2,
        "agent_id": PIN_ID,
    }
    assert [m.content for m in api["repo"].list_messages(companion_id)] == [c for _, c in rows]
    listed = {s["id"] for s in api["client"].get("/api/chat/sessions").json()}
    assert new_id in listed and companion_id in listed
    audits = [a for a in api["state"]["audits"] if a["action"] == "chat.session.open_in_full_chat"]
    assert len(audits) == 1
    assert audits[0]["resource"] == f"session:{new_id}"
    assert audits[0]["params"] == {"source_session_id": companion_id, "messages": 4, "uploads_rescoped": 0}


def test_open_in_full_chat_rescopes_a_selection_image_the_companion_could_see(api):
    from src.repositories import chat_uploads_repo

    created = _post(api, {"artifact_id": "shr_cur", "version": 2})
    assert created.status_code == 201, created.text
    companion_id = created.json()["id"]
    image = "artifact-selection-20260929-100000-abcdef01-1.png"
    foreign = "artifact-selection-20260929-100000-abcdef01-2.png"
    chat_uploads_repo().record_upload(owner_email=READER["email"], chat_id=companion_id, filename=image)
    chat_uploads_repo().record_upload(owner_email=READER["email"], chat_id="chat_elsewhere", filename=foreign)
    for role, content in (
        ("user", f'Selection {{"images": ["uploads/{image}", "uploads/{foreign}"]}}\n\nWhat is this?'),
        ("assistant", "A bar chart."),
    ):
        api["repo"].append_message(session_id=companion_id, role=role, content=content, sender_email=READER["email"])

    resp = _open_full(api, companion_id)
    assert resp.status_code == 201, resp.text
    new_id = resp.json()["id"]
    assert image in chat_uploads_repo().visible_filenames(READER["email"], new_id)
    assert image in chat_uploads_repo().visible_filenames(READER["email"], companion_id)
    assert foreign not in chat_uploads_repo().visible_filenames(READER["email"], new_id)
    audits = [a for a in api["state"]["audits"] if a["action"] == "chat.session.open_in_full_chat"]
    assert audits[-1]["params"]["uploads_rescoped"] == 1


def test_open_in_full_chat_copies_an_empty_transcript_too(api):
    created = _post(api, {"artifact_id": "shr_cur", "version": "latest"})
    resp = _open_full(api, created.json()["id"])
    assert resp.status_code == 201, resp.text
    assert resp.json()["messages_copied"] == 0
    assert api["repo"].list_messages(resp.json()["id"]) == []


def test_open_in_full_chat_refuses_when_the_binding_no_longer_validates(api):
    """The same gates every companion turn passes: a reader who lost the
    artifact gets 404, a switched-off chat 409 — and no session is made."""
    created = _post(api, {"artifact_id": "shr_cur", "version": "latest"})
    companion_id = created.json()["id"]
    before = len(api["repo"].list_sessions(READER["email"], include_profiled=True))

    api["state"]["switch"] = False
    resp = _open_full(api, companion_id)
    assert resp.status_code == 409, resp.text
    assert resp.json()["detail"] == {"error": "artifact_chat_disabled"}

    api["state"]["switch"] = True
    api["state"]["artifacts"] = _ArtifactsRepo(_pub(chat_agent_id=None))
    resp = _open_full(api, companion_id)
    assert resp.status_code == 409, resp.text
    assert resp.json()["detail"] == {"error": "companion_pin_changed"}

    api["state"]["artifacts"] = _ArtifactsRepo(_pub())
    api["state"]["level"] = None
    resp = _open_full(api, companion_id)
    assert resp.status_code == 404, resp.text
    assert resp.json()["detail"] == {"error": "artifact_not_found"}
    assert len(api["repo"].list_sessions(READER["email"], include_profiled=True)) == before
    assert not [a for a in api["state"]["audits"] if a["action"] == "chat.session.open_in_full_chat"]


def test_open_in_full_chat_is_for_the_owner_of_a_companion_only(api):
    created = _post(api, {"artifact_id": "shr_cur", "version": "latest"})
    companion_id = created.json()["id"]
    plain = api["client"].post("/api/chat/sessions", json={"surface": "web"}).json()["id"]

    # Not a companion: nothing to open in full — the session is already one.
    resp = _open_full(api, plain)
    assert resp.status_code == 409, resp.text
    assert resp.json()["detail"] == {"error": "not_a_companion_session"}
    # Unknown session: the ordinary 404.
    assert _open_full(api, "chat_nope").status_code == 404
    # Somebody else's companion: the same 404, no existence leak.
    other = {"id": "pgreader2", "email": "pg-reader2@test.com", "is_admin": False}
    from app.auth.dependencies import get_current_user

    api["client"].app.dependency_overrides[get_current_user] = lambda: other
    assert _open_full(api, companion_id).status_code == 404


# ---------------------------------------------------------------------------
# Review round: version-scoped finder, refused rows flagged, busy copy
# ---------------------------------------------------------------------------


def _find(api, ref: str, version: int | None = None):
    url = f"/api/chat/sessions?profile=artifact-companion&subject={ref}"
    if version is not None:
        url += f"&version={version}"
    return api["client"].get(url)


def test_the_finder_takes_a_version_so_an_older_versions_session_is_found_again(api):
    """Without it the finder answered the NEWEST companion per subject, so
    `?v=3` never found v3's conversation once a v4 one existed."""
    v2 = _post(api, {"artifact_id": "shr_cur", "version": 2}).json()["id"]
    # A conversation with a message: creating another session archives the
    # caller's EMPTY ones (`archive_empty_user_sessions`), which is the
    # ordinary rule for every profile and not what this test is about.
    api["repo"].append_message(session_id=v2, role="user", content="about v2", sender_email=READER["email"])
    v3 = _post(api, {"artifact_id": "shr_cur", "version": 3}).json()["id"]
    # Without a version: the newest conversation WITH a message (v2 — the
    # empty v3 does not hide it, see `test_the_finder_prefers_…`); once v3
    # has one it is the newest.
    assert [r["id"] for r in _find(api, "shr_cur").json()] == [v2]
    api["repo"].append_message(session_id=v3, role="user", content="about v3", sender_email=READER["email"])
    assert [r["id"] for r in _find(api, "shr_cur").json()] == [v3]
    assert [r["id"] for r in _find(api, "shr_cur", 3).json()] == [v3]
    assert [r["id"] for r in _find(api, "shr_cur", 2).json()] == [v2]
    assert _find(api, "shr_cur", 1).json() == []
    assert _find(api, "shr_cur", 2).json()[0]["profile_context"] == {"version": 2}
    # The repository method takes it too, and the facade forwards it.
    assert api["repo"].find_profile_session(READER["email"], "artifact-companion", "shr_cur", version=2).id == v2
    assert api["repo"].find_profile_session(READER["email"], "artifact-companion", "shr_cur").id == v3


def test_the_finder_flags_a_companion_row_the_server_would_refuse(api):
    """A binding that no longer validates (pin cleared, chat off) traps a
    reader who reloads: the page adopted the row and every send was
    refused. The finder now says so — `profile_context.refused` names the
    gate's reason — so the page starts a fresh conversation instead."""
    sid = _post(api, {"artifact_id": "shr_cur", "version": 3}).json()["id"]
    assert "refused" not in _find(api, "shr_cur", 3).json()[0]["profile_context"]
    api["state"]["artifacts"] = _ArtifactsRepo(_pub(chat_agent_id=None))
    rows = _find(api, "shr_cur", 3).json()
    assert [r["id"] for r in rows] == [sid]
    assert rows[0]["profile_context"] == {"version": 3, "refused": "companion_pin_changed"}
    api["state"]["artifacts"] = _ArtifactsRepo(_pub())
    api["state"]["switch"] = False
    assert _find(api, "shr_cur", 3).json()[0]["profile_context"]["refused"] == "artifact_chat_disabled"


def test_open_in_full_chat_refuses_while_a_turn_is_in_flight(api, monkeypatch):
    """Copying mid-turn would carry a partial transcript: the answer being
    written is not persisted yet. Refused with `409 companion_busy`; the
    page's button is disabled while busy too, this is the server's half."""
    created = _post(api, {"artifact_id": "shr_cur", "version": "latest"})
    companion_id = created.json()["id"]
    mgr = api["client"].app.state.chat_manager
    monkeypatch.setattr(mgr, "is_turn_in_flight", lambda chat_id: chat_id == companion_id)
    resp = _open_full(api, companion_id)
    assert resp.status_code == 409, resp.text
    assert resp.json()["detail"] == {"error": "companion_busy"}
    assert not [a for a in api["state"]["audits"] if a["action"] == "chat.session.open_in_full_chat"]
    monkeypatch.setattr(mgr, "is_turn_in_flight", lambda chat_id: False)
    assert _open_full(api, companion_id).status_code == 201


# ---------------------------------------------------------------------------
# "Busy" is decided across gateways, not by the local manager
# ---------------------------------------------------------------------------


def test_open_in_full_chat_trusts_the_published_session_status_over_the_local_manager(api, monkeypatch):
    """`is_turn_in_flight` knows only the sessions THIS gateway hosts. The
    owning gateway publishes every turn flip to the coordination KV
    (`app/chat/session_status.py`); that snapshot is the cross-gateway
    answer, and it wins over a local "idle" for a session hosted elsewhere."""
    import app.api.chat as chat_mod

    companion_id = _post(api, {"artifact_id": "shr_cur", "version": "latest"}).json()["id"]
    mgr = api["client"].app.state.chat_manager
    monkeypatch.setattr(mgr, "is_turn_in_flight", lambda chat_id: False)
    for state in ("running", "awaiting_approval", "awaiting_answer"):
        monkeypatch.setattr(
            chat_mod,
            "read_session_status",
            lambda chat_id, _s=state: {"chat_id": chat_id, "state": _s, "at": datetime.now(UTC).isoformat()},
        )
        resp = _open_full(api, companion_id)
        assert resp.status_code == 409, (state, resp.text)
        assert resp.json()["detail"] == {"error": "companion_busy"}
    monkeypatch.setattr(chat_mod, "read_session_status", lambda chat_id: {"chat_id": chat_id, "state": "idle"})
    assert _open_full(api, companion_id).status_code == 201


def test_open_in_full_chat_falls_back_to_the_persisted_tail_when_no_status_was_published(api, monkeypatch):
    """No snapshot (never published, expired, coordination down): the
    persisted transcript decides. A user turn with no answer after it is a
    turn in flight — unless it is older than `chat.companion_copy_stale_
    after_seconds`, after which it is taken as abandoned and copied."""
    from datetime import datetime, timedelta

    import app.api.chat as chat_mod

    companion_id = _post(api, {"artifact_id": "shr_cur", "version": "latest"}).json()["id"]
    mgr = api["client"].app.state.chat_manager
    monkeypatch.setattr(mgr, "is_turn_in_flight", lambda chat_id: False)
    monkeypatch.setattr(chat_mod, "read_session_status", lambda chat_id: None)
    monkeypatch.setattr(
        "app.instance_config.get_value",
        lambda *keys, default=None: 600 if keys == ("chat", "companion_copy_stale_after_seconds") else default,
    )
    # Empty transcript: nothing in flight.
    assert _open_full(api, companion_id).status_code == 201
    # A fresh, unanswered question: in flight.
    api["repo"].append_message(session_id=companion_id, role="user", content="q1", sender_email=READER["email"])
    resp = _open_full(api, companion_id)
    assert resp.status_code == 409 and resp.json()["detail"] == {"error": "companion_busy"}
    # Answered: idle.
    api["repo"].append_message(session_id=companion_id, role="assistant", content="a1")
    assert _open_full(api, companion_id).status_code == 201
    # Unanswered but older than the window: abandoned, copied.
    stale = api["repo"].append_message(session_id=companion_id, role="user", content="q2", sender_email=READER["email"])
    import sqlalchemy as sa

    with api["repo"]._messages_pg._engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE chat_messages SET created_at = :at WHERE id = :id"),
            {"at": datetime.now(UTC) - timedelta(seconds=601), "id": stale.id},
        )
    assert _open_full(api, companion_id).status_code == 201
    assert _open_full(api, companion_id).json()["messages_copied"] == 3


def test_a_stale_busy_status_does_not_block_the_copy_forever(api, monkeypatch):
    """A gateway killed mid-turn never publishes its idle transition, and the
    snapshot lives for days. A busy snapshot older than the staleness window
    is ignored and the persisted transcript decides; a fresh one still wins."""
    from datetime import UTC, datetime, timedelta

    import app.api.chat as chat_mod

    companion_id = _post(api, {"artifact_id": "shr_cur", "version": "latest"}).json()["id"]
    mgr = api["client"].app.state.chat_manager
    monkeypatch.setattr(mgr, "is_turn_in_flight", lambda chat_id: False)
    monkeypatch.setattr(
        "app.instance_config.get_value",
        lambda *keys, default=None: 600 if keys == ("chat", "companion_copy_stale_after_seconds") else default,
    )
    api["repo"].append_message(session_id=companion_id, role="user", content="q", sender_email=READER["email"])
    api["repo"].append_message(session_id=companion_id, role="assistant", content="a")

    old = (datetime.now(UTC) - timedelta(seconds=601)).isoformat()
    monkeypatch.setattr(chat_mod, "read_session_status", lambda chat_id: {"state": "running", "at": old})
    assert _open_full(api, companion_id).status_code == 201

    fresh = datetime.now(UTC).isoformat()
    monkeypatch.setattr(chat_mod, "read_session_status", lambda chat_id: {"state": "running", "at": fresh})
    resp = _open_full(api, companion_id)
    assert resp.status_code == 409 and resp.json()["detail"] == {"error": "companion_busy"}


def test_a_copy_that_fails_midway_leaves_no_partial_conversation(api, monkeypatch):
    """The target session is created before the transcript is copied; a read
    or write failure part-way must not leave a half-copied conversation in
    the rail (nor hold a concurrency slot). The target is removed and the
    request fails cleanly, so a retry starts from nothing."""
    from app.chat.persistence import ChatRepository

    companion_id = _post(api, {"artifact_id": "shr_cur", "version": "latest"}).json()["id"]
    for i in range(3):
        api["repo"].append_message(session_id=companion_id, role="user", content=f"q{i}", sender_email=READER["email"])
        api["repo"].append_message(session_id=companion_id, role="assistant", content=f"a{i}")
    before = {s.id for s in api["repo"].list_sessions(READER["email"])}

    real_append = ChatRepository.append_message
    calls = {"n": 0}

    def flaky_append(self, *args, **kwargs):
        calls["n"] += 1
        if calls["n"] == 3:
            raise RuntimeError("database went away")
        return real_append(self, *args, **kwargs)

    monkeypatch.setattr(ChatRepository, "append_message", flaky_append)
    resp = _open_full(api, companion_id)
    assert resp.status_code == 503, resp.text
    assert resp.json()["detail"] == {"error": "copy_failed"}
    monkeypatch.setattr(ChatRepository, "append_message", real_append)
    after = {s.id for s in api["repo"].list_sessions(READER["email"])}
    assert after == before  # no half-copied discuss session left behind
    assert _open_full(api, companion_id).status_code == 201  # a retry starts clean


# ---------------------------------------------------------------------------
# The reader is leaving the companion: its runner is released to make room
# ---------------------------------------------------------------------------


def _cap_stub(monkeypatch, mgr, *, counted: tuple[str, ...], fits_after_release: bool):
    """`create_session` refuses at the cap while nothing has been released,
    naming `counted` as the sessions holding the slots; after a release it
    goes through (or keeps refusing, when OTHER sessions hold the cap)."""
    from app.chat.manager import ConcurrencyCapHit

    real_create = mgr.create_session
    kills: list[tuple] = []

    async def _kill(chat_id, *, reason, revoke_preview_tokens=True):
        kills.append((chat_id, reason, revoke_preview_tokens))

    # The companion's runner lives on THIS gateway (the only case a release
    # from here can free a slot).
    monkeypatch.setattr(mgr, "is_live_here", lambda chat_id: chat_id in counted or not counted)

    async def _create(*args, **kwargs):
        if not kills or not fits_after_release:
            raise ConcurrencyCapHit("user has 1 active sessions; cap = 1", active=1, cap=1, session_ids=counted)
        return await real_create(*args, **kwargs)

    monkeypatch.setattr(mgr, "kill", _kill)
    monkeypatch.setattr(mgr, "create_session", _create)
    return kills


def test_open_in_full_chat_releases_the_companions_runner_when_it_holds_the_last_slot(api, monkeypatch):
    """Found live: a reader with several conversations open hit the per-user
    cap on the discuss session the copy creates — refused with
    `concurrency_cap` although the one conversation they were leaving was
    holding a slot. The companion's runner is released first (the row stays,
    never archived, so the page can resume it) and the create is retried.
    The companion carries a transcript, as one the page offers the button
    on does."""
    companion_id = _post(api, {"artifact_id": "shr_cur", "version": "latest"}).json()["id"]
    rows = _seed_transcript(api, companion_id)
    mgr = api["client"].app.state.chat_manager
    kills = _cap_stub(monkeypatch, mgr, counted=(companion_id,), fits_after_release=True)
    resp = _open_full(api, companion_id)
    assert resp.status_code == 201, resp.text
    assert resp.json()["messages_copied"] == len(rows)
    # Released narrowly: the row is never archived and the reader's data-app
    # preview tokens are not revoked for leaving a companion.
    assert kills == [(companion_id, "open_in_full_chat", False)]
    row = api["repo"].get_session(companion_id)
    assert row is not None and row.archived is False
    assert resp.json()["id"] != companion_id
    assert [a for a in api["state"]["audits"] if a["action"] == "chat.session.open_in_full_chat"]


def test_open_in_full_chat_leaves_the_companion_alone_when_other_sessions_hold_the_cap(api, monkeypatch):
    """The cap named OTHER conversations: releasing the companion would free
    nothing, so it is left exactly as it was and the structured 429 is the
    answer."""
    companion_id = _post(api, {"artifact_id": "shr_cur", "version": "latest"}).json()["id"]
    _seed_transcript(api, companion_id)
    mgr = api["client"].app.state.chat_manager
    kills = _cap_stub(monkeypatch, mgr, counted=("chat_other_1",), fits_after_release=True)
    before = {s.id for s in api["repo"].list_sessions(READER["email"], include_profiled=True)}
    resp = _open_full(api, companion_id)
    assert resp.status_code == 429, resp.text
    detail = resp.json()["detail"]
    assert detail["kind"] == "concurrency_cap" and detail["open"] == 1 and detail["cap"] == 1
    assert kills == []
    assert {s.id for s in api["repo"].list_sessions(READER["email"], include_profiled=True)} == before


def test_open_in_full_chat_retries_once_and_answers_429_when_the_release_did_not_make_room(api, monkeypatch):
    """The companion held a slot (or the cap could not say — an empty
    `session_ids` from the producer-side path), it was released, and the
    retry still hit the cap: one release, one retry, the structured 429."""
    companion_id = _post(api, {"artifact_id": "shr_cur", "version": "latest"}).json()["id"]
    _seed_transcript(api, companion_id)
    mgr = api["client"].app.state.chat_manager
    kills = _cap_stub(monkeypatch, mgr, counted=(), fits_after_release=False)
    resp = _open_full(api, companion_id)
    assert resp.status_code == 429, resp.text
    assert resp.json()["detail"]["kind"] == "concurrency_cap"
    assert kills == [(companion_id, "open_in_full_chat", False)]
    assert api["repo"].get_session(companion_id).archived is False


def test_open_in_full_chat_does_not_release_a_companion_this_gateway_does_not_hold(api, monkeypatch):
    """Review: the general kill path archives the row on the cross-gateway
    branch and revokes preview tokens; the release here is only ever the
    local runner. A companion counted by the cap but not live on this
    gateway answers the 429 untouched."""
    companion_id = _post(api, {"artifact_id": "shr_cur", "version": "latest"}).json()["id"]
    _seed_transcript(api, companion_id)
    mgr = api["client"].app.state.chat_manager
    kills = _cap_stub(monkeypatch, mgr, counted=(companion_id,), fits_after_release=True)
    monkeypatch.setattr(mgr, "is_live_here", lambda chat_id: False)
    resp = _open_full(api, companion_id)
    assert resp.status_code == 429, resp.text
    assert kills == [] and api["repo"].get_session(companion_id).archived is False


def test_the_finder_prefers_the_newest_conversation_that_has_a_message(api):
    """ "New conversation" on the companion page drops the adoption and the
    next Send creates a fresh session; a fresh session the server refused
    before its first message (or one still being created) is EMPTY and
    newer. On reload the page must get the conversation the reader was
    actually having back, not an empty newer row — so the finder orders
    rows with a message first, then newest; an only-empty row is still
    found (there is nothing else to continue)."""
    first = _post(api, {"artifact_id": "shr_cur", "version": 3}).json()["id"]
    assert [r["id"] for r in _find(api, "shr_cur", 3).json()] == [first], "an only-empty row is still found"
    api["repo"].append_message(session_id=first, role="user", content="q1", sender_email=READER["email"])
    api["repo"].append_message(session_id=first, role="assistant", content="a1")
    fresh = _post(api, {"artifact_id": "shr_cur", "version": 3}).json()["id"]
    assert fresh != first
    # Newer but empty: the conversation with messages wins.
    assert [r["id"] for r in _find(api, "shr_cur", 3).json()] == [first]
    assert api["repo"].find_profile_session(READER["email"], "artifact-companion", "shr_cur", version=3).id == first
    # Once the fresh one has a message it is the newest conversation.
    api["repo"].append_message(session_id=fresh, role="user", content="q2", sender_email=READER["email"])
    assert [r["id"] for r in _find(api, "shr_cur", 3).json()] == [fresh]
    # Neither row was archived or deleted by any of this.
    assert api["repo"].get_session(first).archived is False and api["repo"].get_session(fresh).archived is False


def test_open_in_full_chat_does_not_let_the_empty_session_sweep_archive_a_released_empty_companion(api, monkeypatch):
    """Devin: releasing an EMPTY companion and retrying the create let
    `create_session`'s empty-session sweep archive the very session being
    copied. The source is excluded from that sweep for this create
    (`keep_session_ids`), so it stays resumable — with nothing copied."""
    companion_id = _post(api, {"artifact_id": "shr_cur", "version": "latest"}).json()["id"]
    mgr = api["client"].app.state.chat_manager
    kills = _cap_stub(monkeypatch, mgr, counted=(companion_id,), fits_after_release=True)
    resp = _open_full(api, companion_id)
    assert resp.status_code == 201, resp.text
    assert resp.json()["messages_copied"] == 0
    assert kills == [(companion_id, "open_in_full_chat", False)]
    row = api["repo"].get_session(companion_id)
    assert row is not None and row.archived is False


# ---------------------------------------------------------------------------
# artifact-discuss bound to the artifact's chat settings (#2983)
# ---------------------------------------------------------------------------


def _post_bound(api, ref: str = "shr_cur"):
    return api["client"].post(
        "/api/chat/sessions",
        json={"surface": "web", "profile": "artifact-discuss", "profile_context": {"artifact_id": ref, "ask": True}},
    )


def _find_bound(api, ref: str):
    listed = api["client"].get(f"/api/chat/sessions?profile=artifact-discuss&subject={ref}")
    assert listed.status_code == 200, listed.text
    return listed.json()


def test_a_bound_discuss_session_stores_the_server_owned_binding(api):
    resp = _post_bound(api)
    assert resp.status_code == 201, resp.text
    body = resp.json()
    row = api["repo"].get_session(body["id"])
    assert row.profile == "artifact-discuss" and row.profile_subject_id == "shr_cur"
    assert row.profile_context == {
        "kind": "artifact_chat",
        "artifact_id": "shr_cur",
        "agent_id": PIN_ID,
        "pin_fingerprint": PIN_FP,
    }
    assert body["artifact_chat"] == {"bound": True}
    # The reader's own default agent, never the pin.
    assert body["agent_id"] == "reader-default-agent" == row.agent_id
    # A bound Discuss conversation follows the head.
    assert body["subject"]["version"] == 3


def test_the_finder_matches_the_subject_by_share_id_and_internal_id(api):
    """PM decision 3: adopt the newest bound conversation — whichever ref the
    page was opened by, a conversation started by the other one is found."""
    by_share = _post_bound(api, "shr_cur")
    assert by_share.status_code == 201, by_share.text
    for ref in ("shr_cur", "art1"):
        rows = _find_bound(api, ref)
        assert [r["id"] for r in rows] == [by_share.json()["id"]]
        assert rows[0]["artifact_chat"] == {"bound": True}
        assert "profile_context" not in rows[0], "nothing of the binding leaves the server"

    by_id = _post_bound(api, "art1")
    assert by_id.status_code == 201, by_id.text
    for ref in ("shr_cur", "art1"):
        assert [r["id"] for r in _find_bound(api, ref)] == [by_id.json()["id"]], "the newest wins"


def test_the_finder_never_adopts_an_unbound_discuss_conversation(api):
    plain = api["client"].post(
        "/api/chat/sessions",
        json={"surface": "web", "profile": "artifact-discuss", "profile_context": {"artifact_id": "shr_cur"}},
    )
    assert plain.status_code == 201, plain.text
    assert plain.json()["artifact_chat"] == {"bound": False}
    assert _find_bound(api, "shr_cur") == []


def test_a_bound_row_the_gate_would_refuse_says_why(api):
    resp = _post_bound(api)
    assert resp.status_code == 201, resp.text
    api["state"]["artifacts"] = _ArtifactsRepo(_pub(chat_agent_id=None))
    rows = _find_bound(api, "shr_cur")
    assert rows[0]["artifact_chat"] == {"bound": True, "refused": "companion_pin_changed"}


def test_a_bound_discuss_session_stays_in_the_rail(api):
    resp = _post_bound(api)
    assert resp.status_code == 201, resp.text
    rows = api["client"].get("/api/chat/sessions").json()
    row = next(r for r in rows if r["id"] == resp.json()["id"])
    assert row["artifact_chat"] == {"bound": True}


def test_another_readers_bound_conversation_is_never_found(api):
    first = _post_bound(api)
    assert first.status_code == 201
    other = {"id": "pgreader2", "email": "pg-reader2@test.com", "is_admin": False}
    from app.auth.dependencies import get_current_user

    api["client"].app.dependency_overrides[get_current_user] = lambda: other
    assert _find_bound(api, "shr_cur") == []


@pytest.mark.parametrize("on_engine", [True, False])
def test_the_finder_refuses_a_row_the_engine_cannot_refresh(api, on_engine):
    """The pin's instructions changed since the conversation was created. On
    the kai-agent engine (which cannot refresh a running persona) every turn
    would be refused with `companion_persona_changed`, so the finder says so
    and the page starts a new conversation; a native provider respawns with
    the new persona, so the row stays adoptable there."""
    resp = _post_bound(api)
    assert resp.status_code == 201, resp.text
    api["client"].app.state.chat_manager._provider.provides_own_credentials = on_engine
    api["state"]["agents"] = _AgentsRepo([_agent(system_prompt="You are someone else now.")])
    (row,) = _find_bound(api, "shr_cur")
    if on_engine:
        assert row["artifact_chat"] == {"bound": True, "refused": "companion_persona_changed"}
    else:
        assert row["artifact_chat"] == {"bound": True}
