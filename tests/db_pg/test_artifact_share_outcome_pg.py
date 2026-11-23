from __future__ import annotations

import json
import types
from datetime import UTC, datetime, timedelta

import pytest
import sqlalchemy as sa

from app.auth.jwt import create_access_token
from tests.artifacts.fakes import FakeObjectStore

pytestmark = pytest.mark.pg_only

BOB, CAROL, DAVE = "bob1", "carol1", "dave1"


def _email(uid: str) -> str:
    return f"{uid}@example.com"


def _bearer(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture(autouse=True)
def _artifacts_env(monkeypatch):
    store = FakeObjectStore()
    monkeypatch.setattr("src.artifacts.store.artifacts_object_store", lambda: store)
    monkeypatch.setenv("AGNES_ARTIFACTS_ENABLED", "1")
    monkeypatch.setenv("AGNES_ARTIFACTS_HOST", "hub.agnes.example.com")
    monkeypatch.setenv("AGNES_ARTIFACTS_EXTERNAL_ACCESS", "allow")


@pytest.fixture
def world(state_backend, seeded_app_both, monkeypatch):
    if state_backend != "pg":
        pytest.skip("Artifact direct grants are Postgres-only")
    from src.repositories import user_group_members_repo, user_groups_repo, users_repo

    told: list[list[tuple[str, str]]] = []
    monkeypatch.setattr(
        "app.api.sharing.notify_new_grantees",
        lambda artifact, diff, *, sharer: told.append([*diff.added, *diff.raised]),
    )
    events: list[str] = []
    from app.api import sharing

    for name in ("record_share_events", "follow_recipients"):
        real = getattr(sharing, name)

        def spied(conn, artifact_id, diff, actor, real=real):
            events.extend(uid for uid, _level in [*diff.added, *diff.raised])
            return real(conn, artifact_id, diff, actor)

        monkeypatch.setattr(sharing, name, spied)
    for uid in (BOB, CAROL, DAVE):
        users_repo().create(id=uid, email=_email(uid), name=uid.title())
    allowed = user_groups_repo().create(name="allowed-team")["id"]
    other = user_groups_repo().create(name="other-team")["id"]
    for group in (allowed, other):
        user_group_members_repo().add_member("analyst1", group, source="test")
    for uid in (BOB, DAVE):
        user_group_members_repo().add_member(uid, allowed, source="test")
    c = seeded_app_both["client"]
    owner, admin = _bearer(seeded_app_both["analyst_token"]), _bearer(seeded_app_both["admin_token"])
    artifact = c.post("/api/artifacts", json={"markdown": "# Doc", "title": "Doc"}, headers=owner).json()
    account = c.post("/api/admin/service-accounts", json={"name": "svc", "slug": "svc-share"}, headers=admin).json()
    audience = c.put(
        f"/api/admin/service-accounts/{account['id']}/artifact-audience", json={"group_ids": [allowed]}, headers=admin
    )
    assert audience.status_code == 200, audience.text
    mode = c.put(
        f"/api/artifacts/{artifact['id']}/data-settings",
        json={"data_mode": "shared", "data_identity_user_id": account["id"]},
        headers=owner,
    )
    assert mode.status_code == 200, mode.text
    return types.SimpleNamespace(
        c=c,
        owner=owner,
        admin=admin,
        id=artifact["id"],
        share_id=artifact["share_id"],
        account=account["id"],
        allowed=allowed,
        other=other,
        told=told,
        events=events,
        url=f"/api/sharing/artifact/{artifact['id']}",
    )


def _put(world, headers=None, **body):
    return world.c.put(world.url, json=body, headers=headers or world.owner)


def _check(world, headers=None, **body):
    return world.c.post(f"{world.url}/outcome", json=body, headers=headers or world.owner)


def _people(*entries) -> list[dict]:
    return [{"email": _email(uid), "level": level, **extra} for uid, level, extra in entries]


def _levels(world) -> dict[str, str]:
    from src.repositories import artifacts_repo

    return {g["user_id"]: g["level"] for g in artifacts_repo().user_grants_for(world.id)}


def _end_of(world, uid: str) -> datetime | None:
    from src.repositories import artifact_access_ends_repo

    rows = artifact_access_ends_repo().list_for(world.id)
    return next((r["ends_at"] for r in rows if r["target_id"] == uid), None)


def _generation(world) -> int:
    from src.repositories import artifacts_repo

    return int(artifacts_repo().get(world.id)["share_generation"])


def _store(world, grants: dict[str, str], ends: dict[str, datetime] | None = None) -> None:
    from src.repositories import artifact_access_ends_repo, artifacts_repo

    with artifacts_repo().engine.begin() as conn:
        artifacts_repo().replace_user_grants(conn, world.id, grants, actor_id="analyst1")
    for uid, moment in (ends or {}).items():
        artifact_access_ends_repo().set(world.id, "user", uid, moment, set_by="analyst1")


def _audits(world, action: str) -> list[dict]:
    from src.repositories import artifacts_repo

    with artifacts_repo().engine.connect() as conn:
        rows = conn.execute(
            sa.text("SELECT params FROM audit_log WHERE action = :a AND resource = :r ORDER BY timestamp"),
            {"a": action, "r": f"artifact:{world.id}"},
        ).scalars()
        return [json.loads(r) if isinstance(r, str) else (r or {}) for r in rows]


def _by_id(body: dict, key: str) -> dict[str | None, dict]:
    return {row["user_id"]: row for row in body[key]}


def test_a_mixed_save_adds_the_covered_person_and_lists_the_other(world):
    body = {"users": _people((BOB, "contribute", {}), (CAROL, "read", {})), "group_ids": [world.allowed]}
    preview = _check(world, **body)
    assert preview.status_code == 200, preview.text
    assert preview.json()["refused"] is None and preview.json()["blockers"] == []
    assert _levels(world) == {}

    generation = preview.json()["share_generation"]
    r = _put(world, skip_uncovered=True, expected_share_generation=generation, **body)
    assert r.status_code == 200, r.text
    saved = r.json()
    assert _levels(world) == {BOB: "contribute"}
    assert saved["group_ids"] == [world.allowed]
    assert saved["not_added"] == [CAROL] and saved["blockers"] == []
    assert saved["share_generation"] == _generation(world) == generation + 1
    outcomes = _by_id(saved, "outcomes")
    assert (outcomes[BOB]["disposition"], outcomes[BOB]["data"]) == ("apply", "will_see_data")
    assert (outcomes[CAROL]["disposition"], outcomes[CAROL]["data"]) == ("skip", "needs_data_approval")
    assert (outcomes[CAROL]["reason"], outcomes[CAROL]["effective_level"]) == ("not_covered", None)
    assert saved["outcomes"] == preview.json()["people"]

    assert world.events == [BOB, BOB]
    assert world.told == [[(BOB, "contribute")]]
    row = _audits(world, "artifact.share.update")[-1]
    assert row["user_ids"] == [BOB]
    assert row["skipped"] == [{"user_id": CAROL, "reason": "not_covered"}]


def test_a_retry_after_a_lost_response_is_refused_and_keeps_a_concurrent_grant(world):
    body = {"users": _people((BOB, "read", {}), (CAROL, "read", {})), "skip_uncovered": True}
    seen = _generation(world)
    assert _put(world, expected_share_generation=seen, **body).status_code == 200

    other = world.c.get(world.url, headers=world.admin).json()
    added = _put(
        world,
        headers=world.admin,
        users=_people((BOB, "read", {}), (DAVE, "manage", {})),
        expected_share_generation=other["share_generation"],
    )
    assert added.status_code == 200, added.text

    retry = _put(world, expected_share_generation=seen, **body)
    assert retry.status_code == 409 and retry.json()["detail"] == "share_changed_since"
    assert _levels(world) == {BOB: "read", DAVE: "manage"}


def test_the_committed_generation_can_be_used_for_the_next_save(world):
    first = _put(
        world, users=_people((BOB, "read", {})), skip_uncovered=True, expected_share_generation=_generation(world)
    ).json()
    second = _put(
        world,
        users=_people((BOB, "manage", {})),
        skip_uncovered=True,
        expected_share_generation=first["share_generation"],
    )
    assert second.status_code == 200, second.text


@pytest.mark.parametrize("case", ["raised", "extended", "end removed", "lowered and extended", "raised and shortened"])
def test_an_uncovered_stored_person_keeps_the_stored_role_and_end(world, case):
    now = datetime.now(UTC).replace(microsecond=0)
    stored_end, later, sooner = now + timedelta(days=5), now + timedelta(days=9), now + timedelta(days=2)
    wanted = {
        "raised": ("manage", {}),
        "extended": ("contribute", {"ends_at": later.isoformat()}),
        "end removed": ("contribute", {"ends_at": None}),
        "lowered and extended": ("read", {"ends_at": later.isoformat()}),
        "raised and shortened": ("manage", {"ends_at": sooner.isoformat()}),
    }[case]
    _store(world, {CAROL: "contribute"}, {CAROL: stored_end})

    r = _put(world, users=_people((CAROL, *wanted), (BOB, "read", {})), skip_uncovered=True)
    assert r.status_code == 200, r.text
    assert _levels(world) == {CAROL: "contribute", BOB: "read"}
    assert _end_of(world, CAROL) == stored_end
    saved = r.json()
    outcomes = _by_id(saved, "outcomes")
    assert outcomes[CAROL]["disposition"] == "skip"
    assert outcomes[CAROL]["effective_level"] == "contribute"
    assert saved["not_added"] == []
    assert (outcomes[BOB]["data"], outcomes[BOB]["reason"]) == ("blocked", "artifact_blocked")
    assert saved["blockers"] == [{"kind": "person", "id": CAROL, "name": CAROL.title()}]
    assert [c for c in _audits(world, "artifact.share.update")[-1].get("end_changes", [])] == []


@pytest.mark.parametrize("users", [_people((CAROL, "read", {})), []])
def test_taking_access_away_from_an_uncovered_person_is_saved(world, users):
    _store(world, {CAROL: "manage"})
    r = _put(world, users=users, skip_uncovered=True)
    assert r.status_code == 200, r.text
    assert _levels(world) == ({CAROL: "read"} if users else {})
    assert [o["disposition"] for o in r.json()["outcomes"]] == (["apply"] if users else [])


def test_an_expired_uncovered_grant_does_not_block_and_is_not_reactivated(world):
    past = datetime.now(UTC) - timedelta(minutes=5)
    _store(world, {CAROL: "read"}, {CAROL: past})
    r = _put(world, users=_people((CAROL, "read", {"ends_at": None}), (BOB, "read", {})), skip_uncovered=True)
    assert r.status_code == 200, r.text
    outcomes = _by_id(r.json(), "outcomes")
    assert outcomes[CAROL]["disposition"] == "skip" and _end_of(world, CAROL) == past
    assert outcomes[BOB]["data"] == "will_see_data" and r.json()["blockers"] == []


def test_all_skipped_writes_nothing_and_tells_nobody(world, monkeypatch):
    emitted: list[str] = []
    monkeypatch.setattr("src.artifacts.usage_telemetry.emit", lambda event, *a, **k: emitted.append(event))
    monkeypatch.setattr("app.api.sharing.product_events.enabled", lambda: True)
    monkeypatch.setattr("app.api.sharing.product_events.record", lambda event, **k: emitted.append(event))
    monkeypatch.setattr("app.api.sharing.mark_journey", lambda *a, **k: emitted.append("journey"))
    _store(world, {BOB: "read"})
    before = _generation(world)
    r = _put(world, users=_people((BOB, "read", {}), (CAROL, "manage", {})), skip_uncovered=True)
    assert r.status_code == 200, r.text
    assert r.json()["not_added"] == [CAROL]
    assert _levels(world) == {BOB: "read"}
    assert _generation(world) == before == r.json()["share_generation"]
    assert world.events == [] and world.told == [] and emitted == []
    assert _audits(world, "artifact.share.update") == []
    left = _audits(world, "artifact.share.left_out")
    assert left[-1]["skipped"] == [{"user_id": CAROL, "reason": "not_covered"}]
    assert left[-1]["checked_user_ids"] == [CAROL]


def test_without_the_flag_one_uncovered_person_still_refuses_everything(world):
    before = _generation(world)
    r = _put(world, users=_people((BOB, "read", {}), (CAROL, "read", {})))
    assert r.status_code == 409, r.text
    detail = r.json()["detail"]
    assert detail["error"] == "audience_exceeded"
    assert detail["uncovered_people"] == [{"user_id": CAROL, "name": CAROL.title()}]
    assert _levels(world) == {} and _generation(world) == before

    ok = _put(world, users=_people((BOB, "read", {})))
    assert ok.status_code == 200, ok.text
    assert ok.json()["outcomes"] is None and ok.json()["not_added"] is None
    assert ok.json()["share_generation"] is None


@pytest.mark.parametrize("target", ["group", "everyone"])
def test_an_uncovered_group_still_refuses_the_whole_request(world, target):
    gid = world.other if target == "group" else "everyone"
    body = {"group_ids": [gid], "users": _people((BOB, "read", {}))}
    preview = _check(world, **body).json()
    assert preview["refused"] == "audience_exceeded"
    assert [b["kind"] for b in preview["blockers"]] == [target]
    assert _by_id(preview, "people")[BOB]["data"] == "blocked"
    r = _put(world, skip_uncovered=True, **body)
    assert r.status_code == 409 and r.json()["detail"]["error"] == "audience_exceeded"
    assert _levels(world) == {}


def test_unknown_people_are_flagged_by_the_check_and_still_refuse_the_save(world):
    users = [*_people((BOB, "read", {})), {"email": "typo@example.com", "level": "read"}]
    preview = _check(world, users=users).json()
    assert preview["refused"] == "unknown_user"
    unknown = preview["people"][1]
    assert (unknown["user_id"], unknown["disposition"], unknown["data"]) == (None, "skip", "not_possible")
    r = _put(world, users=users, skip_uncovered=True)
    assert r.status_code == 422 and r.json()["detail"] == {"error": "unknown_user", "email": "typo@example.com"}
    assert _levels(world) == {}


def test_a_switched_off_account_blocks_everyone_in_the_check(world):
    from src.repositories import artifacts_repo

    with artifacts_repo().engine.begin() as conn:
        conn.execute(sa.text("UPDATE users SET active = FALSE WHERE id = :u"), {"u": world.account})
    preview = _check(world, users=_people((BOB, "read", {}))).json()
    assert [b["kind"] for b in preview["blockers"]] == ["account"]
    assert _by_id(preview, "people")[BOB]["reason"] == "account_unavailable"


def test_an_artifact_without_shared_data_says_so(world):
    made = world.c.post("/api/artifacts", json={"markdown": "# Plain"}, headers=world.owner).json()
    r = world.c.post(
        f"/api/sharing/artifact/{made['id']}/outcome", json={"users": _people((CAROL, "read", {}))}, headers=world.owner
    )
    assert r.status_code == 200, r.text
    assert [p["data"] for p in r.json()["people"]] == ["no_shared_data"]
    assert [p["disposition"] for p in r.json()["people"]] == ["apply"]


def test_the_check_writes_nothing_and_audits_counts_only(world):
    _store(world, {CAROL: "read"})
    before = _generation(world)
    r = _check(world, users=_people((CAROL, "manage", {}), (BOB, "read", {})))
    assert r.status_code == 200, r.text
    assert _levels(world) == {CAROL: "read"} and _generation(world) == before
    assert world.events == [] and world.told == []
    rows = _audits(world, "artifact.share.outcome_check")
    assert rows == [{"people": 2, "skipped": 1, "blockers": 1, "user_ids": sorted([BOB, CAROL])}]
    assert "@" not in json.dumps(rows)
    assert world.allowed not in r.text and "allowed-team" not in r.text


def test_a_check_by_someone_who_may_not_share_looks_nobody_up(world, monkeypatch):
    looked: list[str] = []
    monkeypatch.setattr("app.api.sharing._prepare_artifact_share", lambda *a, **k: looked.append("prepared"))
    stranger = _bearer(create_access_token(BOB, _email(BOB)))
    known = _check(world, headers=stranger, users=_people((CAROL, "read", {})))
    unknown = _check(world, headers=stranger, users=[{"email": "nobody@example.com", "level": "read"}])
    missing = world.c.post("/api/sharing/artifact/missing/outcome", json={}, headers=stranger)
    assert known.status_code == unknown.status_code == missing.status_code == 404
    assert known.json() == unknown.json() == missing.json()
    assert looked == []


def test_the_people_cap_counts_only_people_who_would_gain_access(world, monkeypatch):
    monkeypatch.setattr("app.api.sharing.OUTCOME_PEOPLE_PER_CHECK", 1)
    _store(world, {BOB: "read", DAVE: "manage"})
    fine = _check(world, users=_people((BOB, "read", {}), (DAVE, "read", {}), (CAROL, "read", {})))
    assert fine.status_code == 200, fine.text
    over = _check(world, users=_people((BOB, "manage", {}), (DAVE, "manage", {}), (CAROL, "read", {})))
    assert over.status_code == 422 and over.json()["detail"]["error"] == "too_many_people"
    assert _audits(world, "artifact.share.outcome_check")[-1] == {
        "error": "too_many_people",
        "status": 422,
        "user_ids": sorted([BOB, CAROL]),
    }


@pytest.mark.parametrize("limit", ["OUTCOME_CHECKS_PER_MINUTE", "OUTCOME_PEOPLE_PER_MINUTE"])
def test_the_check_is_rate_limited_per_person_across_artifacts(world, monkeypatch, limit):
    second = world.c.post("/api/artifacts", json={"markdown": "# Two"}, headers=world.owner).json()
    monkeypatch.setattr(f"app.api.sharing.{limit}", 1)
    monkeypatch.setattr("app.api.sharing._outcome_window", lambda: limit)
    body = {"users": _people((BOB, "read", {}))}
    assert _check(world, **body).status_code == 200
    r = world.c.post(f"/api/sharing/artifact/{second['id']}/outcome", json=body, headers=world.owner)
    assert r.status_code == 429 and r.json()["detail"]["error"] == "rate_limited"


def test_a_save_is_never_metered(world, monkeypatch):
    class Down:
        def incr(self, *a, **k):
            raise RuntimeError("down")

    _store(world, {BOB: "read", DAVE: "read"})
    monkeypatch.setattr("app.coordination.factory.coordination", lambda: Down())
    r = _put(world, users=_people((BOB, "read", {}), (CAROL, "read", {})), skip_uncovered=True)
    assert r.status_code == 200, r.text
    assert _levels(world) == {BOB: "read"}
    assert _audits(world, "artifact.share.update")[-1]["checked_user_ids"] == [CAROL]


def test_an_unchanged_retry_is_not_audited_as_leaving_people_out(world):
    _store(world, {BOB: "read"})
    assert _put(world, users=_people((BOB, "read", {})), skip_uncovered=True).status_code == 200
    assert _audits(world, "artifact.share.left_out") == []
    assert len(_audits(world, "artifact.share.update")) == 1


def test_more_people_than_the_minute_budget_is_a_422_not_a_429(world, monkeypatch):
    monkeypatch.setattr("app.api.sharing.OUTCOME_PEOPLE_PER_MINUTE", 1)
    r = _check(world, users=_people((BOB, "read", {}), (DAVE, "read", {})))
    assert r.status_code == 422 and r.json()["detail"]["error"] == "too_many_people"


def test_a_save_committed_while_the_state_is_read_makes_the_next_save_conflict(world, monkeypatch):
    from app.api import sharing
    from src.repositories import artifacts_repo

    _store(world, {BOB: "read"})
    real = sharing._share_users

    def torn(resource_id):
        rows = real(resource_id)
        with artifacts_repo().engine.begin() as conn:
            artifacts_repo().replace_user_grants(conn, world.id, {BOB: "read", DAVE: "manage"}, actor_id="analyst1")
            artifacts_repo().bump_share_generation(conn, world.id)
        return rows

    with monkeypatch.context() as m:
        m.setattr(sharing, "_share_users", torn)
        seen = world.c.get(world.url, headers=world.owner).json()
    r = _put(
        world,
        users=_people((BOB, "read", {})),
        skip_uncovered=True,
        expected_share_generation=seen["share_generation"],
    )
    assert r.status_code == 409 and r.json()["detail"] == "share_changed_since"
    assert _levels(world) == {BOB: "read", DAVE: "manage"}


def test_the_check_is_refused_when_its_budget_cannot_be_read(world, monkeypatch):
    class Down:
        def incr(self, *a, **k):
            raise RuntimeError("down")

    monkeypatch.setattr("app.coordination.factory.coordination", lambda: Down())
    r = _check(world, users=_people((BOB, "read", {})))
    assert r.status_code == 503 and r.json()["detail"]["error"] == "sharing_check_unavailable"


def test_a_deactivated_stored_person_is_kept_but_never_promised_the_data(world):
    from src.repositories import artifacts_repo

    _store(world, {BOB: "read"})
    with artifacts_repo().engine.begin() as conn:
        conn.execute(sa.text("UPDATE users SET active = FALSE WHERE id = :u"), {"u": BOB})
    preview = _check(world, users=_people((BOB, "read", {}))).json()
    bob = _by_id(preview, "people")[BOB]
    assert (bob["disposition"], bob["data"], bob["reason"]) == ("unchanged", "not_possible", "account_inactive")
    assert preview["refused"] is None
    assert _put(world, users=_people((BOB, "read", {})), skip_uncovered=True).status_code == 200
    assert _levels(world) == {BOB: "read"}


def _request_by(world, uid: str) -> str:
    r = world.c.post(
        "/api/artifacts/access-requests",
        json={"share_id": world.share_id},
        headers=_bearer(create_access_token(uid, _email(uid))),
    )
    assert r.status_code == 201, r.text
    return r.json()["id"]


def test_an_access_request_says_what_approving_would_give(world):
    request_id = _request_by(world, CAROL)
    listed = world.c.get("/api/artifacts/access-requests", headers=world.owner).json()["items"]
    assert listed[0]["data_outcome"] == {
        "data": "needs_data_approval",
        "reason": "not_covered",
        "approvable": False,
        "blockers": [],
    }
    refused = world.c.post(
        f"/api/artifacts/access-requests/{request_id}/decision", json={"decision": "approve"}, headers=world.owner
    )
    assert refused.status_code == 409 and refused.json()["detail"]["error"] == "audience_exceeded"
    assert [i["id"] for i in world.c.get("/api/artifacts/access-requests", headers=world.owner).json()["items"]] == [
        request_id
    ]
    declined = world.c.post(
        f"/api/artifacts/access-requests/{request_id}/decision", json={"decision": "decline"}, headers=world.owner
    )
    assert declined.status_code == 200, declined.text


def test_a_blocked_artifact_is_named_on_the_request_and_approving_still_works(world):
    _store(world, {CAROL: "read"})
    request_id = _request_by(world, BOB)
    listed = world.c.get("/api/artifacts/access-requests", headers=world.owner).json()["items"]
    assert listed[0]["data_outcome"] == {
        "data": "blocked",
        "reason": "artifact_blocked",
        "approvable": True,
        "blockers": [{"kind": "person", "id": CAROL, "name": CAROL.title()}],
    }
    approved = world.c.post(
        f"/api/artifacts/access-requests/{request_id}/decision", json={"decision": "approve"}, headers=world.owner
    )
    assert approved.status_code == 200 and approved.json()["status"] == "approved", approved.text


def _decide(world, request_id: str, decision: str = "approve"):
    return world.c.post(
        f"/api/artifacts/access-requests/{request_id}/decision", json={"decision": decision}, headers=world.owner
    )


def _listed_outcome(world) -> dict:
    return world.c.get("/api/artifacts/access-requests", headers=world.owner).json()["items"][0]["data_outcome"]


@pytest.mark.parametrize("broken", ["account switched off", "audience removed"])
def test_a_broken_account_does_not_hide_that_the_requester_is_not_covered(world, broken):
    from src.repositories import artifacts_repo

    column = "active = FALSE" if broken == "account switched off" else "artifact_audience_group_ids = NULL"
    with artifacts_repo().engine.begin() as conn:
        conn.execute(sa.text(f"UPDATE users SET {column} WHERE id = :u"), {"u": world.account})
    request_id = _request_by(world, CAROL)
    outcome = _listed_outcome(world)
    assert (outcome["data"], outcome["approvable"]) == ("needs_data_approval", False)
    assert [b["kind"] for b in outcome["blockers"]] == ["account"]
    refused = _decide(world, request_id)
    assert refused.status_code == 409 and refused.json()["detail"]["error"] == "audience_exceeded"


def _expired(world, uid: str, level: str = "manage") -> str:
    _store(world, {uid: level}, {uid: datetime.now(UTC) - timedelta(minutes=5)})
    return _request_by(world, uid)


def test_approving_someone_whose_access_ended_really_opens_the_artifact(world):
    request_id = _expired(world, BOB)
    assert _listed_outcome(world)["data"] == "will_see_data"
    approved = _decide(world, request_id)
    assert approved.status_code == 200 and approved.json()["status"] == "approved", approved.text
    assert _levels(world) == {BOB: "read"} and _end_of(world, BOB) is None
    opened = world.c.get(f"/api/artifacts/{world.id}", headers=_bearer(create_access_token(BOB, _email(BOB))))
    assert opened.status_code == 200
    assert world.events == [BOB, BOB]


def test_approving_an_ended_person_gives_the_chosen_role_and_leaves_the_others_ended(world, monkeypatch):
    monkeypatch.setattr("src.artifacts.access_requests.quick_share_enabled", lambda: True)
    past = datetime.now(UTC) - timedelta(minutes=5)
    _store(world, {BOB: "read", DAVE: "contribute"}, {BOB: past, DAVE: past})
    request_id = _request_by(world, BOB)
    r = world.c.post(
        f"/api/artifacts/access-requests/{request_id}/decision",
        json={"decision": "approve", "level": "editor"},
        headers=world.owner,
    )
    assert r.status_code == 200 and r.json()["granted_level"] == "manage", r.text
    assert _levels(world) == {BOB: "manage", DAVE: "contribute"}
    assert _end_of(world, BOB) is None and _end_of(world, DAVE) == past


def test_one_pending_request_can_be_read_by_its_id(world):
    _request_by(world, CAROL)
    wanted = _request_by(world, BOB)
    listed = world.c.get("/api/artifacts/access-requests", params={"request_id": wanted}, headers=world.owner)
    assert [i["id"] for i in listed.json()["items"]] == [wanted]
    stranger = _bearer(create_access_token(DAVE, _email(DAVE)))
    none = world.c.get("/api/artifacts/access-requests", params={"request_id": wanted}, headers=stranger)
    assert none.json()["items"] == []


def test_an_uncovered_person_whose_access_ended_is_refused_and_stays_ended(world):
    request_id = _expired(world, CAROL)
    end = _end_of(world, CAROL)
    outcome = _listed_outcome(world)
    assert (outcome["data"], outcome["approvable"]) == ("needs_data_approval", False)
    refused = _decide(world, request_id)
    assert refused.status_code == 409 and refused.json()["detail"]["error"] == "audience_exceeded"
    assert _levels(world) == {CAROL: "manage"} and _end_of(world, CAROL) == end


def test_the_approval_card_names_who_is_left_out(world):
    from app.chat import approval_actions
    from src.repositories import artifacts_repo, users_repo

    ctx = approval_actions._Ctx(
        "artifact_share", {"users": [_email(BOB), _email(CAROL)]}, users_repo().get_by_id("analyst1")
    )
    ctx.artifact = artifacts_repo().get(world.id)
    approval_actions._share_outcome(ctx, None, [_email(BOB), _email(CAROL)], None)
    assert ctx.facts == [
        {"label": "Live data", "value": f"{_email(BOB)}: will see the data; {_email(CAROL)}: needs data approval"}
    ]
    assert _email(CAROL) in ctx.refusals[0] and _email(BOB) not in ctx.refusals[0]


def test_the_approval_card_shows_an_admin_what_an_uncovered_group_blocks_without_spending_the_budget(
    world, monkeypatch
):
    from app.chat import approval_actions
    from src.repositories import artifacts_repo, users_repo

    monkeypatch.setattr("app.api.sharing.OUTCOME_CHECKS_PER_MINUTE", 0)
    with artifacts_repo().engine.begin() as conn:
        conn.execute(sa.text("UPDATE artifacts SET owner_user_id = 'admin1' WHERE id = :a"), {"a": world.id})
    ctx = approval_actions._Ctx("artifact_share", {"group_id": "other-team"}, users_repo().get_by_id("admin1"))
    ctx.artifact = artifacts_repo().get(world.id)
    approval_actions._share_outcome(ctx, "other-team", [], "read")
    assert len(ctx.refusals) == 1 and "other-team" in ctx.refusals[0]
    assert ctx.notes == []
