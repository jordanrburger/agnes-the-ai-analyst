"""Restricted principals get no human-authorship exceptions (review round 2, R1).

The outer gate (``require_artifact_level``) already answers a restricted
principal's own level — see ``tests/test_artifacts_principal_gate.py``. The
service, though, has a handful of AUTHOR exceptions on top of the level:
"authors see their own comments while comments are hidden", "the version's
author may edit its summary", "the author may withdraw / delete their own
comment". Those used to compare the stored ``author_user_id`` with the
PERSON behind the principal, so a read-scoped co-session or agent saw the
person's hidden comments and rewrote the person's version summary.

The rule now: a restricted principal gets exactly its intersection level.
The only authorship it keeps is the one it can prove as ITSELF — an agent
is the author of a version whose ``author_agent_id`` is that agent (and it
already owns the artifacts it published, via ``created_by_agent_id``).

Real routers, real ``ArtifactsService``, in-memory repositories — no Postgres.
"""

from __future__ import annotations

from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.artifacts import access
from app.auth.dependencies import get_current_user
from app.auth.session_principal import AgentPrincipal, SessionPrincipal
from src.artifacts.service import ArtifactsService

ALICE = "u-alice"
ART = "art-private"
HIDDEN_BODY = "ALICE_PRIVATE_COMMENT"


def _artifact(**kw: Any) -> dict:
    row = {
        "id": ART,
        "share_id": "share-private",
        "owner_user_id": ALICE,
        "created_by_agent_id": None,
        "visibility": "instance",
        "instance_audience": "shared",
        "status": "draft",
        "comments_open": False,
        "comments_visible": False,
        "head_version": 1,
        "title": "Alice private",
    }
    row.update(kw)
    return row


class _Repo:
    def __init__(self, rows: list[dict]):
        self.rows = {r["id"]: r for r in rows}
        self.versions: dict[tuple[str, int], dict] = {}
        self.list_rows: list[dict] = []

    def get(self, artifact_id: str):
        row = self.rows.get(artifact_id)
        return dict(row) if row else None

    def get_version(self, artifact_id: str, number: int):
        v = self.versions.get((artifact_id, number))
        return dict(v) if v else None

    def set_version_summary(self, artifact_id: str, number: int, **fields: Any):
        v = self.versions[(artifact_id, number)]
        v.update(fields)
        return dict(v)

    def list_view(self, user_id, **kw):
        return [dict(r) for r in self.list_rows], len(self.list_rows)

    def user_level(self, artifact_id: str, user_id: str):
        return None

    def share_user_ids(self, artifact_id: str) -> list:
        return []


class _Comments:
    def __init__(self, threads: list[dict]):
        self.threads = {t["id"]: t for t in threads}
        self.deleted: list[str] = []
        self.status_calls: list[dict] = []

    def list_threads(self, artifact_id, *, author_user_id=None, **kw):
        return [
            dict(t)
            for t in self.threads.values()
            if t["artifact_id"] == artifact_id and author_user_id in (None, t["author_user_id"])
        ]

    def counts(self, artifact_id, *, author_user_id=None, **kw):
        n = len(self.list_threads(artifact_id, author_user_id=author_user_id))
        return {"open": n, "addressed": 0, "dismissed": 0}

    def get_thread(self, thread_id):
        t = self.threads.get(thread_id)
        return dict(t) if t else None

    def set_status(self, thread_id, **kw):
        self.status_calls.append(kw)
        return {**self.threads[thread_id], "status": kw["status"]}

    def delete_thread(self, thread_id):
        self.deleted.append(thread_id)


class _Service(ArtifactsService):
    def _decorated(self, row):
        return dict(row)

    def notify_changed(self, *a, **kw):
        return None

    @staticmethod
    def _with_author_names(threads):
        return threads


def _agent(intersection: dict | None = None) -> AgentPrincipal:
    return AgentPrincipal(
        session_id="sess-1",
        agent_id="agent-1",
        owner_user_id=ALICE,
        owner_email="alice@example.com",
        intersection=intersection or {},
        caller_user_id=ALICE,
        caller_email="alice@example.com",
    )


