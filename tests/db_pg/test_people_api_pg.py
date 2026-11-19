from __future__ import annotations

import contextlib
import uuid
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
import yaml

from app.auth.jwt import create_access_token

from ._parity_sweep_util import build_seeded_client

pytestmark = pytest.mark.pg_only

SETTINGS = "/api/v1/agent-settings-changes"
HELP = "/api/v1/help-records"


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _set_switches(
    tmp_path,
    directory: bool = True,
    people: bool = True,
    sections: dict | None = None,
) -> None:
    from app import instance_config

    (tmp_path / "state" / "instance.yaml").write_text(
        yaml.dump(
            {
                "features": {"directory": directory, "people": people},
                **(sections or {}),
            }
        )
    )
    instance_config._instance_config = None


def _set_people_switch(tmp_path, on: bool) -> None:
    _set_switches(tmp_path, people=on)


def _set_people_switches(tmp_path, *, people: bool = True) -> None:
    _set_switches(tmp_path, people=people)


def _client(tmp_path, monkeypatch, pg_engine):
    client, admin_token = build_seeded_client("pg", tmp_path, monkeypatch, pg_engine)
    _set_switches(tmp_path)
    return client, admin_token


def _import(client, token, rows, source="hr"):
    return client.put(
        f"/api/admin/directory/sources/{source}",
        json={"generated_at": "2026-11-07T08:00:00Z", "rows": rows},
        headers=_auth(token),
    )


def _seed_directory(client, admin_token):
    from src.repositories import users_repo

    users_repo().create(id="petra1", email="petra@test.com", name="Petra")
    users_repo().create(id="loner1", email="loner@test.com", name="Loner")
    r = _import(
        client,
        admin_token,
        [
            {"email": "admin@test.com", "unit_path": ["Finance"], "title": "CFO"},
            {
                "email": "analyst@test.com",
                "unit_path": ["Finance", "Controlling"],
                "manager_email": "admin@test.com",
                "title": "Controller",
            },
            {
                "email": "petra@test.com",
                "unit_path": ["Finance", "Treasury"],
                "manager_email": "admin@test.com",
                "title": "Treasurer",
            },
        ],
    )
    assert r.status_code == 200, r.text


