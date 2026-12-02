from __future__ import annotations

import pytest
import sqlalchemy as sa

from scripts.dev.directory_mocks.scim_driver import ScimDriver
from scripts.dev.directory_mocks.world import World

from ._hr_util import write_settings
from ._parity_sweep_util import build_seeded_client

pytestmark = pytest.mark.pg_only

SCIM = "/scim/v2"


class Scim:
    def __init__(self, client, admin_token, engine, tmp_path):
        self.client, self.admin_token, self.engine, self.tmp_path = client, admin_token, engine, tmp_path
        self.world = World()
        self.token: str | None = None

    def admin(self, method: str, path: str, **kwargs):
        return self.client.request(method, path, headers={"Authorization": f"Bearer {self.admin_token}"}, **kwargs)

    def add_source(self, name: str) -> str:
        created = self.admin("POST", "/api/admin/directory/sources", json={"name": name, "kind": "scim"})
        assert created.status_code == 201, created.text
        issued = self.admin("POST", f"/api/admin/directory/sources/{name}/scim-token", json={})
        assert issued.status_code == 201, issued.text
        self.token = issued.json()["token"]
        return self.token

    def call(self, method: str, path: str, body=None, params=None, token: str | None = None):
        headers = {"Authorization": f"Bearer {token or self.token}"}
        return self.client.request(method, SCIM + path, json=body, params=params, headers=headers)

    def send(self, method: str, path: str, body, params):
        response = self.call(method, path, body, params)
        return response.status_code, (response.json() if response.content else {})

    def driver(self, flavour: str) -> ScimDriver:
        return ScimDriver(flavour, self.send, self.world)

    def scalar(self, query: str, **params):
        with self.engine.connect() as conn:
            return conn.execute(sa.text(query), params).scalar()

    def rows(self, query: str, **params):
        with self.engine.connect() as conn:
            return conn.execute(sa.text(query), params).mappings().all()


@pytest.fixture
def scim(tmp_path, monkeypatch, pg_engine):
    from src.directory import scim as scim_module

    client, token = build_seeded_client("pg", tmp_path, monkeypatch, pg_engine)
    write_settings(tmp_path)
    scim_module.reset_limits()
    return Scim(client, token, pg_engine, tmp_path)


def test_entra_creates_ten_with_managers_finds_them_deactivates_one_and_deletes_one_from_this_source_only(scim):
    scim.add_source("entra-scim")
    driver = scim.driver("entra")
    assert driver.create_all(10) and len(driver.ids) == 10
    assert scim.scalar("SELECT count(*) FROM directory_scim_resources") == 10
    assert scim.scalar("SELECT count(*) FROM directory_source_rows WHERE source = 'entra-scim'") == 10
    assert scim.scalar("SELECT count(*) FROM user_org_attributes WHERE manager_email IS NOT NULL") == 9
    assert scim.scalar("SELECT rank FROM org_sources WHERE source = 'entra-scim'") >= 1

    people = driver.people(10)
    found = scim.call("GET", "/Users", params={"filter": f'userName eq "{people[4].email.upper()}"'})
    assert found.status_code == 200 and found.headers["content-type"].startswith("application/scim+json")
    body = found.json()
    assert (body["totalResults"], len(body["Resources"]), body["startIndex"]) == (1, 1, 1)
    assert isinstance(body["itemsPerPage"], int)
    assert body["Resources"][0]["id"] == driver.ids[people[4].key]
    assert (
        scim.call("GET", "/Users", params={"filter": 'userName eq "nobody@lumen-labs.example"'}).json()["totalResults"]
        == 0
    )

    leaver = people[9]
    assert driver.deactivate(leaver) == 200
    shown = scim.call("GET", f"/Users/{driver.ids[leaver.key]}")
    assert shown.status_code == 200 and shown.json()["active"] is False
    status = scim.rows("SELECT status FROM directory_people WHERE lower(primary_email) = :e", e=leaver.email)[0][
        "status"
    ]
    assert status == "departed"

    kept = people[5]
    from src.repositories import directory_repo

    directory_repo().replace_source(
        source="hr-file",
        generated_at=__import__("datetime").datetime.now(__import__("datetime").timezone.utc),
        rows=[{"email": kept.email, "title": "Filed Title", "present_fields": ["title"]}],
        imported_by=None,
    )
    assert driver.delete(kept) == 204
    assert scim.call("GET", f"/Users/{driver.ids[kept.key]}").status_code == 404
    assert scim.scalar("SELECT count(*) FROM directory_scim_resources") == 9
    assert scim.scalar("SELECT count(*) FROM directory_source_rows WHERE source = 'hr-file'") == 1
    visible = scim.rows("SELECT title FROM user_org_attributes WHERE email = :e", e=kept.email)
    assert visible and visible[0]["title"] == "Filed Title"
    assert scim.call("GET", "/Users", params={"count": "3"}).json()["itemsPerPage"] == 3