def _co_session(intersection: dict | None = None) -> SessionPrincipal:
    return SessionPrincipal(
        session_id="sess-2",
        participant_user_ids=[ALICE, "u-bob"],
        participant_emails=["alice@example.com", "bob@example.com"],
        intersection=intersection or {},
    )


READ = {"artifact": frozenset({ART, "art-by-agent"})}


@pytest.fixture
def api(monkeypatch):
    from app.api import artifact_comments, artifacts

    monkeypatch.setenv("AGNES_ARTIFACTS_ENABLED", "1")
    # The person behind every principal owns and manages everything, so any
    # pass below can only come from the principal's own authority.
    monkeypatch.setattr(access, "_group_ids", lambda uid: ["g-1"])
    monkeypatch.setattr(access, "_read_grant_matches", lambda pid, groups, **kw: True)
    monkeypatch.setattr(access, "_level_for_groups", lambda pid, groups: "manage")

    repo = _Repo([_artifact(), _artifact(id="art-by-agent", share_id="s2", created_by_agent_id="agent-1")])
    repo.versions[(ART, 1)] = {"number": 1, "state": "live", "author_user_id": ALICE, "summary": "original"}
    repo.versions[("art-by-agent", 1)] = {
        "number": 1,
        "state": "live",
        "author_user_id": ALICE,
        "author_agent_id": "agent-1",
        "summary": "original",
    }
    comments = _Comments(
        [
            {
                "id": "t-1",
                "artifact_id": ART,
                "author_user_id": ALICE,
                "body": HIDDEN_BODY,
                "status": "open",
                "replies": [],
            },
            {
                "id": "t-2",
                "artifact_id": "art-by-agent",
                "author_user_id": ALICE,
                "body": "on the agent's own",
                "status": "open",
                "replies": [],
            },
        ]
    )
    svc = _Service(repo=repo, comments_repo=comments, store=None, limits={}, config={})
    monkeypatch.setattr("src.repositories.artifacts_repo", lambda: repo)
    monkeypatch.setattr(artifacts, "log_safe", lambda **kw: None)
    monkeypatch.setattr(artifact_comments, "log_safe", lambda **kw: None)

    app = FastAPI()
    app.include_router(artifacts.router)
    app.include_router(artifact_comments.router)
    app.dependency_overrides[artifacts._service] = lambda: svc
    state: dict[str, Any] = {}
    app.dependency_overrides[get_current_user] = lambda: state["user"]

    class _Api:
        def as_(self, user):
            state["user"] = user
            return TestClient(app)

    out = _Api()
    out.svc, out.repo, out.comments = svc, repo, comments  # type: ignore[attr-defined]
    return out


MAKERS = pytest.mark.parametrize("make", [_agent, _co_session], ids=["agent", "co-session"])


@MAKERS
def test_hidden_comments_of_the_person_are_not_the_principals_own(api, make):
    client = api.as_(make(READ))
    listed = client.get(f"/api/artifacts/{ART}/comments")
    assert listed.status_code == 200, listed.text
    body = listed.json()
    assert body["data"] == [] and body["scope"] == "own"
    assert body["counts"]["open"] == 0
    assert HIDDEN_BODY not in listed.text
    assert client.get(f"/api/artifacts/{ART}/comments/t-1").status_code == 404


@MAKERS
def test_principal_cannot_withdraw_or_delete_the_persons_comment(api, make):
    client = api.as_(make(READ))
    assert client.patch(f"/api/artifacts/{ART}/comments/t-1", json={"status": "dismissed"}).status_code == 404
    assert client.delete(f"/api/artifacts/{ART}/comments/t-1").status_code == 404
    assert api.comments.status_calls == [] and api.comments.deleted == []


@MAKERS
def test_principal_cannot_edit_the_persons_version_summary(api, make):
    r = api.as_(make(READ)).patch(f"/api/artifacts/{ART}/versions/1/summary", json={"summary": "rewritten"})
    assert r.status_code == 403, r.text
    assert api.repo.versions[(ART, 1)]["summary"] == "original"


