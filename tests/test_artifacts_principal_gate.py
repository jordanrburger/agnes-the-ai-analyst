"""Restricted principals on the artifacts + design-systems APIs (review #4).

An ``AgentPrincipal`` / co-session ``SessionPrincipal`` / data-app
``DataAppViewerPrincipal`` is a RESTRICTION of a person, never that person:
its authority is its live ``intersection`` (``app.auth.access.
can_access_session``), exactly what ``require_resource_access`` enforces for
every other resource family. The artifacts gate used to collapse it to the
person's user id (``human_id``) and answer that person's ownership and
grants, so an agent with an EMPTY intersection could read and trash its
owner's private artifact.

The rule now: a restricted principal reaches an artifact at ``read`` when the
artifact id is in its intersection; an agent is additionally the owner of
the artifacts IT published for that person (``created_by_agent_id``), which
is what keeps "an agent may publish and then update its own artifact"
working. Nothing else — no ownership, no group levels, no instance-wide
visibility, no Admin.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.artifacts import access
from app.auth.dependencies import get_current_user
from app.auth.session_principal import AgentPrincipal, DataAppViewerPrincipal, SessionPrincipal

OWNER = "u-alice"


def _pub(**kw: Any) -> dict:
    base = {
        "id": "art-private",
        "share_id": "share-private",
        "owner_user_id": OWNER,
        "created_by_agent_id": None,
        "visibility": "instance",
        "instance_audience": "shared",
        "comments_open": True,
        "comments_visible": True,
        "status": "draft",
        "head_version": 1,
        "title": "Alice private",
    }
    base.update(kw)
    return base


def _agent(intersection: dict | None = None, *, agent_id: str = "agent-1") -> AgentPrincipal:
    return AgentPrincipal(
        session_id="sess-1",
        agent_id=agent_id,
        owner_user_id=OWNER,
        owner_email="alice@example.com",
        intersection=intersection or {},
        caller_user_id=OWNER,
        caller_email="alice@example.com",
    )


def _co_session(intersection: dict | None = None) -> SessionPrincipal:
    return SessionPrincipal(
        session_id="sess-2",
        participant_user_ids=[OWNER, "u-bob"],
        participant_emails=["alice@example.com", "bob@example.com"],
        intersection=intersection or {},
    )


def _viewer(intersection: dict | None = None) -> DataAppViewerPrincipal:
    return DataAppViewerPrincipal(
        slug="app",
        app_id="app-1",
        owner_user_id="u-bob",
        owner_email="bob@example.com",
        viewer_user_id=OWNER,
        viewer_email="alice@example.com",
        intersection=intersection or {},
    )


@pytest.fixture
def no_human_grants(monkeypatch):
    """The human behind every principal owns / is granted everything — so a
    pass below can only come from the principal's own authority."""
    monkeypatch.setattr(access, "_group_ids", lambda uid: ["g-admin-ish"])
    monkeypatch.setattr(access, "_read_grant_matches", lambda pid, groups, **kw: True)
    monkeypatch.setattr(access, "_level_for_groups", lambda pid, groups: "manage")


# ---------------------------------------------------------------------------
# effective_level
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("make", [_agent, _co_session, _viewer], ids=["agent", "co-session", "viewer"])
def test_empty_intersection_reaches_nothing_even_on_the_humans_own_artifact(make, no_human_grants):
    assert access.effective_level(make(), _pub()) is None
    assert access.effective_level(make(), _pub(instance_audience="everyone")) is None


@pytest.mark.parametrize("make", [_agent, _co_session, _viewer], ids=["agent", "co-session", "viewer"])
def test_intersection_member_is_read_only(make, no_human_grants):
    assert access.effective_level(make({"artifact": frozenset({"art-private"})}), _pub()) == "read"


def test_agent_owns_what_it_published_for_its_human(no_human_grants):
    assert access.effective_level(_agent(), _pub(created_by_agent_id="agent-1")) == "owner"


def test_agent_does_not_own_another_agents_or_another_humans_artifact(no_human_grants):
    assert access.effective_level(_agent(), _pub(created_by_agent_id="agent-2")) is None
    # Same agent, but the artifact belongs to a different person (a shared
    # agent run by someone else published it for THEM).
    assert access.effective_level(_agent(), _pub(created_by_agent_id="agent-1", owner_user_id="u-bob")) is None