def test_okta_looks_up_with_count_replaces_with_put_and_a_duplicate_user_name_is_a_409(scim):
    scim.add_source("okta-scim")
    driver = scim.driver("okta")
    assert driver.create_all(4)
    person = driver.people(4)[3]
    assert driver.lookup(person.email)[0]["userName"] == person.email
    status, data = driver.send("POST", "/Users", driver.user_body(person), None)
    assert status == 409
    assert data["status"] == "409" and data["scimType"] == "uniqueness"
    assert data["schemas"] == ["urn:ietf:params:scim:api:messages:2.0:Error"]

    assert driver.patch_title(person, "Principal Engineer") == 200
    assert scim.call("GET", f"/Users/{driver.ids[person.key]}").json()["title"] == "Principal Engineer"
    assert driver.deactivate(person) == 200
    stored = scim.rows(
        "SELECT employment_status FROM directory_source_rows WHERE source = 'okta-scim' AND lower(email) = :e",
        e=person.email,
    )
    assert stored[0]["employment_status"] == "terminated"
    reactivated = driver.user_body(person)
    status, _ = scim.send("PUT", f"/Users/{driver.ids[person.key]}", reactivated, None)
    assert status == 200
    assert (
        scim.rows("SELECT status FROM directory_people WHERE lower(primary_email) = :e", e=person.email)[0]["status"]
        == "active"
    )
    manager_as_string = driver.user_body(driver.people(4)[2])[
        "urn:ietf:params:scim:schemas:extension:enterprise:2.0:User"
    ]["manager"]
    assert isinstance(manager_as_string, str)
    never_deleted = [c for c in driver.calls if c["method"] == "DELETE"]
    assert never_deleted == []


def test_errors_use_the_scim_schema_and_the_token_works_nowhere_else(scim):
    scim.add_source("errors-scim")
    assert scim.call("GET", "/Users/not-a-uuid").status_code == 404
    unknown = scim.call("GET", "/Users/6f1c1d0e-0000-4000-8000-000000000000")
    assert unknown.status_code == 404 and unknown.json()["status"] == "404"
    bad_filter = scim.call("GET", "/Users", params={"filter": 'title eq "x" or active eq true'})
    assert bad_filter.status_code == 400 and bad_filter.json()["scimType"] == "invalidFilter"
    bad_op = scim.call("PATCH", "/Users/6f1c1d0e-0000-4000-8000-000000000000", {"Operations": [{"op": "bogus"}]})
    assert bad_op.status_code in (400, 404)
    missing_name = scim.call("POST", "/Users", {"schemas": ["urn:ietf:params:scim:schemas:core:2.0:User"]})
    assert missing_name.status_code == 400 and missing_name.json()["scimType"] == "invalidValue"
    anonymous = scim.client.get(SCIM + "/Users")
    assert anonymous.status_code == 401 and anonymous.json()["status"] == "401"
    assert "Bearer" in anonymous.headers["www-authenticate"]
    assert scim.client.get(SCIM + "/Users", headers={"Authorization": f"Bearer {scim.admin_token}"}).status_code == 401

    other = scim.client.get("/api/admin/directory/sources", headers={"Authorization": f"Bearer {scim.token}"})
    assert other.status_code == 401

    config = scim.call("GET", "/ServiceProviderConfig").json()
    assert config["patch"]["supported"] is True and "etag" in config and config["filter"]["maxResults"] == 200
    assert scim.call("GET", "/Groups").json()["totalResults"] == 0
    assert scim.call("GET", "/Schemas").json()["totalResults"] == 2
    assert scim.call("GET", "/ResourceTypes").json()["Resources"][0]["id"] == "User"

    import yaml

    from app import instance_config

    settings = scim.tmp_path / "state" / "instance.yaml"
    kept = settings.read_text()
    settings.write_text(yaml.dump({"features": {"people": False}}))
    instance_config._instance_config = None
    off = scim.call("GET", "/Groups")
    assert off.status_code == 503
    assert off.headers["x-request-id"]
    assert off.json() == {
        "schemas": ["urn:ietf:params:scim:api:messages:2.0:Error"],
        "status": "503",
        "detail": "The People section is switched off on this instance.",
    }
    assert scim.client.get(SCIM + "/Groups", headers={"Authorization": "Bearer nonsense"}).status_code == 401
    settings.write_text(kept)
    instance_config._instance_config = None
    assert scim.call("GET", "/Groups").status_code == 200


