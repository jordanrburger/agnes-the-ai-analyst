from __future__ import annotations

import yaml

from app.auth.jwt import create_access_token

from ._parity_sweep_util import build_seeded_client


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _set_directory_switch(tmp_path, on: bool) -> None:
    from app import instance_config

    (tmp_path / "state" / "instance.yaml").write_text(yaml.dump({"features": {"directory": on}}))
    instance_config._instance_config = None


def _client(tmp_path, monkeypatch, pg_engine):
    client, admin_token = build_seeded_client("pg", tmp_path, monkeypatch, pg_engine)
    _set_directory_switch(tmp_path, True)
    return client, admin_token


def _import(client, token, rows, source="hr", **extra):
    return client.put(
        f"/api/admin/directory/sources/{source}",
        json={"generated_at": "2026-10-18T08:00:00Z", "rows": rows, **extra},
        headers=_auth(token),
    )


def _people(client, token, source):
    sources = client.get("/api/admin/directory/sources", headers=_auth(token)).json()["sources"]
    return next((s["row_count"] for s in sources if s["source"] == source), None)


class TestDirectoryImport:
    def test_import_stores_every_row_reports_accountless_people_and_replaces_per_source(
        self, tmp_path, monkeypatch, pg_engine
    ):
        client, admin_token = _client(tmp_path, monkeypatch, pg_engine)

        r = _import(
            client,
            admin_token,
            [
                {
                    "email": " Analyst@Test.com ",
                    "unit_path": ["Engineering", "Platform", "Data Platform"],
                    "manager_email": "Admin@test.com",
                    "title": "Analyst",
                },
                {"email": "admin@test.com", "unit": "Platform", "title": "Head of Platform"},
                {"email": "nobody@test.com", "unit": "Ghosts"},
            ],
        )
        assert r.status_code == 200, r.text
        body = r.json()
        assert (body["row_count"], body["matched_count"], body["unmatched_count"]) == (3, 2, 1)
        assert body["unmatched_emails"] == ["nobody@test.com"]

        analyst_token = create_access_token("analyst1", "analyst@test.com")
        me = client.get("/api/directory/person", headers=_auth(analyst_token)).json()
        assert (me["unit"], me["unit_path"], me["title"]) == (
            "Data Platform",
            ["Engineering", "Platform", "Data Platform"],
            "Analyst",
        )
        assert me["manager"]["email"] == "admin@test.com"
        assert me["manager"]["user_id"] == "admin1"

        ghost = client.get("/api/directory/person", params={"email": "nobody@test.com"}, headers=_auth(analyst_token))
        assert ghost.status_code == 200
        assert ghost.json()["user_id"] is None

        unit = client.get("/api/directory/unit", params={"name": "Platform"}, headers=_auth(analyst_token)).json()
        assert unit["sub_units"] == ["Data Platform"]
        assert unit["member_count"] == 2
        assert [m["email"] for m in unit["members"]] == ["admin@test.com"]
        assert not {"direct_member_count", "direct_members", "status"} & {*unit, *unit["members"][0]}

        r = _import(client, admin_token, [{"email": "admin@test.com", "unit": "Leadership"}])
        assert r.status_code == 200, r.text
        assert client.get("/api/directory/person", headers=_auth(analyst_token)).json()["in_directory"] is True
        from src.repositories import directory_repo

        departed, _ = directory_repo().departed(10)
        assert sorted(d["email"] for d in departed) == ["analyst@test.com", "nobody@test.com"]

        sources = client.get("/api/admin/directory/sources", headers=_auth(admin_token)).json()["sources"]
        assert [(s["source"], s["row_count"], s["unmatched_count"]) for s in sources] == [("hr", 1, 0)]

    def test_a_directory_name_names_people_without_one_and_an_account_name_wins(self, tmp_path, monkeypatch, pg_engine):
        client, admin_token = _client(tmp_path, monkeypatch, pg_engine)
        rows = [
            {"email": "analyst@test.com", "name": "Anna Lytik", "unit": "Data", "manager_email": "nobody@test.com"},
            {"email": "nobody@test.com", "name": "  Zoë Nováková ", "unit": "Data"},
            {"email": "blank@test.com", "name": "   ", "unit": "Data"},
        ]
        assert _import(client, admin_token, rows).status_code == 200
        analyst_token = create_access_token("analyst1", "analyst@test.com")

        me = client.get("/api/directory/person", headers=_auth(analyst_token)).json()
        assert (me["name"], me["manager"]["name"]) == ("Analyst", "Zoë Nováková")
        blank = client.get("/api/directory/person", params={"email": "blank@test.com"}, headers=_auth(analyst_token))
        assert blank.json()["name"] is None
        unit = client.get("/api/directory/unit", params={"name": "Data"}, headers=_auth(analyst_token)).json()
        assert [(m["email"], m["name"]) for m in unit["members"]] == [
            ("analyst@test.com", "Analyst"),
            ("blank@test.com", None),
            ("nobody@test.com", "Zoë Nováková"),
        ]

    def test_a_non_admin_cannot_import_and_an_unknown_person_is_404(self, tmp_path, monkeypatch, pg_engine):
        client, _ = _client(tmp_path, monkeypatch, pg_engine)
        analyst_token = create_access_token("analyst1", "analyst@test.com")

        r = _import(client, analyst_token, [{"email": "analyst@test.com", "unit": "Data Platform"}])
        assert r.status_code == 403

        r = client.get("/api/directory/person", params={"email": "stranger@test.com"}, headers=_auth(analyst_token))
        assert r.status_code == 404

    def test_inconsistent_rows_are_refused_and_a_shared_unit_name_needs_its_path(
        self, tmp_path, monkeypatch, pg_engine
    ):
        client, admin_token = _client(tmp_path, monkeypatch, pg_engine)
        analyst_token = create_access_token("analyst1", "analyst@test.com")

        r = _import(client, admin_token, [{"email": "analyst@test.com", "unit": "Sales", "unit_path": ["Engineering"]}])
        assert r.status_code == 422
        detail = r.json()["detail"]
        assert (detail["error"], detail["emails"], bool(detail["message"])) == (
            "directory_rows_inconsistent",
            ["analyst@test.com"],
            True,
        )

        r = _import(
            client,
            admin_token,
            [
                {"email": "analyst@test.com", "unit_path": ["Sales", "Operations"]},
                {"email": "admin@test.com", "unit_path": ["Engineering", "Operations"]},
            ],
        )
        assert r.status_code == 200, r.text
        r = client.get("/api/directory/unit", params={"name": "Operations"}, headers=_auth(analyst_token))
        assert r.status_code == 409
        assert r.json()["detail"]["paths"] == [["Engineering", "Operations"], ["Sales", "Operations"]]
        r = client.get("/api/directory/unit", params={"name": "Sales / Operations"}, headers=_auth(analyst_token))
        assert r.status_code == 200
        assert [m["email"] for m in r.json()["members"]] == ["analyst@test.com"]

        r = _import(
            client,
            admin_token,
            [
                {"email": "analyst@test.com", "unit": "Sales", "unit_path": ["Engineering"]},
                {"email": "analyst@test.com", "unit": "Research / Development"},
            ],
        )
        assert r.status_code == 200, r.text
        r = client.get("/api/directory/unit", params={"name": "Research / Development"}, headers=_auth(analyst_token))
        assert r.status_code == 200
        assert r.json()["unit_path"] == ["Research / Development"]


