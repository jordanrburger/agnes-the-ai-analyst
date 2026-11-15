from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from ._hr_util import WORKDAY_SOURCE, hr_reset, hr_world_fixture  # noqa: F401

pytestmark = pytest.mark.pg_only


@pytest.fixture
def world(tmp_path, monkeypatch, pg_engine, hr_reset):  # noqa: F811
    world, _ = hr_world_fixture(
        tmp_path, monkeypatch, pg_engine, {"workday": WORKDAY_SOURCE}, {"directory-workday-secret": "isu-password"}
    )
    return world


def _tomorrow() -> str:
    return (datetime.now(UTC) + timedelta(days=1)).strftime("%Y-%m-%d")


def test_paging_reads_everyone_once_and_a_delta_reads_only_the_change(world):
    world.mock.scenario("paging", vendor="workday")
    first = world.sweep("workday")
    assert (first["read"], first["failed"], first["full"]) == (65, 0, True)
    assert world.scalar("SELECT count(*) FROM directory_people") == 65
    assert world.scalar("SELECT count(*) FROM directory_identities WHERE kind = 'workday'") == 65
    assert world.scalar("SELECT count(*) FROM user_org_attributes") == 65
    assert world.scalar("SELECT count(*) FROM user_org_attributes WHERE manager_email IS NOT NULL") == 64
    assert world.scalar("SELECT kind FROM org_sources WHERE source = 'workday'") == "hris:workday"
    assert world.scalar("SELECT rank FROM org_sources WHERE source = 'workday'") == 1
    assert len([e for e in world.mock.log if e.get("path", "").startswith("/ccx/service/")]) == 10

    quiet = world.sweep("workday")
    assert (quiet["read"], quiet["full"]) == (0, False)

    person = world.member("platform")
    world.mock.scenario("delta", params={"person": person.key, "title": "Staff Engineer"})
    changed = world.sweep("workday")
    assert (changed["read"], changed["updated"], changed["full"]) == (1, 1, False)
    assert world.visible(person.email)["title"] == "Staff Engineer"
    again = world.sweep("workday", force_full=True)
    assert (again["read"], again["updated"]) == (65, 0)


def test_a_termination_with_a_future_date_waits_for_the_day_and_an_immediate_one_does_not(world):
    world.configure(grace=0)
    world.sweep("workday")
    later, now_gone = world.member("platform", 1), world.member("platform", 2)
    world.mock.scenario("terminate", params={"person": later.key, "date": _tomorrow()})
    world.mock.scenario("terminate", params={"person": now_gone.key, "mode": "disable"})
    done = world.sweep("workday")
    assert done["departed"] == 1
    assert world.status_of(later.email) == "active" and world.visible(later.email) is not None
    row = world.row_of("workday", later.email)
    assert row["employment_status"] == "active" and row["end_date"].isoformat() == _tomorrow()
    assert world.status_of(now_gone.email) == "departed"
    assert world.visible(now_gone.email) is None

    world.mock.scenario("terminate", params={"person": later.key, "date": "today"})
    world.sweep("workday")
    assert world.status_of(later.email) == "departed"
    assert world.row_of("workday", later.email)["employment_status"] == "terminated"


def test_leave_stays_in_the_chart_and_a_future_hire_appears_on_the_start_date(world):
    world.sweep("workday")
    away = world.member("data")
    world.mock.scenario("leave", params={"person": away.key})
    world.sweep("workday")
    assert world.row_of("workday", away.email)["employment_status"] == "leave"
    assert world.status_of(away.email) == "active" and world.visible(away.email) is not None

    hire = world.mock.scenario("future_hire", params={"days": 10})
    world.sweep("workday")
    email = world.mock.world.hr_people[hire["person"]].email
    assert world.row_of("workday", email)["employment_status"] == "future"
    assert world.visible(email) is None
    world.mock.scenario("future_hire", params={"start": hire["person"]})
    world.sweep("workday")
    assert world.row_of("workday", email)["employment_status"] == "active"
    assert world.visible(email) is not None


def test_a_rehire_with_a_new_wid_is_the_same_person(world):
    world.configure(grace=30)
    world.sweep("workday")
    person = world.member("applications")
    world.mock.scenario("terminate", params={"person": person.key, "mode": "disable"})
    world.sweep("workday")
    assert world.status_of(person.email) == "departed"
    before = world.row_of("workday", person.email)["external_ids"]["wid"]
    world.mock.scenario("rehire", params={"person": person.key})
    done = world.sweep("workday")
    assert done["failed"] == 0
    assert world.scalar("SELECT count(*) FROM directory_people") == 65
    assert world.status_of(person.email) == "active"
    row = world.row_of("workday", person.email)
    assert row["employment_status"] == "active" and row["external_ids"]["wid"] != before
    assert row["external_ids"]["employee_id"] == person.employee_id


