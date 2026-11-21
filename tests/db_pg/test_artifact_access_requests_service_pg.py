from __future__ import annotations

import threading
import time
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
import sqlalchemy as sa

from src.artifacts import access_requests as svc
from src.artifacts.errors import (
    ArtifactError,
    MessageTooLong,
    NotFound,
    QuotaExceeded,
    RequestClosed,
    RequestDeclinedRecently,
)
from tests.artifacts.fakes import FakeObjectStore

pytestmark = pytest.mark.pg_only


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture(autouse=True)
def _artifacts_env(monkeypatch):
    monkeypatch.setattr("src.artifacts.store.artifacts_object_store", lambda: FakeObjectStore())
    monkeypatch.setenv("AGNES_ARTIFACTS_ENABLED", "1")
    monkeypatch.setenv("AGNES_ARTIFACTS_HOST", "hub.agnes.example.com")
    monkeypatch.setenv("AGNES_ARTIFACTS_EXTERNAL_ACCESS", "allow")


@pytest.fixture(autouse=True)
def _spies(monkeypatch):
    calls: dict[str, list] = {"grantees": [], "owner": [], "declined": []}
    monkeypatch.setattr(
        "src.artifacts.share_notify.notify_new_grantees",
        lambda artifact, diff, *, sharer: calls["grantees"].append((artifact["id"], diff)),
    )
    return calls


def _user(uid: str) -> dict:
    from app.auth.access import is_user_admin
    from src.repositories import users_repo

    row = dict(users_repo().get_by_id(uid))
    row["is_admin"] = is_user_admin(uid)
    return row


@pytest.fixture
def env(state_backend, seeded_app_both):
    if state_backend != "pg":
        pytest.skip("Artifacts are Postgres-only (A3 ratchet)")
    from src.repositories import users_repo

    for uid, name in (("req1", "Req One"), ("req2", "Req Two"), ("bob1", "Bob"), ("carol1", "Carol")):
        users_repo().create(id=uid, email=f"{uid}@test.com", name=name)
    c = seeded_app_both["client"]
    owner_h = _auth(seeded_app_both["analyst_token"])

    def make() -> dict:
        r = c.post("/api/artifacts", json={"markdown": "# Doc"}, headers=owner_h)
        assert r.status_code == 201, r.text
        return r.json()

    pub = make()
    return {"c": c, "owner_h": owner_h, "make": make, "pid": pub["id"], "sid": pub["share_id"]}


def _share_user(env, email: str, level: str, *keep: str) -> None:
    users = [{"email": e, "level": lv} for e, lv in keep] + [{"email": email, "level": level}]
    r = env["c"].put(f"/api/sharing/artifact/{env['pid']}", json={"users": users}, headers=env["owner_h"])
    assert r.status_code == 200, r.text


def _grants(pid: str) -> dict[str, str]:
    from src.repositories import artifacts_repo

    return {g["user_id"]: g["level"] for g in artifacts_repo().user_grants_for(pid)}


def _row_count() -> int:
    from src.repositories import artifacts_repo

    with artifacts_repo().engine.connect() as conn:
        return conn.execute(sa.text("SELECT count(*) FROM artifact_access_requests")).scalar_one()


def test_create_repeat_returns_existing_without_new_row(env):
    row, created = svc.create_request(env["sid"], _user("req1"), "  please  ")
    assert created is True and row["message"] == "please" and row["status"] == "pending"
    again, created2 = svc.create_request(env["sid"], _user("req1"), "other text")
    assert created2 is False and again["id"] == row["id"] and again["message"] == "please"
    assert _row_count() == 1


def test_create_rejects_1001_chars(env):
    with pytest.raises(MessageTooLong):
        svc.create_request(env["sid"], _user("req1"), "x" * 1001)
    row, _ = svc.create_request(env["sid"], _user("req1"), "x" * 1000)
    assert len(row["message"]) == 1000