class TestImportSafety:
    def test_an_import_with_no_rows_is_refused_and_removes_nobody(self, tmp_path, monkeypatch, pg_engine):
        client, admin_token = _client(tmp_path, monkeypatch, pg_engine)
        assert _import(client, admin_token, [{"email": "analyst@test.com", "unit": "Data"}]).status_code == 200

        for rows in ([], [{"email": "  "}]):
            r = _import(client, admin_token, rows)
            assert r.status_code == 409, r.text
            detail = r.json()["detail"]
            assert detail["error"] == "import_guard_not_accepted"
            assert [g["code"] for g in detail["guards"]] == ["empty"]
            dry = _import(client, admin_token, rows, dry_run=True)
            assert dry.status_code == 200
            assert [g["code"] for g in dry.json()["guards"]] == ["empty"]
        assert _people(client, admin_token, "hr") == 1

    def test_the_real_answer_names_who_left_and_the_dry_run_writes_nothing(self, tmp_path, monkeypatch, pg_engine):
        client, admin_token = _client(tmp_path, monkeypatch, pg_engine)
        first = [{"email": "analyst@test.com", "unit": "Data"}, {"email": "leaver@test.com", "unit": "Data"}]
        body = _import(client, admin_token, first).json()
        assert (body["added_count"], body["removed_count"], body["kept_count"], body["dry_run"]) == (2, 0, 0, False)

        incoming = [{"email": "analyst@test.com", "unit": "Data"}, {"email": "newbie@test.com", "unit": "Data"}]
        dry = _import(client, admin_token, incoming, dry_run=True)
        assert dry.status_code == 200, dry.text
        preview = dry.json()
        assert preview["dry_run"] is True
        assert (preview["would_add"], preview["would_remove"], preview["would_keep"]) == (1, 1, 1)
        assert preview["would_remove_emails"] == ["leaver@test.com"]
        assert preview["would_add_emails"] == ["newbie@test.com"]
        assert preview["unmatched_count"] == 1
        assert (preview["would_add_truncated"], preview["would_remove_truncated"]) == (False, False)
        assert _people(client, admin_token, "hr") == 2
        person = client.get("/api/directory/person", params={"email": "leaver@test.com"}, headers=_auth(admin_token))
        assert person.json()["in_directory"] is True

        real = _import(client, admin_token, incoming).json()
        assert real["removed_count"] == 1
        assert real["removed_emails"] == ["leaver@test.com"]
        assert (real["added_count"], real["kept_count"]) == (1, 1)

    def test_a_dry_run_validates_like_an_import(self, tmp_path, monkeypatch, pg_engine):
        client, admin_token = _client(tmp_path, monkeypatch, pg_engine)
        bad = [{"email": "analyst@test.com", "unit": "Sales", "unit_path": ["Engineering"]}]
        assert _import(client, admin_token, bad, dry_run=True).status_code == 422
        ok = [{"email": "analyst@test.com", "unit": "Data"}]
        assert _import(client, admin_token, ok, source="admin", dry_run=True).status_code == 422
        assert _import(client, admin_token, ok, source="sync:okta", dry_run=True).status_code == 422

    def test_remove_source_hides_the_source_and_departs_its_people_with_the_grace_period(
        self, tmp_path, monkeypatch, pg_engine
    ):
        client, admin_token = _client(tmp_path, monkeypatch, pg_engine)
        analyst = create_access_token("analyst1", "analyst@test.com")
        _import(client, admin_token, [{"email": "analyst@test.com", "unit": "Data"}], source="lms")
        url = "/api/admin/directory/sources/lms"

        assert client.delete(url, headers=_auth(analyst)).status_code == 403
        r = client.delete(url, headers=_auth(admin_token))
        assert r.status_code == 200, r.text
        removal = r.json()
        assert removal.pop("plan_id")
        assert removal == {
            "source": "lms",
            "removed_count": 1,
            "removed_emails": ["analyst@test.com"],
            "removed_truncated": False,
        }
        assert _people(client, admin_token, "lms") is None
        departed = client.get("/api/admin/directory/departed", headers=_auth(admin_token)).json()
        assert [d["email"] for d in departed["data"]] == ["analyst@test.com"]
        _import(client, admin_token, [{"email": "analyst@test.com", "unit": "Data"}], source="lms")
        assert _people(client, admin_token, "lms") == 1
        assert client.get("/api/admin/directory/departed", headers=_auth(admin_token)).json()["data"] == []
        for reserved in ("admin", "sync:okta"):
            r = client.delete(f"/api/admin/directory/sources/{reserved}", headers=_auth(admin_token))
            assert r.status_code == 422
            assert r.json()["detail"]["error"] == "directory_source_reserved"

    def test_removing_a_source_keeps_a_person_another_source_holds_active(self, tmp_path, monkeypatch, pg_engine):
        client, admin_token = _client(tmp_path, monkeypatch, pg_engine)
        row = [{"email": "analyst@test.com", "unit": "Data"}]
        _import(client, admin_token, row, source="lms")
        _import(client, admin_token, row, source="hr")
        assert client.delete("/api/admin/directory/sources/lms", headers=_auth(admin_token)).status_code == 200
        assert client.delete("/api/admin/directory/sources/lms", headers=_auth(admin_token)).status_code == 404
        assert client.get("/api/admin/directory/departed", headers=_auth(admin_token)).json()["data"] == []
        assert (_people(client, admin_token, "lms"), _people(client, admin_token, "hr")) == (None, 1)