def test_a_throttle_is_waited_out_and_a_soap_fault_is_shown_in_the_vendors_words(world):
    world.mock.scenario("rate_limit", vendor="workday", params={"count": 2})
    done = world.sweep("workday")
    assert (done["read"], done["failed"]) == (65, 0)
    assert len(world.sleeps) == 2 and all(s >= 1.0 for s in world.sleeps)

    world.mock.scenario("bad_permission", vendor="workday")
    failed = world.sweep("workday", force_full=True)
    assert failed["failed"] == 1
    assert failed["message"] == "Processing error occurred. The task submitted is not authorized."
    header = world.rows("SELECT last_error, last_error_detail FROM org_sources WHERE source = 'workday'")[0]
    assert header["last_error"] == "permission_missing"
    assert world.scalar("SELECT count(*) FROM user_org_attributes") == 65


def test_a_worker_pairs_with_the_identity_provider_by_employee_id_and_shared_emails_go_to_unmatched(world):
    from src.directory.sync import ListedUser
    from src.repositories import directory_repo

    world.sweep("workday")
    person = world.member("platform")
    listed = ListedUser(
        external_id="00uOktaAda",
        email="ada.new-name@lumen-labs.example",
        employee_id=person.employee_id,
        title="Engineer",
    )
    applied = directory_repo().apply_listed("sync:okta", [listed])
    assert applied["unmatched"] == 0 and applied["created"] == 0
    assert world.scalar("SELECT count(*) FROM directory_people") == 65
    holder = world.scalar("SELECT person_id FROM directory_identities WHERE kind = 'okta' AND value = '00uOktaAda'")
    assert holder == world.scalar(
        "SELECT person_id FROM directory_identities WHERE kind = 'workday' AND value = :v", v=person.employee_id
    )

    first, second = world.member("data", 0), world.member("data", 1)
    world.mock.reset()
    world.mock.scenario("duplicate_email", params={"person": second.key, "other": first.key})
    from src.repositories import directory_hr_repo  # noqa: F401

    fresh = world.sweep("workday", force_full=True)
    assert fresh["failed"] == 0
    clash = world.rows("SELECT external_id, reason FROM directory_unmatched WHERE source = 'workday' ORDER BY 1")
    assert [r["reason"] for r in clash] == ["duplicate_email", "duplicate_email"]
    assert {r["external_id"] for r in clash} == {first.employee_id, second.employee_id}