def test_a_co_session_never_owns_by_creation(no_human_grants):
    assert access.effective_level(_co_session(), _pub(created_by_agent_id="agent-1")) is None


@pytest.mark.parametrize("make", [_agent, _co_session, _viewer], ids=["agent", "co-session", "viewer"])
def test_restricted_principal_ignores_direct_grant(make, no_human_grants, monkeypatch):
    """The owner behind the principal has a direct ``manage`` grant on the
    artifact — the principal must get only what ``_principal_level`` gives
    today, never the human's own direct grant."""
    monkeypatch.setattr(access, "_level_for_user", lambda pid, uid: "manage")
    assert access.effective_level(make(), _pub()) is None
    assert access.effective_level(make({"artifact": frozenset({"art-private"})}), _pub()) == "read"


# ---------------------------------------------------------------------------
# the routes (real routers, fake storage)
# ---------------------------------------------------------------------------


class _FakeRepo:
    def __init__(self, rows: list[dict]):
        self.rows = {r["id"]: r for r in rows}
        self.list_calls: list[dict] = []
        self.facet_calls: list[dict] = []

    def get(self, artifact_id: str):
        return self.rows.get(artifact_id)

    def get_by_share_id(self, share_id: str):
        return next((r for r in self.rows.values() if r["share_id"] == share_id), None)

    def list_view(self, user_id, **kw):
        self.list_calls.append({"user_id": user_id, **kw})
        return [], 0

    def list_view_facets(self, user_id, **kw):
        self.facet_calls.append({"user_id": user_id, **kw})
        return {
            "status": {"draft": 0, "final": 0, "trashed": 0},
            "topics": [],
            "owners": [],
            "agents": [],
            "made_by_my_agents": 0,
            "my_labels": None if kw.get("principal_ids") is not None else [],
            "total": 0,
        }


class _FakeService:
    def __init__(self, repo: _FakeRepo):
        self.repo = repo
        self.calls: list[tuple[str, dict]] = []

    def _decorated(self, row):
        return dict(row)

    def head_summary(self, row):
        return {}

    def reader_urls(self, row):
        return {}

    def cover_view(self, row, *, audience=None):
        return {}

    def trash(self, **kw):
        self.calls.append(("trash", kw))

    def create(self, **kw):
        self.calls.append(("create", kw))
        return _pub(id="art-new", created_by_agent_id=kw["actor"].get("agent_id"))


@pytest.fixture
def api(monkeypatch, no_human_grants):
    from app.api import artifact_comments, artifact_watches, artifacts, design_systems

    monkeypatch.setenv("AGNES_ARTIFACTS_ENABLED", "1")
    repo = _FakeRepo([_pub(), _pub(id="art-by-agent", share_id="s2", created_by_agent_id="agent-1")])
    svc = _FakeService(repo)
    monkeypatch.setattr("src.repositories.artifacts_repo", lambda: repo)
    monkeypatch.setattr(artifacts, "log_safe", lambda **kw: None)

    ds_row = {"id": "ds-1", "slug": "alice-ds", "owner_user_id": OWNER, "head_version": 1}
    ds_repo = SimpleNamespace(
        get=lambda ref: ds_row if ref in ("ds-1", "alice-ds") else None,
        list=lambda owner_user_id=None, limit=200: [ds_row],
        list_versions=lambda _id: [],
        update_meta=lambda *a, **k: ds_row,
        delete=lambda _id: [],
        count_for_owner=lambda uid: 0,
    )

    app = FastAPI()
    for module in (artifacts, artifact_comments, artifact_watches, design_systems):
        app.include_router(module.router)
    app.dependency_overrides[artifacts._service] = lambda: svc
    app.dependency_overrides[artifact_watches._service] = lambda: svc
    app.dependency_overrides[design_systems._repo] = lambda: ds_repo
    state: dict[str, Any] = {"user": None}
    app.dependency_overrides[get_current_user] = lambda: state["user"]

    def as_(user):
        state["user"] = user
        return TestClient(app)

    return SimpleNamespace(as_=as_, svc=svc, repo=repo)


@pytest.mark.parametrize("make", [_agent, _co_session], ids=["agent", "co-session"])
def test_empty_intersection_cannot_read_or_trash_the_owners_private_artifact(api, make):
    client = api.as_(make())
    assert client.get("/api/artifacts/art-private").status_code == 404
    assert client.delete("/api/artifacts/art-private").status_code == 404
    assert client.get("/api/artifacts/by-share/share-private").status_code == 404
    assert api.svc.calls == []