class TestDirectorySwitch:
    def test_off_closes_every_route_hides_the_tools_and_keeps_imported_rows(self, tmp_path, monkeypatch, pg_engine):
        from app.api.mcp.foundation_tools import feature_hidden_tool_names

        client, admin_token = _client(tmp_path, monkeypatch, pg_engine)
        analyst_token = create_access_token("analyst1", "analyst@test.com")
        assert _import(client, admin_token, [{"email": "analyst@test.com", "unit": "Sales"}]).status_code == 200
        assert {"directory_person", "directory_unit"}.isdisjoint(feature_hidden_tool_names())

        _set_directory_switch(tmp_path, False)
        refused = [
            _import(client, admin_token, [{"email": "analyst@test.com", "unit": "Sales"}]),
            client.get("/api/admin/directory/sources", headers=_auth(admin_token)),
            client.get("/api/directory/person", headers=_auth(analyst_token)),
            client.get("/api/directory/unit", params={"name": "Sales"}, headers=_auth(analyst_token)),
        ]
        assert [(r.status_code, r.json()["detail"]["error"]) for r in refused] == [(409, "directory_disabled")] * 4
        assert {"directory_person", "directory_unit"} <= feature_hidden_tool_names()

        _set_directory_switch(tmp_path, True)
        assert client.get("/api/directory/person", headers=_auth(analyst_token)).json()["unit"] == "Sales"