def test_quota_per_day(env, monkeypatch):
    monkeypatch.setattr(svc, "REQUESTER_DAILY_QUOTA", 2)
    sids = [env["sid"], env["make"]()["share_id"], env["make"]()["share_id"]]
    svc.create_request(sids[0], _user("req1"), "")
    svc.create_request(sids[1], _user("req1"), "")
    with pytest.raises(QuotaExceeded):
        svc.create_request(sids[2], _user("req1"), "")
    assert _row_count() == 2


def test_cooldown_after_decline(env):
    row, _ = svc.create_request(env["sid"], _user("req1"), "")
    svc.decline(row["id"], _user("analyst1"))
    with pytest.raises(RequestDeclinedRecently):
        svc.create_request(env["sid"], _user("req1"), "")
    state, _ = svc.page_state(svc.resolve_link(env["sid"]), _user("req1"))
    assert state is svc.RequestState.DECLINED
    from src.repositories import artifacts_repo

    with artifacts_repo().engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE artifact_access_requests SET decided_at = :t"),
            {"t": datetime.now(UTC) - svc.DECLINE_COOLDOWN - timedelta(minutes=1)},
        )
    state, _ = svc.page_state(svc.resolve_link(env["sid"]), _user("req1"))
    assert state is svc.RequestState.FORM
    again, created = svc.create_request(env["sid"], _user("req1"), "again")
    assert created is True and again["id"] != row["id"]


def test_decline_keeps_cooldown_and_never_resets_on_new_requests(env):
    row, _ = svc.create_request(env["sid"], _user("req1"), "")
    svc.decline(row["id"], _user("analyst1"))
    with pytest.raises(RequestDeclinedRecently):
        svc.create_request(env["sid"], _user("req1"), "")
    with pytest.raises(RequestDeclinedRecently):
        svc.create_request(env["sid"], _user("req1"), "")


def test_not_eligible_trashed_rotated_or_has_access(env):
    from src.repositories import artifacts_repo

    old_sid = env["sid"]
    new_sid = artifacts_repo().rotate_share_id(env["pid"])
    assert new_sid != old_sid
    assert svc.resolve_link(old_sid) is None
    with pytest.raises(NotFound):
        svc.create_request(old_sid, _user("req1"), "")
    assert svc.resolve_link(new_sid)["id"] == env["pid"]
    _share_user(env, "req2@test.com", "read")
    with pytest.raises(NotFound):
        svc.create_request(new_sid, _user("req2"), "")
    state, _ = svc.page_state(svc.resolve_link(new_sid), _user("req2"))
    assert state is svc.RequestState.HAS_ACCESS
    with artifacts_repo().engine.begin() as conn:
        conn.execute(sa.text("UPDATE artifacts SET status = 'trashed' WHERE id = :i"), {"i": env["pid"]})
    assert svc.resolve_link(new_sid) is None
    with pytest.raises(NotFound):
        svc.create_request(new_sid, _user("req1"), "")


def test_inactive_and_service_accounts_not_eligible(env):
    artifact = svc.resolve_link(env["sid"])
    assert svc.request_eligible(artifact, _user("req1")) is True
    assert svc.request_eligible(artifact, {**_user("req1"), "active": False}) is False
    assert svc.request_eligible(artifact, {**_user("req1"), "kind": "service"}) is False


def test_view_as_cannot_request_or_decide(env, monkeypatch):
    row, _ = svc.create_request(env["sid"], _user("req1"), "")
    monkeypatch.setattr("app.auth.view_as.active_ticket", lambda: object())
    with pytest.raises(NotFound):
        svc.create_request(env["sid"], _user("req2"), "")
    with pytest.raises(ArtifactError) as exc:
        svc.approve(row["id"], _user("analyst1"))
    assert exc.value.status == 403
    assert _grants(env["pid"]) == {}


def test_disabled_feature_404_everywhere(env, monkeypatch):
    from fastapi import HTTPException

    row, _ = svc.create_request(env["sid"], _user("req1"), "")
    monkeypatch.setenv("AGNES_ARTIFACTS_ENABLED", "0")
    for call in (
        lambda: svc.resolve_link(env["sid"]),
        lambda: svc.create_request(env["sid"], _user("req2"), ""),
        lambda: svc.list_requests(_user("analyst1")),
        lambda: svc.approve(row["id"], _user("analyst1")),
        lambda: svc.decline(row["id"], _user("analyst1")),
    ):
        with pytest.raises(HTTPException) as exc:
            call()
        assert exc.value.status_code == 404


