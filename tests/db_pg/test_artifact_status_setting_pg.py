from __future__ import annotations

import types
from datetime import UTC, datetime, timedelta

import pytest
import sqlalchemy as sa
import yaml
from fastapi.testclient import TestClient

pytestmark = pytest.mark.pg_only

HOST = "hub.agnes.example.com"
OWNER = "analyst1"
EMAIL = "analyst@test.com"
VALID_UNTIL = datetime(2099, 10, 10, tzinfo=UTC)


@pytest.fixture(autouse=True)
def _artifacts_env(monkeypatch):
    monkeypatch.setenv("AGNES_ARTIFACTS_ENABLED", "1")
    monkeypatch.setenv("AGNES_ARTIFACTS_HOST", HOST)
    monkeypatch.setenv("AGNES_ARTIFACTS_EXTERNAL_ACCESS", "allow")


def _write_overlay(section: str, values: dict) -> None:
    from app.instance_config import reset_cache
    from app.secrets import _state_dir
    from src.artifacts.store import reset_artifacts_object_store_cache

    path = _state_dir() / "instance.yaml"
    path.parent.mkdir(parents=True, exist_ok=True)
    overlay = (yaml.safe_load(path.read_text()) or {}) if path.exists() else {}
    overlay.setdefault(section, {}).update(values)
    path.write_text(yaml.safe_dump(overlay))
    path.chmod(0o600)
    reset_cache()
    reset_artifacts_object_store_cache()


@pytest.fixture
def features():
    from app.instance_config import reset_cache
    from src.artifacts.store import reset_artifacts_object_store_cache

    yield lambda **values: _write_overlay("features", values)
    reset_cache()
    reset_artifacts_object_store_cache()