def test_a_rate_limit_per_token_answers_in_the_scim_error_schema(scim):
    scim.add_source("limited-scim")
    scim.admin("PATCH", "/api/admin/directory/sources/limited-scim", json={"rank": 1})
    from app.api.admin import _overlay_write_lock, _write_overlay_sections
    from app.instance_config import reset_cache

    with _overlay_write_lock:
        _write_overlay_sections(
            scim.tmp_path / "state" / "instance.yaml",
            {"directory": {"sources": {"limited-scim": {"rate_limit_per_minute": 3}}}},
        )
        reset_cache()
    statuses = [scim.call("GET", "/Groups").status_code for _ in range(5)]
    assert statuses[:3] == [200, 200, 200] and statuses[3:] == [429, 429]
    limited = scim.call("GET", "/Groups")
    assert limited.json()["status"] == "429" and int(limited.headers["retry-after"]) >= 1


def test_issuing_a_new_token_revokes_the_old_one_and_audits_each_write(scim):
    first = scim.add_source("rotate-scim")
    second = scim.admin(
        "POST", "/api/admin/directory/sources/rotate-scim/scim-token", json={"expires_in_days": 30}
    ).json()
    assert scim.call("GET", "/Groups", token=first).status_code == 401
    assert scim.call("GET", "/Groups", token=second["token"]).status_code == 200
    assert second["scope"] == "directory-scim:rotate-scim"
    created = scim.call(
        "POST", "/Users", {"userName": "new.person@lumen-labs.example", "active": True}, token=second["token"]
    )
    assert created.status_code == 201 and created.headers["location"].endswith(created.json()["id"])
    actions = [r["action"] for r in scim.rows("SELECT action FROM audit_log")]
    assert actions.count("directory.scim_write") == 1
    assert "directory.scim_token_issue" in actions and "directory.source_add" in actions