def test_approve_adds_reader_and_keeps_other_grants(env):
    _share_user(env, "carol1@test.com", "manage")
    _share_user(env, "bob1@test.com", "contribute", ("carol1@test.com", "manage"))
    row, _ = svc.create_request(env["sid"], _user("req1"), "")
    done = svc.approve(row["id"], _user("analyst1"))
    assert done["status"] == "approved" and done["granted_level"] == "read" and done["decided_by"] == "analyst1"
    assert _grants(env["pid"]) == {"carol1": "manage", "bob1": "contribute", "req1": "read"}
    r = env["c"].get(f"/api/artifacts/{env['pid']}", headers={"Authorization": _bearer("req1")})
    assert r.status_code == 200, r.text


def _bearer(uid: str) -> str:
    from app.auth.jwt import create_access_token

    return "Bearer " + create_access_token(uid, f"{uid}@test.com")


def test_approve_notifies_new_grantee_after_commit(env, _spies):
    row, _ = svc.create_request(env["sid"], _user("req1"), "")
    svc.approve(row["id"], _user("analyst1"))
    assert len(_spies["grantees"]) == 1
    assert _spies["grantees"][0][1].added == [("req1", "read")]


def test_double_approve_second_raises_request_closed(env):
    row, _ = svc.create_request(env["sid"], _user("req1"), "")
    svc.approve(row["id"], _user("analyst1"))
    with pytest.raises(RequestClosed):
        svc.approve(row["id"], _user("analyst1"))
    with pytest.raises(RequestClosed):
        svc.decline(row["id"], _user("analyst1"))


def test_approve_by_non_owner_editor_404(env):
    _share_user(env, "carol1@test.com", "manage")
    row, _ = svc.create_request(env["sid"], _user("req1"), "")
    with pytest.raises(NotFound):
        svc.approve(row["id"], _user("carol1"))
    with pytest.raises(NotFound):
        svc.decline(row["id"], _user("carol1"))
    assert svc.list_requests(_user("carol1")) == []
    with pytest.raises(NotFound):
        svc.list_requests(_user("carol1"), artifact_id=env["pid"])
    assert svc._repo().get(row["id"])["status"] == "pending"


def test_admin_can_approve(env):
    row, _ = svc.create_request(env["sid"], _user("req1"), "")
    done = svc.approve(row["id"], _user("admin1"))
    assert done["status"] == "approved" and _grants(env["pid"]) == {"req1": "read"}


def test_approve_when_access_via_group_marks_resolved_no_grant(env, monkeypatch):
    monkeypatch.setattr("app.api.sharing._reconcile_access_request_notices", lambda artifact_id: None)
    from src.repositories import user_group_members_repo, user_groups_repo

    group = user_groups_repo().create(name="readers")
    user_group_members_repo().add_member("analyst1", group["id"], source="test")
    user_group_members_repo().add_member("req1", group["id"], source="test")
    row, _ = svc.create_request(env["sid"], _user("req1"), "")
    r = env["c"].put(f"/api/sharing/artifact/{env['pid']}", json={"group_ids": [group["id"]]}, headers=env["owner_h"])
    assert r.status_code == 200, r.text
    assert [x["id"] for x in svc.list_requests(_user("analyst1"))] == []
    assert svc._repo().get(row["id"])["status"] == "pending"
    done = svc.approve(row["id"], _user("analyst1"))
    assert done["status"] == "resolved"
    assert _grants(env["pid"]) == {}


def test_approve_after_owner_transfer_requires_new_owner(env):
    row, _ = svc.create_request(env["sid"], _user("req1"), "")
    r = env["c"].post(
        f"/api/admin/artifacts/{env['pid']}/transfer-ownership",
        json={"new_owner_user_id": "bob1"},
        headers=_auth(_bearer("admin1").split(" ", 1)[1]),
    )
    assert r.status_code == 200, r.text
    with pytest.raises(NotFound):
        svc.approve(row["id"], _user("analyst1"))
    assert [x["id"] for x in svc.list_requests(_user("bob1"))] == [row["id"]]
    assert svc.list_requests(_user("analyst1")) == []
    assert svc.approve(row["id"], _user("bob1"))["status"] == "approved"


