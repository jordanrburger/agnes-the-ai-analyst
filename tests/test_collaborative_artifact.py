from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import HTTPException

import app.api.artifacts as artifacts_api
from app.api import collaborative_artifact as ca
from app.api import sharing
from app.artifacts import access
from src import audit_helpers, repositories
from src.artifacts.errors import Finalized
from src.artifacts.grants import GrantDiff
from src.chat_channels import collaborative as cs

OWNER = {"id": "u-owner", "email": "owner@example.com", "active": True}
PETR = {"id": "u-petr", "email": "petr@example.com", "active": True}
RENAT = {"id": "u-renat", "email": "renat@example.com", "active": True}
PEOPLE = {p["id"]: p for p in (OWNER, PETR, RENAT)}
ARTIFACT = {
    "id": "art-1",
    "owner_user_id": OWNER["id"],
    "title": "CEO report",
    "share_id": "s-1",
    "head_version": 3,
    "status": "draft",
    "visibility": "instance",
    "instance_audience": "shared",
}
CHANNEL = {
    "id": "ch-1",
    "kind": "collaborative_session",
    "context_mode": "contributed",
    "main_thread_id": "th-main",
    "artifact_id": ARTIFACT["id"],
}


class _Channels:
    def __init__(self, members: list[str]) -> None:
        self.members = members
        self.set_calls: list[tuple[str, str]] = []
        self.set_result = True

    def get_member(self, channel_id: str, user_id: str) -> dict | None:
        return {"user_id": user_id, "role": "member"} if user_id in self.members else None

    def list_members(self, channel_id: str) -> list[dict]:
        return [{"user_id": uid, "role": "member"} for uid in self.members]

    def set_artifact(self, channel_id: str, artifact_id: str) -> bool:
        self.set_calls.append((channel_id, artifact_id))
        return self.set_result

    def get_channel(self, channel_id: str) -> dict:
        return {**CHANNEL, "artifact_id": "art-other"}


class _Users:
    def get_by_id(self, user_id: str) -> dict | None:
        return PEOPLE.get(user_id)


class _Artifacts:
    def __init__(self, *artifacts: dict) -> None:
        self.rows = {a["id"]: a for a in artifacts}
        self.grants: list[dict] = []

    def get(self, artifact_id: str) -> dict | None:
        return self.rows.get(artifact_id)

    def user_grants_for(self, artifact_id: str) -> list[dict]:
        return self.grants


class _Service:
    def __init__(self, error: Exception | None = None) -> None:
        self.error = error
        self.calls: list[tuple[str, dict]] = []

    def _record(self, name: str, kwargs: dict) -> None:
        self.calls.append((name, kwargs))
        if self.error is not None:
            raise self.error

    def create(self, **kwargs: Any) -> dict:
        self._record("create", kwargs)
        return {
            "id": "art-new",
            "title": kwargs["title"],
            "share_id": "s-new",
            "head_version": 1,
            "visibility": "instance",
        }

    def submit_version(self, **kwargs: Any) -> dict:
        self._record("submit_version", kwargs)
        return {"number": 4, "state": "live"}

    def trash(self, **kwargs: Any) -> dict:
        self._record("trash", kwargs)
        return {}

    def reader_urls(self, artifact: dict) -> dict:
        return {"url": f"https://reader.example/p/{artifact['share_id']}"}

    def head_summary(self, artifact: dict) -> dict:
        return {"head_summary": "What the CEO needs."}


class _SessionGrants:
    def __init__(self) -> None:
        self.rows: list[dict] = []

    def record_artifact_grant(
        self, channel_id: str, user_id: str, artifact_id: str, previous_level: str | None
    ) -> None:
        self.rows.append(
            {"channel_id": channel_id, "user_id": user_id, "artifact_id": artifact_id, "previous_level": previous_level}
        )

    def get_artifact_grant(self, channel_id: str, user_id: str, artifact_id: str) -> dict | None:
        for row in self.rows:
            if (row["channel_id"], row["user_id"], row["artifact_id"]) == (channel_id, user_id, artifact_id):
                return row
        return None

    def take_artifact_grant(self, channel_id: str, user_id: str, artifact_id: str) -> dict | None:
        for row in list(self.rows):
            if (row["channel_id"], row["user_id"], row["artifact_id"]) == (channel_id, user_id, artifact_id):
                self.rows.remove(row)
                return row
        return None


