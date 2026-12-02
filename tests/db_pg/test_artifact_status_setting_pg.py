from __future__ import annotations

import types
from datetime import UTC, datetime, timedelta

import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient

from tests.artifacts.fakes import FakeObjectStore

pytestmark = pytest.mark.pg_only

HOST = "hub.agnes.example.com"
OWNER = "analyst1"
EMAIL = "analyst@test.com"
VALID_UNTIL = datetime(2099, 10, 10, tzinfo=UTC)


@pytest.fixture(autouse=True)
def _artifacts_env(monkeypatch):
    store = FakeObjectStore()
    monkeypatch.setattr("src.artifacts.store.artifacts_object_store", lambda: store)
    monkeypatch.setenv("AGNES_ARTIFACTS_ENABLED", "1")
    monkeypatch.setenv("AGNES_ARTIFACTS_HOST", HOST)
    monkeypatch.setenv("AGNES_ARTIFACTS_EXTERNAL_ACCESS", "allow")


@pytest.fixture
def status_setting(monkeypatch):
    from app import switches

    real = switches.switch_value
    state = {"on": True}
    monkeypatch.setattr(switches, "switch_value", lambda name: state["on"] if name == "artifact_status" else real(name))
    return state


@pytest.fixture
def world(state_backend, seeded_app_both, status_setting):
    if state_backend != "pg":
        pytest.skip("artifact app-state is Postgres-only (A3 ratchet)")
    from app.artifacts.reader_auth import VIEWER_COOKIE
    from app.auth.jwt import create_access_token
    from src.artifacts.secrets import mint_viewer_cookie

    client = seeded_app_both["client"]
    reader = TestClient(client.app, base_url=f"https://{HOST}", follow_redirects=False)
    reader.cookies.set(f"__Host-{VIEWER_COOKIE}", mint_viewer_cookie(OWNER, HOST), domain=HOST)
    return types.SimpleNamespace(
        client=client,
        owner={"Authorization": f"Bearer {create_access_token(OWNER, EMAIL)}"},
        reader=reader,
        status=status_setting,
    )


def _sql(statement: str, **params) -> None:
    from src.repositories import artifacts_repo

    with artifacts_repo().engine.begin() as conn:
        conn.execute(sa.text(statement), params)


def _stored(artifact_id: str) -> dict:
    from src.repositories import artifacts_repo

    return artifacts_repo().get(artifact_id)


def _final(world) -> dict:
    created = world.client.post(
        "/api/artifacts", json={"markdown": "# Policy\n\nTravel rules.\n", "title": "Policy"}, headers=world.owner
    )
    assert created.status_code == 201, created.text
    artifact = created.json()
    _sql(
        "UPDATE artifacts SET status = 'final', expires_at = :until, expiry_reminder_days = 7 WHERE id = :id",
        id=artifact["id"],
        until=VALID_UNTIL,
    )
    return artifact


def _error(response) -> str:
    detail = response.json()["detail"]
    return detail["error"] if isinstance(detail, dict) else detail


def test_page_data_says_whether_the_instance_uses_draft_final(world):
    assert world.client.get("/api/page-data/artifacts", headers=world.owner).json()["status_enabled"] is True
    world.status["on"] = False
    assert world.client.get("/api/page-data/artifacts", headers=world.owner).json()["status_enabled"] is False


def test_status_and_validity_are_hidden_and_refused_while_off_and_return_when_on(world):
    artifact = _final(world)
    url = f"/api/artifacts/{artifact['id']}"
    world.status["on"] = False

    shown = world.client.get(url, headers=world.owner).json()
    assert shown["status"] is None and shown["expires_at"] is None
    assert shown["expiry_reminder_days"] is None and shown["effective_expiry_reminder_days"] is None
    for patch in (
        {"status": "draft"},
        {"status": "final"},
        {"expires_at": None},
        {"expires_at": "2099-01-01"},
        {"expiry_reminder_days": 3},
        {"expiry_remind_editors": True},
    ):
        refused = world.client.patch(url, json=patch, headers=world.owner)
        assert refused.status_code == 409 and _error(refused) == "artifact_status_disabled", (patch, refused.text)
    renamed = world.client.patch(url, json={"title": "Travel policy"}, headers=world.owner)
    assert renamed.status_code == 200 and renamed.json()["status"] is None
    stored = _stored(artifact["id"])
    assert stored["status"] == "final" and stored["expires_at"] == VALID_UNTIL
    assert stored["expiry_reminder_days"] == 7 and not stored["expiry_remind_editors"]

    world.status["on"] = True
    shown = world.client.get(url, headers=world.owner).json()
    assert shown["status"] == "final" and shown["expires_at"] is not None and shown["expiry_reminder_days"] == 7