def test_approve_trashed_cancels(env):
    from src.repositories import artifacts_repo

    row, _ = svc.create_request(env["sid"], _user("req1"), "")
    with artifacts_repo().engine.begin() as conn:
        conn.execute(sa.text("UPDATE artifacts SET status = 'trashed' WHERE id = :i"), {"i": env["pid"]})
    assert svc.list_requests(_user("analyst1")) == []
    assert svc._repo().get(row["id"])["status"] == "pending"
    with pytest.raises(RequestClosed):
        svc.approve(row["id"], _user("analyst1"))
    assert svc._repo().get(row["id"])["status"] == "cancelled"
    assert _grants(env["pid"]) == {}


def test_approve_deactivated_requester_cancels(env):
    from src.repositories import users_repo

    row, _ = svc.create_request(env["sid"], _user("req1"), "")
    users_repo().update("req1", active=False)
    assert svc.list_requests(_user("analyst1")) == []
    with pytest.raises(RequestClosed):
        svc.approve(row["id"], _user("analyst1"))
    assert svc._repo().get(row["id"])["status"] == "cancelled"
    assert _grants(env["pid"]) == {}


def test_list_owner_sees_own_admin_sees_all(env):
    other = env["make"]()
    svc.create_request(env["sid"], _user("req1"), "")
    svc.create_request(other["share_id"], _user("req2"), "")
    from src.repositories import users_repo

    users_repo().create(id="own2", email="own2@test.com", name="Own Two")
    from src.repositories import artifacts_repo

    with artifacts_repo().engine.begin() as conn:
        conn.execute(sa.text("UPDATE artifacts SET owner_user_id = 'own2' WHERE id = :i"), {"i": other["id"]})
    mine = svc.list_requests(_user("analyst1"))
    assert [r["artifact_id"] for r in mine] == [env["pid"]]
    assert mine[0]["requester_email"] == "req1@test.com"
    assert {r["artifact_id"] for r in svc.list_requests(_user("admin1"))} == {env["pid"], other["id"]}
    assert [r["artifact_id"] for r in svc.list_requests(_user("admin1"), artifact_id=other["id"])] == [other["id"]]


def test_reads_do_not_mutate(env, monkeypatch):
    monkeypatch.setattr("app.api.sharing._reconcile_access_request_notices", lambda artifact_id: None)
    svc.create_request(env["sid"], _user("req1"), "")
    _share_user(env, "req1@test.com", "read")
    state, _ = svc.page_state(svc.resolve_link(env["sid"]), _user("req1"))
    assert state is svc.RequestState.HAS_ACCESS
    svc.list_requests(_user("analyst1"))
    assert svc._repo().pending_for(env["pid"], "req1")["status"] == "pending"


def _wait_for_lock_waiter() -> None:
    from src.repositories import artifacts_repo

    engine = artifacts_repo().engine
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        with engine.connect() as conn:
            waiting = conn.execute(
                sa.text("SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' AND NOT granted")
            ).scalar_one()
        if waiting:
            return
        time.sleep(0.05)
    raise AssertionError("approve never waited on the reach lock")


def _pause_first_call(monkeypatch, module, attr) -> tuple[threading.Event, threading.Event]:
    import importlib

    mod = importlib.import_module(module)
    real = getattr(mod, attr)
    paused, go = threading.Event(), threading.Event()
    state = {"first": True}
    guard = threading.Lock()

    def wrapper(*args: Any, **kwargs: Any) -> Any:
        with guard:
            first, state["first"] = state["first"], False
        if first:
            paused.set()
            assert go.wait(20)
        return real(*args, **kwargs)

    monkeypatch.setattr(mod, attr, wrapper)
    return paused, go


