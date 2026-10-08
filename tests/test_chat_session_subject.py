"""The ``subject`` a profiled chat session reports — what the web chat shows
as "Discussing: <title> (vN)" above an ``artifact-discuss`` conversation.

Resolved server-side, as the caller, through the same rule the discuss
context and the agent read routes use (``agent_read_level``), so a grant
holder and a grantless public-link reader addressing by share id both get
it, and a caller who lost access gets nothing.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient

from tests.test_chat_api import TEST_USER, _make_app

USER = {"id": "u1", "email": "u1@test.com", "is_admin": False}


def _pub(**kw):
    base = {
        "id": "art1",
        "share_id": "shr_cur",
        "owner_user_id": "owner",
        "head_version": 3,
        "visibility": "instance",
        "instance_audience": "shared",
        "status": "live",
        "title": "Q3 revenue",
    }
    base.update(kw)
    return base


class _Repo:
    def __init__(self, pub):
        self.pub = pub
        self.calls = 0

    def get(self, ref):
        self.calls += 1
        return self.pub if ref == self.pub["id"] else None

    def get_by_share_id(self, ref):
        return self.pub if ref == self.pub.get("share_id") else None


def _no_grants(monkeypatch):
    from app.artifacts import access

    monkeypatch.setattr(access, "_group_ids", lambda uid: [])
    monkeypatch.setattr(access, "_read_grant_matches", lambda pid, groups: False)
    monkeypatch.setattr(access, "_level_for_groups", lambda pid, groups: None)
    monkeypatch.setattr(access, "_level_for_user", lambda pid, uid: None)


@pytest.fixture
def artifacts_host(monkeypatch):
    monkeypatch.setattr(
        "app.instance_config.artifacts_config",
        lambda: {"host": "artifacts.example.com", "external_access": "allow"},
    )


def test_summary_for_a_grant_holder(monkeypatch, artifacts_host):
    from app.chat.profile_context import profile_subject_summary

    monkeypatch.setattr("src.repositories.artifacts_repo", lambda: _Repo(_pub()))
    monkeypatch.setattr("app.artifacts.access.effective_level", lambda user, pub: "read")

    assert profile_subject_summary("artifact-discuss", "art1", USER) == {
        "kind": "artifact",
        "title": "Q3 revenue",
        "version": 3,
        "url": "https://artifacts.example.com/p/shr_cur",
        "suggested_questions": [],
    }


def test_summary_offers_no_questions_while_the_instance_switch_is_off(monkeypatch, artifacts_host):
    """Review round: the Discuss line's chips follow the instance switch like
    every other reader surface — off means no questions offered."""
    from app.chat.profile_context import profile_subject_summary

    monkeypatch.setattr(
        "src.repositories.artifacts_repo",
        lambda: _Repo(_pub(chat_suggested_questions=["Why?"])),
    )
    monkeypatch.setattr("app.artifacts.access.effective_level", lambda user, pub: "read")
    monkeypatch.setattr("app.instance_config.artifact_chat_enabled", lambda: False)
    got = profile_subject_summary("artifact-discuss", "art1", USER)
    assert got["title"] == "Q3 revenue" and got["suggested_questions"] == []


def test_summary_carries_the_editors_suggested_questions(monkeypatch, artifacts_host):
    """Issue #2983: the chips the web chat offers under the "Discussing" line
    come with the subject — resolved as the caller, by the same rule, so a
    public-link reader by share id gets them too. Only strings, never blank."""
    from app.chat.profile_context import profile_subject_summary

    monkeypatch.setattr(
        "src.repositories.artifacts_repo",
        lambda: _Repo(_pub(chat_suggested_questions=["Why?", "", 3, "How much?"])),
    )
    monkeypatch.setattr("app.artifacts.access.effective_level", lambda user, pub: "read")
    monkeypatch.setattr("app.instance_config.artifact_chat_enabled", lambda: True)
    got = profile_subject_summary("artifact-discuss", "art1", USER)
    assert got["suggested_questions"] == ["Why?", "How much?"]


def test_a_public_link_reader_gets_the_questions_by_share_id_only(monkeypatch, artifacts_host):
    from app.chat.profile_context import profile_subject_summary

    _no_grants(monkeypatch)
    monkeypatch.setattr(
        "src.repositories.artifacts_repo",
        lambda: _Repo(_pub(visibility="public", chat_suggested_questions=["Why?"])),
    )
    monkeypatch.setattr("app.instance_config.artifact_chat_enabled", lambda: True)
    assert profile_subject_summary("artifact-discuss", "shr_cur", USER)["suggested_questions"] == ["Why?"]
    assert profile_subject_summary("artifact-discuss", "art1", USER) is None


def test_summary_for_a_grantless_public_link_reader_by_share_id(monkeypatch, artifacts_host):
    from app.chat.profile_context import profile_subject_summary

    _no_grants(monkeypatch)
    monkeypatch.setattr("src.repositories.artifacts_repo", lambda: _Repo(_pub(visibility="public")))

    got = profile_subject_summary("artifact-discuss", "shr_cur", USER)
    assert got is not None and got["title"] == "Q3 revenue"
    # ...but never by the internal id, which outlives a link rotation.
    assert profile_subject_summary("artifact-discuss", "art1", USER) is None


def test_summary_truncates_a_long_title(monkeypatch, artifacts_host):
    from app.chat.profile_context import SUBJECT_TITLE_MAX, profile_subject_summary

    monkeypatch.setattr("src.repositories.artifacts_repo", lambda: _Repo(_pub(title="x" * 500)))
    monkeypatch.setattr("app.artifacts.access.effective_level", lambda user, pub: "read")

    title = profile_subject_summary("artifact-discuss", "art1", USER)["title"]
    assert SUBJECT_TITLE_MAX == 120
    assert len(title) == SUBJECT_TITLE_MAX
    assert title.endswith("…")


def test_summary_has_no_url_without_a_reader_host(monkeypatch):
    from app.chat.profile_context import profile_subject_summary

    monkeypatch.setattr("app.instance_config.artifacts_config", lambda: {"host": ""})
    monkeypatch.setattr("src.repositories.artifacts_repo", lambda: _Repo(_pub()))
    monkeypatch.setattr("app.artifacts.access.effective_level", lambda user, pub: "read")

    assert profile_subject_summary("artifact-discuss", "art1", USER)["url"] is None


def test_summary_is_none_for_an_unreadable_artifact(monkeypatch, artifacts_host):
    from app.chat.profile_context import profile_subject_summary

    monkeypatch.setattr("src.repositories.artifacts_repo", lambda: _Repo(_pub()))
    monkeypatch.setattr("app.artifacts.access.effective_level", lambda user, pub: None)

    assert profile_subject_summary("artifact-discuss", "art1", USER) is None


def test_summary_is_none_for_a_restricted_principal(monkeypatch, artifacts_host):
    from app.auth.session_principal import AgentPrincipal
    from app.chat.profile_context import profile_subject_summary

    monkeypatch.setattr("src.repositories.artifacts_repo", lambda: _Repo(_pub()))
    monkeypatch.setattr("app.artifacts.access.effective_level", lambda user, pub: "read")
    principal = AgentPrincipal(
        session_id="s", agent_id="a", owner_user_id="o", owner_email="o@test.com", intersection={}
    )

    assert profile_subject_summary("artifact-discuss", "art1", principal) is None


@pytest.mark.parametrize(
    ("profile", "subject"), [(None, "art1"), ("agent-builder", "art1"), ("artifact-discuss", None)]
)
def test_summary_is_none_for_other_sessions(profile, subject):
    from app.chat.profile_context import profile_subject_summary

    assert profile_subject_summary(profile, subject, USER) is None


def test_summary_never_raises(monkeypatch):
    """Cosmetic: a lookup failure (a DuckDB instance's typed 501, a DB error)
    must never fail the session route it rides on."""
    from app.chat.profile_context import profile_subject_summary

    def _boom():
        raise RuntimeError("db down")

    monkeypatch.setattr("src.repositories.artifacts_repo", _boom)
    assert profile_subject_summary("artifact-discuss", "art1", USER) is None


# ---------------------------------------------------------------------------
# The routes
# ---------------------------------------------------------------------------


def test_create_session_returns_the_subject(monkeypatch, artifacts_host):
    import app.api.chat as chat_mod

    monkeypatch.setattr(chat_mod, "render_profile_context", lambda profile, ctx, user: "ctx")
    monkeypatch.setattr("src.repositories.artifacts_repo", lambda: _Repo(_pub()))
    monkeypatch.setattr("app.artifacts.access.effective_level", lambda user, pub: "read")
    client = TestClient(_make_app(chat_enabled=True))

    r = client.post(
        "/api/chat/sessions",
        json={"surface": "web", "profile": "artifact-discuss", "profile_context": {"artifact_id": "art1"}},
    )
    assert r.status_code == 201, r.text
    assert r.json()["subject"] == {
        "kind": "artifact",
        "title": "Q3 revenue",
        "version": 3,
        "url": "https://artifacts.example.com/p/shr_cur",
        "suggested_questions": [],
    }


def test_plain_session_has_a_null_subject():
    client = TestClient(_make_app(chat_enabled=True))
    r = client.post("/api/chat/sessions", json={"surface": "web"})
    assert r.status_code == 201, r.text
    assert r.json()["subject"] is None


def test_session_list_reports_the_subject_of_a_reopened_discussion(monkeypatch, artifacts_host):
    """Reopening an artifact-discuss conversation from the rail shows the
    same line — the list row carries it (the session's profile and subject
    are Postgres-only columns, so the row is doubled here)."""
    from app.chat.types import ChatSession, Surface

    repo = _Repo(_pub())
    monkeypatch.setattr("src.repositories.artifacts_repo", lambda: repo)
    monkeypatch.setattr("app.artifacts.access.effective_level", lambda user, pub: "read")
    app = _make_app(chat_enabled=True)

    def _row(sid, profile=None, subject=None):
        return ChatSession(
            id=sid,
            user_email=TEST_USER["email"],
            surface=Surface.WEB,
            slack_channel_id=None,
            slack_thread_ts=None,
            title="t",
            started_at=datetime.now(UTC),
            last_message_at=None,
            message_count=2,
            archived=False,
            profile=profile,
            profile_subject_id=subject,
        )

    rows = [
        _row("c1", "artifact-discuss", "art1"),
        _row("c2", "artifact-discuss", "art1"),
        _row("c3"),
    ]
    app.state.chat_repo.list_sessions = lambda *a, **k: rows
    got = {s["id"]: s["subject"] for s in TestClient(app).get("/api/chat/sessions").json()}

    assert (
        got["c1"]
        == got["c2"]
        == {
            "kind": "artifact",
            "title": "Q3 revenue",
            "version": 3,
            "url": "https://artifacts.example.com/p/shr_cur",
            "suggested_questions": [],
        }
    )
    assert got["c3"] is None
    # Memoized per request: two rows about one artifact cost one lookup.
    assert repo.calls == 1


def test_session_list_resolves_subjects_off_the_event_loop(monkeypatch, artifacts_host):
    """The synchronous artifact read + grant check must not run inline on the
    event loop — the whole per-listing projection goes through one
    ``asyncio.to_thread`` call, not one thread hop per session."""
    import app.api.chat as chat_mod
    from app.chat.types import ChatSession, Surface

    repo = _Repo(_pub())
    monkeypatch.setattr("src.repositories.artifacts_repo", lambda: repo)
    monkeypatch.setattr("app.artifacts.access.effective_level", lambda user, pub: "read")

    calls: list[tuple] = []
    real_to_thread = chat_mod.asyncio.to_thread

    async def _spy_to_thread(func, *args, **kwargs):
        calls.append((func, args, kwargs))
        return await real_to_thread(func, *args, **kwargs)

    monkeypatch.setattr(chat_mod.asyncio, "to_thread", _spy_to_thread)
    app = _make_app(chat_enabled=True)

    def _row(sid, profile=None, subject=None):
        return ChatSession(
            id=sid,
            user_email=TEST_USER["email"],
            surface=Surface.WEB,
            slack_channel_id=None,
            slack_thread_ts=None,
            title="t",
            started_at=datetime.now(UTC),
            last_message_at=None,
            message_count=2,
            archived=False,
            profile=profile,
            profile_subject_id=subject,
        )

    rows = [_row("c1", "artifact-discuss", "art1"), _row("c2", "artifact-discuss", "art1"), _row("c3")]
    app.state.chat_repo.list_sessions = lambda *a, **k: rows
    got = {s["id"]: s["subject"] for s in TestClient(app).get("/api/chat/sessions").json()}

    assert got["c1"]["title"] == "Q3 revenue"
    # One thread hop for the whole listing, not one per session.
    subject_calls = [c for c in calls if c[0] is chat_mod._resolve_session_subjects]
    assert len(subject_calls) == 1


def test_session_list_caps_subject_resolution_at_fifty_distinct(monkeypatch, artifacts_host):
    """Beyond the cap, later distinct subjects are silently dropped — the
    row simply has no ``subject``, which the UI already tolerates."""
    from app.chat.types import ChatSession, Surface

    class _MultiRepo:
        def __init__(self, pubs):
            self.pubs = pubs

        def get(self, ref):
            return self.pubs.get(ref)

        def get_by_share_id(self, ref):
            return None

    pubs = {f"art{i}": _pub(id=f"art{i}", share_id=f"shr{i}", title=f"T{i}") for i in range(51)}
    monkeypatch.setattr("src.repositories.artifacts_repo", lambda: _MultiRepo(pubs))
    monkeypatch.setattr("app.artifacts.access.effective_level", lambda user, pub: "read")
    app = _make_app(chat_enabled=True)

    def _row(sid, i):
        return ChatSession(
            id=sid,
            user_email=TEST_USER["email"],
            surface=Surface.WEB,
            slack_channel_id=None,
            slack_thread_ts=None,
            title="t",
            started_at=datetime.now(UTC),
            last_message_at=None,
            message_count=1,
            archived=False,
            profile="artifact-discuss",
            profile_subject_id=f"art{i}",
        )

    rows = [_row(f"c{i}", i) for i in range(51)]
    app.state.chat_repo.list_sessions = lambda *a, **k: rows
    got = {s["id"]: s["subject"] for s in TestClient(app).get("/api/chat/sessions").json()}

    resolved = [v for v in got.values() if v is not None]
    assert len(resolved) == 50
    assert got["c50"] is None