def test_the_person_keeps_their_author_exceptions(api):
    """Control: Alice herself (as a plain Reader via her groups) still sees
    her own hidden thread and edits her own version's summary."""
    alice = {"id": ALICE, "email": "alice@example.com"}
    client = api.as_(alice)
    # Owner → Editor anyway; drop to a plain reader artifact to test the
    # author path itself.
    api.repo.rows[ART]["owner_user_id"] = "u-carol"
    access_level = access._level_for_groups
    try:
        access._level_for_groups = lambda pid, groups: None  # type: ignore[assignment]
        listed = client.get(f"/api/artifacts/{ART}/comments").json()
        assert [t["id"] for t in listed["data"]] == ["t-1"] and listed["scope"] == "own"
        assert client.get(f"/api/artifacts/{ART}/comments/t-1").status_code == 200
        r = client.patch(f"/api/artifacts/{ART}/versions/1/summary", json={"summary": "mine"})
        assert r.status_code == 200, r.text
    finally:
        access._level_for_groups = access_level  # type: ignore[assignment]


def test_agent_keeps_authorship_of_its_own_version(api):
    """An agent that authored a version (``author_agent_id``) may still edit
    that version's summary even at ``read`` level on the artifact."""
    api.repo.rows["art-by-agent"]["created_by_agent_id"] = None  # read level only, via intersection
    r = api.as_(_agent(READ)).patch("/api/artifacts/art-by-agent/versions/1/summary", json={"summary": "agent's"})
    assert r.status_code == 200, r.text
    # ...but a co-session never inherits an agent's authorship.
    r = api.as_(_co_session(READ)).patch("/api/artifacts/art-by-agent/versions/1/summary", json={"summary": "x"})
    assert r.status_code == 403


def test_agent_owns_and_sees_everything_on_its_own_publication(api):
    client = api.as_(_agent())
    listed = client.get("/api/artifacts/art-by-agent/comments").json()
    assert listed["scope"] == "all" and [t["id"] for t in listed["data"]] == ["t-2"]


@MAKERS
def test_service_level_without_a_precomputed_level_uses_the_principal(api, make):
    """An actor dict built for a principal but WITHOUT ``level`` must not fall
    back to the person's own level (owner, here)."""
    from app.api.artifacts import _actor

    actor = _actor(make(READ))
    assert "level" not in actor
    assert api.svc._level(actor, api.repo.get(ART)) == "read"
    assert api.svc._level(_actor(make()), api.repo.get(ART)) is None


@MAKERS
def test_list_rows_drop_the_persons_private_metadata(api, make):
    api.repo.list_rows = [
        {
            **_artifact(),
            "open_comments": 3,
            "opens_total": 10,
            "opens_unique": 4,
            "my_tags": ["alice-private-tag"],
            "via_group_ids": ["g-1"],
            "i_watch": True,
            "readership_enabled": True,
        }
    ]
    r = api.as_(make(READ)).get("/api/artifacts")
    assert r.status_code == 200, r.text
    (row,) = r.json()["data"]
    assert row["open_comments"] == 0
    assert row["opens_total"] is None and row["opens_unique"] is None
    assert row["my_tags"] == [] and row["via_group_ids"] == [] and row["i_watch"] is False
    assert row["capabilities"]["edit"] is False and row["capabilities"]["share"] is False


def test_list_rows_keep_counts_on_the_agents_own_publication(api):
    api.repo.list_rows = [
        {
            **_artifact(id="art-by-agent", created_by_agent_id="agent-1"),
            "open_comments": 3,
            "opens_total": 10,
            "opens_unique": 4,
            "my_tags": ["alice-private-tag"],
            "via_group_ids": ["g-1"],
            "i_watch": True,
            "readership_enabled": True,
        }
    ]
    (row,) = api.as_(_agent()).get("/api/artifacts").json()["data"]
    assert row["open_comments"] == 3 and row["opens_total"] == 10
    assert row["my_tags"] == [] and row["i_watch"] is False
    assert row["capabilities"]["edit"] is True and row["capabilities"]["share"] is False


def test_list_rows_carry_every_topic_beside_the_first_two(api):
    api.repo.list_rows = [
        {
            **_artifact(id="art-by-agent", created_by_agent_id="agent-1"),
            "head_keywords": ["draft", "Security", "sandbox", "CSP", "security"],
        }
    ]
    (row,) = api.as_(_agent()).get("/api/artifacts").json()["data"]
    assert row["head_topics"] == ["security", "sandbox"]
    assert row["all_topics"] == ["security", "sandbox", "csp"]