class TestPeopleSearchAndJobDescription:
    def test_search_sees_writes_made_after_an_earlier_search(self, tmp_path, monkeypatch, pg_engine):
        from src.repositories import users_repo

        client, admin_token = _client(tmp_path, monkeypatch, pg_engine)
        _seed_directory(client, admin_token)
        analyst = create_access_token("analyst1", "analyst@test.com")

        def names(q):
            body = client.get("/api/directory/people", params={"q": q}, headers=_auth(analyst)).json()
            return [i["name"] for i in body["data"]]

        assert names("Zebulon") == []
        users_repo().create(id="zeb1", email="zeb@test.com", name="Zebulon")
        assert names("Zebulon") == ["Zebulon"]

    def test_an_exact_name_or_email_ranks_before_a_name_prefix_and_other_matches(
        self, tmp_path, monkeypatch, pg_engine
    ):
        from src.repositories import users_repo

        client, admin_token = _client(tmp_path, monkeypatch, pg_engine)
        _seed_directory(client, admin_token)
        analyst = create_access_token("analyst1", "analyst@test.com")
        users_repo().create(id="fc1", email="fc@test.com", name="Finance Controller")
        users_repo().create(id="fc2", email="fcj@test.com", name="Finance Controller Junior")
        users_repo().create(id="zed1", email="zed@test.com", name="Zed")
        users_repo().create(id="zed2", email="xzed@test.com", name="Aaron")

        def keys(q):
            body = client.get("/api/directory/people", params={"q": q}, headers=_auth(analyst)).json()
            return [i["key"] for i in body["data"]]

        assert keys("finance controller")[:3] == ["fc@test.com", "fcj@test.com", "analyst@test.com"]
        assert keys("  FINANCE   controller ")[0] == "fc@test.com"
        assert keys("zed@test.com") == ["zed@test.com", "xzed@test.com"]

    def test_responsibilities_rank_first_accents_fold_and_views_narrow(self, tmp_path, monkeypatch, pg_engine):
        client, admin_token = _client(tmp_path, monkeypatch, pg_engine)
        _seed_directory(client, admin_token)
        analyst = create_access_token("analyst1", "analyst@test.com")
        r = client.put(
            "/api/directory/me/job-description",
            json={
                "text": "I close the books.",
                "responsibilities": [{"text": "  Stripe reconciliation  ", "note": ""}],
            },
            headers=_auth(analyst),
        )
        assert r.status_code == 200, r.text
        assert r.json()["responsibilities"] == [{"text": "Stripe reconciliation", "note": None, "cadence": None}]

        for q in ("stripe", "strípé"):
            body = client.get("/api/directory/people", params={"q": q}, headers=_auth(analyst)).json()
            assert body["data"][0]["key"] == "analyst@test.com"
            assert body["data"][0]["matched_responsibility"] == 0

        leads = client.get("/api/directory/people", params={"view": "leads"}, headers=_auth(analyst)).json()
        assert [row["key"] for row in leads["data"]] == ["admin@test.com"]

        loner = client.get("/api/directory/people", params={"q": "loner"}, headers=_auth(analyst)).json()
        assert [(row["key"], row["in_directory"]) for row in loner["data"]] == [("loner@test.com", False)]


    def test_an_agent_led_unit_opens_as_a_unit_panel(self, tmp_path, monkeypatch, pg_engine):
        client, _admin, analyst = self._world(tmp_path, monkeypatch, pg_engine)
        petra = create_access_token("petra1", "petra@test.com")
        led = client.put("/api/v1/agents/ag_fin", json={"leads_unit": "Bots"}, headers=_auth(petra))
        assert led.status_code == 200, led.text

        opened = client.get(self.UNIT, params={"name": "Finance / Treasury / Bots"}, headers=_auth(petra))
        assert opened.status_code == 200, opened.text
        assert opened.json()["unit_path"] == ["Finance", "Treasury", "Bots"]
        assert opened.json()["lead_agent"]["id"] == "ag_fin"
        from src.repositories import agents_repo

        agents_repo().create(id="ag_rev", owner_user_id="petra1", name="Reviewer", slug="reviewer", status="ready")
        assert (
            client.put(
                "/api/v1/agents/ag_rev",
                json={"parent_agent_id": "ag_fin", "leads_unit": "Reviews"},
                headers=_auth(petra),
            ).status_code
            == 200
        )
        assert client.get(self.UNIT, params={"name": "Finance / Treasury / Bots"}, headers=_auth(petra)).json()[
            "sub_units"
        ] == ["Reviews"]
        agents_repo().create(id="ag_two", owner_user_id="petra1", name="Other", slug="other", status="ready")
        assert (
            client.put("/api/v1/agents/ag_two", json={"leads_unit": "Reviews"}, headers=_auth(petra)).status_code == 200
        )
        twice = client.get(self.UNIT, params={"name": "Reviews"}, headers=_auth(petra))
        assert (twice.status_code, twice.json()["detail"]["error"]) == (409, "directory_unit_ambiguous")
        missing = client.get(self.UNIT, params={"name": "Finance / Treasury / Nope"}, headers=_auth(petra))
        assert missing.status_code == 404

    def test_the_unit_home_is_absent_while_people_is_off(self, tmp_path, monkeypatch, pg_engine):
        client, _admin, analyst = self._world(tmp_path, monkeypatch, pg_engine)
        _set_people_switches(tmp_path, people=False)
        body = client.get(self.UNIT, params={"name": "Finance"}, headers=_auth(analyst)).json()
        assert "lead" not in body and "coverage" not in body

    def test_the_operations_and_coverage_lenses_mark_and_the_list_filters(self, tmp_path, monkeypatch, pg_engine):
        client, admin_token, analyst = self._world(tmp_path, monkeypatch, pg_engine)
        petra = create_access_token("petra1", "petra@test.com")
        assert (
            client.put(
                "/api/directory/me/job-description",
                json={"text": "", "responsibilities": [{"text": "Treasury forecasts"}]},
                headers=_auth(petra),
            ).status_code
            == 200
        )
        self._ask(pg_engine, "q1", "ag_fin", "petra1", answered=False)

        response = client.get(self.LINES, params={"depth": 5, "highlight": "operations"}, headers=_auth(analyst))
        body = response.json()
        nodes = {n["id"]: n for n in body["nodes"]}
        assert nodes["person:petra@test.com"]["operations_count"] == 1
        assert nodes["person:petra@test.com"]["highlight_match"] is True
        assert body["highlight_total"] == 1

        response = client.get(self.LINES, params={"depth": 5, "highlight": "coverage"}, headers=_auth(petra))
        body = response.json()
        nodes = {n["id"]: n for n in body["nodes"]}
        assert nodes["person:petra@test.com"]["coverage_reason"] == "no_backup"
        assert nodes["agent:ag_fin"]["coverage_reason"] == "agent_no_backup"

        listed = client.get("/api/directory/people", params={"view": "operations"}, headers=_auth(analyst)).json()
        assert [(r["key"], r["operations_count"]) for r in listed["data"]] == [("petra@test.com", 1)]
        assert listed["view_counts"]["operations"] == 1
        covered = client.get("/api/directory/people", params={"view": "coverage"}, headers=_auth(petra)).json()
        assert {r["key"] for r in covered["data"]} == {"petra@test.com", "ag_fin"}
        assert covered["view_counts"]["coverage"] == 2