def test_a_scim_user_with_a_taken_email_waits_for_an_admin_and_links_with_its_resource(scim):
    scim.add_source("okta-scim")

    def body(name, email):
        return {
            "schemas": ["urn:ietf:params:scim:schemas:core:2.0:User"],
            "userName": name,
            "emails": [{"value": email, "primary": True}],
            "active": True,
        }

    for name in ("ada@x.example", "cleo@x.example"):
        assert scim.call("POST", "/Users", body(name, name)).status_code == 201
    clash = scim.call("POST", "/Users", body("ada.second@x.example", "ada@x.example"))
    assert clash.status_code == 409 and "email" in clash.json()["detail"]

    auth = {"Authorization": f"Bearer {scim.admin_token}"}
    listed = scim.admin("GET", "/api/admin/directory/unmatched")
    assert listed.status_code == 200, listed.text
    item = listed.json()["data"][0]
    assert (item["kind"], item["provider"], item["reason"]) == ("scim", "scim", "duplicate_email")
    assert scim.scalar("SELECT count(*) FROM directory_scim_resources WHERE source = 'okta-scim'") == 2

    holder = scim.scalar("SELECT id FROM directory_people WHERE lower(primary_email) = 'cleo@x.example'")
    refused = scim.client.post(
        f"/api/admin/directory/people/{holder}/link", json={"unmatched_id": item["id"]}, headers=auth
    )
    assert refused.status_code == 409 and refused.json()["detail"]["error"] == "directory_person_has_record"
    cleo = scim.call("GET", "/Users", params={"filter": 'userName eq "cleo@x.example"'}).json()["Resources"][0]
    assert scim.call("DELETE", f"/Users/{cleo['id']}").status_code == 204
    assert scim.scalar("SELECT count(*) FROM directory_scim_resources WHERE source = 'okta-scim'") == 1
    linked = scim.client.post(
        f"/api/admin/directory/people/{holder}/link", json={"unmatched_id": item["id"]}, headers=auth
    )
    assert linked.status_code == 200, linked.text
    assert scim.call("GET", f"/Users/{item['external_id']}").json()["userName"] == "ada.second@x.example"
    stay = scim.call(
        "PATCH",
        f"/Users/{item['external_id']}",
        {"Operations": [{"op": "replace", "path": "active", "value": False}]},
    )
    assert stay.status_code == 200, stay.text
    assert scim.scalar("SELECT count(*) FROM directory_scim_resources WHERE source = 'okta-scim'") == 2
    assert scim.scalar("SELECT count(*) FROM directory_sync_rows WHERE source = 'okta-scim'") == 0

    gone = scim.client.delete(
        f"/api/admin/directory/people/{holder}/link", params={"unmatched_id": item["id"]}, headers=auth
    )
    assert gone.status_code == 200, gone.text
    assert scim.call("GET", f"/Users/{item['external_id']}").status_code == 404
    assert scim.scalar("SELECT count(*) FROM directory_scim_resources WHERE source = 'okta-scim'") == 1
    assert [i["id"] for i in scim.admin("GET", "/api/admin/directory/unmatched").json()["data"]] == [item["id"]]


def test_a_duplicate_employee_number_is_named_and_every_write_records_when_it_happened(scim):
    scim.add_source("hr-scim")
    enterprise = "urn:ietf:params:scim:schemas:extension:enterprise:2.0:User"

    def body(name):
        return {
            "schemas": ["urn:ietf:params:scim:schemas:core:2.0:User"],
            "userName": name,
            "emails": [{"value": name, "primary": True}],
            "active": True,
            enterprise: {"employeeNumber": "N-1"},
        }

    shown = scim.admin("GET", "/api/admin/directory/sources/hr-scim").json()
    assert shown["last_event_at"] is None
    assert scim.call("POST", "/Users", body("dora@x.example")).status_code == 201
    stamped = scim.admin("GET", "/api/admin/directory/sources/hr-scim").json()["last_event_at"]
    assert stamped is not None
    twin = scim.call("POST", "/Users", body("dora.twin@x.example"))
    assert twin.status_code == 409 and "employee number" in twin.json()["detail"]
    assert scim.scalar("SELECT reason FROM directory_unmatched WHERE source = 'hr-scim'") == "duplicate_employee_id"
    created = scim.call("GET", "/Users", params={"filter": 'userName eq "dora@x.example"'}).json()["Resources"][0]
    assert scim.call("DELETE", f"/Users/{created['id']}").status_code == 204
    assert scim.admin("GET", "/api/admin/directory/sources/hr-scim").json()["last_event_at"] >= stamped


def test_a_scim_delete_keeps_the_row_until_the_grace_period_and_departs_the_person(scim):
    scim.add_source("entra-scim")
    driver = scim.driver("entra")
    assert len(driver.create_all(2)) == 2
    kept, deleted = driver.people(2)
    assert driver.delete(deleted) == 204
    assert (
        scim.scalar("SELECT count(*) FROM directory_source_rows WHERE source = 'entra-scim' AND removed_at IS NOT NULL")
        == 1
    )
    assert scim.scalar("SELECT status FROM directory_people WHERE lower(primary_email) = :e", e=deleted.email) == (
        "departed"
    )
    assert scim.scalar("SELECT status FROM directory_people WHERE lower(primary_email) = :e", e=kept.email) == "active"
    assert scim.call("GET", f"/Users/{driver.ids[deleted.key]}").status_code == 404