def test_intersection_read_does_not_grant_writes(api):
    client = api.as_(_agent({"artifact": frozenset({"art-private"})}))
    assert client.get("/api/artifacts/art-private").status_code == 200
    denied = client.delete("/api/artifacts/art-private")
    assert denied.status_code == 403 and denied.json()["detail"]["error"] == "insufficient_level"


def test_agent_manages_its_own_publication(api):
    client = api.as_(_agent())
    assert client.delete("/api/artifacts/art-by-agent").status_code == 204
    ((name, kw),) = api.svc.calls
    assert name == "trash" and kw["actor"]["level"] == "owner" and kw["actor"]["agent_id"] == "agent-1"


def test_agent_may_still_publish(api):
    client = api.as_(_agent())
    r = client.post("/api/artifacts", json={"markdown": "# hi", "title": "t"})
    assert r.status_code == 201, r.text
    assert api.svc.calls[0][1]["actor"]["agent_id"] == "agent-1"


@pytest.mark.parametrize("make", [_co_session, _viewer], ids=["co-session", "viewer"])
def test_principals_without_an_agent_identity_cannot_publish(api, make):
    r = api.as_(make()).post("/api/artifacts", json={"markdown": "# hi", "title": "t"})
    assert r.status_code == 403
    assert r.json()["detail"]["error"] == "principal_not_supported"
    assert api.svc.calls == []


def test_list_is_narrowed_to_the_principal(api):
    api.as_(_agent({"artifact": frozenset({"art-x"})})).get("/api/artifacts")
    (call,) = api.repo.list_calls
    assert call["principal_ids"] == ["art-x"] and call["principal_agent_id"] == "agent-1"
    api.repo.list_calls.clear()
    api.as_(_co_session()).get("/api/artifacts")
    (call,) = api.repo.list_calls
    assert call["principal_ids"] == [] and call["principal_agent_id"] is None


@pytest.mark.parametrize("make", [_agent, _co_session, _viewer], ids=["agent", "co-session", "viewer"])
def test_a_principal_cannot_filter_by_the_humans_private_tags(api, make):
    # Round-3 review #1: a personal tag is the human's private state; a
    # restricted principal cannot use it as a filter (count/probe oracle).
    r = api.as_(make()).get("/api/artifacts", params={"tag": "secret-x"})
    assert r.status_code == 400 and r.json()["detail"]["error"] == "person_only_filter"
    assert api.repo.list_calls == []


_REMINDER_FIELDS = {
    "expiry_reminder_agent_id": "agt-r",
    "expiry_remind_editors": True,
    # Ask Agnes (spec §5.2): whose agent is pinned is a manager's detail;
    # the opt-in and its availability stay reader-visible.
    "chat_agent_id": "agt-c",
    "chat_agent_name": "Companion",
    "chat_enabled": True,
    "chat_available": True,
}
_MANAGER_ONLY = ("expiry_reminder_agent_id", "expiry_remind_editors", "chat_agent_id", "chat_agent_name")


@pytest.mark.parametrize(
    ("make", "artifact_id", "sees"),
    [
        (lambda: _agent({"artifact": frozenset({"art-private"})}), "art-private", False),
        (lambda: _co_session({"artifact": frozenset({"art-private"})}), "art-private", False),
        (lambda: _viewer({"artifact": frozenset({"art-private"})}), "art-private", False),
        (_agent, "art-by-agent", True),
    ],
    ids=["agent-read", "co-session-read", "viewer-read", "agent-owner"],
)
def test_reminder_fields_follow_the_principals_own_level_on_list_and_detail(api, monkeypatch, make, artifact_id, sees):
    """Devin 4113353046: the person behind every principal is the owner
    (``caller_edits`` true for the PERSON), yet a restricted principal sees
    the manager-only reminder fields only at its OWN manage-or-better level
    — identically in the list and on the detail."""
    for row in api.repo.rows.values():
        row.update(_REMINDER_FIELDS)
    row = api.repo.rows[artifact_id]
    monkeypatch.setattr(api.repo, "list_view", lambda uid, **kw: ([{**row, "caller_edits": True}], 1))
    client = api.as_(make())
    detail = client.get(f"/api/artifacts/{artifact_id}")
    assert detail.status_code == 200, detail.text
    (listed,) = client.get("/api/artifacts").json()["data"]
    for body in (detail.json(), listed):
        for key in _MANAGER_ONLY:
            assert (key in body) is sees, key
        assert body["chat_enabled"] is True and body["chat_available"] is True


