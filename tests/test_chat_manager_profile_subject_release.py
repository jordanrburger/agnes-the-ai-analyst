"""``release_profile_subject`` archives EVERY session carrying a given
``profile_subject_id``, with no user or profile filter (see
``src/repositories/chat_sessions_pg.py::release_profile_subject``). That is
correct for the agent builder, whose subject (a draft) has exactly one owner
and one live conversation about it — but wrong for ``artifact-discuss``,
whose subject (an artifact) many different users each hold their own
conversation about. ``ChatManager.create_session`` must call it only for a
profile whose subject is exclusive (``profile_subject_is_exclusive``);
calling it unconditionally would let one reader's "Discuss" silently archive
every other reader's conversation about the same artifact.
"""

from __future__ import annotations

import asyncio
import dataclasses
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.chat.config import ChatConfig
from app.chat.manager import ChatManager
from app.chat.persistence import ChatRepository
from app.chat.types import Surface
from app.chat.workdir import WorkdirManager
from tests._system_db import migrated_system_db


def _make_workdir_mgr(tmp_path: Path, repo: ChatRepository) -> WorkdirManager:
    bundled = tmp_path / "bundled"
    bundled.mkdir()
    (bundled / "CLAUDE.md").write_text("d")
    return WorkdirManager(
        data_dir=tmp_path / "data",
        repo=repo,
        bundled_template_dir=bundled,
        server_url="https://example",
        agnes_version="0.55.0",
        get_marketplace_sha=lambda: "sha-1",
        get_template_status=lambda: None,
    )


@pytest.fixture
def manager(tmp_path: Path) -> ChatManager:
    conn = migrated_system_db()
    repo = ChatRepository(conn)
    workdir_mgr = _make_workdir_mgr(tmp_path, repo)
    provider = MagicMock()
    provider.spawn = AsyncMock()
    return ChatManager(
        provider=provider,
        workdir_mgr=workdir_mgr,
        repo=repo,
        config=ChatConfig(enabled=True, concurrency_per_user=5, provider="docker"),
    )


def test_artifact_discuss_never_calls_release_profile_subject(manager: ChatManager, monkeypatch):
    calls: list[str] = []
    monkeypatch.setattr(manager._repo, "release_profile_subject", lambda subject: calls.append(subject) or 0)

    async def _run():
        await manager.create_session(
            user_email="a@x", surface=Surface.WEB, profile="artifact-discuss", profile_subject_id="art-1"
        )
        await manager.create_session(
            user_email="b@x", surface=Surface.WEB, profile="artifact-discuss", profile_subject_id="art-1"
        )

    asyncio.run(_run())

    assert calls == []


def test_agent_builder_still_calls_release_profile_subject(manager: ChatManager, monkeypatch):
    """Regression guard for the fix above: the exclusive-subject profile must
    keep its existing one-conversation-per-draft behaviour."""
    calls: list[str] = []
    monkeypatch.setattr(manager._repo, "release_profile_subject", lambda subject: calls.append(subject) or 0)

    async def _run():
        await manager.create_session(
            user_email="owner@x", surface=Surface.WEB, profile="agent-builder", profile_subject_id="agent-1"
        )

    asyncio.run(_run())

    assert calls == ["agent-1"]


def test_two_users_artifact_discuss_sessions_both_stay_unarchived(manager: ChatManager, monkeypatch):
    """End-to-end through the real (DuckDB-backed) repo: user B opening
    Discuss on the same artifact must not archive user A's conversation
    about it.

    ``archive_empty_user_sessions`` (the unrelated "+ New chat" empty-session
    GC, WEB-surface-only) is stubbed out here so this test isolates the
    profile-subject-release bug from that separate, legitimate mechanism —
    it would otherwise also archive an empty prior session of the SAME user
    and make this assertion about the wrong cause."""
    monkeypatch.setattr(manager._repo, "archive_empty_user_sessions", lambda *a, **k: None)

    async def _run():
        a1 = await manager.create_session(
            user_email="a@x", surface=Surface.WEB, profile="artifact-discuss", profile_subject_id="art-1"
        )
        b1 = await manager.create_session(
            user_email="b@x", surface=Surface.WEB, profile="artifact-discuss", profile_subject_id="art-1"
        )
        return a1, b1

    a1, b1 = asyncio.run(_run())

    for row_id, user_email in ((a1.id, "a@x"), (b1.id, "b@x")):
        found = manager._repo.get_session(row_id)
        assert found is not None, f"{row_id} was archived/removed"
        assert found.archived is False, f"{row_id} ({user_email}) was archived by a later session's creation"


def test_rebuild_profile_context_uses_the_artifact_subject(manager: ChatManager, monkeypatch):
    """After a respawn, an ``artifact-discuss`` session must rebuild its
    context from ``{"artifact_id": subject}``, not the agent-builder's
    hardcoded ``{"agent_id": subject}`` shape.

    ``profile_subject_id`` is Postgres-only (A3): the DuckDB-backed
    ``manager`` fixture drops it on write, so the session used here is built
    directly (``dataclasses.replace``) rather than round-tripped through
    ``create_session`` — the point under test is what ``_rebuild_profile_
    context`` DOES with a subject, not whether this backend can persist one."""
    import uuid

    from src.repositories import users_repo

    uid = f"u-{uuid.uuid4().hex[:12]}"
    email = f"{uid}@x"
    users_repo().create(id=uid, email=email, name="Rebuild Test User")

    captured: dict = {}

    def _fake_render(profile, context, user):
        captured["profile"] = profile
        captured["context"] = context
        return "rendered"

    monkeypatch.setattr("app.chat.profile_context.render_profile_context", _fake_render)

    async def _run():
        s = await manager.create_session(user_email=email, surface=Surface.WEB)
        return dataclasses.replace(s, profile_subject_id="art-42")

    session = asyncio.run(_run())
    text = manager._rebuild_profile_context(session, "artifact-discuss")

    assert text == "rendered"
    assert captured["profile"] == "artifact-discuss"
    assert captured["context"] == {"artifact_id": "art-42"}


def test_artifact_companion_never_calls_release_profile_subject(manager: ChatManager, monkeypatch):
    """Same rule as artifact-discuss (B10): many readers each hold their own
    companion conversation about one artifact — none may archive another's."""
    from app.chat.profile_context import profile_subject_is_exclusive
    from app.chat.profiles import ARTIFACT_COMPANION_SLUG

    assert profile_subject_is_exclusive(ARTIFACT_COMPANION_SLUG) is False
    calls = []
    monkeypatch.setattr(manager._repo, "release_profile_subject", lambda subject: calls.append(subject) or 0)

    async def _run():
        await manager.create_session(
            user_email="a@x", surface=Surface.WEB, profile=ARTIFACT_COMPANION_SLUG, profile_subject_id="shr_1"
        )
        await manager.create_session(
            user_email="b@x", surface=Surface.WEB, profile=ARTIFACT_COMPANION_SLUG, profile_subject_id="shr_1"
        )

    asyncio.run(_run())
    assert calls == []