def _race(first, second, paused, go):
    out: dict[str, Any] = {}

    def run(key, fn):
        try:
            out[key] = fn()
        except Exception as exc:  # noqa: BLE001
            out[key] = exc

    t1 = threading.Thread(target=run, args=("first", first))
    t1.start()
    assert paused.wait(20)
    t2 = threading.Thread(target=run, args=("second", second))
    t2.start()
    _wait_for_lock_waiter()
    go.set()
    t1.join(30)
    t2.join(30)
    return out["first"], out["second"]


def test_approve_preserves_concurrent_grant(env, monkeypatch):
    row, _ = svc.create_request(env["sid"], _user("req1"), "")
    paused, go = _pause_first_call(monkeypatch, "app.api.sharing", "_guard_artifact_audience")
    c, pid = env["c"], env["pid"]
    share, approved = _race(
        lambda: c.put(
            f"/api/sharing/artifact/{pid}",
            json={"users": [{"email": "carol1@test.com", "level": "manage"}]},
            headers=env["owner_h"],
        ),
        lambda: svc.approve(row["id"], _user("analyst1")),
        paused,
        go,
    )
    assert share.status_code == 200, share.text
    assert not isinstance(approved, Exception), approved
    assert _grants(pid) == {"carol1": "manage", "req1": "read"}


def test_approve_vs_transfer_new_owner_wins(env, monkeypatch):
    row, _ = svc.create_request(env["sid"], _user("req1"), "")
    paused, go = _pause_first_call(monkeypatch, "src.artifacts.audience", "audience_covers")
    c, pid = env["c"], env["pid"]
    transfer, approved = _race(
        lambda: c.post(
            f"/api/admin/artifacts/{pid}/transfer-ownership",
            json={"new_owner_user_id": "bob1"},
            headers=_auth(_bearer("admin1").split(" ", 1)[1]),
        ),
        lambda: svc.approve(row["id"], _user("analyst1")),
        paused,
        go,
    )
    assert transfer.status_code == 200, transfer.text
    assert isinstance(approved, NotFound)
    assert _grants(pid) == {}
    assert svc._repo().get(row["id"])["status"] == "pending"


def test_create_notifies_owner_once(env, monkeypatch):
    sent: list[str] = []
    monkeypatch.setattr("src.artifacts.access_request_notify.notify_owner", lambda rid: sent.append(rid))
    row, created = svc.create_request(env["sid"], _user("req1"), "")
    assert created and sent == [row["id"]]
    svc.create_request(env["sid"], _user("req1"), "")
    assert sent == [row["id"]]


def test_decline_notifies_requester(env, monkeypatch):
    sent: list[dict] = []
    monkeypatch.setattr("src.artifacts.access_request_notify.notify_declined", lambda row: sent.append(row))
    row, _ = svc.create_request(env["sid"], _user("req1"), "")
    svc.decline(row["id"], _user("analyst1"))
    assert [r["id"] for r in sent] == [row["id"]] and sent[0]["status"] == "declined"


def test_stale_pending_is_superseded_by_a_fresh_request(env):
    from src.repositories import artifacts_repo

    row, _ = svc.create_request(env["sid"], _user("req1"), "old")
    with artifacts_repo().engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE artifact_access_requests SET created_at = :t"),
            {"t": datetime.now(UTC) - svc.PENDING_RENOTIFY_AFTER - timedelta(minutes=1)},
        )
    state, _ = svc.page_state(svc.resolve_link(env["sid"]), _user("req1"))
    assert state is svc.RequestState.FORM
    fresh, created = svc.create_request(env["sid"], _user("req1"), "new")
    assert created is True and fresh["id"] != row["id"] and fresh["message"] == "new"
    assert svc._repo().get(row["id"])["status"] == "cancelled"