def test_removing_a_scim_source_departs_its_people_with_the_grace_period_and_adding_it_again_brings_them_back(scim):
    scim.add_source("entra-scim")
    driver = scim.driver("entra")
    assert len(driver.create_all(2)) == 2
    first = driver.people(2)[0]
    removed = scim.admin("DELETE", "/api/admin/directory/sources/entra-scim")
    assert removed.status_code == 200 and removed.json()["removed_count"] == 2
    assert scim.call("GET", "/Users").status_code in (401, 403)
    assert scim.scalar("SELECT count(*) FROM directory_scim_resources") == 0
    assert scim.scalar("SELECT count(*) FROM directory_source_rows WHERE removed_at IS NOT NULL") == 2
    assert scim.scalar("SELECT count(*) FROM directory_people WHERE status = 'departed'") == 2
    assert scim.admin("GET", "/api/admin/directory/sources/entra-scim").status_code == 404
    scim.add_source("entra-scim")
    assert scim.driver("entra").create_all(1)
    assert scim.scalar("SELECT count(*) FROM directory_source_rows WHERE source = 'entra-scim' AND removed_at IS NULL")
    assert scim.scalar("SELECT status FROM directory_people WHERE lower(primary_email) = :e", e=first.email) == (
        "active"
    )


def test_a_patch_on_one_email_leaves_the_others_and_a_removed_status_source_returns_the_person(scim):
    scim.add_source("hr-scim")
    created = scim.call(
        "POST",
        "/Users",
        {
            "schemas": ["urn:ietf:params:scim:schemas:core:2.0:User"],
            "userName": "ana@x.example",
            "emails": [
                {"value": "ana@x.example", "type": "work", "primary": True},
                {"value": "ana@home.example", "type": "home"},
            ],
            "active": True,
        },
    )
    assert created.status_code == 201, created.text
    scim_id = created.json()["id"]
    patched = scim.call(
        "PATCH",
        f"/Users/{scim_id}",
        {"Operations": [{"op": "remove", "path": 'emails[value eq "ana@home.example"]'}]},
    )
    assert patched.status_code == 200, patched.text
    assert [e["value"] for e in patched.json()["emails"]] == ["ana@x.example"]
    swapped = scim.call(
        "PATCH",
        f"/Users/{scim_id}",
        {
            "Operations": [
                {
                    "op": "replace",
                    "path": 'emails[type eq "work"]',
                    "value": [{"value": "ana2@x.example", "type": "work"}],
                }
            ]
        },
    )
    assert swapped.status_code == 200, swapped.text
    assert [e["value"] for e in swapped.json()["emails"]] == ["ana2@x.example"]

    person = scim.scalar("SELECT person_id FROM directory_source_rows WHERE source = 'hr-scim'")
    assert scim.call(
        "PATCH", f"/Users/{scim_id}", {"Operations": [{"op": "replace", "path": "active", "value": False}]}
    )
    assert scim.scalar("SELECT status FROM directory_people WHERE id = :p", p=person) == "departed"
    with scim.engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO org_sources (source, generated_at, imported_at, row_count, matched_count, "
                "unmatched_count, kind, rank, version) VALUES ('file-hr', now(), now(), 1, 1, 0, 'import', 9, 1)"
            )
        )
        conn.execute(
            sa.text(
                "INSERT INTO directory_source_rows (source, person_id, email, fields, present_fields) "
                "VALUES ('file-hr', :p, 'ana2@x.example', '{}', '{}')"
            ),
            {"p": person},
        )
    assert scim.admin("DELETE", "/api/admin/directory/sources/hr-scim").status_code == 200
    assert scim.scalar("SELECT status FROM directory_people WHERE id = :p", p=person) == "active"