def test_an_hr_record_waits_in_the_unmatched_list_and_links_and_unlinks_like_a_provider_record(world):
    first, second, target = world.member("data", 0), world.member("data", 1), world.member("data", 2)
    world.mock.scenario("duplicate_email", params={"person": second.key, "other": first.key})
    assert world.sweep("workday")["failed"] == 0
    auth = {"Authorization": f"Bearer {world.token}"}

    listed = world.client.get("/api/admin/directory/unmatched", headers=auth)
    assert listed.status_code == 200, listed.text
    items = {i["external_id"]: i for i in listed.json()["data"]}
    assert set(items) == {first.employee_id, second.employee_id}
    item = items[second.employee_id]
    assert (item["kind"], item["provider"], item["reason"]) == ("hris:workday", "workday", "duplicate_email")

    holder = world.scalar("SELECT id FROM directory_people WHERE lower(primary_email) = :e", e=target.email)
    linked = world.client.post(
        f"/api/admin/directory/people/{holder}/link", json={"unmatched_id": item["id"]}, headers=auth
    )
    assert linked.status_code == 200, linked.text
    assert [r["external_id"] for r in linked.json()["linked"]] == [second.employee_id]
    assert (
        world.scalar(
            "SELECT person_id FROM directory_identities WHERE kind = 'workday' AND source = 'workday' AND value = :v",
            v=second.employee_id,
        )
        == holder
    )
    assert world.scalar(
        "SELECT count(*) FROM directory_source_rows WHERE source = 'workday' AND person_id = :p "
        "AND external_ids ->> 'key' = :k",
        p=holder,
        k=second.employee_id,
    )
    assert world.scalar("SELECT count(*) FROM directory_sync_rows WHERE source = 'workday'") == 0
    assert [
        i["external_id"] for i in world.client.get("/api/admin/directory/unmatched", headers=auth).json()["data"]
    ] == [first.employee_id]

    gone = world.client.delete(
        f"/api/admin/directory/people/{holder}/link", params={"unmatched_id": item["id"]}, headers=auth
    )
    assert gone.status_code == 200 and gone.json()["linked"] == []
    assert (
        world.scalar(
            "SELECT count(*) FROM directory_identities WHERE kind = 'workday' AND value = :v", v=second.employee_id
        )
        == 0
    )
    assert (
        world.scalar(
            "SELECT count(*) FROM directory_source_rows WHERE source = 'workday' AND external_ids ->> 'key' = :k",
            k=second.employee_id,
        )
        == 0
    )
    back = world.client.get("/api/admin/directory/unmatched", headers=auth).json()["data"]
    assert {i["external_id"] for i in back} == {first.employee_id, second.employee_id}

    from app.api.admin_directory import UnmatchedRecord
    from src.directory.sources.hr import HrRow
    from src.directory.unmatched import REASONS
    from src.repositories import directory_hr_repo

    hr = directory_hr_repo()
    hr.ensure_source("wd-dup", "hris:workday")
    hr.apply_rows(
        "wd-dup",
        "hris:workday",
        [
            HrRow(key="W-1", email="twin.one@x.example", name="Twin", employee_id="E-77"),
            HrRow(key="W-2", email="twin.two@x.example", name="Twin", employee_id="E-77"),
        ],
    )
    both = world.client.get("/api/admin/directory/unmatched", headers=auth)
    assert both.status_code == 200, both.text
    twin = next(i for i in both.json()["data"] if i["external_id"] == "W-2")
    assert (twin["kind"], twin["reason"]) == ("hris:workday", "duplicate_employee_id")
    linked = world.client.post(
        f"/api/admin/directory/people/{holder}/link", json={"unmatched_id": twin["id"]}, headers=auth
    )
    assert linked.status_code == 200, linked.text
    assert [r["external_id"] for r in linked.json()["linked"]] == ["W-2"]
    for reason in REASONS:
        assert UnmatchedRecord(**{**twin, "reason": reason}).reason == reason


def test_two_workday_sources_that_reuse_a_worker_id_keep_two_people_and_rename_nobody(world):
    from src.directory.sources.hr import HrRow
    from src.repositories import directory_hr_repo

    repo = directory_hr_repo()
    for name in ("wd-a", "wd-b"):
        repo.ensure_source(name, "hris:workday")
    first = repo.apply_rows("wd-a", "hris:workday", [HrRow(key="1001", email="dmitri@x.example", name="Dmitri")])
    second = repo.apply_rows("wd-b", "hris:workday", [HrRow(key="1001", email="bob@x.example", name="Bob")])
    assert (first["created"], second["created"], second["renamed"]) == (1, 1, 0)
    again = repo.apply_rows("wd-a", "hris:workday", [HrRow(key="1001", email="dmitri@x.example", name="Dmitri")])
    assert (again["created"], again["renamed"]) == (0, 0)
    assert {r["primary_email"] for r in world.rows("SELECT primary_email FROM directory_people")} >= {
        "dmitri@x.example",
        "bob@x.example",
    }
    assert world.visible("dmitri@x.example")["name"] == "Dmitri"
    assert world.visible("bob@x.example")["name"] == "Bob"
    held = world.rows(
        "SELECT source, value FROM directory_identities WHERE kind = 'workday' AND value = '1001' ORDER BY source"
    )
    assert [(r["source"], r["value"]) for r in held] == [("wd-a", "1001"), ("wd-b", "1001")]
    repo.remove_source("wd-b")
    assert world.scalar("SELECT count(*) FROM directory_identities WHERE source = 'wd-b'") == 0
    assert world.scalar("SELECT count(*) FROM directory_identities WHERE source = 'wd-a' AND value = '1001'") == 1


