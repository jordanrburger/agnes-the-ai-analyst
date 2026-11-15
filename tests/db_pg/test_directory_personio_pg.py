from __future__ import annotations

import json

import pytest

from ._hr_util import PERSONIO_SOURCE, hr_reset, hr_world_fixture  # noqa: F401

pytestmark = pytest.mark.pg_only

WEBHOOK = "/api/directory/sources/personio/webhook"
HOOK_URL = "https://agnes.lumen-labs.example/api/directory/sources/personio/webhook"


@pytest.fixture
def world(tmp_path, monkeypatch, pg_engine, hr_reset):  # noqa: F811
    world, _ = hr_world_fixture(
        tmp_path,
        monkeypatch,
        pg_engine,
        {"personio": PERSONIO_SOURCE},
        {"directory-personio-secret": "client-secret"},
    )
    return world


def _subscribe(world) -> str:
    from src.repositories import system_secrets_repo

    status, _, body = world.mock.handle(
        "personio",
        "POST",
        "/v2/auth/token",
        {},
        {},
        b"grant_type=client_credentials&client_id=c&client_secret=s",
    )
    token = json.loads(body)["access_token"]
    headers = {"authorization": f"Bearer {token}"}
    status, _, body = world.mock.handle(
        "personio",
        "POST",
        "/v2/webhooks",
        {},
        headers,
        json.dumps(
            {"url": HOOK_URL, "enabled_events": ["person.updated", "person.deleted", "ping"], "status": "ENABLED"}
        ).encode(),
    )
    assert status == 201
    secret = json.loads(body)["_data"]["signing"]["active_secret"]["value"]
    system_secrets_repo().upsert("directory-personio-webhook-secret", secret)
    deliveries: list[tuple[dict, bytes, int]] = []

    def sender(url: str, headers: dict, body: bytes) -> int:
        response = world.client.post(WEBHOOK, content=body, headers=headers)
        deliveries.append((headers, body, response.status_code))
        return response.status_code

    world.mock.webhooks.sender = sender
    world.deliveries = deliveries
    return secret


def _queued(world) -> list[dict]:
    return [
        json.loads(r["payload_json"]) if isinstance(r["payload_json"], str) else r["payload_json"]
        for r in world.rows("SELECT payload_json FROM jobs WHERE kind = 'directory-source-event' AND status = 'queued'")
    ]


def _run_jobs(world) -> None:
    from app.worker.kinds_directory_sweep import run_directory_source_event

    for payload in _queued(world):
        run_directory_source_event(payload)
    with world.engine.begin() as conn:
        import sqlalchemy as sa

        conn.execute(sa.text("UPDATE jobs SET status = 'done' WHERE kind = 'directory-source-event'"))


def test_paging_a_delta_and_a_manager_given_as_an_employment_id(world):
    world.mock.scenario("paging", vendor="personio", params={"page_size": 7})
    for person in world.mock.world.people.values():
        person.supervisor_by_employment = True
    first = world.sweep("personio")
    assert (first["read"], first["failed"], first["full"]) == (65, 0, True)
    assert world.scalar("SELECT count(*) FROM directory_identities WHERE kind = 'personio'") == 65
    assert world.scalar("SELECT count(*) FROM user_org_attributes") == 65
    assert world.scalar("SELECT count(*) FROM user_org_attributes WHERE manager_email IS NOT NULL") == 64
    assert world.scalar("SELECT rank FROM org_sources WHERE source = 'personio'") == 1
    person = world.member("platform")
    assert world.visible(person.email)["unit_path"] == ["Engineering", "Platform"]

    world.mock.scenario("delta", params={"person": person.key, "title": "Staff Engineer"})
    changed = world.sweep("personio")
    assert (changed["read"], changed["updated"], changed["full"]) == (1, 1, False)
    assert world.visible(person.email)["title"] == "Staff Engineer"


def test_units_fall_back_to_flat_departments_when_org_units_are_off(world):
    world.mock.scenario("org_units_off")
    done = world.sweep("personio")
    assert (done["read"], done["failed"]) == (65, 0)
    person = world.member("platform")
    assert world.visible(person.email)["unit_path"] == ["Platform"]


def test_an_expired_token_is_refreshed_and_a_problem_json_error_names_the_trace(world):
    world.mock.scenario("token_expired", vendor="personio")
    done = world.sweep("personio")
    assert (done["read"], done["failed"]) == (65, 0)

    world.mock.scenario("bad_permission", vendor="personio")
    failed = world.sweep("personio", force_full=True)
    assert failed["failed"] == 1 and failed["blocked"] == 1
    assert "Forbidden" in failed["message"] and "trace " in failed["message"]
    assert (
        world.rows("SELECT last_error FROM org_sources WHERE source = 'personio'")[0]["last_error"]
        == "permission_missing"
    )