@pytest.fixture
def world(monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    state = SimpleNamespace(
        channels=_Channels([OWNER["id"], PETR["id"], RENAT["id"]]),
        artifacts=_Artifacts(ARTIFACT),
        levels={ARTIFACT["id"]: {OWNER["id"]: "owner", PETR["id"]: "manage", RENAT["id"]: "read"}},
        audits=[],
        grants=[],
        session_grants=_SessionGrants(),
        svc=_Service(),
    )
    monkeypatch.setattr(cs, "_channels", lambda: state.channels)
    monkeypatch.setattr(cs, "_repo", lambda: state.session_grants)
    monkeypatch.setattr(repositories, "chat_channel_repo", lambda: state.channels)
    monkeypatch.setattr(repositories, "users_repo", lambda: _Users())
    monkeypatch.setattr(repositories, "artifacts_repo", lambda: state.artifacts)

    def _level(user: dict, artifact: dict) -> str | None:
        return state.levels.get(artifact["id"], {}).get(user["id"])

    monkeypatch.setattr(access, "effective_level", _level)
    monkeypatch.setattr(ca, "effective_level", _level)
    monkeypatch.setattr(audit_helpers, "log_safe", lambda **kw: state.audits.append(kw))
    monkeypatch.setattr(ca, "log_safe", lambda **kw: state.audits.append(kw))
    monkeypatch.setattr(artifacts_api, "_service", lambda: state.svc)

    def _grant(artifact_id: str, user_id: str, level: str, *, actor: dict) -> GrantDiff:
        state.grants.append((artifact_id, user_id, level, actor["id"]))
        return GrantDiff(added=[(user_id, level)])

    monkeypatch.setattr(sharing, "add_artifact_user_grant", _grant)
    return state


def _seat(thread_id: str = "th-main", asker: str = PETR["id"]) -> SimpleNamespace:
    return SimpleNamespace(thread_id=thread_id, turn_id="turn-1", actor_user_id=asker, agent_id="agent-1")


def _code(excinfo: pytest.ExceptionInfo[HTTPException]) -> tuple[int, str]:
    return excinfo.value.status_code, excinfo.value.detail["code"]


def test_grant_gives_a_member_editor_access_as_the_artifact_owner(world):
    assert cs.grant_artifact_access(CHANNEL, RENAT) is True

    assert world.grants == [(ARTIFACT["id"], RENAT["id"], "manage", OWNER["id"])]
    assert world.audits[-1]["action"] == "artifact.share.update"
    assert world.audits[-1]["params"]["user_ids"] == [RENAT["id"]]


@pytest.mark.parametrize(
    "channel, user, members",
    [
        ({**CHANNEL, "artifact_id": None}, RENAT, None),
        (CHANNEL, OWNER, None),
        (CHANNEL, PETR, None),
        (CHANNEL, RENAT, [PETR["id"], RENAT["id"]]),
    ],
    ids=["no_artifact", "artifact_owner", "already_editor", "owner_not_a_member"],
)
def test_grant_does_nothing_when_nothing_is_owed_or_nobody_may_grant(world, channel, user, members):
    if members is not None:
        world.channels.members = members

    assert cs.grant_artifact_access(channel, user) is False
    assert world.grants == []


def test_grant_never_raises(world, monkeypatch):
    def _refused(*args: Any, **kwargs: Any) -> GrantDiff:
        raise HTTPException(status_code=409, detail="artifact_trashed")

    monkeypatch.setattr(sharing, "add_artifact_user_grant", _refused)

    assert cs.grant_artifact_access(CHANNEL, RENAT) is False


def test_revoke_rewrites_the_direct_grants_without_the_member(world, monkeypatch):
    world.artifacts.grants = [
        {"user_id": PETR["id"], "email": PETR["email"], "level": "manage"},
        {"user_id": RENAT["id"], "email": RENAT["email"], "level": "contribute"},
    ]
    world.session_grants.record_artifact_grant(CHANNEL["id"], PETR["id"], ARTIFACT["id"], None)
    seen: dict[str, Any] = {}

    def _write(resource_type, resource_id, payload, levels, user, admin):
        seen.update(resource_id=resource_id, users=payload.users, actor=user["id"], admin=admin)
        return {}, GrantDiff(removed=[(PETR["id"], "manage")])

    monkeypatch.setattr(sharing, "_locked_validate_and_write_shares", _write)

    assert cs.revoke_artifact_access(CHANNEL, PETR["id"]) is True
    assert seen["resource_id"] == ARTIFACT["id"]
    assert [(u.email, u.level) for u in seen["users"]] == [(RENAT["email"], "contribute")]
    assert (seen["actor"], seen["admin"]) == (OWNER["id"], False)
    assert world.audits[-1]["params"]["removed_user_ids"] == [PETR["id"]]
    assert world.session_grants.rows == []


def test_revoke_restores_the_level_the_member_had_before_the_session(world, monkeypatch):
    world.artifacts.grants = [{"user_id": PETR["id"], "email": PETR["email"], "level": "manage"}]
    world.session_grants.record_artifact_grant(CHANNEL["id"], PETR["id"], ARTIFACT["id"], "read")
    seen: dict[str, Any] = {}

    def _write(resource_type, resource_id, payload, levels, user, admin):
        seen.update(users=payload.users)
        return {}, GrantDiff(lowered=[(PETR["id"], "read")])

    monkeypatch.setattr(sharing, "_locked_validate_and_write_shares", _write)

    assert cs.revoke_artifact_access(CHANNEL, PETR["id"]) is True
    assert [(u.email, u.level) for u in seen["users"]] == [(PETR["email"], "read")]


def test_revoke_leaves_an_editor_grant_the_session_did_not_record(world, monkeypatch):
    world.artifacts.grants = [{"user_id": PETR["id"], "email": PETR["email"], "level": "manage"}]
    called = []
    monkeypatch.setattr(sharing, "_locked_validate_and_write_shares", lambda *a, **k: called.append(a))

    assert cs.revoke_artifact_access(CHANNEL, PETR["id"]) is False
    assert called == []


def test_revoke_leaves_a_grant_the_session_did_not_give_and_never_raises(world, monkeypatch):
    world.artifacts.grants = [{"user_id": RENAT["id"], "email": RENAT["email"], "level": "read"}]

    def _boom(*args: Any) -> None:
        raise RuntimeError("db down")

    monkeypatch.setattr(sharing, "_locked_validate_and_write_shares", _boom)

    assert cs.revoke_artifact_access(CHANNEL, RENAT["id"]) is False
    world.artifacts.grants = [{"user_id": PETR["id"], "email": PETR["email"], "level": "manage"}]
    assert cs.revoke_artifact_access(CHANNEL, PETR["id"]) is False


def test_seat_routes_need_a_collaborative_session():
    with pytest.raises(HTTPException) as excinfo:
        ca._collab_seat((_seat(), {**CHANNEL, "kind": None}))

    assert _code(excinfo) == (409, "channel_not_collaborative")


def test_read_returns_the_head_fenced_as_the_asker_reads_it(world, monkeypatch):
    from src.artifacts import agent_access

    calls: list[dict] = []

    def _read(svc, artifact, level, **kwargs):
        calls.append({"level": level, **kwargs})
        return {
            "title": artifact["title"],
            "version": 3,
            "url": "https://reader.example/p/s-1",
            "representation": "author_markdown",
            "total_chars": 9000,
            "truncated": True,
            "content": "# Report",
        }

    monkeypatch.setattr(agent_access, "read_content", _read)

    out = ca.seat_session_artifact((_seat(thread_id="th-renat", asker=RENAT["id"]), CHANNEL))

    assert calls == [{"level": "read", "version": None, "limit": ca.READ_CHARS, "client_key": RENAT["id"]}]
    assert (out["artifact_id"], out["version"], out["summary"]) == (ARTIFACT["id"], 3, "What the CEO needs.")
    assert "# Report" in out["content"] and out["content"].startswith(agent_access.FENCE_BEGIN)
    assert out["notice"] == agent_access.UNTRUSTED_CONTENT_NOTICE


def test_create_publishes_as_the_asker_and_makes_every_member_an_editor(world):
    world.artifacts.rows["art-new"] = {**ARTIFACT, "id": "art-new", "owner_user_id": PETR["id"], "share_id": "s-new"}
    world.levels["art-new"] = {PETR["id"]: "owner"}
    body = ca.SessionArtifactCreateBody(title="Plan", content="# Plan", summary="The plan.")

    out = ca.seat_session_artifact_create(body, (_seat(), {**CHANNEL, "artifact_id": None}))

    name, kwargs = world.svc.calls[0]
    assert name == "create"
    assert kwargs["actor"] == {"id": PETR["id"], "agent_id": None}
    assert (kwargs["visibility"], kwargs["instance_audience"]) == ("instance", "shared")
    assert kwargs["content"] == {"markdown": "# Plan"}
    assert world.channels.set_calls == [(CHANNEL["id"], "art-new")]
    assert sorted(uid for _a, uid, _l, _g in world.grants) == [OWNER["id"], RENAT["id"]]
    assert {g for _a, _u, _l, g in world.grants} == {PETR["id"]}
    assert (out["author_user_id"], out["version"], out["artifact_id"]) == (PETR["id"], 1, "art-new")
    assert [a["action"] for a in world.audits if a["action"].startswith("collaborative")] == [
        "collaborative_session.artifact_create"
    ]


def test_create_that_loses_the_race_trashes_its_artifact(world):
    world.channels.set_result = False
    body = ca.SessionArtifactCreateBody(title="Plan", content="# Plan")

    with pytest.raises(HTTPException) as excinfo:
        ca.seat_session_artifact_create(body, (_seat(), {**CHANNEL, "artifact_id": None}))

    assert _code(excinfo) == (409, "collaborative_session_artifact_exists")
    assert excinfo.value.detail["artifact_id"] == "art-other"
    assert [name for name, _kw in world.svc.calls] == ["create", "trash"]


def test_update_publishes_a_version_authored_by_the_asker(world):
    body = ca.SessionArtifactUpdateBody(
        content="<h1>v4</h1>", format="html", markdown_source="# v4", note="GCP numbers"
    )

    out = ca.seat_session_artifact_update(body, (_seat(), CHANNEL))

    name, kwargs = world.svc.calls[0]
    assert name == "submit_version"
    assert kwargs["actor"] == {"id": PETR["id"], "agent_id": None, "level": "manage"}
    assert kwargs["content"] == {"html": "<h1>v4</h1>", "markdown_source": "# v4"}
    assert (kwargs["base_version"], kwargs["require_head"]) == (3, False)
    assert (out["version"], out["author_user_id"]) == (4, PETR["id"])


@pytest.mark.parametrize(
    "route, body, channel, seat, svc_error, expected",
    [
        (
            "create",
            {"title": "T", "content": "x"},
            CHANNEL,
            _seat(),
            None,
            (409, "collaborative_session_artifact_exists"),
        ),
        (
            "create",
            {"title": "T", "content": "x"},
            {**CHANNEL, "artifact_id": None},
            _seat("th-petr"),
            None,
            (409, "main_session_only"),
        ),
        (
            "update",
            {"content": "x"},
            {**CHANNEL, "artifact_id": None},
            _seat(),
            None,
            (404, "collaborative_session_has_no_artifact"),
        ),
        ("update", {"content": "x"}, CHANNEL, _seat(asker=RENAT["id"]), None, (403, "artifact_access_denied")),
        ("update", {"content": "x"}, CHANNEL, _seat(asker="u-stranger"), None, (403, "artifact_access_denied")),
        ("update", {"content": "x", "base_version": 2}, CHANNEL, _seat(), Finalized("frozen"), (409, "finalized")),
        ("read", None, {**CHANNEL, "artifact_id": None}, _seat(), None, (404, "collaborative_session_has_no_artifact")),
    ],
    ids=["exists", "member_session", "no_artifact", "not_editor", "not_member", "service_refusal", "read_none"],
)
def test_routes_refuse(world, route, body, channel, seat, svc_error, expected):
    world.svc.error = svc_error
    with pytest.raises(HTTPException) as excinfo:
        if route == "create":
            ca.seat_session_artifact_create(ca.SessionArtifactCreateBody(**body), (seat, channel))
        elif route == "update":
            ca.seat_session_artifact_update(ca.SessionArtifactUpdateBody(**body), (seat, channel))
        else:
            ca.seat_session_artifact((seat, channel))

    assert _code(excinfo) == expected
    if svc_error is not None:
        assert world.svc.calls[0][1]["require_head"] is True