def test_email_patches_keep_one_primary_and_never_store_an_empty_entry(scim):
    scim.add_source("hr-scim")
    created = scim.call(
        "POST",
        "/Users",
        {
            "schemas": ["urn:ietf:params:scim:schemas:core:2.0:User"],
            "userName": "bo@x.example",
            "emails": [
                {"value": "bo@x.example", "type": "work", "primary": True},
                {"value": "bo@home.example", "type": "home"},
            ],
        },
    )
    scim_id = created.json()["id"]

    def patch(op, path, value=None):
        operation = {"op": op, "path": path, **({"value": value} if value is not None else {})}
        return scim.call("PATCH", f"/Users/{scim_id}", {"Operations": [operation]})

    swapped = patch("replace", 'emails[type eq "home"].primary', True)
    assert swapped.status_code == 200, swapped.text
    assert [e.get("primary") for e in swapped.json()["emails"]] == [False, True]
    emptied = patch("replace", 'emails[type eq "home"].value', "")
    assert emptied.status_code == 200, emptied.text
    assert [e["value"] for e in emptied.json()["emails"]] == ["bo@x.example"]
    assert patch("replace", 'emails[type eq "work"].type', "home").status_code == 200
    added = patch("add", "emails.value", "bo@work2.example")
    assert added.status_code == 200, added.text
    assert sorted(e["value"] for e in added.json()["emails"]) == ["bo@work2.example", "bo@x.example"]


def test_adds_append_an_email_a_manager_value_can_be_removed_counts_follow_and_an_update_cannot_take_a_taken_number(
    scim,
):
    scim.add_source("hr-scim")
    enterprise = "urn:ietf:params:scim:schemas:extension:enterprise:2.0:User"

    def make(name, number, manager=None):
        extension = {"employeeNumber": number, **({"manager": {"value": manager}} if manager else {})}
        made = scim.call(
            "POST",
            "/Users",
            {
                "schemas": ["urn:ietf:params:scim:schemas:core:2.0:User"],
                "userName": name,
                "emails": [{"value": name, "type": "work", "primary": True}],
                enterprise: extension,
            },
        )
        assert made.status_code == 201, made.text
        return made.json()["id"]

    boss = make("boss@x.example", "E-1")
    ana = make("ana@x.example", "E-2", boss)
    assert scim.scalar("SELECT row_count FROM org_sources WHERE source = 'hr-scim'") == 2

    def patch(scim_id, *operations):
        return scim.call("PATCH", f"/Users/{scim_id}", {"Operations": list(operations)})

    added = patch(ana, {"op": "add", "path": "emails", "value": [{"value": "ana@home.example", "type": "home"}]})
    assert added.status_code == 200, added.text
    assert [e["value"] for e in added.json()["emails"]] == ["ana@x.example", "ana@home.example"]
    assert (
        scim.scalar(
            "SELECT lower(primary_email) FROM directory_people WHERE id = (SELECT person_id FROM directory_source_rows WHERE external_ids ->> 'key' = :k)",
            k=ana,
        )
        == "ana@x.example"
    )

    primary = patch(ana, {"op": "add", "path": "emails", "value": [{"value": "ana@new.example", "primary": True}]})
    assert [e["value"] for e in primary.json()["emails"] if e.get("primary")] == ["ana@new.example"]

    cleared = patch(ana, {"op": "remove", "path": f"{enterprise}:manager.value"})
    assert cleared.status_code == 200, cleared.text
    assert "manager" not in cleared.json().get(enterprise, {})

    taken = patch(ana, {"op": "replace", "path": f"{enterprise}:employeeNumber", "value": "E-1"})
    assert taken.status_code == 409 and "employee number" in taken.json()["detail"]

    ranked = scim.admin("POST", "/api/admin/directory/sources", json={"name": "first-scim", "kind": "scim", "rank": 1})
    assert ranked.status_code == 201, ranked.text
    assert scim.scalar("SELECT rank FROM org_sources WHERE source = 'first-scim'") == 1