def test_approve_skips_grant_when_access_arrives_before_the_lock(env, monkeypatch):
    from src.repositories import user_group_members_repo, user_groups_repo

    group = user_groups_repo().create(name="late-readers")
    user_group_members_repo().add_member("analyst1", group["id"], source="test")
    user_group_members_repo().add_member("req1", group["id"], source="test")
    row, _ = svc.create_request(env["sid"], _user("req1"), "")
    monkeypatch.setattr(svc, "_reconcile", lambda *a, **k: None)
    monkeypatch.setattr("app.api.sharing._reconcile_access_request_notices", lambda artifact_id: None)
    r = env["c"].put(f"/api/sharing/artifact/{env['pid']}", json={"group_ids": [group["id"]]}, headers=env["owner_h"])
    assert r.status_code == 200, r.text
    done = svc.approve(row["id"], _user("analyst1"))
    assert done["status"] == "resolved"
    assert _grants(env["pid"]) == {}


def test_list_scans_past_rows_that_are_no_longer_actionable(env, monkeypatch):
    from src.repositories import user_group_members_repo, user_groups_repo

    monkeypatch.setattr(svc, "LIST_SCAN_PAGE", 1)
    group = user_groups_repo().create(name="covered")
    user_group_members_repo().add_member("analyst1", group["id"], source="test")
    other = env["make"]()
    old, _ = svc.create_request(env["sid"], _user("req1"), "")
    wanted, _ = svc.create_request(other["share_id"], _user("req2"), "")
    user_group_members_repo().add_member("req1", group["id"], source="test")
    r = env["c"].put(f"/api/sharing/artifact/{env['pid']}", json={"group_ids": [group["id"]]}, headers=env["owner_h"])
    assert r.status_code == 200, r.text
    from src.repositories import artifacts_repo

    with artifacts_repo().engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE artifact_access_requests SET created_at = now() + interval '1 hour' WHERE id = :i"),
            {"i": old["id"]},
        )
    assert [x["id"] for x in svc.list_requests(_user("analyst1"), limit=1)] == [wanted["id"]]


def _owner_notice(request_id: str) -> dict | None:
    from src.repositories import notifications_inbox_repo

    key = f"access_request:{request_id}:created"
    with notifications_inbox_repo().engine.connect() as conn:
        row = (
            conn.execute(
                sa.text(
                    "SELECT read_at, resolved_at, resolution FROM notifications "
                    "WHERE user_id = 'analyst1' AND event_key = :k"
                ),
                {"k": key},
            )
            .mappings()
            .first()
        )
    return dict(row) if row else None


@pytest.mark.parametrize("decide", ["approve", "decline"])
def test_deciding_a_request_marks_the_owner_notice_handled(env, decide):
    row, _ = svc.create_request(env["sid"], _user("req1"), "")
    assert _owner_notice(row["id"]) == {"read_at": None, "resolved_at": None, "resolution": None}
    admin = _user("admin1")
    getattr(svc, decide)(row["id"], admin)
    notice = _owner_notice(row["id"])
    assert notice is not None and notice["resolved_at"] is not None and notice["read_at"] is None
    verb = "Approved" if decide == "approve" else "Declined"
    assert notice["resolution"] == f"{verb} by {admin.get('name') or admin['email']}"


def test_a_request_closed_because_access_arrived_marks_the_owner_notice_handled(env, monkeypatch):
    monkeypatch.setattr("app.api.sharing._reconcile_access_request_notices", lambda artifact_id: None)
    row, _ = svc.create_request(env["sid"], _user("req1"), "")
    _share_user(env, "req1@test.com", "read")
    done = svc.approve(row["id"], _user("analyst1"))
    assert done["status"] == "resolved"
    assert _owner_notice(row["id"])["resolved_at"] is not None
    assert _owner_notice(row["id"])["resolution"] == "They already had access"


def test_a_superseded_request_marks_its_owner_notice_handled(env):
    from src.repositories import artifacts_repo

    row, _ = svc.create_request(env["sid"], _user("req1"), "old")
    with artifacts_repo().engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE artifact_access_requests SET created_at = :t"),
            {"t": datetime.now(UTC) - svc.PENDING_RENOTIFY_AFTER - timedelta(minutes=1)},
        )
    fresh, _ = svc.create_request(env["sid"], _user("req1"), "new")
    assert _owner_notice(row["id"])["resolution"] == "No longer needed"
    assert _owner_notice(fresh["id"]) == {"read_at": None, "resolved_at": None, "resolution": None}