def test_access_end_dates_and_the_bin_keep_working_while_off(world):
    artifact = _final(world)
    url = f"/api/artifacts/{artifact['id']}"
    world.status["on"] = False

    assert world.client.patch(url, json={"instance_audience": "everyone"}, headers=world.owner).status_code == 200
    ends = (datetime.now(UTC) + timedelta(days=3)).replace(microsecond=0)
    ended = world.client.patch(url, json={"everyone_ends_at": ends.isoformat()}, headers=world.owner)
    assert ended.status_code == 200, ended.text
    assert ended.json()["everyone_ends_at"] is not None
    assert world.client.delete(url, headers=world.owner).status_code == 204
    assert _stored(artifact["id"])["status"] == "trashed"
    restored = world.client.post(f"{url}/restore", headers=world.owner)
    assert restored.status_code == 200 and restored.json()["status"] is None


def test_draft_and_final_filters_are_refused_while_off(world):
    _final(world)
    world.status["on"] = False

    for path in ("/api/artifacts", "/api/artifacts/facets"):
        for status in ("draft", "final"):
            refused = world.client.get(path, params={"status": status}, headers=world.owner)
            assert refused.status_code == 409 and _error(refused) == "artifact_status_disabled", refused.text
        assert world.client.get(path, params={"status": "trashed"}, headers=world.owner).status_code == 200
    facets = world.client.get("/api/artifacts/facets", headers=world.owner).json()["status"]
    assert facets["draft"] is None and facets["final"] is None and isinstance(facets["trashed"], int)
    rows = world.client.get("/api/artifacts", params={"view": "mine"}, headers=world.owner).json()["data"]
    assert rows and all(row["status"] is None and row.get("expires_at") is None for row in rows)

    world.status["on"] = True
    listed = world.client.get("/api/artifacts", params={"status": "final"}, headers=world.owner)
    assert listed.status_code == 200 and len(listed.json()["data"]) == 1


def test_final_and_expiry_subscriptions_are_refused_while_off_and_existing_ones_stay(world, monkeypatch):
    from src.artifacts.errors import StatusDisabled
    from src.artifacts.service import ArtifactsService
    from src.artifacts.watches import check_events

    monkeypatch.setattr(ArtifactsService, "_webhook_url_validator", staticmethod(lambda: lambda _url: None))
    artifact = _final(world)
    hooks = f"/api/artifacts/{artifact['id']}/webhooks"
    kept = world.client.post(
        hooks, json={"url": "https://hook.example.com/a", "events": ["expiry"]}, headers=world.owner
    )
    assert kept.status_code == 201, kept.text
    world.status["on"] = False

    refused = world.client.post(
        hooks, json={"url": "https://hook.example.com/b", "events": ["version", "expiry"]}, headers=world.owner
    )
    assert refused.status_code == 409 and _error(refused) == "artifact_status_disabled", refused.text
    added = world.client.post(
        hooks, json={"url": "https://hook.example.com/c", "events": ["version"]}, headers=world.owner
    )
    assert added.status_code == 201, added.text
    assert kept.json()["id"] in [hook["id"] for hook in world.client.get(hooks, headers=world.owner).json()["data"]]
    monkeypatch.setattr("src.artifacts.watches.manager_events_enabled", lambda: True)
    with pytest.raises(StatusDisabled):
        check_events(["version", "expiry"], manages=True)
    assert check_events(["version"], manages=True) == ["version"]


