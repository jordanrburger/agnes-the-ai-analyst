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


def _import(client, token, rows, source="hr"):
    return client.put(
        f"/api/admin/directory/sources/{source}",
        json={"generated_at": "2026-10-18T08:00:00Z", "rows": rows},
        headers=_auth(token),
    )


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

        r = _import(client, admin_token, [{"email": "admin@test.com", "unit": "Leadership"}])
        assert r.status_code == 200, r.text
        assert client.get("/api/directory/person", headers=_auth(analyst_token)).json()["in_directory"] is False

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
        assert r.json()["detail"] == {"error": "directory_rows_inconsistent", "emails": ["analyst@test.com"]}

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