@pytest.fixture
def world(state_backend, seeded_app_both, features):
    if state_backend != "pg":
        pytest.skip("artifact app-state is Postgres-only (A3 ratchet)")
    from app.artifacts.reader_auth import VIEWER_COOKIE
    from app.auth.jwt import create_access_token
    from src.artifacts.secrets import mint_viewer_cookie

    _write_overlay("artifacts", {"object_store": {"backend": "local"}})
    client = seeded_app_both["client"]
    reader = TestClient(client.app, base_url=f"https://{HOST}", follow_redirects=False)
    reader.cookies.set(f"__Host-{VIEWER_COOKIE}", mint_viewer_cookie(OWNER, HOST), domain=HOST)
    return types.SimpleNamespace(
        client=client,
        owner={"Authorization": f"Bearer {create_access_token(OWNER, EMAIL)}"},
        admin={"Authorization": f"Bearer {seeded_app_both['admin_token']}"},
        reader=reader,
        features=features,
        set_status=lambda on: features(artifact_status=on),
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
    world.set_status(False)
    assert world.client.get("/api/page-data/artifacts", headers=world.owner).json()["status_enabled"] is False


def test_status_and_validity_are_hidden_and_refused_while_off_and_return_when_on(world):
    artifact = _final(world)
    url = f"/api/artifacts/{artifact['id']}"
    world.set_status(False)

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

    world.set_status(True)
    shown = world.client.get(url, headers=world.owner).json()
    assert shown["status"] == "final" and shown["expires_at"] is not None and shown["expiry_reminder_days"] == 7


def test_a_refused_cli_settings_change_leaves_the_sharing_as_it_was(world, monkeypatch):
    import cli.commands.artifact as artifact_mod
    from cli.main import app
    from tests._cli import CliRunner

    for name, verb in (("api_get", "get"), ("api_patch", "patch"), ("api_put", "put")):
        send = getattr(world.client, verb)
        monkeypatch.setattr(artifact_mod, name, lambda path, _send=send, **kw: _send(path, headers=world.owner, **kw))
    artifact = _final(world)
    before = _stored(artifact["id"])["visibility"]
    assert before != "public"
    world.set_status(False)

    argv = ["artifact", "settings", artifact["id"], "--visibility", "public", "--status", "draft"]
    refused = CliRunner().invoke(app, argv)
    assert refused.exit_code == 1, refused.output
    assert _stored(artifact["id"])["visibility"] == before
    world.set_status(True)
    applied = CliRunner().invoke(app, argv)
    assert applied.exit_code == 0, applied.output
    stored = _stored(artifact["id"])
    assert (stored["visibility"], stored["status"]) == ("public", "draft")


def test_access_end_dates_and_the_bin_keep_working_while_off(world):
    artifact = _final(world)
    url = f"/api/artifacts/{artifact['id']}"
    world.set_status(False)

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
    world.set_status(False)

    for path in ("/api/artifacts", "/api/artifacts/facets"):
        for status in ("draft", "final"):
            refused = world.client.get(path, params={"status": status}, headers=world.owner)
            assert refused.status_code == 409 and _error(refused) == "artifact_status_disabled", refused.text
        assert world.client.get(path, params={"status": "trashed"}, headers=world.owner).status_code == 200
    facets = world.client.get("/api/artifacts/facets", headers=world.owner).json()["status"]
    assert facets["draft"] is None and facets["final"] is None and isinstance(facets["trashed"], int)
    rows = world.client.get("/api/artifacts", params={"view": "mine"}, headers=world.owner).json()["data"]
    assert rows and all(row["status"] is None and row.get("expires_at") is None for row in rows)

    world.set_status(True)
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
    world.set_status(False)

    refused = world.client.post(
        hooks, json={"url": "https://hook.example.com/b", "events": ["version", "expiry"]}, headers=world.owner
    )
    assert refused.status_code == 409 and _error(refused) == "artifact_status_disabled", refused.text
    added = world.client.post(
        hooks, json={"url": "https://hook.example.com/c", "events": ["version"]}, headers=world.owner
    )
    assert added.status_code == 201, added.text
    assert kept.json()["id"] in [hook["id"] for hook in world.client.get(hooks, headers=world.owner).json()["data"]]
    world.features(artifact_watch_manager_events=True)
    with pytest.raises(StatusDisabled):
        check_events(["version", "expiry"], manages=True)
    assert check_events(["version"], manages=True) == ["version"]


def test_a_status_write_admitted_before_the_setting_turned_off_fails_under_the_lock(world, monkeypatch):
    from src.artifacts import lifecycle
    from src.artifacts.errors import StatusDisabled
    from src.artifacts.service import service

    created = world.client.post("/api/artifacts", json={"markdown": "# Draft\n", "title": "Draft"}, headers=world.owner)
    artifact_id = created.json()["id"]
    real = lifecycle.status_enabled

    def admitted_then_turned_off() -> bool:
        monkeypatch.setattr(lifecycle, "status_enabled", real)
        world.set_status(False)
        return True

    monkeypatch.setattr(lifecycle, "status_enabled", admitted_then_turned_off)

    with pytest.raises(StatusDisabled):
        service().update_settings(actor={"id": OWNER, "level": "owner"}, artifact_id=artifact_id, status="final")
    assert _stored(artifact_id)["status"] == "draft"


@pytest.mark.parametrize(
    ("status_on", "redesign_on", "frozen"),
    [(True, False, True), (True, True, False), (False, False, False), (False, True, False)],
)
def test_final_freezes_content_only_while_status_is_on_and_the_redesign_is_off(world, status_on, redesign_on, frozen):
    from src.artifacts.artifact_edit import _refuse_final
    from src.artifacts.errors import Finalized
    from src.artifacts.lifecycle import content_frozen

    world.features(artifact_status=status_on, artifact_settings_redesign=redesign_on)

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
    world.set_status(False)
    assert world.client.post(versions, json=body, headers=world.owner).status_code == 201


def test_the_reader_host_shows_no_status_or_validity_while_off(world):
    artifact = _final(world)
    share = artifact["share_id"]
    world.set_status(False)

    meta = world.reader.get(f"/p/{share}/meta").json()
    assert meta["status"] is None and meta["expires_at"] is None
    page = world.reader.get(f"/p/{share}")
    assert page.status_code == 200
    assert b'data-status="none"' in page.content and b"data-expires-at" not in page.content

    world.set_status(True)
    meta = world.reader.get(f"/p/{share}/meta").json()
    assert meta["status"] == "final" and meta["expires_at"]
    assert b"data-expires-at" in world.reader.get(f"/p/{share}").content


def test_decisions_and_the_personal_agent_read_no_status_while_off(world, monkeypatch):
    from src.artifacts.service import service
    from src.personal_agent.owner_reads import OwnerReads

    artifact = _final(world)
    world.set_status(False)
    decisions = world.client.get(f"/api/artifacts/{artifact['id']}/decisions", headers=world.owner)
    assert decisions.status_code == 200 and decisions.json()["artifact_status"] is None

    reads = OwnerReads(OWNER, "pab_test")
    monkeypatch.setattr(reads, "_open", lambda _ref: (_stored(artifact["id"]), "owner", {}, service()))
    monkeypatch.setattr(reads, "_record", lambda _id: None)
    assert reads.get(artifact["id"])["status"] is None

    world.set_status(True)
    assert (
        world.client.get(f"/api/artifacts/{artifact['id']}/decisions", headers=world.owner).json()["artifact_status"]
        == "final"
    )
    assert reads.get(artifact["id"])["status"] == "final"


def test_the_handover_still_warns_that_the_reminder_agent_is_cleared_while_off(world):
    from src.artifacts.handover_warnings import Lookups, handover_warnings

    row = {"id": "art_1", "data_mode": "none", "expiry_reminder_agent_id": "agt_1"}
    world.set_status(False)
    assert [w["code"] for w in handover_warnings(row, Lookups())] == ["expiry_reminder_agent"]


def test_recently_opened_share_lookup_and_the_handover_list_carry_no_status_while_off(world):
    from src.repositories import artifact_recent_opens_repo

    artifact = _final(world)
    world.features(artifact_recently_opened=True)
    artifact_recent_opens_repo().record(
        user_id=OWNER,
        artifact_id=artifact["id"],
        title="Policy",
        share_id=artifact["share_id"],
        opened_at=datetime.now(UTC),
    )

    def statuses() -> tuple:
        recent = world.client.get("/api/me/recent-artifacts", headers=world.owner)
        assert recent.status_code == 200, recent.text
        [item] = [i for i in recent.json()["items"] if i["artifact_id"] == artifact["id"]]
        shared = world.client.get(f"/api/artifacts/by-share/{artifact['share_id']}", headers=world.owner)
        assert shared.status_code == 200, shared.text
        owned = world.client.get(f"/api/admin/artifacts/owned-by/{OWNER}", headers=world.admin)
        assert owned.status_code == 200, owned.text
        [row] = [r for r in owned.json()["data"] if r["id"] == artifact["id"]]
        return item.get("status"), shared.json().get("status"), row["status"]

    assert statuses() == ("final", "final", "final")
    world.set_status(False)
    assert statuses() == (None, None, "")


def test_a_watch_cannot_gain_expiry_while_off(world, monkeypatch):
    import src.artifacts.watches as watches

    monkeypatch.setattr(watches, "validate_url", lambda url: None)
    world.features(artifact_watch_manager_events=True)
    artifact = _final(world)
    channel = world.client.post(
        "/api/me/artifact-watch-channels",
        json={"name": "hook", "target_kind": "url", "url": "https://hook.example.com/watch"},
        headers=world.owner,
    )
    assert channel.status_code == 201, channel.text
    made = world.client.post(
        f"/api/artifacts/{artifact['id']}/watches", json={"channel": "hook", "events": ["version"]}, headers=world.owner
    )
    assert made.status_code == 201, made.text
    url = f"/api/artifacts/{artifact['id']}/watches/{made.json()['id']}"
    world.set_status(False)

    refused = world.client.patch(url, json={"events": ["version", "expiry"]}, headers=world.owner)
    assert refused.status_code == 409 and _error(refused) == "artifact_status_disabled", refused.text
    changed = world.client.patch(url, json={"events": ["version", "comment"]}, headers=world.owner)
    assert changed.status_code == 200 and changed.json()["events"] == ["version", "comment"], changed.text


def test_a_queued_expiry_agent_run_stops_while_off(world, monkeypatch):
    from app.worker import kinds_agent_run
    from app.worker import kinds_artifact_expiry as expiry
    from app.worker.kinds import _run_agent_response
    from app.worker.registry import ClaimContext, HandedOff
    from src.artifacts.lifecycle import stops_agent_job
    from src.repositories.agent_job_protocol_pg import NOT_STARTED

    sent: list[dict] = []
    monkeypatch.setattr(
        "app.artifacts.watch_delivery.dispatch_agent_run",
        lambda channel, user, prompt, *, metadata, idempotency_key=None: sent.append(metadata),
    )

    def noop(*args, **kwargs):
        return None

    watches = types.SimpleNamespace(
        get_channel=lambda _id: {"id": "ch_1", "instruction": ""}, record_watch_status=noop, record_success=noop
    )
    artifact = {"id": "art_1", "title": "Policy", "expires_at": VALID_UNTIL}
    watch = {"id": "w_1", "channel_id": "ch_1", "user_id": OWNER}
    expiry._run_watch_agent(types.SimpleNamespace(watches=watches), artifact, "expiring", "ntc_1", watch)
    from_watch = {"metadata": {"trigger": "artifact_watch", **sent[0]}}
    direct = {"metadata": {"trigger": expiry.AGENT_TRIGGER, "artifact_id": "art_1", "phase": "expiring"}}
    digest = {"metadata": {"trigger": "artifact_watch", "artifact_ids": ["art_1"]}}
    assert not any(stops_agent_job(p) for p in (from_watch, direct, digest))
    world.set_status(False)
    assert stops_agent_job(from_watch) and stops_agent_job(direct) and not stops_agent_job(digest)

    with pytest.raises(RuntimeError, match="artifact_status_disabled"):
        _run_agent_response({**direct, "mode": "fresh", "owner_email": EMAIL, "prompt": "remind"})
    finalized: list[tuple] = []
    binding = {"state": NOT_STARTED, "generation": 1, "run_id": None}
    monkeypatch.setattr(
        kinds_agent_run.agent_jobs, "protocol", lambda: types.SimpleNamespace(get_binding=lambda _id: binding)
    )
    monkeypatch.setattr(
        kinds_agent_run.agent_jobs,
        "finalize_job",
        lambda job, generation, status, *, error=None, lease_token=None: finalized.append((job["id"], status, error)),
    )
    outcome = kinds_agent_run.start_agent_run(from_watch, ClaimContext(job_id="job_1", lease_token="lease"))
    assert isinstance(outcome, HandedOff) and finalized == [("job_1", "failed", "artifact_status_disabled")]


def test_an_admin_transfer_answers_without_status_or_validity_while_off(world):
    artifact = _final(world)
    world.set_status(False)
    moved = world.client.post(
        f"/api/admin/artifacts/{artifact['id']}/transfer-ownership",
        json={"new_owner_user_id": "admin1"},
        headers=world.admin,
    )
    assert moved.status_code == 200, moved.text
    body = moved.json()
    assert body["owner_user_id"] == "admin1"
    assert body.get("status") is None and body.get("expires_at") is None and body.get("expiry_reminder_days") is None
    stored = _stored(artifact["id"])
    assert stored["status"] == "final" and stored["expires_at"] == VALID_UNTIL


def test_status_subscriptions_are_refused_as_turned_off_before_other_event_checks(world, monkeypatch):
    import src.artifacts.watches as watches
    from src.artifacts.service import ArtifactsService

    monkeypatch.setattr(ArtifactsService, "_webhook_url_validator", staticmethod(lambda: lambda _url: None))
    monkeypatch.setattr(watches, "validate_url", lambda url: None)
    world.features(artifact_settings_redesign=False, artifact_watch_manager_events=False)
    artifact = _final(world)
    base = f"/api/artifacts/{artifact['id']}"
    channel = world.client.post(
        "/api/me/artifact-watch-channels",
        json={"name": "hook", "target_kind": "url", "url": "https://hook.example.com/watch"},
        headers=world.owner,
    )
    assert channel.status_code == 201, channel.text
    made = world.client.post(f"{base}/watches", json={"channel": "hook", "events": ["version"]}, headers=world.owner)
    assert made.status_code == 201, made.text
    world.set_status(False)

    for refused in (
        world.client.post(
            f"{base}/webhooks", json={"url": "https://hook.example.com/a", "events": ["final"]}, headers=world.owner
        ),
        world.client.post(f"{base}/watches", json={"channel": "hook", "events": ["expiry"]}, headers=world.owner),
        world.client.patch(f"{base}/watches/{made.json()['id']}", json={"events": ["expiry"]}, headers=world.owner),
    ):
        assert refused.status_code == 409 and _error(refused) == "artifact_status_disabled", refused.text
    unknown = world.client.post(f"{base}/watches", json={"channel": "hook", "events": ["nope"]}, headers=world.owner)
    assert unknown.status_code == 400, unknown.text
