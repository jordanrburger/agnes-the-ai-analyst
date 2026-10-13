from __future__ import annotations

import json

import pytest

from app.auth.jwt import create_access_token
from tests.artifacts.fakes import FakeObjectStore

pytestmark = pytest.mark.pg_only


@pytest.fixture(autouse=True)
def _artifacts_env(monkeypatch):
    monkeypatch.setattr("src.artifacts.store.artifacts_object_store", lambda: FakeObjectStore())
    monkeypatch.setenv("AGNES_ARTIFACTS_ENABLED", "1")
    monkeypatch.setenv("AGNES_ARTIFACTS_HOST", "hub.agnes.example.com")
    monkeypatch.setattr("src.artifacts.access_request_notify.notify_owner", lambda rid: None)
    monkeypatch.setattr("src.artifacts.access_request_notify.notify_declined", lambda row: None)
    monkeypatch.setattr("src.artifacts.share_notify.notify_new_grantees", lambda artifact, diff, *, sharer: None)


@pytest.fixture
def pending(state_backend, seeded_app_both, cli_client_both):
    if state_backend != "pg":
        pytest.skip("Artifacts are Postgres-only (A3 ratchet)")
    from src.repositories import users_repo

    users_repo().create(id="req1", email="req1@test.com", name="Req One")
    c = seeded_app_both["client"]
    admin = {"Authorization": f"Bearer {seeded_app_both['admin_token']}"}
    owner = {"Authorization": f"Bearer {seeded_app_both['analyst_token']}"}
    pub = c.post("/api/artifacts", json={"markdown": "# Plan", "title": "Plan"}, headers=owner).json()
    requester = {"Authorization": f"Bearer {create_access_token('req1', 'req1@test.com')}"}
    made = c.post(
        "/api/artifacts/access-requests", json={"share_id": pub["share_id"], "message": "hi"}, headers=requester
    )
    assert made.status_code == 201, made.text
    return {
        "c": c,
        "pub": pub,
        "rid": made.json()["id"],
        "cli": cli_client_both,
        "requester": requester,
        "admin": admin,
    }


def _invoke(pending, *args):
    return pending["cli"]["invoke"](["artifact", "access-requests", *args])


@pytest.fixture
def _pinned_new_id(monkeypatch):
    monkeypatch.setattr("src.artifacts.ids.new_id", lambda: "pinnedArtifactId00000000")


def test_a_created_artifact_takes_its_id_and_share_id_from_new_id(_pinned_new_id, pending):
    assert pending["pub"]["id"] == "pinnedArtifactId00000000"
    assert pending["pub"]["share_id"] == "pinnedArtifactId00000000"


def test_cli_list_then_approve_grants_reader_access(pending):
    listed = _invoke(pending, "list", "--json")
    assert listed.exit_code == 0, listed.output
    (item,) = json.JSONDecoder().raw_decode(listed.output.lstrip())[0]["items"]
    assert item["id"] == pending["rid"] and item["requester"]["email"] == "req1@test.com"

    scoped = _invoke(pending, "list", pending["pub"]["id"])
    assert scoped.exit_code == 0 and pending["rid"] in scoped.output

    approved = _invoke(pending, "approve", pending["rid"])
    assert approved.exit_code == 0, approved.output
    assert f"Request {pending['rid']}: approved" in approved.output
    assert pending["c"].get(f"/api/artifacts/{pending['pub']['id']}", headers=pending["requester"]).status_code == 200

    again = _invoke(pending, "approve", pending["rid"])
    assert again.exit_code == 1 and "HTTP 409" in again.output


def test_cli_decline_closes_the_request(pending):
    declined = _invoke(pending, "decline", pending["rid"])
    assert declined.exit_code == 0, declined.output
    assert f"Request {pending['rid']}: declined" in declined.output
    mine = pending["c"].get(
        f"/api/artifacts/access-requests/mine?share_id={pending['pub']['share_id']}", headers=pending["requester"]
    )
    assert mine.json()["state"] == "declined"
    assert pending["c"].get(f"/api/artifacts/{pending['pub']['id']}", headers=pending["requester"]).status_code == 404