def test_a_request_decided_while_the_owner_is_being_told_still_ends_handled(env, monkeypatch):
    from app import notifications
    from src.artifacts import access_request_notify

    row, _ = svc.create_request(env["sid"], _user("req1"), "", notify=False)
    real_publish = notifications.publish_notification

    def publish_then_decide(user, payload, **kw):
        real_publish(user, payload, **kw)
        with svc._artifacts().engine.begin() as conn:
            svc._repo().transition(conn, row["id"], to="declined", decided_by="admin1")

    monkeypatch.setattr(notifications, "publish_notification", publish_then_decide)
    access_request_notify.notify_owner(row["id"])
    assert _owner_notice(row["id"])["resolved_at"] is not None


def _artifact_service():
    from src.artifacts.service import service

    return service()


def test_moving_the_artifact_to_the_bin_resolves_the_open_request_notice(env):
    row, _ = svc.create_request(env["sid"], _user("req1"), "")
    _artifact_service().trash(actor=_user("analyst1"), artifact_id=env["pid"])
    notice = _owner_notice(row["id"])
    assert notice["resolved_at"] is not None and notice["resolution"] == "Artifact moved to the bin"


def test_restoring_the_artifact_rearms_a_request_that_is_still_pending(env):
    row, _ = svc.create_request(env["sid"], _user("req1"), "")
    service = _artifact_service()
    service.trash(actor=_user("analyst1"), artifact_id=env["pid"])
    service.restore(actor=_user("analyst1"), artifact_id=env["pid"])
    assert _owner_notice(row["id"]) == {"read_at": None, "resolved_at": None, "resolution": None}


def test_restoring_does_not_rearm_a_request_that_was_answered_meanwhile(env):
    from src.repositories import artifact_access_requests_repo, artifacts_repo

    row, _ = svc.create_request(env["sid"], _user("req1"), "")
    service = _artifact_service()
    service.trash(actor=_user("analyst1"), artifact_id=env["pid"])
    with artifacts_repo().engine.begin() as conn:
        artifact_access_requests_repo().transition(conn, row["id"], to="declined", decided_by="admin1")
    service.restore(actor=_user("analyst1"), artifact_id=env["pid"])
    assert _owner_notice(row["id"])["resolved_at"] is not None


def test_restoring_does_not_rearm_a_notice_that_ended_for_another_reason(env):
    row, _ = svc.create_request(env["sid"], _user("req1"), "")
    _share_user(env, "req1@test.com", "read")
    service = _artifact_service()
    service.trash(actor=_user("analyst1"), artifact_id=env["pid"])
    service.restore(actor=_user("analyst1"), artifact_id=env["pid"])
    notice = _owner_notice(row["id"])
    assert notice["resolved_at"] is not None and notice["resolution"] == "They already had access"


def test_deleting_the_artifact_resolves_the_open_request_notice(env):
    from src.repositories import artifacts_repo

    row, _ = svc.create_request(env["sid"], _user("req1"), "")
    with artifacts_repo().engine.begin() as conn:
        conn.execute(sa.text("UPDATE artifacts SET status = 'trashed' WHERE id = :i"), {"i": env["pid"]})
    _artifact_service().purge(actor=_user("analyst1"), artifact_id=env["pid"])
    notice = _owner_notice(row["id"])
    assert notice["resolved_at"] is not None and notice["resolution"] == "Artifact deleted"


def test_sharing_the_artifact_with_the_requester_resolves_the_notice_without_a_decision(env):
    from src.repositories import artifact_access_requests_repo

    row, _ = svc.create_request(env["sid"], _user("req1"), "")
    _share_user(env, "req1@test.com", "read")
    notice = _owner_notice(row["id"])
    assert notice["resolved_at"] is not None and notice["resolution"] == "They already had access"
    closed = artifact_access_requests_repo().get(row["id"])
    assert closed["status"] == "resolved" and closed["decided_by"] is None