def test_leave_and_a_future_hire_follow_the_employment_status(world):
    world.sweep("personio")
    away = world.member("data")
    world.mock.scenario("leave", params={"person": away.key})
    hire = world.mock.scenario("future_hire", params={"days": 20})
    world.sweep("personio", force_full=True)
    assert world.row_of("personio", away.email)["employment_status"] == "leave"
    assert world.visible(away.email) is not None
    email = world.mock.world.hr_people[hire["person"]].email
    assert world.row_of("personio", email)["employment_status"] == "future"
    assert world.visible(email) is None


def test_a_signed_webhook_re_reads_one_person_and_a_replay_counts_once(world):
    world.sweep("personio")
    _subscribe(world)
    person = world.member("platform", 1)
    world.mock.scenario("delta", params={"person": person.key, "title": "Principal Engineer"})
    headers, body, status = world.deliveries[-1]
    assert status == 202
    assert _queued(world) == [{"source": "personio", "person": person.personio_id}]
    _run_jobs(world)
    assert world.visible(person.email)["title"] == "Principal Engineer"

    replay = world.client.post(WEBHOOK, content=body, headers=headers)
    assert replay.status_code == 202 and replay.json() == {"status": "duplicate"}
    assert _queued(world) == []
    counts = world.rows(
        "SELECT outcome, duplicate_count FROM directory_source_events WHERE source = 'personio' AND event_name = 'person.updated'"
    )
    assert [(r["outcome"], r["duplicate_count"]) for r in counts] == [("accepted", 1)]


def test_an_event_that_arrives_while_the_person_is_being_read_is_read_again_afterwards(world):
    import sqlalchemy as sa

    world.sweep("personio")
    _subscribe(world)
    person = world.member("platform", 1)
    world.mock.scenario("delta", params={"person": person.key, "title": "Principal Engineer"})
    assert _queued(world) == [{"source": "personio", "person": person.personio_id}]
    with world.engine.begin() as conn:
        conn.execute(sa.text("UPDATE jobs SET status = 'running' WHERE kind = 'directory-source-event'"))
    for title in ("Distinguished Engineer", "Fellow"):
        world.mock.scenario("delta", params={"person": person.key, "title": title})
    assert [d[2] for d in world.deliveries] == [202, 202, 202]
    live = world.rows(
        "SELECT idempotency_key, status, run_after FROM jobs WHERE kind = 'directory-source-event' ORDER BY created_at"
    )
    assert [(r["idempotency_key"], r["status"]) for r in live] == [
        (f"directory-person:personio:{person.personio_id}", "running"),
        (f"directory-person-next:personio:{person.personio_id}", "queued"),
    ]
    assert (
        world.scalar("SELECT count(*) FROM directory_source_events WHERE source = 'personio' AND outcome = 'accepted'")
        == 3
    )
    _run_jobs(world)
    assert world.visible(person.email)["title"] == "Fellow"


def test_a_bad_signature_a_stale_timestamp_and_an_unknown_source_get_401_and_change_nothing(world):
    world.sweep("personio")
    _subscribe(world)
    person = world.member("platform", 2)
    world.mock.scenario("pe_webhook_bad_signature", params={"person": person.key})
    world.mock.scenario("pe_webhook_stale", params={"person": person.key})
    assert [d[2] for d in world.deliveries] == [401, 401]
    assert world.scalar("SELECT count(*) FROM directory_source_events") == 0
    assert _queued(world) == []
    other = world.client.post(
        "/api/directory/sources/nobody/webhook", content=world.deliveries[0][1], headers=world.deliveries[0][0]
    )
    assert other.status_code == 401 and other.json() == {"error": "invalid_signature"}
    actions = [r["action"] for r in world.rows("SELECT action FROM audit_log")]
    assert actions.count("directory.source_event_rejected") == 1


def test_a_burst_of_rejected_deliveries_is_counted_exactly_and_shown_with_the_deliveries(world):
    world.sweep("personio")
    _subscribe(world)
    person = world.member("platform", 2)
    for _ in range(12):
        world.mock.scenario("pe_webhook_bad_signature", params={"person": person.key})
    assert [d[2] for d in world.deliveries] == [401] * 12
    counts = world.client.get(
        "/api/admin/directory/sources/personio", headers={"Authorization": f"Bearer {world.token}"}
    ).json()["events_24h"]
    assert counts["rejected"] == 12
    audited = world.rows(
        "SELECT params FROM audit_log WHERE action = 'directory.source_event_rejected' ORDER BY timestamp"
    )
    seen = [
        (json.loads(r["params"]) if isinstance(r["params"], str) else r["params"])["rejected_this_minute"]
        for r in audited
    ]
    assert seen[0] == 1 and 2 <= len(seen) <= 4