def test_list_row_without_caller_edits_fails_closed(api, monkeypatch):
    """A list row that does not say the caller edits it is treated as not
    editable: the manager-only fields are dropped, never shown by default."""
    row = {**api.repo.rows["art-private"], **_REMINDER_FIELDS}
    monkeypatch.setattr(api.repo, "list_view", lambda uid, **kw: ([dict(row)], 1))
    (listed,) = api.as_({"id": "u-reader", "email": "r@example.com"}).get("/api/artifacts").json()["data"]
    assert not any(key in listed for key in _MANAGER_ONLY)
    assert listed["chat_enabled"] is True and listed["chat_available"] is True


def test_manager_only_fields_are_exactly_the_pinned_set():
    from app.api.artifacts import _MANAGER_ONLY_FIELDS

    assert tuple(_MANAGER_ONLY_FIELDS) == _MANAGER_ONLY


def test_a_person_lists_unrestricted(api):
    api.as_({"id": OWNER, "email": "alice@example.com"}).get("/api/artifacts")
    (call,) = api.repo.list_calls
    assert "principal_ids" not in call


@pytest.mark.parametrize(
    "method,path",
    [
        ("get", "/api/artifacts/tags"),
        ("put", "/api/artifacts/art-by-agent/tags"),
        ("get", "/api/me/artifact-watch-channels"),
        ("get", "/api/me/artifact-watches"),
        ("get", "/api/artifacts/art-by-agent/watches"),
    ],
)
def test_the_humans_private_lists_are_person_only(api, method, path):
    client = api.as_(_agent())
    r = getattr(client, method)(path, **({"json": {"tags": ["x"]}} if method == "put" else {}))
    assert r.status_code == 403, r.text


@pytest.mark.parametrize(
    "method,path,body",
    [
        ("post", "/api/design-systems", {"slug": "new-ds", "name": "N"}),
        ("put", "/api/design-systems/alice-ds", {"name": "renamed"}),
        ("delete", "/api/design-systems/alice-ds", None),
        ("post", "/api/design-systems/alice-ds/versions", {"bundle": {}}),
        ("post", "/api/design-systems/alice-ds/fork", {"slug": "forked", "name": "F"}),
        ("delete", "/api/design-systems/alice-ds/versions/1", None),
    ],
)
@pytest.mark.parametrize("make", [_agent, _co_session], ids=["agent", "co-session"])
def test_design_system_writes_need_a_person(api, make, method, path, body):
    client = api.as_(make())
    kwargs = {"json": body} if body is not None else {}
    r = client.request(method.upper(), path, **kwargs)
    assert r.status_code == 403, r.text
    assert r.json()["detail"]["error"] == "principal_not_supported"


def test_design_system_catalogue_stays_readable(api):
    client = api.as_(_agent())
    assert client.get("/api/design-systems").status_code == 200
    assert client.get("/api/design-systems/alice-ds").status_code == 200


@pytest.mark.parametrize("make", [_agent, _co_session, _viewer], ids=["agent", "co-session", "viewer"])
@pytest.mark.parametrize("path", ["/api/artifacts", "/api/artifacts/facets"])
@pytest.mark.parametrize("params", [{"tag": "x"}, {"watching": "true"}, {"made_by_agents": "true"}])
def test_a_principal_cannot_use_person_only_filters(api, make, path, params):
    r = api.as_(make()).get(path, params=params)
    assert r.status_code == 400 and r.json()["detail"]["error"] == "person_only_filter"
    assert api.repo.list_calls == [] and api.repo.facet_calls == []


@pytest.mark.parametrize("make", [_agent, _co_session], ids=["agent", "co-session"])
def test_facets_for_a_principal_are_narrowed_and_carry_no_labels(api, make):
    r = api.as_(make({"artifact": frozenset({"art-x"})})).get("/api/artifacts/facets")
    assert r.status_code == 200, r.text
    assert r.json()["my_labels"] is None
    (call,) = api.repo.facet_calls
    assert call["principal_ids"] == ["art-x"]


def test_an_agent_may_filter_by_agent(api):
    r = api.as_(_agent()).get("/api/artifacts", params={"agent": "agent-9"})
    assert r.status_code == 200 and api.repo.list_calls[0]["agent"] == "agent-9"