def test_opening_the_artifact_to_everyone_closes_the_pending_request(env):
    from src.repositories import artifact_access_requests_repo

    row, _ = svc.create_request(env["sid"], _user("req1"), "")
    r = env["c"].patch(f"/api/artifacts/{env['pid']}", json={"instance_audience": "everyone"}, headers=env["owner_h"])
    assert r.status_code == 200, r.text
    assert artifact_access_requests_repo().get(row["id"])["status"] == "resolved"
    assert _owner_notice(row["id"])["resolution"] == "They already had access"


def test_deactivating_the_requester_resolves_the_notice_as_no_longer_needed(env):
    row, _ = svc.create_request(env["sid"], _user("req1"), "")
    resp = env["c"].patch("/api/users/req1", json={"active": False}, headers={"Authorization": _bearer("admin1")})
    assert resp.status_code == 200, resp.text
    notice = _owner_notice(row["id"])
    assert notice["resolved_at"] is not None and notice["resolution"] == "No longer needed"


def test_deciding_a_request_records_who_decided_it(env):
    from src.repositories import notifications_inbox_repo

    row, _ = svc.create_request(env["sid"], _user("req1"), "")
    svc.approve(row["id"], _user("admin1"))
    with notifications_inbox_repo().engine.connect() as conn:
        by = conn.execute(
            sa.text("SELECT resolved_by FROM notifications WHERE event_key = :k"),
            {"k": f"access_request:{row['id']}:created"},
        ).scalar()
    assert by == "admin1"


def test_the_periodic_sweep_closes_the_notice_of_a_requester_who_got_access_through_a_group(env, monkeypatch):
    from app.worker.kinds_artifact_expiry import run_expiry_reminders
    from src.repositories import user_group_members_repo, user_groups_repo

    row, _ = svc.create_request(env["sid"], _user("req1"), "")
    group = user_groups_repo().create(name="readers")
    user_group_members_repo().add_member("req1", group["id"], source="test")
    user_group_members_repo().add_member("analyst1", group["id"], source="test")
    monkeypatch.setattr("app.api.sharing._reconcile_access_request_notices", lambda artifact_id: None)
    r = env["c"].put(f"/api/sharing/artifact/{env['pid']}", json={"group_ids": [group["id"]]}, headers=env["owner_h"])
    assert r.status_code == 200, r.text
    assert _owner_notice(row["id"])["resolved_at"] is None
    result = run_expiry_reminders({})
    assert result["access_notices_closed"] >= 1
    notice = _owner_notice(row["id"])
    assert notice["resolved_at"] is not None and notice["resolution"] == "They already had access"


def test_the_periodic_sweep_closes_notices_of_inactive_requesters_and_answered_requests(env):
    from src.repositories import artifact_access_requests_repo, artifacts_repo, users_repo

    inactive, _ = svc.create_request(env["sid"], _user("req1"), "")
    answered, _ = svc.create_request(env["sid"], _user("req2"), "")
    users_repo().update(id="req1", active=False)
    with artifacts_repo().engine.begin() as conn:
        artifact_access_requests_repo().transition(conn, answered["id"], to="declined", decided_by="admin1")
    assert svc.reconcile_open_notices() == 2
    assert _owner_notice(inactive["id"])["resolution"] == "No longer needed"
    assert _owner_notice(answered["id"])["resolution"].startswith("Declined by")
    assert svc.reconcile_open_notices() == 0


def test_the_periodic_sweep_leaves_a_live_request_open(env):
    row, _ = svc.create_request(env["sid"], _user("req1"), "")
    assert svc.reconcile_open_notices() == 0
    assert _owner_notice(row["id"])["resolved_at"] is None


def test_open_notice_listing_pages_past_earlier_live_requests(env):
    from src.repositories import artifact_access_requests_repo

    svc.create_request(env["sid"], _user("req1"), "")
    svc.create_request(env["sid"], _user("req2"), "")
    repo = artifact_access_requests_repo()
    first = repo.with_open_notice(limit=1)
    assert len(first) == 1
    second = repo.with_open_notice(limit=1, after=(first[0]["created_at"], first[0]["id"]))
    assert len(second) == 1 and second[0]["id"] != first[0]["id"]
    assert repo.with_open_notice(limit=1, after=(second[0]["created_at"], second[0]["id"])) == []