def test_an_event_that_arrives_while_the_person_is_being_read_is_read_again_afterwards(world):
    import sqlalchemy as sa

    world.sweep("personio")
    _subscribe(world)
    person = world.member("platform", 1)
    world.mock.scenario("delta", params={"person": person.key, "title": "Principal Engineer"})
    assert _queued(world) == [{"source": "personio", "person": person.personio_id}]
    with world.engine.begin() as conn:
        conn.execute(sa.text("UPDATE jobs SET status = 'running' WHERE kind = 'directory-source-event'"))
    for title in ("Distinguished Engineer", "Fellow"):
        world.mock.scenario("delta", params={"person": person.key, "title": title})
    assert [d[2] for d in world.deliveries] == [202, 202, 202]
    live = world.rows(
        "SELECT idempotency_key, status, run_after FROM jobs WHERE kind = 'directory-source-event' ORDER BY created_at"
    )
    assert [(r["idempotency_key"], r["status"]) for r in live] == [
        (f"directory-person:personio:{person.personio_id}", "running"),
        (f"directory-person-next:personio:{person.personio_id}", "queued"),
    ]
    assert (
        world.scalar("SELECT count(*) FROM directory_source_events WHERE source = 'personio' AND outcome = 'accepted'")
        == 3
    )
    _run_jobs(world)
    assert world.visible(person.email)["title"] == "Fellow"


def test_a_bad_signature_a_stale_timestamp_and_an_unknown_source_get_401_and_change_nothing(world):
    world.sweep("personio")
    _subscribe(world)
    person = world.member("platform", 2)
    world.mock.scenario("pe_webhook_bad_signature", params={"person": person.key})
    world.mock.scenario("pe_webhook_stale", params={"person": person.key})
    assert [d[2] for d in world.deliveries] == [401, 401]
    assert world.scalar("SELECT count(*) FROM directory_source_events") == 0
    assert _queued(world) == []
    other = world.client.post(
        "/api/directory/sources/nobody/webhook", content=world.deliveries[0][1], headers=world.deliveries[0][0]
    )
    assert other.status_code == 401 and other.json() == {"error": "invalid_signature"}
    actions = [r["action"] for r in world.rows("SELECT action FROM audit_log")]
    assert actions.count("directory.source_event_rejected") == 1


def test_a_burst_of_rejected_deliveries_is_counted_exactly_and_shown_with_the_deliveries(world):
    world.sweep("personio")
    _subscribe(world)
    person = world.member("platform", 2)
    for _ in range(12):
        world.mock.scenario("pe_webhook_bad_signature", params={"person": person.key})
    assert [d[2] for d in world.deliveries] == [401] * 12
    counts = world.client.get(
        "/api/admin/directory/sources/personio", headers={"Authorization": f"Bearer {world.token}"}
    ).json()["events_24h"]
    assert counts["rejected"] == 12
    audited = world.rows(
        "SELECT params FROM audit_log WHERE action = 'directory.source_event_rejected' ORDER BY timestamp"
    )
    assert [
        (json.loads(r["params"]) if isinstance(r["params"], str) else r["params"])["rejected_this_minute"]
        for r in audited
    ] == [1, 10]


def test_a_valid_signature_over_a_malformed_body_is_400_and_a_secret_rotation_is_accepted(world):
    secret = _subscribe(world)
    from src.directory.sources.personio_events import expected_signature

    stamp = world.mock.webhooks._timestamp()
    raw = b'{"hello": "world"}'
    headers = {
        "X-Personio-Webhook-Timestamp": stamp,
        "X-Personio-Webhook-Signature": expected_signature(secret, stamp, raw),
    }
    assert world.client.post(WEBHOOK, content=raw, headers=headers).status_code == 400
    assert world.client.post(WEBHOOK, content=b"x" * (300 * 1024), headers=headers).status_code == 413
    person = world.member("platform")
    world.mock.scenario("pe_webhook_rotation", params={"person": person.key})
    assert world.deliveries[-1][2] == 202
    assert "," in world.deliveries[-1][0]["X-Personio-Webhook-Signature"]


def test_a_deleted_person_is_a_leaver_and_the_daily_check_catches_a_missed_change(world):
    world.configure(grace=30)
    world.sweep("personio")
    _subscribe(world)
    gone = world.member("platform", 3)
    world.mock.scenario("terminate", params={"person": gone.key, "mode": "hard_delete"})
    _run_jobs(world)
    assert world.status_of(gone.email) == "departed"

    missed = world.member("applications", 1)
    world.mock.scenario("pe_webhook_missed", params={"person": missed.key, "title": "Staff Engineer"})
    assert world.visible(missed.email)["title"] != "Staff Engineer"
    daily = world.sweep("personio", force_full=True)
    assert daily["failed"] == 0
    assert world.visible(missed.email)["title"] == "Staff Engineer"