def test_a_status_write_admitted_before_the_setting_turned_off_fails_under_the_lock(world, monkeypatch):
    from app import switches
    from src.artifacts.errors import StatusDisabled
    from src.artifacts.service import service

    created = world.client.post("/api/artifacts", json={"markdown": "# Draft\n", "title": "Draft"}, headers=world.owner)
    artifact_id = created.json()["id"]
    real = switches.switch_value
    answers = iter([True])
    monkeypatch.setattr(
        switches, "switch_value", lambda name: next(answers, False) if name == "artifact_status" else real(name)
    )

    with pytest.raises(StatusDisabled):
        service().update_settings(actor={"id": OWNER, "level": "owner"}, artifact_id=artifact_id, status="final")
    assert _stored(artifact_id)["status"] == "draft"


@pytest.mark.parametrize(
    ("status_on", "redesign_on", "frozen"),
    [(True, False, True), (True, True, False), (False, False, False), (False, True, False)],
)
def test_final_freezes_content_only_while_status_is_on_and_the_redesign_is_off(
    status_on, redesign_on, frozen, monkeypatch
):
    from app import switches
    from src.artifacts.artifact_edit import _refuse_final
    from src.artifacts.errors import Finalized
    from src.artifacts.lifecycle import content_frozen

    flags = {"artifact_status": status_on, "artifact_settings_redesign": redesign_on}
    real = switches.switch_value
    monkeypatch.setattr(switches, "switch_value", lambda name: flags[name] if name in flags else real(name))

    assert content_frozen({"status": "final"}) is frozen
    assert content_frozen({"status": "draft"}) is False
    if frozen:
        with pytest.raises(Finalized):
            _refuse_final({"status": "final"})
    else:
        _refuse_final({"status": "final"})


def test_a_stored_final_artifact_takes_new_versions_while_off(world):
    artifact = _final(world)
    versions = f"/api/artifacts/{artifact['id']}/versions"
    body = {"markdown": "# Policy\n\nNew rules.\n", "base_version": 1}

    frozen = world.client.post(versions, json=body, headers=world.owner)
    assert frozen.status_code == 409 and _error(frozen) == "finalized", frozen.text
    world.status["on"] = False
    assert world.client.post(versions, json=body, headers=world.owner).status_code == 201


def test_the_reader_host_shows_no_status_or_validity_while_off(world):
    artifact = _final(world)
    share = artifact["share_id"]
    world.status["on"] = False

    meta = world.reader.get(f"/p/{share}/meta").json()
    assert meta["status"] is None and meta["expires_at"] is None
    page = world.reader.get(f"/p/{share}")
    assert page.status_code == 200
    assert b'data-status="none"' in page.content and b"data-expires-at" not in page.content

    world.status["on"] = True
    meta = world.reader.get(f"/p/{share}/meta").json()
    assert meta["status"] == "final" and meta["expires_at"]
    assert b"data-expires-at" in world.reader.get(f"/p/{share}").content


def test_decisions_and_the_personal_agent_read_no_status_while_off(world, monkeypatch):
    from src.artifacts.service import service
    from src.personal_agent.owner_reads import OwnerReads

    artifact = _final(world)
    world.status["on"] = False
    decisions = world.client.get(f"/api/artifacts/{artifact['id']}/decisions", headers=world.owner)
    assert decisions.status_code == 200 and decisions.json()["artifact_status"] is None

    reads = OwnerReads(OWNER, "pab_test")
    monkeypatch.setattr(reads, "_open", lambda _ref: (_stored(artifact["id"]), "owner", {}, service()))
    monkeypatch.setattr(reads, "_record", lambda _id: None)
    assert reads.get(artifact["id"])["status"] is None

    world.status["on"] = True
    assert (
        world.client.get(f"/api/artifacts/{artifact['id']}/decisions", headers=world.owner).json()["artifact_status"]
        == "final"
    )
    assert reads.get(artifact["id"])["status"] == "final"


def test_the_handover_warning_about_the_reminder_agent_is_left_out_while_off(status_setting):
    from src.artifacts.handover_warnings import Lookups, handover_warnings

    row = {"id": "art_1", "data_mode": "none", "expiry_reminder_agent_id": "agt_1"}
    assert [w["code"] for w in handover_warnings(row, Lookups())] == ["expiry_reminder_agent"]
    status_setting["on"] = False
    assert handover_warnings(row, Lookups()) == []