def test_two_workday_tenants_that_report_one_person_under_one_worker_id_each_keep_their_identity(world):
    from src.directory.sources.hr import HrRow
    from src.repositories import directory_hr_repo

    repo = directory_hr_repo()
    for name in ("wd-eu", "wd-us"):
        repo.ensure_source(name, "hris:workday")
    row = HrRow(key="2002", email="carla@x.example", name="Carla", employee_id="E-2002")
    repo.apply_rows("wd-eu", "hris:workday", [row])
    second = repo.apply_rows("wd-us", "hris:workday", [row])
    assert second["created"] == 0
    assert world.scalar("SELECT count(*) FROM directory_people WHERE primary_email = 'carla@x.example'") == 1
    held = world.rows(
        "SELECT source FROM directory_identities WHERE kind = 'workday' AND value = '2002' ORDER BY source"
    )
    assert [r["source"] for r in held] == ["wd-eu", "wd-us"]
    again = repo.apply_rows("wd-eu", "hris:workday", [row])
    assert (again["created"], again["renamed"]) == (0, 0)
    assert world.scalar("SELECT count(*) FROM directory_identities WHERE kind = 'workday' AND value = '2002'") == 2


def test_a_lower_ranked_hr_record_never_gives_a_person_another_persons_address_as_an_alias(world):
    from src.directory.sources.hr import HrRow
    from src.repositories import directory_hr_repo

    repo = directory_hr_repo()
    for name in ("wd-a", "wd-b"):
        repo.ensure_source(name, "hris:workday")
    repo.apply_rows(
        "wd-a",
        "hris:workday",
        [
            HrRow(key="1", email="ada@x.example", name="Ada", employee_id="E-1"),
            HrRow(key="2", email="bob@x.example", name="Bob", employee_id="E-2"),
        ],
    )
    done = repo.apply_rows(
        "wd-b", "hris:workday", [HrRow(key="9", email="bob@x.example", name="Ada", employee_id="E-1")]
    )
    assert done["unmatched"] == 1
    held = world.rows(
        "SELECT person_id FROM directory_identities WHERE kind IN ('email', 'alias') AND lower(value) = 'bob@x.example'"
    )
    assert len(held) == 1
    assert world.scalar("SELECT reason FROM directory_unmatched WHERE source = 'wd-b'") == "email_taken"


def test_a_workday_and_an_okta_record_that_disagree_on_the_email_do_not_rename_the_person_back_and_forth(world):
    from src.directory.sync import ListedUser
    from src.repositories import directory_repo

    world.sources["okta"] = {"kind": "idp:okta", "rank": 1}
    world.configure()
    world.sweep("workday")
    person = world.member("platform")
    other = "ada.other@lumen-labs.example"
    listed = ListedUser(external_id="00uOktaAda", email=other, employee_id=person.employee_id, title="Engineer")
    for _ in range(2):
        directory_repo().apply_listed("sync:okta", [listed])
        assert world.sweep("workday", force_full=True)["failed"] == 0
        emails = [r["primary_email"] for r in world.rows("SELECT primary_email FROM directory_people")]
        assert other in emails and person.email not in emails
    assert (
        world.scalar(
            "SELECT count(*) FROM directory_identities WHERE kind = 'alias' AND lower(value) = :v", v=person.email
        )
        == 1
    )


def test_a_person_on_leave_in_hr_is_not_departed_when_every_identity_provider_account_is_disabled(world):
    from src.directory.sync import ListedUser
    from src.repositories import directory_repo

    world.sweep("workday")
    away = world.member("platform")
    world.mock.scenario("leave", params={"person": away.key})
    world.sweep("workday")
    listed = ListedUser(
        external_id="00uAway", email=away.email, employee_id=away.employee_id, account_status="disabled"
    )
    directory_repo().apply_listed("sync:okta", [listed])
    assert world.row_of("workday", away.email)["employment_status"] == "leave"
    assert world.status_of(away.email) == "active"


def test_one_hr_source_saying_terminated_does_not_depart_a_person_another_hr_source_lists_as_active(world):
    from src.directory.sources.hr import HrRow
    from src.repositories import directory_hr_repo

    repo = directory_hr_repo()
    for name in ("wd-a", "wd-b"):
        repo.ensure_source(name, "hris:workday")
    email = "moved@x.example"
    repo.apply_rows("wd-a", "hris:workday", [HrRow(key="1", email=email, name="Moved", status="active")])
    repo.apply_rows("wd-b", "hris:workday", [HrRow(key="9", email=email, name="Moved", status="active")])
    repo.apply_rows("wd-a", "hris:workday", [HrRow(key="1", email=email, name="Moved", status="terminated")])
    assert world.status_of(email) == "active"
    repo.apply_rows("wd-b", "hris:workday", [HrRow(key="9", email=email, name="Moved", status="terminated")])
    assert world.status_of(email) == "departed"
