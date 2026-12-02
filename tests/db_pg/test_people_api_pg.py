from __future__ import annotations

import contextlib
import json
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

        by_email = client.get("/api/directory/people", params={"q": "loner@test.com"}, headers=_auth(analyst)).json()
        assert [row["key"] for row in by_email["data"]] == ["loner@test.com"]

        first = client.get("/api/directory/people", params={"limit": 1}, headers=_auth(analyst)).json()
        assert first["has_more"] is True and len(first["data"]) == 1 and first["next_cursor"]
        second = client.get(
            "/api/directory/people", params={"limit": 1, "cursor": first["next_cursor"]}, headers=_auth(analyst)
        ).json()
        assert second["data"][0]["key"] != first["data"][0]["key"]
        bad = client.get("/api/directory/people", params={"cursor": "!!"}, headers=_auth(analyst))
        assert bad.status_code == 400 and bad.json()["detail"]["error"] == "invalid_cursor"

        mine = client.get("/api/directory/people", params={"view": "my_unit"}, headers=_auth(analyst)).json()
        assert [row["key"] for row in mine["data"]] == ["analyst@test.com"]

        units = client.get("/api/directory/units", headers=_auth(analyst)).json()["units"]
        assert [(u["name"], u["member_count"]) for u in units] == [("Finance", 3)]
        assert [c["name"] for c in units[0]["children"]] == ["Controlling", "Treasury"]

        flat = [
            {"email": "flat@test.com", "unit": "Controlling"},
            {"email": "ops@test.com", "unit_path": ["Finance", "Ops", "Controlling"]},
        ]
        assert _import(client, admin_token, flat, source="it").status_code == 200
        mine = client.get("/api/directory/people", params={"view": "my_unit"}, headers=_auth(analyst)).json()
        assert {row["key"] for row in mine["data"]} == {"analyst@test.com", "flat@test.com"}
        units = client.get("/api/directory/units", headers=_auth(analyst)).json()["units"]
        assert [(u["name"], u["member_count"]) for u in units] == [("Finance", 5)]
        page = client.get("/api/directory/unit", params={"name": "Finance"}, headers=_auth(analyst)).json()
        assert (page["member_count"], [m["email"] for m in page["direct_members"]]) == (
            5,
            ["admin@test.com", "flat@test.com"],
        )
        assert "members" not in page

        apart = [*flat, {"email": "sales@test.com", "unit_path": ["Sales", "Controlling"]}]
        assert _import(client, admin_token, apart, source="it").status_code == 200
        units = client.get("/api/directory/units", headers=_auth(analyst)).json()["units"]
        assert [(u["name"], u["member_count"]) for u in units] == [("Finance", 4), ("Sales", 1)]

        card = client.get("/api/directory/person", params={"email": "analyst@test.com"}, headers=_auth(admin_token))
        assert card.json()["job_description"] == "I close the books."
        assert card.json()["is_self"] is False

    def test_the_job_description_is_bounded_and_refused_to_an_agent_run(self, tmp_path, monkeypatch, pg_engine):
        client, _ = _client(tmp_path, monkeypatch, pg_engine)
        analyst = create_access_token("analyst1", "analyst@test.com")
        url = "/api/directory/me/job-description"

        too_many = client.put(
            url, json={"responsibilities": [{"text": f"r{i}"} for i in range(21)]}, headers=_auth(analyst)
        )
        too_long = client.put(url, json={"responsibilities": [{"text": "x" * 121}]}, headers=_auth(analyst))
        assert (too_many.status_code, too_long.status_code) == (422, 422)

        sandbox = create_access_token(
            "analyst1", "analyst@test.com", extra_claims={"scope": "chat", "chat_session_id": "sess-1"}
        )
        refused = client.put(url, json={"text": "Sneaky"}, headers=_auth(sandbox))
        assert refused.status_code == 403
        assert refused.json()["detail"]["code"] == "sandbox_credential_not_allowed"
        assert client.get(url, headers=_auth(analyst)).json()["text"] == ""

    def test_a_card_names_only_the_agents_the_reader_may_run(self, tmp_path, monkeypatch, pg_engine):
        from src.repositories import (
            agents_repo,
            metric_owners_repo,
            metric_repo,
            resource_grants_repo,
            user_group_members_repo,
            user_groups_repo,
        )

        client, admin_token = _client(tmp_path, monkeypatch, pg_engine)
        _seed_directory(client, admin_token)
        for agent_id, status in (("ag_shared", "ready"), ("ag_private", "ready"), ("ag_draft", "draft")):
            agents_repo().create(id=agent_id, owner_user_id="analyst1", name=agent_id, slug=agent_id, status=status)
        group = user_groups_repo().create("Readers", created_by="admin1")
        user_group_members_repo().add_member("petra1", group["id"], "admin", "admin1")
        resource_grants_repo().create(group["id"], "agent", "ag_shared", assigned_by="admin1")
        for metric_id, table in (("m_open", None), ("m_private", "unregistered_table")):
            metric_repo().create(
                id=metric_id, name=metric_id, display_name=metric_id, category="c", sql="SELECT 1", table_name=table
            )
            metric_owners_repo().set(metric_id, "analyst1", assigned_by="admin1")

        petra = create_access_token("petra1", "petra@test.com")
        card = client.get("/api/directory/person", params={"email": "analyst@test.com"}, headers=_auth(petra)).json()
        assert [a["id"] for a in card["agents"]] == ["ag_shared"]
        assert [i["id"] for i in card["also_owns"] if i["kind"] == "metric"] == ["m_open"]
        assert (card["private_agent_count"], card["ask_agent"]["id"]) == (None, "ag_shared")
        assert [s["role"] for s in card["escalation"]] == ["manager"]

        admin_card = client.get(
            "/api/directory/person", params={"email": "analyst@test.com"}, headers=_auth(admin_token)
        ).json()
        assert sorted(a["id"] for a in admin_card["agents"]) == ["ag_private", "ag_shared"]
        assert admin_card["private_agent_count"] == 0
        assert "private_agent_count" in card

        analyst = create_access_token("analyst1", "analyst@test.com")
        own = client.get("/api/directory/person", headers=_auth(analyst)).json()
        assert sorted(a["id"] for a in own["agents"]) == ["ag_draft", "ag_private", "ag_shared"]
        assert own["private_agent_count"] == 0
        assert own["is_self"] is True
        rows = client.get(
            "/api/directory/people", params={"q": "ag", "include_agents": "true"}, headers=_auth(petra)
        ).json()["data"]
        assert [r["key"] for r in rows if r["kind"] == "agent"] == ["ag_shared"]
        lines_params = {"focus": "analyst@test.com", "include_agents": "true"}
        for token, expected in ((petra, ["ag_shared"]), (analyst, ["ag_draft", "ag_private", "ag_shared"])):
            nodes = client.get("/api/directory/reporting-lines", params=lines_params, headers=_auth(token)).json()
            agents = [(n["id"], n["parent_id"]) for n in nodes["nodes"] if n["kind"] == "agent"]
            assert agents == [(f"agent:{a}", "person:analyst@test.com") for a in expected]
            person = next(n for n in nodes["nodes"] if n["id"] == "person:analyst@test.com")
            assert person["agent_count"] == len(expected)
            assert person["reports_count"] == person["children_count"] - len(expected)
        plain = client.get("/api/directory/reporting-lines", params={"focus": "analyst@test.com"}, headers=_auth(petra))
        shown = next(n for n in plain.json()["nodes"] if n["id"] == "person:analyst@test.com")
        assert (shown["agent_count"], shown["reports_count"]) == (None, shown["children_count"])

    def _every_view_of(self, client, token, email, unit):
        card = client.get("/api/directory/person", params={"email": email}, headers=_auth(token)).json()
        row = next(
            r for r in client.get("/api/directory/people", headers=_auth(token)).json()["data"] if r["key"] == email
        )
        nodes = client.get("/api/directory/reporting-lines", params={"depth": 5}, headers=_auth(token)).json()["nodes"]
        node = next(n for n in nodes if n["id"] == f"person:{email}")
        members = client.get("/api/directory/unit", params={"name": unit}, headers=_auth(token)).json()[
            "direct_members"
        ]
        member = next(m for m in members if m["email"] == email)
        return {"card": card, "row": row, "node": node, "member": member}

    def test_a_deactivated_person_stays_listed_marked_and_loses_their_responsibilities(
        self, tmp_path, monkeypatch, pg_engine
    ):
        from src.repositories import users_repo

        client, admin_token = _client(tmp_path, monkeypatch, pg_engine)
        _seed_directory(client, admin_token)
        analyst = create_access_token("analyst1", "analyst@test.com")
        petra = create_access_token("petra1", "petra@test.com")
        put = client.put(
            "/api/directory/me/job-description",
            json={"responsibilities": [{"text": "Stripe reconciliation"}]},
            headers=_auth(analyst),
        )
        assert put.status_code == 200, put.text
        before = self._every_view_of(client, petra, "analyst@test.com", "Controlling")
        assert {v["status"] for v in before.values()} == {"active"}
        assert before["card"]["responsibilities"] != [] and before["row"]["responsibilities"] != []

        users_repo().update("analyst1", active=False, deactivated_at=datetime.now(UTC))
        after = self._every_view_of(client, petra, "analyst@test.com", "Controlling")
        assert {v["status"] for v in after.values()} == {"deactivated"}
        assert (after["card"]["responsibilities"], after["row"]["responsibilities"]) == ([], [])
        assert after["card"]["name"]
        assert client.get("/api/directory/people", params={"q": "stripe"}, headers=_auth(petra)).json()["data"] == []
        assert after["row"]["not_reported_by"] is None

    def test_a_person_the_provider_stopped_reporting_is_marked_with_the_provider_and_the_date(
        self, tmp_path, monkeypatch, pg_engine
    ):
        from src.directory.sync import ListedUser
        from src.repositories import directory_repo, users_repo

        client, admin_token = _client(tmp_path, monkeypatch, pg_engine)
        _seed_directory(client, admin_token)
        users_repo().create(id="ghost1", email="ghost@test.com", name="Ghost")
        repo = directory_repo()

        def listed(external_id, email):
            return ListedUser(external_id=external_id, email=email, unit_path=("Finance", "Treasury"), title="Clerk")

        ghost, analyst = listed("u1", "ghost@test.com"), listed("u2", "analyst@test.com")
        repo.apply_listed("sync:okta", [ghost, analyst])
        petra = create_access_token("petra1", "petra@test.com")

        def seen(email):
            return self._every_view_of(client, petra, email, "Treasury")

        assert {v["status"] for v in seen("ghost@test.com").values()} == {"active"}
        repo.finish_sweep("sync:okta", cursor=None, seen=set())
        stale = seen("ghost@test.com")
        for view in stale.values():
            assert view["status"] == "not_reported"
            assert view["not_reported_by"] == "Okta"
            assert view["not_reported_since"] is not None
        assert stale["row"]["title"] == "Clerk"
        imported = client.get(
            "/api/directory/person", params={"email": "analyst@test.com"}, headers=_auth(petra)
        ).json()
        assert (imported["status"], imported["not_reported_by"]) == ("active", None)

        repo.apply_listed("sync:okta", [ghost])
        assert {v["status"] for v in seen("ghost@test.com").values()} == {"active"}

    def test_the_units_tree_counts_only_the_agents_the_caller_may_run(self, tmp_path, monkeypatch, pg_engine):
        from src.repositories import agents_repo

        client, admin_token = _client(tmp_path, monkeypatch, pg_engine)
        _seed_directory(client, admin_token)
        agents_repo().create(id="ag_alone", owner_user_id="analyst1", name="Alone", slug="alone", status="ready")

        def counts(token):
            units = client.get("/api/directory/units", headers=_auth(token)).json()["units"]
            finance = units[0]
            controlling = next(c for c in finance["children"] if c["name"] == "Controlling")
            return finance["agent_count"], controlling["agent_count"]

        def listed(token):
            params = {"view": "agents", "unit": "Finance / Controlling"}
            rows = client.get("/api/directory/people", params=params, headers=_auth(token)).json()["data"]
            return [r["key"] for r in rows]

        def listed_with_people(token):
            params = {"include_agents": "true", "unit": "Finance / Controlling"}
            rows = client.get("/api/directory/people", params=params, headers=_auth(token)).json()["data"]
            return [r["key"] for r in rows if r["kind"] == "agent"]

        petra = create_access_token("petra1", "petra@test.com")
        analyst = create_access_token("analyst1", "analyst@test.com")
        assert counts(petra) == (0, 0)
        assert listed(petra) == []
        assert counts(analyst) == (1, 1)
        assert listed(analyst) == ["ag_alone"]
        assert counts(admin_token) == (1, 1)
        assert listed_with_people(petra) == []
        assert listed_with_people(analyst) == listed_with_people(admin_token) == ["ag_alone"]

    def test_a_system_agent_is_not_part_of_the_structure_even_for_an_admin(self, tmp_path, monkeypatch, pg_engine):
        from src.repositories import agents_repo, users_repo

        client, admin_token = _client(tmp_path, monkeypatch, pg_engine)
        _seed_directory(client, admin_token)
        curator = users_repo().get_by_email("memory-curator@system.local")
        if curator is None:
            users_repo().create(id="curator1", email="memory-curator@system.local", name="Memory Curator")
            curator = users_repo().get_by_email("memory-curator@system.local")
        agents_repo().create(
            id="ag_system",
            owner_user_id=curator["id"],
            name="Memory Improvement",
            slug="memory-improvement",
            status="ready",
        )

        nodes = client.get(
            "/api/directory/reporting-lines", params={"depth": 5, "include_agents": "true"}, headers=_auth(admin_token)
        ).json()["nodes"]
        assert "agent:ag_system" not in {n["id"] for n in nodes}
        units = client.get("/api/directory/units", headers=_auth(admin_token)).json()["units"]
        assert units[0]["agent_count"] == 0
        found = client.get(
            "/api/directory/people", params={"q": "memory", "include_agents": "true"}, headers=_auth(admin_token)
        ).json()["data"]
        assert [r["key"] for r in found if r["kind"] == "agent"] == []

    def test_off_closes_the_new_routes_and_leaves_the_card_as_it_was(self, tmp_path, monkeypatch, pg_engine):
        client, admin_token = _client(tmp_path, monkeypatch, pg_engine)
        _seed_directory(client, admin_token)
        _set_switches(tmp_path, people=False)
        analyst = create_access_token("analyst1", "analyst@test.com")

        for path in ("/api/directory/people", "/api/directory/units", "/api/directory/me/job-description"):
            r = client.get(path, headers=_auth(analyst))
            assert (r.status_code, r.json()["detail"]["error"]) == (409, "people_disabled"), path
        card = client.get("/api/directory/person", headers=_auth(analyst)).json()
        assert not set(card) & {
            "job_description",
            "responsibilities",
            "agents",
            "helped_count",
            "capabilities",
            "escalation",
            "is_self",
            "field_sources",
        }
        assert "field_sources" not in (card["manager"] or {})
        assert all("field_sources" not in report for report in card["reports"])


class TestReportingLines:
    def test_one_tree_from_the_top_loses_nobody_and_opens_a_chain_or_a_branch(self, tmp_path, monkeypatch, pg_engine):
        client, admin_token = _client(tmp_path, monkeypatch, pg_engine)
        _seed_directory(client, admin_token)
        more = [
            {"email": "kid@test.com", "name": "Kíd Report", "manager_email": "analyst@test.com"},
            {"email": "loop-a@test.com", "name": "Loop A", "manager_email": "loop-b@test.com"},
            {"email": "loop-b@test.com", "name": "Loop B", "manager_email": "loop-a@test.com"},
            {"email": "under-loop@test.com", "manager_email": "loop-a@test.com"},
            {"email": "stray@test.com", "manager_email": "gone@test.com"},
            {"email": "self@test.com", "manager_email": "self@test.com"},
        ]
        assert _import(client, admin_token, more, source="it").status_code == 200
        analyst = _auth(create_access_token("analyst1", "analyst@test.com"))
        url = "/api/directory/reporting-lines"

        top = client.get(url, params={"depth": 0}, headers=analyst).json()
        reasons = {n["id"]: n["root_reason"] for n in top["nodes"]}
        assert reasons == {
            "person:admin@test.com": "no_manager",
            "person:loop-a@test.com": "manager_cycle",
            "person:loop-b@test.com": "manager_cycle",
            "person:self@test.com": "manager_cycle",
            "person:stray@test.com": "manager_not_listed",
        }
        assert (top["total"], top["roots_total"], top["outside_directory_count"]) == (9, 5, 1)
        assert top["root_ids"] == [n["id"] for n in top["nodes"]]
        assert top["root_ids"][:2] == ["person:admin@test.com", "person:loop-a@test.com"]
        assert next(n for n in top["nodes"] if n["id"] == "person:stray@test.com")["name"] is None
        boss = next(n for n in top["nodes"] if n["id"] == "person:admin@test.com")
        assert (boss["children_count"], boss["descendants_count"], boss["children_included"]) == (2, 3, False)

        chain = client.get(url, params={"depth": 0, "focus": "kid@test.com"}, headers=analyst).json()
        by_id = {n["id"]: n for n in chain["nodes"]}
        assert chain["focus_id"] == "person:kid@test.com"
        assert {"person:admin@test.com", "person:analyst@test.com", "person:kid@test.com"} <= by_id.keys()
        assert "person:petra@test.com" not in by_id
        assert by_id["person:kid@test.com"]["name"] == "Kíd Report"
        assert [by_id[i]["level"] for i in ("person:admin@test.com", "person:kid@test.com")] == [0, 2]

        peers = client.get(url, params={"depth": 0, "focus": "analyst@test.com"}, headers=analyst).json()
        assert {"person:petra@test.com", "person:kid@test.com"} <= {n["id"] for n in peers["nodes"]}

        branch = client.get(url, params={"root": "person:admin@test.com", "depth": 1}, headers=analyst).json()
        assert [n["id"] for n in branch["nodes"]] == [
            "person:admin@test.com",
            "person:analyst@test.com",
            "person:petra@test.com",
        ]
        assert branch["nodes"][1]["title"] == "Controller"

        loner = _auth(create_access_token("loner1", "loner@test.com"))
        outside = client.get(url, params={"depth": 0, "focus": "loner@test.com"}, headers=loner).json()
        assert (outside["viewer_outside_directory"], outside["focus_id"]) == (True, None)
        assert outside["root_ids"] == top["root_ids"]

        missing = client.get(url, params={"focus": "nobody@test.com"}, headers=analyst)
        assert (missing.status_code, missing.json()["detail"]["param"]) == (404, "focus")
        outside = client.get(url, params={"root": "petra@test.com", "focus": "kid@test.com"}, headers=analyst)
        assert outside.status_code == 422

        found = client.get("/api/directory/people", params={"q": "kid report"}, headers=analyst).json()
        assert [(row["key"], row["name"]) for row in found["data"]] == [("kid@test.com", "Kíd Report")]

    def test_an_empty_directory_answers_no_nodes(self, tmp_path, monkeypatch, pg_engine):
        from src.repositories import users_repo

        client, admin_token = _client(tmp_path, monkeypatch, pg_engine)
        users_repo().create(id="loner1", email="loner@test.com", name="Loner")
        analyst = _auth(create_access_token("analyst1", "analyst@test.com"))
        body = client.get("/api/directory/reporting-lines", params={"depth": 0}, headers=analyst).json()
        assert (body["nodes"], body["directory_empty"], body["roots_total"]) == ([], True, 0)
        assert body["outside_directory_count"] >= 1

    def test_a_name_correction_names_a_person_without_an_account(self, tmp_path, monkeypatch, pg_engine):
        client, admin_token = _client(tmp_path, monkeypatch, pg_engine)
        assert (
            _import(client, admin_token, [{"email": "temp@test.com", "name": "Tmp", "title": "Contractor"}]).status_code
            == 200
        )
        analyst = _auth(create_access_token("analyst1", "analyst@test.com"))
        report = client.post(
            "/api/directory/corrections",
            json={"about_email": "temp@test.com", "field": "name", "proposed": "Tereza Malá"},
            headers=analyst,
        ).json()
        assert (report["current"], report["about"]["name"]) == ("Tmp", "Tmp")
        r = client.post(
            f"/api/admin/directory/corrections/{report['id']}/decide",
            json={"decision": "apply"},
            headers=_auth(admin_token),
        )
        assert r.status_code == 200, r.text
        assert (
            _import(client, admin_token, [{"email": "temp@test.com", "name": "Tmp", "title": "Lead"}]).status_code
            == 200
        )
        card = client.get("/api/directory/person", params={"email": "temp@test.com"}, headers=analyst).json()
        assert (card["name"], card["title"], card["field_sources"]["name"]) == ("Tereza Malá", "Lead", "admin")

        from src.repositories import users_repo

        users_repo().create(id="named1", email="named@test.com", name="Named")
        refused = client.post(
            "/api/directory/corrections",
            json={"about_email": "named@test.com", "field": "name", "proposed": "Someone Else"},
            headers=analyst,
        )
        assert (refused.status_code, refused.json()["detail"]["error"]) == (409, "correction_name_from_account")


class TestAgentPlace:
    def _world(self, tmp_path, monkeypatch, pg_engine):
        import sqlalchemy as sa

        from app import switches
        from src.chief_of_staff.provisioning import SWITCH
        from src.db_pg import get_engine
        from src.repositories import agents_repo, resource_grants_repo, user_group_members_repo, users_repo

        client, admin_token = _client(tmp_path, monkeypatch, pg_engine)
        monkeypatch.setenv("AGNES_CHAT_ENABLED", "true")
        real = switches.switch_value
        flags = {
            name: True
            for name in (
                "autonomous_agent",
                "agent_conversations",
                "agent_topics",
                "agent_job_durable_runs",
                "agent_chat_setup",
                SWITCH,
            )
        }
        monkeypatch.setattr(switches, "switch_value", lambda name: flags[name] if name in flags else real(name))
        users_repo().create(id="petra1", email="petra@test.com", name="Petra")
        users_repo().create(id="gone1", email="gone@test.com", name="Gone")
        with get_engine().begin() as conn:
            conn.execute(sa.text("UPDATE users SET active = false, deactivated_at = now() WHERE id = 'gone1'"))
            everyone = conn.execute(sa.text("SELECT id FROM user_groups WHERE name = 'Everyone'")).scalar()
        for uid in ("analyst1", "admin1", "petra1"):
            with contextlib.suppress(Exception):
                user_group_members_repo().add_member(uid, everyone, source="system_seed")
        with contextlib.suppress(Exception):
            resource_grants_repo().create(everyone, "chat", "chat", assigned_by="test")
        ids = {}
        for key, owner in (("A", "analyst1"), ("B", "analyst1"), ("C", "analyst1"), ("X", "admin1")):
            ids[key] = str(uuid.uuid4())
            agents_repo().create(
                id=ids[key], owner_user_id=owner, name=f"Agent {key}", slug=f"agent-{key.lower()}", status="ready"
            )
        imported = client.put(
            "/api/admin/directory/sources/hr",
            json={
                "generated_at": "2026-11-07T08:00:00Z",
                "rows": [
                    {
                        "email": "analyst@test.com",
                        "unit_path": ["Finance", "Controlling"],
                        "manager_email": "admin@test.com",
                    },
                    {"email": "petra@test.com", "unit_path": ["Finance", "Controlling", "Audit"]},
                    {"email": "admin@test.com", "unit_path": ["Finance"]},
                    {"email": "gone@test.com", "unit_path": ["Sales"]},
                ],
            },
            headers=_auth(admin_token),
        )
        assert imported.status_code == 200, imported.text
        return SimpleNamespace(
            client=client, ids=ids, owner=create_access_token("analyst1", "analyst@test.com"), admin=admin_token
        )

    def _change(self, world, agent_key, patch):
        from app.api.broker import _mint_identity_jwt
        from tests.db_pg.test_agent_schedule_proposals_pg import _live_turn

        session = _live_turn(
            SimpleNamespace(agent_id=world.ids[agent_key]), email="analyst@test.com", user_id="analyst1"
        )
        return world.client.post(
            SETTINGS,
            json={"agent_id": world.ids[agent_key], "patch": patch},
            headers=_auth(_mint_identity_jwt(session.id)),
        )

    def _refused(self, response, code, reason=None):
        assert response.status_code == 400, response.text
        detail = response.json()["detail"]
        assert detail["error"] == code
        assert detail["code"] == code
        assert detail["message"]
        assert detail.get("reason") == reason

    def test_place_is_validated_applied_shown_and_undone(self, tmp_path, monkeypatch, pg_engine):
        from src.repositories import agent_questions_repo

        world = self._world(tmp_path, monkeypatch, pg_engine)
        ids = world.ids

        under = self._change(world, "B", {"parent_agent_id": ids["A"]})
        assert under.status_code == 201, under.text
        assert under.json()["status"] == "applied"
        assert under.json()["changes"][0]["after"] == "Agent A"

        self._refused(self._change(world, "A", {"parent_agent_id": ids["B"]}), "agent_parent_invalid", "parent_cycle")
        self._refused(
            self._change(world, "B", {"parent_agent_id": ids["X"]}), "agent_parent_invalid", "parent_other_owner"
        )
        self._refused(
            self._change(world, "B", {"unit_path": ["Finance", "Controlling", "Audit"]}), "agent_unit_follows_parent"
        )
        self._refused(self._change(world, "A", {"unit_path": ["Finance", "Nowhere"]}), "agent_unit_unknown")
        self._refused(self._change(world, "A", {"backup_user_id": "gone1"}), "agent_backup_invalid", "backup_inactive")

        self._refused(self._change(world, "A", {"unit_path": ["Finance"]}), "agent_unit_outside_owner_unit")
        self._refused(
            self._change(world, "C", {"unit_path": ["Sales"], "leads_unit": "Desk"}), "agent_unit_outside_owner_unit"
        )
        admin_x = world.client.put(
            f"/api/v1/agents/{ids['X']}", json={"unit_path": ["Sales"]}, headers=_auth(world.admin)
        )
        assert admin_x.status_code == 200, admin_x.text

        unit = self._change(world, "A", {"unit_path": ["Finance", "Controlling", "Audit"]})
        assert unit.status_code == 201 and unit.json()["status"] == "applied", unit.text
        backup = self._change(world, "A", {"backup_user_id": "petra1"})
        assert backup.status_code == 201 and backup.json()["status"] == "applied", backup.text

        child = world.client.get(f"/api/v1/agents/{ids['B']}", headers=_auth(world.owner)).json()["accountability"]
        assert child["parent"]["id"] == ids["A"]
        assert (child["unit_path"], child["unit_source"]) == (["Finance", "Controlling", "Audit"], "parent")
        assert [step["role"] for step in child["escalation"]] == ["owner", "manager"]
        parent = world.client.get(f"/api/v1/agents/{ids['A']}", headers=_auth(world.owner)).json()["accountability"]
        assert parent["backup"]["user_id"] == "petra1"
        assert [c["id"] for c in parent["children"]] == [ids["B"]]
        index = world.client.get("/api/v1/agents/index", headers=_auth(world.owner)).json()["agents"]
        assert {r["id"]: r["accountability"]["unit_source"] for r in index}[ids["C"]] == "owner"

        undone = world.client.post(f"{SETTINGS}/{backup.json()['id']}/undo", headers=_auth(world.owner))
        assert undone.status_code == 200 and undone.json()["status"] == "undone", undone.text
        assert agent_questions_repo().backups_for([ids["A"]]) == {}
        assert (
            world.client.get(f"/api/v1/agents/{ids['A']}", headers=_auth(world.owner)).json()["accountability"][
                "backup"
            ]
            is None
        )
        import sqlalchemy as sa

        from src.db_pg import get_engine

        with get_engine().connect() as conn:
            kept = conn.execute(
                sa.text("SELECT count(*) FROM agent_contacts WHERE agent_id = :a AND user_id = 'petra1'"),
                {"a": ids["A"]},
            ).scalar()
        assert kept == 0

        agent_c = f"/api/v1/agents/{ids['C']}"
        put = world.client.put(
            agent_c, json={"unit_path": ["Finance", "Controlling", "Audit"]}, headers=_auth(world.owner)
        )
        assert put.status_code == 200, put.text
        assert put.json()["accountability"]["unit_source"] == "agent"
        shown = world.client.get(agent_c, headers=_auth(world.owner)).json()["accountability"]
        assert (shown["unit_path"], shown["unit_source"]) == (["Finance", "Controlling", "Audit"], "agent")
        foreign = world.client.put(agent_c, json={"unit_path": None}, headers=_auth(world.admin))
        assert foreign.status_code == 403, foreign.text
        back = world.client.put(agent_c, json={"unit_path": None}, headers=_auth(world.owner))
        assert back.status_code == 200, back.text
        assert (back.json()["accountability"]["unit_path"], back.json()["accountability"]["unit_source"]) == (
            ["Finance", "Controlling"],
            "owner",
        )

        led = world.client.put(f"/api/v1/agents/{ids['A']}", json={"leads_unit": "Bots"}, headers=_auth(world.owner))
        assert led.status_code == 200, led.text
        echo = world.client.put(f"/api/v1/agents/{ids['A']}", json={"leads_unit": "audit"}, headers=_auth(world.owner))
        self._refused(echo, "agent_unit_name_invalid", "same_as_parent_unit")

        def lead_seen_by(token):
            pending = list(world.client.get("/api/directory/units", headers=_auth(token)).json()["units"])
            while pending:
                node = pending.pop()
                if node.get("kind") == "agent_led" and node["name"] == "Bots":
                    return node["lead"]
                pending.extend(node["children"])
            return "missing"

        assert lead_seen_by(world.owner) == {"id": ids["A"], "name": "Agent A"}
        assert lead_seen_by(world.admin) == {"id": ids["A"], "name": "Agent A"}
        assert lead_seen_by(create_access_token("petra1", "petra@test.com")) == "missing"

        flat = world.client.put(
            "/api/admin/directory/sources/hr",
            json={
                "generated_at": "2026-11-08T08:00:00Z",
                "rows": [
                    {"email": "analyst@test.com", "unit": "Controlling"},
                    {"email": "petra@test.com", "unit_path": ["Finance", "Controlling", "Audit"]},
                ],
            },
            headers=_auth(world.admin),
        )
        assert flat.status_code == 200, flat.text
        placed = world.client.put(agent_c, json={"unit_path": ["Finance", "Controlling"]}, headers=_auth(world.owner))
        assert placed.status_code == 200, placed.text
        owners = world.client.put(agent_c, json={"unit_path": None}, headers=_auth(world.owner))
        assert owners.json()["accountability"]["unit_path"] == ["Finance", "Controlling"]

        from src.repositories import resource_grants_repo

        with get_engine().connect() as conn:
            everyone = conn.execute(sa.text("SELECT id FROM user_groups WHERE name = 'Everyone'")).scalar()
        resource_grants_repo().create(everyone, "agent", ids["B"], assigned_by="test")
        petra = create_access_token("petra1", "petra@test.com")
        shared = world.client.get(f"/api/v1/agents/{ids['B']}", headers=_auth(petra)).json()
        own = world.client.get(f"/api/v1/agents/{ids['B']}", headers=_auth(world.owner)).json()
        assert (shared["parent_agent_id"], own["parent_agent_id"]) == (None, ids["A"])

        def agent_keys(token, q):
            params = {"q": q, "include_agents": "true"}
            rows = world.client.get("/api/directory/people", params=params, headers=_auth(token)).json()["data"]
            return [r["key"] for r in rows if r["kind"] == "agent"], [r["key"] for r in rows if r["kind"] == "person"]

        def tree_ids(token):
            params = {"depth": 5, "include_agents": "true"}
            nodes = world.client.get("/api/directory/reporting-lines", params=params, headers=_auth(token)).json()
            return {n["id"] for n in nodes["nodes"]}

        assert agent_keys(petra, "Agent") == ([], [])
        assert agent_keys(petra, "Bots") == ([], [])
        assert f"agent:{ids['B']}" not in tree_ids(petra)
        assert ids["B"] in agent_keys(world.owner, "Agent")[0]
        assert agent_keys(world.owner, "Bots")[1] == ["analyst@test.com"]
        assert f"agent:{ids['B']}" in tree_ids(world.owner)

        from src.repositories import agents_repo, user_group_members_repo, users_repo

        users_repo().create(id="nobody1", email="nobody@test.com", name="Nobody")
        user_group_members_repo().add_member("nobody1", everyone, source="system_seed")
        agents_repo().create(id="ag_nobody", owner_user_id="nobody1", name="Stray", slug="stray", status="ready")
        nobody = create_access_token("nobody1", "nobody@test.com")
        stray = world.client.put("/api/v1/agents/ag_nobody", json={"leads_unit": "Nowhere"}, headers=_auth(nobody))
        self._refused(stray, "agent_unit_lead_invalid", "owner_without_unit")

    def test_a_transfer_keeps_the_agents_under_it_in_the_unit_they_were_in(self, tmp_path, monkeypatch, pg_engine):
        from src.repositories import agent_place_repo, agents_repo

        world = self._world(tmp_path, monkeypatch, pg_engine)
        ids = world.ids
        ids["D"] = str(uuid.uuid4())
        agents_repo().create(id=ids["D"], owner_user_id="analyst1", name="Agent D", slug="agent-d", status="ready")
        audit = ["Finance", "Controlling", "Audit"]
        for key, patch in (
            ("A", {"unit_path": audit, "leads_unit": "Refunds desk"}),
            ("B", {"parent_agent_id": ids["A"]}),
            ("C", {"unit_path": audit}),
            ("D", {"parent_agent_id": ids["C"]}),
        ):
            done = self._change(world, key, patch)
            assert done.status_code == 201 and done.json()["status"] == "applied", done.text

        def place(key):
            shown = world.client.get(f"/api/v1/agents/{ids[key]}", headers=_auth(world.owner)).json()
            return shown["accountability"]["unit_path"], shown["accountability"]["unit_source"]

        assert place("B") == ([*audit, "Refunds desk"], "agent_led")
        assert place("D") == (audit, "parent")
        assert agent_place_repo().places([ids["B"], ids["D"]]) == {
            ids["B"]: {"parent_agent_id": ids["A"], "unit_path": None},
            ids["D"]: {"parent_agent_id": ids["C"], "unit_path": None},
        }
        for key in ("A", "C"):
            moved = world.client.post(
                f"/api/admin/agents/{ids[key]}/transfer-ownership",
                json={"new_owner_user_id": "petra1"},
                headers=_auth(world.admin),
            )
            assert moved.status_code == 200, moved.text
        assert (place("B"), place("D")) == ((audit, "agent"), (audit, "agent"))
        assert agents_repo().get_by_id(ids["B"])["owner_user_id"] == "analyst1"

    def test_a_transfer_reads_the_units_under_it_after_a_placement_change_committed_meanwhile(
        self, tmp_path, monkeypatch, pg_engine
    ):
        from src import agents_managed
        from src.repositories import agent_place_repo

        world = self._world(tmp_path, monkeypatch, pg_engine)
        ids = world.ids
        audit, controlling = ["Finance", "Controlling", "Audit"], ["Finance", "Controlling"]
        for key, patch in (("A", {"unit_path": audit}), ("B", {"parent_agent_id": ids["A"]})):
            done = self._change(world, key, patch)
            assert done.status_code == 201 and done.json()["status"] == "applied", done.text
        real = agents_managed.assert_unmanaged

        def moved_meanwhile(agent_id):
            agent_place_repo().set_place(ids["A"], parent_agent_id=None, unit_path=controlling, owner_id="analyst1")
            real(agent_id)

        monkeypatch.setattr(agents_managed, "assert_unmanaged", moved_meanwhile)
        moved = world.client.post(
            f"/api/admin/agents/{ids['A']}/transfer-ownership",
            json={"new_owner_user_id": "petra1"},
            headers=_auth(world.admin),
        )
        assert moved.status_code == 200, moved.text
        assert agent_place_repo().places([ids["B"]])[ids["B"]] == {"parent_agent_id": None, "unit_path": controlling}

    def test_place_keys_are_refused_while_people_is_off(self, tmp_path, monkeypatch, pg_engine):
        world = self._world(tmp_path, monkeypatch, pg_engine)
        _set_people_switch(tmp_path, False)
        off = self._change(world, "B", {"parent_agent_id": world.ids["A"]})
        assert off.status_code == 409 and off.json()["detail"]["error"] == "people_disabled"
        shown = world.client.get(f"/api/v1/agents/{world.ids['A']}", headers=_auth(world.owner)).json()
        assert "accountability" not in shown

    def test_confirming_a_parent_proposal_refuses_when_the_unit_changed_or_people_is_off(
        self, tmp_path, monkeypatch, pg_engine
    ):
        from datetime import UTC, datetime, timedelta

        from src.repositories import agent_place_repo, agent_settings_changes_repo

        world = self._world(tmp_path, monkeypatch, pg_engine)
        ids = world.ids

        def propose() -> str:
            row = agent_settings_changes_repo().create(
                max_pending=None,
                id=str(uuid.uuid4()),
                agent_id=ids["B"],
                owner_user_id="analyst1",
                session_id=None,
                status="pending",
                origin="agent",
                critical=False,
                patch={"values": {"parent_agent_id": ids["A"]}},
                before={"parent_agent_id": None},
                expires_at=datetime.now(UTC) + timedelta(days=1),
            )
            return row["id"]

        stale = propose()
        agent_place_repo().set_place(ids["B"], parent_agent_id=None, unit_path=["Finance", "Controlling", "Audit"])
        refused = world.client.post(f"{SETTINGS}/{stale}/confirm", headers=_auth(world.owner))
        assert (refused.status_code, refused.json()["detail"]["code"]) == (409, "changed_since")
        assert agent_place_repo().places([ids["B"]])[ids["B"]]["unit_path"] == ["Finance", "Controlling", "Audit"]

        agent_place_repo().set_place(ids["B"], parent_agent_id=None, unit_path=None)
        off = propose()
        _set_people_switch(tmp_path, False)
        blocked = world.client.post(f"{SETTINGS}/{off}/confirm", headers=_auth(world.owner))
        assert blocked.status_code == 409 and blocked.json()["detail"]["code"] == "people_disabled"


class TestHelpRecords:
    @pytest.fixture
    def world(self, tmp_path, monkeypatch, pg_engine):
        from src.repositories import agents_repo, users_repo

        client, _admin_token = build_seeded_client("pg", tmp_path, monkeypatch, pg_engine)
        _set_people_switch(tmp_path, True)
        users_repo().create(id="owner1", email="owner@test.com", name="Olga Owner")
        users_repo().create(id="third1", email="third@test.com", name="Third Person")
        agents_repo().create(
            id="agent1", owner_user_id="owner1", name="Payout checker", slug="payout-checker", status="ready"
        )
        return client

    def _as_agent(self, client, *, session_id: str, driver: str | None, driver_email: str | None):
        from app.auth.dependencies import get_current_user
        from app.auth.session_principal import AgentPrincipal

        principal = AgentPrincipal(
            session_id=session_id,
            agent_id="agent1",
            owner_user_id="owner1",
            owner_email="owner@test.com",
            intersection={},
            caller_user_id=driver,
            caller_email=driver_email,
        )
        client.app.dependency_overrides[get_current_user] = lambda: principal

    def _post(self, client, what: str, *, session_id: str, driver: str | None = "analyst1"):
        from app.auth.dependencies import get_current_user

        self._as_agent(client, session_id=session_id, driver=driver, driver_email="analyst@test.com")
        try:
            return client.post(HELP, json={"what": what})
        finally:
            client.app.dependency_overrides.pop(get_current_user, None)

    def test_only_an_agent_session_records_help_and_never_for_its_owner(self, world):
        from src.repositories import help_records_repo

        client = world
        analyst = create_access_token("analyst1", "analyst@test.com")
        refused = client.post(HELP, json={"what": "Reconciled the March Stripe payouts"}, headers=_auth(analyst))
        assert refused.status_code == 403 and refused.json()["detail"]["error"] == "help_agent_required"

        made = self._post(client, "  Reconciled the March Stripe payouts ", session_id="s1")
        assert made.status_code == 201, made.text
        body = made.json()
        assert (body["helper"]["user_id"], body["helped"]["user_id"]) == ("owner1", "analyst1")
        assert (body["state"], body["what"], body["you_are"]) == (
            "recorded",
            "Reconciled the March Stripe payouts",
            "helped",
        )
        inbox = client.get("/api/notifications", params={"section": "needs_you"}, headers=_auth(analyst)).json()
        assert [i["target_id"] for i in inbox["items"] if i["kind"] == "help_record"] == [body["id"]]

        own = self._post(client, "Did my own chores", session_id="s2", driver="owner1")
        assert own.status_code == 409 and own.json()["detail"]["error"] == "help_self"

        for n in range(2):
            assert self._post(client, f"Second job {n}", session_id="s1").status_code == 201
        limited = self._post(client, "One too many", session_id="s1")
        assert limited.status_code == 429
        assert limited.json()["detail"]["error"] == "help_rate_limited"
        assert limited.json()["detail"]["scope"] == "session"
        assert help_records_repo().list_for("analyst1", as_="helped", state=None, limit=50, offset=0)[1] == 3

    def test_a_shared_agent_run_reads_none_of_its_drivers_private_records_A8(self, world):
        from app.auth.dependencies import get_current_user

        client = world
        assert self._post(client, "Reconciled the March Stripe payouts", session_id="s1").status_code == 201
        reads = (HELP, "/api/directory/me/capabilities", "/api/v1/capability-evidence/no-such-key")
        try:
            self._as_agent(client, session_id="s1", driver="analyst1", driver_email="analyst@test.com")
            shared = [client.get(path) for path in reads]
            found = client.get("/api/directory/capabilities")
            self._as_agent(client, session_id="s2", driver="owner1", driver_email="owner@test.com")
            own = [client.get(path) for path in reads]
        finally:
            client.app.dependency_overrides.pop(get_current_user, None)
        assert [(r.status_code, r.json().get("detail", {}).get("code")) for r in shared] == [
            (403, "person_credential_required")
        ] * 3
        assert found.status_code == 200, found.text
        assert [r.status_code for r in own] == [200, 200, 404]
        assert own[0].json()["data"][0]["you_are"] == "helper"

    def test_the_helped_person_confirms_the_owner_hides_and_nobody_else_sees_it(self, world):
        from src.repositories import help_records_repo, notifications_inbox_repo

        client = world
        analyst = create_access_token("analyst1", "analyst@test.com")
        owner = create_access_token("owner1", "owner@test.com")
        third = create_access_token("third1", "third@test.com")
        record_id = self._post(client, "Reconciled the March Stripe payouts", session_id="s1").json()["id"]

        forbidden = client.post(f"{HELP}/{record_id}/decide", json={"decision": "confirm"}, headers=_auth(owner))
        assert forbidden.status_code == 403 and forbidden.json()["detail"]["error"] == "help_decide_forbidden"
        stranger = client.post(f"{HELP}/{record_id}/decide", json={"decision": "hide"}, headers=_auth(third))
        assert stranger.status_code == 404

        confirmed = client.post(f"{HELP}/{record_id}/decide", json={"decision": "confirm"}, headers=_auth(analyst))
        assert confirmed.status_code == 200 and confirmed.json()["state"] == "confirmed"
        [item] = [
            row
            for row in notifications_inbox_repo().list_for_user("analyst1", limit=100)
            if row["kind"] == "help_record"
        ]
        assert item["resolved_at"] is not None
        since = datetime.now(UTC) - timedelta(days=90)
        assert help_records_repo().helped_counts(["owner1"], since) == {"owner1": 1}
        again = client.post(f"{HELP}/{record_id}/decide", json={"decision": "decline"}, headers=_auth(analyst))
        assert again.status_code == 409 and again.json()["detail"]["error"] == "help_record_decided"

        assert client.get(HELP, headers=_auth(third)).json() == {
            "data": [],
            "has_more": False,
            "next_cursor": None,
            "total": 0,
        }
        mine = client.get(HELP, params={"as": "helper"}, headers=_auth(owner)).json()
        assert [(i["id"], i["you_are"]) for i in mine["data"]] == [(record_id, "helper")]

        hidden = client.post(f"{HELP}/{record_id}/decide", json={"decision": "hide"}, headers=_auth(owner))
        assert hidden.status_code == 200 and hidden.json()["state"] == "hidden"


class TestCorrectionsAndOrphans:
    def test_a_manager_confirms_a_report_about_their_team_before_the_admin_decides(
        self, tmp_path, monkeypatch, pg_engine
    ):
        from src.repositories import notifications_inbox_repo, users_repo

        client, admin_token = build_seeded_client("pg", tmp_path, monkeypatch, pg_engine)
        _set_people_switches(tmp_path)
        users = users_repo()
        users.create(id="bob1", email="bob@test.com", name="Bob")
        users.create(id="carol1", email="carol@test.com", name="Carol")
        rows = [
            {"email": "analyst@test.com", "unit": "Data", "manager_email": "bob@test.com", "title": "Analyst"},
            {"email": "bob@test.com", "unit": "Data", "title": "Lead"},
        ]
        assert _import(client, admin_token, rows).status_code == 200
        carol = create_access_token("carol1", "carol@test.com")
        bob = create_access_token("bob1", "bob@test.com")
        report = client.post(
            "/api/directory/corrections",
            json={
                "about_email": "analyst@test.com",
                "field": "title",
                "proposed": "Senior Analyst",
                "note": "for admins only",
            },
            headers=_auth(carol),
        ).json()
        assert report["confirmed_by"] is None

        offered = [
            n for n in notifications_inbox_repo().list_for_user("bob1") if n["kind"] == "directory_correction_confirm"
        ]
        assert [n["target_id"] for n in offered] == [report["id"]]

        url = f"/api/directory/corrections/{report['id']}/confirm"
        refused = client.post(url, headers=_auth(carol))
        assert (refused.status_code, refused.json()["detail"]["error"]) == (403, "correction_confirm_not_manager")

        own = client.post(
            "/api/directory/corrections",
            json={"about_email": "analyst@test.com", "field": "unit", "proposed": "Ops"},
            headers=_auth(bob),
        ).json()
        own_confirm = client.post(f"/api/directory/corrections/{own['id']}/confirm", headers=_auth(bob))
        assert (own_confirm.status_code, own_confirm.json()["detail"]["error"]) == (
            403,
            "correction_confirm_own_report",
        )

        confirmed = client.post(url, headers=_auth(bob))
        assert confirmed.status_code == 200, confirmed.text
        assert confirmed.json()["confirmed_by"]["email"] == "bob@test.com"
        assert confirmed.json()["note"] is None
        again = client.post(url, headers=_auth(bob))
        assert (again.status_code, again.json()["confirmed_at"]) == (200, confirmed.json()["confirmed_at"])

        listed = client.get("/api/admin/directory/corrections", headers=_auth(admin_token)).json()
        assert next(i for i in listed["data"] if i["id"] == report["id"])["confirmed_by"]["email"] == "bob@test.com"

        decided = client.post(
            f"/api/admin/directory/corrections/{report['id']}/decide",
            json={"decision": "apply"},
            headers=_auth(admin_token),
        )
        assert decided.status_code == 200 and decided.json()["confirmed_by"]["email"] == "bob@test.com"
        late = client.post(url, headers=_auth(bob))
        assert (late.status_code, late.json()["detail"]["error"]) == (409, "directory_correction_decided")

    def test_a_manager_known_by_a_linked_account_with_another_email_can_confirm(self, tmp_path, monkeypatch, pg_engine):
        from src.repositories import directory_repo, notifications_inbox_repo, users_repo

        client, admin_token = build_seeded_client("pg", tmp_path, monkeypatch, pg_engine)
        _set_people_switches(tmp_path)
        users = users_repo()
        users.create(id="lead1", email="lead@test.com", name="Lead")
        users.create(id="carol1", email="carol@test.com", name="Carol")
        rows = [{"email": "analyst@test.com", "unit": "Data", "manager_email": "lead@hr.test", "title": "Analyst"}]
        assert _import(client, admin_token, rows).status_code == 200
        person_id = directory_repo().ensure_person("lead@hr.test")
        assert directory_repo().link_account(person_id, "lead1") == "linked"
        report = client.post(
            "/api/directory/corrections",
            json={"about_email": "analyst@test.com", "field": "title", "proposed": "Senior Analyst"},
            headers=_auth(create_access_token("carol1", "carol@test.com")),
        ).json()
        offered = [
            n for n in notifications_inbox_repo().list_for_user("lead1") if n["kind"] == "directory_correction_confirm"
        ]
        assert [n["target_id"] for n in offered] == [report["id"]]
        confirmed = client.post(
            f"/api/directory/corrections/{report['id']}/confirm",
            headers=_auth(create_access_token("lead1", "lead@test.com")),
        )
        assert confirmed.status_code == 200, confirmed.text

    def test_an_applied_correction_survives_a_reimport_and_reaches_the_reporter(self, tmp_path, monkeypatch, pg_engine):
        from src.repositories import directory_repo, notifications_inbox_repo, users_repo

        client, admin_token = build_seeded_client("pg", tmp_path, monkeypatch, pg_engine)
        _set_people_switches(tmp_path)
        users = users_repo()
        users.create(id="bob1", email="bob@test.com", name="Bob")
        users.create(id="carol1", email="carol@test.com", name="Carol")
        users.create(id="dan1", email="dan@test.com", name="Dan")
        hr_rows = [
            {"email": "analyst@test.com", "unit": "Data", "manager_email": "bob@test.com", "title": "Analyst"},
            {"email": "dan@test.com", "unit": "Data", "title": "Engineer"},
        ]
        assert _import(client, admin_token, hr_rows).status_code == 200
        assert directory_repo().unit_path_exists(["Data"])
        assert _import(client, admin_token, hr_rows, source="admin").json()["detail"]["error"] == (
            "directory_source_reserved"
        )

        ann = create_access_token("analyst1", "analyst@test.com")
        r = client.post(
            "/api/directory/corrections",
            json={"about_email": "Analyst@test.com", "field": "manager", "proposed": " carol@test.com "},
            headers=_auth(ann),
        )
        assert r.status_code == 201, r.text
        report = r.json()
        assert (report["current"], report["current_source"], report["proposed"]) == (
            "bob@test.com",
            "hr",
            "carol@test.com",
        )
        for i in range(9):
            extra = {"about_email": "dan@test.com", "field": "title", "proposed": f"Lead {i}"}
            assert client.post("/api/directory/corrections", json=extra, headers=_auth(ann)).status_code == 201
        extra = {"about_email": "dan@test.com", "field": "title", "proposed": "Lead 9"}
        r = client.post("/api/directory/corrections", json=extra, headers=_auth(ann))
        assert r.status_code == 429
        assert r.json()["detail"]["error"] == "correction_rate_limited"

        listed = client.get("/api/admin/directory/corrections", headers=_auth(admin_token)).json()
        assert listed["open_count"] == 10
        mine = next(i for i in listed["data"] if i["id"] == report["id"])
        assert (mine["current"], mine["current_source"]) == ("bob@test.com", "hr")

        r = client.post(
            f"/api/admin/directory/corrections/{report['id']}/decide",
            json={"decision": "apply"},
            headers=_auth(admin_token),
        )
        assert r.status_code == 200, r.text
        assert r.json()["state"] == "applied"
        card = client.get("/api/directory/person", params={"email": "analyst@test.com"}, headers=_auth(ann)).json()
        assert (card["manager_email"], card["title"]) == ("carol@test.com", "Analyst")
        assert card["field_sources"] == {"unit": "hr", "manager_email": "admin", "title": "hr", "name": "account"}
        again = client.post(
            f"/api/admin/directory/corrections/{report['id']}/decide",
            json={"decision": "decline"},
            headers=_auth(admin_token),
        )
        assert again.json()["detail"]["error"] == "directory_correction_decided"

        hr_rows[0] = {"email": "analyst@test.com", "unit": "Sales", "manager_email": "bob@test.com", "title": "Lead"}
        hr_rows[1] = {"email": "dan@test.com", "unit": "Data", "title": "Staff Engineer"}
        assert _import(client, admin_token, hr_rows).status_code == 200
        card = client.get("/api/directory/person", params={"email": "analyst@test.com"}, headers=_auth(ann)).json()
        assert (card["manager_email"], card["unit"], card["title"]) == ("carol@test.com", "Sales", "Lead")
        dan = client.get("/api/directory/person", params={"email": "dan@test.com"}, headers=_auth(ann)).json()
        assert (dan["title"], dan["source"]) == ("Staff Engineer", "hr")

        assert _import(client, admin_token, hr_rows[1:]).status_code == 200
        card = client.get("/api/directory/person", params={"email": "analyst@test.com"}, headers=_auth(ann)).json()
        assert (card["in_directory"], card["manager_email"]) == (True, "carol@test.com")

        kinds = [n["kind"] for n in notifications_inbox_repo().list_for_user("analyst1")]
        assert "directory_correction_decided" in kinds

        bob = create_access_token("bob1", "bob@test.com")
        other = client.post(
            "/api/directory/corrections",
            json={"about_email": "dan@test.com", "field": "other", "proposed": "Works part time"},
            headers=_auth(bob),
        ).json()
        r = client.post(
            f"/api/admin/directory/corrections/{other['id']}/decide",
            json={"decision": "apply"},
            headers=_auth(admin_token),
        )
        assert r.status_code == 409
        assert r.json()["detail"]["error"] == "correction_not_applicable"

    def test_a_repeated_report_returns_the_open_one_and_a_manager_must_be_an_email(
        self, tmp_path, monkeypatch, pg_engine
    ):
        from src.repositories import directory_corrections_repo, users_repo

        client, admin_token = build_seeded_client("pg", tmp_path, monkeypatch, pg_engine)
        _set_people_switches(tmp_path)
        users_repo().create(id="dan1", email="dan@test.com", name="Dan")
        assert _import(client, admin_token, [{"email": "dan@test.com", "unit": "Data"}]).status_code == 200
        ann = _auth(create_access_token("analyst1", "analyst@test.com"))
        body = {"about_email": "dan@test.com", "field": "title", "proposed": "Lead"}

        first = client.post("/api/directory/corrections", json=body, headers=ann)
        again = client.post("/api/directory/corrections", json=body, headers=ann)
        assert (first.status_code, again.status_code) == (201, 200)
        assert again.json()["id"] == first.json()["id"]
        assert directory_corrections_repo().list(None)[1] == 1

        other = client.post("/api/directory/corrections", json={**body, "proposed": "Staff"}, headers=ann)
        assert other.status_code == 201
        assert client.post("/api/directory/corrections", json=body, headers=_auth(admin_token)).status_code == 201

        bad = client.post(
            "/api/directory/corrections",
            json={"about_email": "dan@test.com", "field": "manager", "proposed": "not-an-email"},
            headers=ann,
        )
        assert (bad.status_code, bad.json()["detail"]["error"]) == (422, "correction_manager_not_email")
        assert bad.json()["detail"]["message"]
        assert directory_corrections_repo().list(None)[1] == 3

    def test_a_duplicate_open_report_is_refused_by_the_database_and_the_window_is_counted_in_the_write(
        self, tmp_path, monkeypatch, pg_engine
    ):
        import sqlalchemy as sa

        from src.repositories import directory_corrections_repo, users_repo

        build_seeded_client("pg", tmp_path, monkeypatch, pg_engine)
        users_repo().create(id="rep1", email="rep@test.com", name="Rep")
        repo = directory_corrections_repo()
        since = datetime.now(UTC) - timedelta(hours=24)
        row = {"reporter_user_id": "rep1", "about_email": "dan@test.com", "field": "title", "proposed": "Lead"}
        first = repo.submit(row, per_window=2, since=since)
        again = repo.submit(row, per_window=2, since=since)
        assert (first[0], again[0]) == ("created", "existing")
        assert again[1]["id"] == first[1]["id"]
        with pytest.raises(sa.exc.IntegrityError), pg_engine.begin() as conn:
            conn.execute(
                sa.text(
                    "INSERT INTO directory_corrections (id, reporter_user_id, about_email, field, proposed) "
                    "VALUES ('dup', 'rep1', 'dan@test.com', 'title', 'Lead')"
                )
            )
        assert repo.submit({**row, "proposed": "Staff"}, per_window=2, since=since)[0] == "created"
        assert repo.submit({**row, "proposed": "Chief"}, per_window=2, since=since)[0] == "rate_limited"

    def test_applying_a_manager_report_refuses_the_person_themselves_and_a_stranger(
        self, tmp_path, monkeypatch, pg_engine
    ):
        client, admin_token = build_seeded_client("pg", tmp_path, monkeypatch, pg_engine)
        _set_people_switches(tmp_path)
        assert _import(client, admin_token, [{"email": "dan@test.com", "unit": "Data"}]).status_code == 200
        ann = _auth(create_access_token("analyst1", "analyst@test.com"))
        for proposed, error in (
            ("Dan@test.com", "correction_manager_is_self"),
            ("ghost@test.com", "correction_manager_unknown"),
        ):
            report = client.post(
                "/api/directory/corrections",
                json={"about_email": "dan@test.com", "field": "manager", "proposed": proposed},
                headers=ann,
            ).json()
            refused = client.post(
                f"/api/admin/directory/corrections/{report['id']}/decide",
                json={"decision": "apply"},
                headers=_auth(admin_token),
            )
            assert (refused.status_code, refused.json()["detail"]["error"]) == (422, error)
            assert refused.json()["detail"]["message"]

    def test_every_refusal_carries_a_message(self, tmp_path, monkeypatch, pg_engine):
        client, admin_token = _client(tmp_path, monkeypatch, pg_engine)
        _seed_directory(client, admin_token)
        analyst = _auth(create_access_token("analyst1", "analyst@test.com"))
        admin = _auth(admin_token)
        refused = [
            client.get("/api/directory/person", params={"email": "nobody@test.com"}, headers=analyst),
            client.get("/api/directory/unit", params={"name": "Nowhere"}, headers=analyst),
            client.get("/api/directory/reporting-lines", params={"root": "person:nobody@test.com"}, headers=analyst),
            client.post(
                "/api/directory/corrections",
                json={"about_email": "nobody@test.com", "field": "title", "proposed": "x"},
                headers=analyst,
            ),
            client.post("/api/admin/directory/corrections/missing/decide", json={"decision": "apply"}, headers=admin),
        ]
        for r in refused:
            detail = r.json()["detail"]
            assert r.status_code in (404, 409, 422), r.text
            assert detail["error"] and detail["message"], detail

    def test_a_deactivated_owners_agent_is_listed_with_its_backup_and_the_owners_manager(
        self, tmp_path, monkeypatch, pg_engine
    ):
        from app.services.admin_dashboard import resolve_waiting_decisions
        from src.repositories import agent_questions_repo, agents_repo, users_repo

        client, admin_token = build_seeded_client("pg", tmp_path, monkeypatch, pg_engine)
        _set_people_switches(tmp_path)
        users = users_repo()
        users.create(id="olga1", email="olga@test.com", name="Olga")
        users.create(id="ben1", email="ben@test.com", name="Ben")
        users.create(id="carol1", email="carol@test.com", name="Carol")
        rows = [{"email": "olga@test.com", "unit": "Data", "manager_email": "carol@test.com"}]
        assert _import(client, admin_token, rows).status_code == 200
        agents_repo().create(id="ag-olga", owner_user_id="olga1", name="Olga's helper", slug="olgas-helper")
        agent_questions_repo().set_backup("ag-olga", "ben1", added_by_user_id="olga1", now=datetime.now(UTC))

        assert client.get("/api/admin/directory/orphans", headers=_auth(admin_token)).json()["data"] == []
        users.update("olga1", active=False, deactivated_at=datetime.now(UTC))

        items = client.get("/api/admin/directory/orphans", headers=_auth(admin_token)).json()["data"]
        assert [i["agent"]["id"] for i in items] == ["ag-olga"]
        assert [(c["role"], c["person"]["email"]) for c in items[0]["candidates"]] == [
            ("backup", "ben@test.com"),
            ("manager", "carol@test.com"),
        ]
        waiting = {s.key: s.signal.count for s in resolve_waiting_decisions() if s.signal is not None}
        assert waiting.get("orphaned_agents") == 1

        _set_people_switches(tmp_path, people=False)
        r = client.get("/api/admin/directory/orphans", headers=_auth(admin_token))
        assert r.status_code == 409
        assert r.json()["detail"]["error"] == "people_disabled"


class TestCapabilitiesSwitchAndHiddenGroups:
    def test_capabilities_gate_help_records_tools_and_helped_counts(self, tmp_path, monkeypatch, pg_engine):
        from app.api.mcp.foundation_tools import feature_hidden_tool_names

        client, admin_token = _client(tmp_path, monkeypatch, pg_engine)
        _seed_directory(client, admin_token)
        analyst = create_access_token("analyst1", "analyst@test.com")

        def helped() -> object:
            card = client.get("/api/directory/person", params={"email": "petra@test.com"}, headers=_auth(analyst))
            return card.json()["helped_count"]

        assert client.get(HELP, headers=_auth(analyst)).status_code == 200
        assert "record_help" not in feature_hidden_tool_names()
        assert helped() == 0

        _set_switches(tmp_path, people=False)
        off = client.get(HELP, headers=_auth(analyst))
        assert (off.status_code, off.json()["detail"]["error"]) == (409, "people_disabled")
        assert {"record_help", "help_records_list", "help_record_decide"} <= feature_hidden_tool_names()
        assert "directory_person" not in feature_hidden_tool_names()

        _set_switches(tmp_path, sections={"capabilities": {"help_counts": False}})
        assert client.get(HELP, headers=_auth(analyst)).status_code == 200
        assert helped() is None

    def test_hidden_groups_leave_people_out_and_a_transfer_detaches_the_agents_under_it(
        self, tmp_path, monkeypatch, pg_engine
    ):
        from app.auth.dependencies import get_current_user
        from app.auth.session_principal import AgentPrincipal
        from src.repositories import (
            agent_place_repo,
            agents_repo,
            resource_grants_repo,
            user_group_members_repo,
            user_groups_repo,
        )

        client, admin_token = _client(tmp_path, monkeypatch, pg_engine)
        _seed_directory(client, admin_token)
        guests = user_groups_repo().create(name="Guests", description="External guests", created_by="test")
        user_group_members_repo().add_member("petra1", guests["id"], source="admin", added_by="test")
        _set_switches(tmp_path, sections={"people": {"hidden_groups": ["Guests"]}})
        analyst = create_access_token("analyst1", "analyst@test.com")
        petra = create_access_token("petra1", "petra@test.com")

        listed = client.get("/api/directory/people", headers=_auth(analyst)).json()
        assert "petra@test.com" not in [row["key"] for row in listed["data"]]
        agents_repo().create(
            id="ag_petra", owner_user_id="petra1", name="Petra agent", slug="petra-agent", status="ready"
        )
        readers = user_groups_repo().create(name="Readers", description="Readers", created_by="test")
        user_group_members_repo().add_member("analyst1", readers["id"], source="admin", added_by="test")
        resource_grants_repo().create(readers["id"], "agent", "ag_petra", assigned_by="test")
        with_agents = client.get("/api/directory/people", params={"include_agents": "true"}, headers=_auth(analyst))
        assert "ag_petra" not in [row["key"] for row in with_agents.json()["data"]]
        units = client.get("/api/directory/units", headers=_auth(analyst)).json()["units"]
        assert units[0]["member_count"] == 2
        about = client.get("/api/directory/person", params={"email": "petra@test.com"}, headers=_auth(analyst))
        assert (about.status_code, about.json()["detail"]["error"]) == (404, "directory_person_not_found")
        own = client.get("/api/directory/person", headers=_auth(petra)).json()
        assert own["hidden_from_listing"] is True
        boss = client.get("/api/directory/person", params={"email": "admin@test.com"}, headers=_auth(analyst))
        assert [r["email"] for r in boss.json()["reports"]] == ["analyst@test.com"]
        finance = client.get("/api/directory/unit", params={"name": "Finance"}, headers=_auth(analyst)).json()
        assert (finance["member_count"], finance["sub_units"]) == (2, ["Controlling"])

        client.app.dependency_overrides[get_current_user] = lambda: AgentPrincipal(
            session_id="s-hidden",
            agent_id="ag-hidden",
            owner_user_id="analyst1",
            owner_email="analyst@test.com",
            intersection={},
        )
        try:
            by_agent = client.get("/api/directory/person", params={"email": "petra@test.com"})
        finally:
            client.app.dependency_overrides.pop(get_current_user, None)
        assert by_agent.status_code == 404

        parent, child = str(uuid.uuid4()), str(uuid.uuid4())
        for agent_id, name in ((parent, "Parent agent"), (child, "Child agent")):
            agents_repo().create(
                id=agent_id, owner_user_id="analyst1", name=name, slug=name.lower().replace(" ", "-"), status="ready"
            )
        agent_place_repo().set_place(child, parent_agent_id=parent, unit_path=["Finance", "Treasury"])
        moved = client.post(
            f"/api/admin/agents/{parent}/transfer-ownership",
            json={"new_owner_user_id": "petra1"},
            headers=_auth(admin_token),
        )
        assert moved.status_code == 200, moved.text
        assert moved.json()["detached_agents"] == [{"id": child, "name": "Child agent"}]
        assert agent_place_repo().places([child])[child] == {
            "parent_agent_id": None,
            "unit_path": ["Finance", "Treasury"],
        }
        assert agents_repo().get_by_id(child)["owner_user_id"] == "analyst1"
        assert moved.json()["detached_from"] is None

        leaf = str(uuid.uuid4())
        agents_repo().create(id=leaf, owner_user_id="analyst1", name="Leaf agent", slug="leaf-agent", status="ready")
        agent_place_repo().set_place(leaf, parent_agent_id=child, unit_path=["Finance"])
        moved_leaf = client.post(
            f"/api/admin/agents/{leaf}/transfer-ownership",
            json={"new_owner_user_id": "petra1"},
            headers=_auth(admin_token),
        )
        assert moved_leaf.status_code == 200, moved_leaf.text
        assert moved_leaf.json()["detached_from"] == {"id": child, "name": "Child agent"}
        assert agent_place_repo().places([leaf])[leaf] == {"parent_agent_id": None, "unit_path": None}

    def test_a_hidden_manager_and_a_hidden_persons_report_are_not_served_to_others(
        self, tmp_path, monkeypatch, pg_engine
    ):
        from src.repositories import user_group_members_repo, user_groups_repo, users_repo

        client, admin_token = _client(tmp_path, monkeypatch, pg_engine)
        users = users_repo()
        users.create(id="bob1", email="bob@test.com", name="Bob")
        users.create(id="dan1", email="dan@test.com", name="Dan")
        rows = [
            {"email": "bob@test.com", "unit_path": ["Finance"], "title": "Head"},
            {"email": "analyst@test.com", "unit_path": ["Finance"], "manager_email": "bob@test.com"},
            {"email": "dan@test.com", "unit_path": ["Finance"]},
        ]
        assert _import(client, admin_token, rows).status_code == 200
        guests = user_groups_repo().create(name="Guests", description="Guests", created_by="test")
        user_group_members_repo().add_member("bob1", guests["id"], source="admin", added_by="test")
        _set_switches(tmp_path, sections={"people": {"hidden_groups": ["Guests"]}})
        analyst = _auth(create_access_token("analyst1", "analyst@test.com"))
        dan = _auth(create_access_token("dan1", "dan@test.com"))
        bob = _auth(create_access_token("bob1", "bob@test.com"))

        card = {"email": "analyst@test.com"}
        other = client.get("/api/directory/person", params=card, headers=dan).json()
        assert (other["manager"], other["manager_email"]) == (None, None)
        own = client.get("/api/directory/person", headers=analyst).json()
        assert own["manager"]["email"] == "bob@test.com"

        report = {"about_email": "bob@test.com", "field": "title", "proposed": "Chief"}
        refused = client.post("/api/directory/corrections", json=report, headers=dan)
        assert (refused.status_code, refused.json()["detail"]["error"]) == (404, "directory_person_not_found")
        assert client.post("/api/directory/corrections", json=report, headers=bob).status_code == 201

    def test_a_hidden_branch_does_not_displace_a_visible_pathless_member_of_a_unit(
        self, tmp_path, monkeypatch, pg_engine
    ):
        from src.repositories import user_group_members_repo, user_groups_repo, users_repo

        client, admin_token = _client(tmp_path, monkeypatch, pg_engine)
        users_repo().create(id="bob1", email="bob@test.com", name="Bob")
        rows = [
            {"email": "bob@test.com", "unit_path": ["Sales", "Ops"]},
            {"email": "admin@test.com", "unit_path": ["Finance", "Ops"]},
            {"email": "analyst@test.com", "unit": "Ops"},
        ]
        assert _import(client, admin_token, rows).status_code == 200
        guests = user_groups_repo().create(name="Guests", description="Guests", created_by="test")
        user_group_members_repo().add_member("bob1", guests["id"], source="admin", added_by="test")
        _set_switches(tmp_path, sections={"people": {"hidden_groups": ["Guests"]}})
        viewer = _auth(create_access_token("analyst1", "analyst@test.com"))

        unit = client.get("/api/directory/unit", params={"name": "Ops"}, headers=viewer).json()
        tree = client.get("/api/directory/units", headers=viewer).json()["units"]
        finance = next(node for node in tree if node["name"] == "Finance")["children"][0]
        assert unit["unit_path"] == ["Finance", "Ops"]
        assert unit["member_count"] == finance["member_count"] == 2


class TestAgentPlaceCycleGuard:
    def test_a_parent_that_would_close_a_loop_is_refused_inside_the_write(self, tmp_path, monkeypatch, pg_engine):
        from src.repositories import agent_place_repo, agents_repo, users_repo

        build_seeded_client("pg", tmp_path, monkeypatch, pg_engine)
        users_repo().create(id="loop_owner", email="loop@test.com", name="Loop Owner")
        a, b = str(uuid.uuid4()), str(uuid.uuid4())
        for agent_id, name in ((a, "Agent a"), (b, "Agent b")):
            agents_repo().create(
                id=agent_id, owner_user_id="loop_owner", name=name, slug=name.lower().replace(" ", "-"), status="ready"
            )
        repo = agent_place_repo()
        assert repo.set_place(a, parent_agent_id=b, unit_path=None, owner_id="loop_owner") is True
        assert repo.set_place(b, parent_agent_id=a, unit_path=None, owner_id="loop_owner") is False
        assert repo.set_place(b, parent_agent_id=b, unit_path=None, owner_id="loop_owner") is False
        assert repo.places([b])[b]["parent_agent_id"] is None


class TestReportingLinesHighlights:
    URL = "/api/directory/reporting-lines"

    def _lines(self, client, token, **params):
        response = client.get(self.URL, params=params, headers=_auth(token))
        assert response.status_code == 200, response.text
        body = response.json()
        return body, {n["id"]: n for n in body["nodes"]}

    def test_lenses_mark_matches_and_count_them_below(self, tmp_path, monkeypatch, pg_engine):
        client, admin_token = _client(tmp_path, monkeypatch, pg_engine)
        _seed_directory(client, admin_token)
        analyst = create_access_token("analyst1", "analyst@test.com")

        body, nodes = self._lines(client, analyst, depth=5, highlight="leads")
        assert nodes["person:admin@test.com"]["highlight_match"] is True
        assert nodes["person:admin@test.com"]["highlight_below"] == 0
        assert nodes["person:analyst@test.com"]["highlight_match"] is False
        assert body["highlight_total"] == 1

        body, nodes = self._lines(client, analyst, depth=0, unit="Finance / Treasury")
        assert nodes["person:admin@test.com"]["highlight_match"] is False
        assert nodes["person:admin@test.com"]["highlight_below"] == 1
        assert body["highlight_total"] == 1

        body, _ = self._lines(client, analyst, depth=0, highlight="leads", unit="Finance / Treasury")
        assert body["highlight_total"] == 0

        body, nodes = self._lines(client, analyst, depth=5, highlight="my_unit")
        assert [i for i, n in nodes.items() if n["highlight_match"]] == ["person:analyst@test.com"]
        counts = client.get("/api/directory/people", headers=_auth(analyst)).json()["view_counts"]
        assert body["highlight_total"] == counts["my_unit"]

        body, nodes = self._lines(client, analyst, depth=5)
        assert body["highlight_total"] == 0
        assert {n["highlight_match"] for n in nodes.values()} == {False}

    def test_the_agents_lens_counts_only_agents_the_reader_may_see(self, tmp_path, monkeypatch, pg_engine):
        from src.repositories import agents_repo

        client, admin_token = _client(tmp_path, monkeypatch, pg_engine)
        _seed_directory(client, admin_token)
        agents_repo().create(id="ag_own", owner_user_id="analyst1", name="Own", slug="own", status="ready")
        petra = create_access_token("petra1", "petra@test.com")
        analyst = create_access_token("analyst1", "analyst@test.com")

        body, nodes = self._lines(client, petra, depth=0, highlight="agents")
        assert (nodes["person:admin@test.com"]["highlight_below"], body["highlight_total"]) == (0, 0)

        body, nodes = self._lines(client, analyst, depth=0, highlight="agents")
        assert (nodes["person:admin@test.com"]["highlight_below"], body["highlight_total"]) == (1, 1)

    def test_needs_fixing_names_the_reason_skips_hidden_managers_and_is_for_admins(
        self, tmp_path, monkeypatch, pg_engine
    ):
        from src.repositories import user_group_members_repo, user_groups_repo

        client, admin_token = _client(tmp_path, monkeypatch, pg_engine)
        _seed_directory(client, admin_token)
        more = [
            {"email": "lone@test.com"},
            {"email": "orphan@test.com", "manager_email": "gone@test.com"},
            {"email": "kid@test.com", "manager_email": "petra@test.com"},
        ]
        assert _import(client, admin_token, more, source="it").status_code == 200
        guests = user_groups_repo().create(name="Guests", description="External guests", created_by="test")
        user_group_members_repo().add_member("petra1", guests["id"], source="admin", added_by="test")
        _set_switches(tmp_path, sections={"people": {"hidden_groups": ["Guests"]}})

        body, nodes = self._lines(client, admin_token, depth=0, highlight="needs_fixing")
        reasons = {i: n["fix_reason"] for i, n in nodes.items() if n["highlight_match"]}
        assert reasons == {"person:lone@test.com": "no_manager", "person:orphan@test.com": "manager_not_listed"}
        assert nodes["person:kid@test.com"]["highlight_match"] is False
        assert body["highlight_total"] == 2

        analyst = _auth(create_access_token("analyst1", "analyst@test.com"))
        refused = client.get(self.URL, params={"highlight": "needs_fixing"}, headers=analyst)
        assert refused.status_code == 403
        assert refused.json()["detail"]["error"] == "reporting_lines_highlight_forbidden"
        assert refused.json()["detail"]["message"]
        loner = _auth(create_access_token("loner1", "loner@test.com"))
        outside = client.get(self.URL, params={"highlight": "my_unit"}, headers=loner)
        assert outside.status_code == 409
        assert outside.json()["detail"]["error"] == "reporting_lines_view_unavailable"
        assert outside.json()["detail"]["message"]
        assert client.get(self.URL, params={"highlight": "nope"}, headers=analyst).status_code == 422

    def test_reveal_opens_the_paths_to_matches_a_page_at_a_time(self, tmp_path, monkeypatch, pg_engine):
        client, admin_token = _client(tmp_path, monkeypatch, pg_engine)
        _seed_directory(client, admin_token)
        reports = [{"email": f"r{i}@test.com", "manager_email": "petra@test.com"} for i in range(3)]
        assert _import(client, admin_token, reports, source="it").status_code == 200
        analyst = create_access_token("analyst1", "analyst@test.com")

        body, nodes = self._lines(client, analyst, depth=0, highlight="leads")
        assert "person:petra@test.com" not in nodes
        assert nodes["person:admin@test.com"]["highlight_below"] == 1

        body, nodes = self._lines(client, analyst, depth=0, highlight="leads", reveal="true")
        assert {"person:admin@test.com", "person:petra@test.com"} <= nodes.keys()
        assert body["highlight_revealed"] == 2

        body, nodes = self._lines(client, analyst, depth=0, highlight="leads", reveal="true", reveal_offset=1)
        assert "person:petra@test.com" in nodes
        assert body["highlight_revealed"] == 1

    def test_needs_fixing_ignores_agents_and_hidden_reports_and_prefers_the_active_account(
        self, tmp_path, monkeypatch, pg_engine
    ):
        from datetime import UTC, datetime

        from src.repositories import agents_repo, user_group_members_repo, user_groups_repo, users_repo

        client, admin_token = _client(tmp_path, monkeypatch, pg_engine)
        _seed_directory(client, admin_token)
        users = users_repo()
        users.create(id="lone1", email="lone@test.com", name="Lone")
        users.create(id="hid1", email="hid@test.com", name="Hid")
        users.create(id="dupold", email="Dup@test.com", name="Dup")
        users.update("dupold", active=False, deactivated_at=datetime.now(UTC))
        users.create(id="dupnew", email="dup@test.com", name="Dup")
        agents_repo().create(id="ag_lone", owner_user_id="lone1", name="L", slug="l", status="ready")
        more = [
            {"email": "lone@test.com"},
            {"email": "boss@test.com"},
            {"email": "hid@test.com", "manager_email": "boss@test.com"},
            {"email": "dup@test.com", "manager_email": "admin@test.com"},
        ]
        assert _import(client, admin_token, more, source="it").status_code == 200
        guests = user_groups_repo().create(name="Guests", description="External guests", created_by="test")
        user_group_members_repo().add_member("hid1", guests["id"], source="admin", added_by="test")
        _set_switches(tmp_path, sections={"people": {"hidden_groups": ["Guests"]}})

        body, nodes = self._lines(client, admin_token, depth=1, highlight="needs_fixing", include_agents="true")
        reasons = {i: n["fix_reason"] for i, n in nodes.items() if n["highlight_match"]}
        assert reasons == {"person:lone@test.com": "no_manager"}
        assert body["highlight_total"] == 1

    def test_reveal_opens_matches_in_the_order_the_chart_draws_them(self, tmp_path, monkeypatch, pg_engine):
        client, admin_token = _client(tmp_path, monkeypatch, pg_engine)
        _seed_directory(client, admin_token)
        more = [
            {"email": "amy@test.com", "name": "Zoe Amy", "manager_email": "admin@test.com"},
            {"email": "zed@test.com", "name": "Aaron Zed", "manager_email": "admin@test.com"},
            {"email": "ar@test.com", "manager_email": "amy@test.com"},
            {"email": "zr@test.com", "manager_email": "zed@test.com"},
        ]
        assert _import(client, admin_token, more, source="it").status_code == 200
        monkeypatch.setattr("src.people.tree.REVEAL_PAGE", 1)
        analyst = create_access_token("analyst1", "analyst@test.com")

        body, nodes = self._lines(client, analyst, depth=0, highlight="leads", reveal="true", reveal_offset=1)
        assert "person:zed@test.com" in nodes
        assert "person:amy@test.com" not in nodes
        assert body["highlight_revealed"] == 1

    def test_unit_lenses_match_the_list_for_ambiguous_units_and_count_only_people(
        self, tmp_path, monkeypatch, pg_engine
    ):
        from src.repositories import agent_place_repo, agents_repo, users_repo

        client, admin_token = _client(tmp_path, monkeypatch, pg_engine)
        _seed_directory(client, admin_token)
        users_repo().create(id="amb1", email="amb@test.com", name="Amb")
        more = [
            {"email": "a1@test.com", "unit_path": ["Finance", "A", "Ops"], "manager_email": "admin@test.com"},
            {"email": "b1@test.com", "unit_path": ["Finance", "B", "Ops"], "manager_email": "admin@test.com"},
            {"email": "amb@test.com", "unit": "Ops", "manager_email": "admin@test.com"},
        ]
        assert _import(client, admin_token, more, source="it").status_code == 200
        amb = create_access_token("amb1", "amb@test.com")
        body, _ = self._lines(client, amb, depth=5, highlight="my_unit")
        counts = client.get("/api/directory/people", headers=_auth(amb)).json()["view_counts"]
        assert body["highlight_total"] == counts["my_unit"]
        body, nodes = self._lines(client, amb, depth=5, unit="Finance / A / Ops")
        listed = client.get("/api/directory/people", params={"unit": "Finance / A / Ops"}, headers=_auth(amb)).json()
        assert "person:amb@test.com" not in {i for i, n in nodes.items() if n["highlight_match"]}
        assert body["highlight_total"] == listed["view_counts"]["everyone"]

        agents_repo().create(id="ag_t", owner_user_id="petra1", name="T", slug="t", status="ready")
        agent_place_repo().set_place("ag_t", parent_agent_id=None, unit_path=["Finance", "Treasury"], owner_id="petra1")
        petra = create_access_token("petra1", "petra@test.com")
        body, nodes = self._lines(client, petra, depth=5, unit="Finance / Treasury", include_agents="true")
        assert "agent:ag_t" in nodes
        assert nodes["agent:ag_t"]["highlight_match"] is False
        assert body["highlight_total"] == 1


class TestRouteAndColleagues:
    def _write_stripe(self, client, headers):
        r = client.put(
            "/api/directory/me/job-description",
            json={"text": "I close the books.", "responsibilities": [{"text": "Stripe reconciliation"}]},
            headers=headers,
        )
        assert r.status_code == 200, r.text

    def test_the_route_names_who_answers_the_agent_to_use_the_backup_and_the_line_above(
        self, tmp_path, monkeypatch, pg_engine
    ):
        from src.repositories import agent_questions_repo, agents_repo

        client, admin_token = _client(tmp_path, monkeypatch, pg_engine)
        _seed_directory(client, admin_token)
        analyst = _auth(create_access_token("analyst1", "analyst@test.com"))
        petra = _auth(create_access_token("petra1", "petra@test.com"))
        self._write_stripe(client, analyst)
        agents_repo().create(
            id="ag_docker", owner_user_id="analyst1", name="Docker Helper", slug="docker", status="ready"
        )
        agents_repo().create(
            id="ag_stripe", owner_user_id="analyst1", name="Stripe Ledger", slug="ledger", status="ready"
        )
        agent_questions_repo().set_backup("ag_stripe", "petra1", added_by_user_id="analyst1", now=datetime.now(UTC))

        theirs = client.get("/api/directory/route", params={"topic": "stripe"}, headers=petra).json()
        assert theirs["answers_for"]["person"]["email"] == "analyst@test.com"
        assert theirs["answers_for"]["why"] == "Responsibility: Stripe reconciliation"
        assert theirs["answers_for"]["source"]["by"] == "self"
        assert theirs["can_do_now"] is None
        assert [p["email"] for p in theirs["escalation"]] == ["admin@test.com"]
        assert theirs["backup"]["person"]["email"] == "petra@test.com"

        own = client.get("/api/directory/route", params={"topic": "stripe"}, headers=analyst).json()
        assert own["can_do_now"]["agent"]["id"] == "ag_stripe"
        assert own["backup"]["person"]["email"] == "petra@test.com" and own["backup"]["after_hours"] == 4

        unknown = client.get("/api/directory/route", params={"topic": "treasurer"}, headers=analyst).json()
        assert unknown["answers_for"] is None
        assert [n["person"]["email"] for n in unknown["near"]] == ["petra@test.com"]

        _set_switches(tmp_path, people=False)
        off = client.get("/api/directory/route", params={"topic": "stripe"}, headers=analyst)
        assert (off.status_code, off.json()["detail"]["error"]) == (409, "people_disabled")

    def test_a_card_lists_the_colleagues_with_the_same_manager(self, tmp_path, monkeypatch, pg_engine):
        client, admin_token = _client(tmp_path, monkeypatch, pg_engine)
        _seed_directory(client, admin_token)
        petra = _auth(create_access_token("petra1", "petra@test.com"))
        card = client.get("/api/directory/person", headers=petra).json()
        assert [c["email"] for c in card["colleagues"]] == ["analyst@test.com"]
        assert card["colleagues"][0]["title"] == "Controller"
        boss = client.get("/api/directory/person", params={"email": "admin@test.com"}, headers=petra).json()
        assert boss["colleagues"] == []


class TestUnitHomeAndLenses:
    UNIT = "/api/directory/unit"
    LINES = "/api/directory/reporting-lines"

    def _world(self, tmp_path, monkeypatch, pg_engine):
        from src.repositories import agents_repo, users_repo

        client, admin_token = _client(tmp_path, monkeypatch, pg_engine)
        _seed_directory(client, admin_token)
        users_repo().create(id="sam1", email="sam@test.com", name="Sam")
        users_repo().create(id="uma1", email="uma@test.com", name="Uma")
        assert (
            _import(
                client,
                admin_token,
                [
                    {"email": "sam@test.com", "unit_path": ["Sales"], "manager_email": "admin@test.com"},
                    {"email": "uma@test.com", "unit_path": ["Sales"], "manager_email": "admin@test.com"},
                ],
                source="crm",
            ).status_code
            == 200
        )
        agents_repo().create(id="ag_fin", owner_user_id="petra1", name="Ledger", slug="ledger", status="ready")
        return client, admin_token, create_access_token("analyst1", "analyst@test.com")

    def _ask(self, pg_engine, question_id, agent_id, addressee, *, answered):
        import sqlalchemy as sa

        with pg_engine.begin() as conn:
            conn.execute(
                sa.text(
                    "INSERT INTO agent_tasks (id, agent_id, owner_user_id, subject_id, subject_label, "
                    "topic_session_id, origin_prompt) VALUES (:t, :agent, 'petra1', :t, :t, :t, 'p')"
                ),
                {"t": f"task_{question_id}", "agent": agent_id},
            )
            conn.execute(
                sa.text(
                    "INSERT INTO agent_questions (id, task_id, agent_id, asked_by_run_id, addressee_user_id, "
                    "question_text, tried_text, state, asked_at, remind_at, expires_at, answered_at) VALUES "
                    "(:q, :t, :agent, :r, :a, 'q', 't', :state, now() - interval '2 hours', now(), "
                    "now() + interval '1 day', CASE WHEN :answered THEN now() - interval '1 hour' END)"
                ),
                {
                    "q": question_id,
                    "t": f"task_{question_id}",
                    "agent": agent_id,
                    "r": f"run_{question_id}",
                    "a": addressee,
                    "state": "answered" if answered else "open",
                    "answered": answered,
                },
            )

    def test_the_lead_is_derived_from_managers_and_a_tie_names_the_candidates(self, tmp_path, monkeypatch, pg_engine):
        client, _admin, analyst = self._world(tmp_path, monkeypatch, pg_engine)

        finance = client.get(self.UNIT, params={"name": "Finance"}, headers=_auth(analyst)).json()
        assert finance["lead"]["person"]["email"] == "admin@test.com"
        treasury = client.get(self.UNIT, params={"name": "Finance / Treasury"}, headers=_auth(analyst)).json()
        assert treasury["lead"]["person"]["email"] == "petra@test.com"
        sales = client.get(self.UNIT, params={"name": "Sales"}, headers=_auth(analyst)).json()
        assert sales["lead"]["person"] is None
        assert [c["email"] for c in sales["lead"]["candidates"]] == ["sam@test.com", "uma@test.com"]

    def test_the_unit_home_carries_agents_responsibilities_operations_and_gaps(
        self, tmp_path, monkeypatch, pg_engine, caplog
    ):
        client, _admin, analyst = self._world(tmp_path, monkeypatch, pg_engine)
        petra = create_access_token("petra1", "petra@test.com")
        assert (
            client.put(
                "/api/directory/me/job-description",
                json={"text": "", "responsibilities": [{"text": "Treasury forecasts"}]},
                headers=_auth(petra),
            ).status_code
            == 200
        )
        self._ask(pg_engine, "q_open", "ag_fin", "petra1", answered=False)
        self._ask(pg_engine, "q_done", "ag_fin", "petra1", answered=True)

        home = client.get(self.UNIT, params={"name": "Finance / Treasury"}, headers=_auth(petra)).json()
        assert [a["id"] for a in home["agents"]] == ["ag_fin"] and home["agent_count"] == 1
        assert [(r["person"]["email"], r["text"]) for r in home["responsibilities"]] == [
            ("petra@test.com", "Treasury forecasts")
        ]
        assert home["operations"]["questions"] == 2 and home["operations"]["median_answer_seconds"] == pytest.approx(
            3600, abs=5
        )
        reasons = {
            (g["reason"], (g["person"] or {}).get("email"), (g["agent"] or {}).get("id")) for g in home["coverage"]
        }
        assert ("agent_no_backup", None, "ag_fin") in reasons
        assert ("no_backup", "petra@test.com", None) in reasons
        assert home["owned"] == [] and home["owned_hidden_count"] == 0
        assert "of a unit failed" not in caplog.text

        import sqlalchemy as sa

        with pg_engine.begin() as conn:
            conn.execute(
                sa.text(
                    "INSERT INTO agent_question_hops (question_id, seq, user_id, role, handed_at) "
                    "VALUES ('q_open', 0, 'petra1', 'owner', now())"
                )
            )
            conn.execute(sa.text("UPDATE agent_questions SET addressee_user_id = 'analyst1' WHERE id = 'q_open'"))
        handed = client.get(self.UNIT, params={"name": "Finance / Treasury"}, headers=_auth(petra)).json()
        assert handed["operations"]["questions"] == 2

    def test_the_unit_responsibilities_are_searched_across_all_of_them(self, tmp_path, monkeypatch, pg_engine):
        client, _admin, analyst = self._world(tmp_path, monkeypatch, pg_engine)
        petra = create_access_token("petra1", "petra@test.com")
        monkeypatch.setattr("src.people.unit_home.RESPONSIBILITIES_SHOWN", 1)
        lines = [{"text": "Routine"}, {"text": "Quarterly tax filing"}]
        assert (
            client.put(
                "/api/directory/me/job-description", json={"text": "", "responsibilities": lines}, headers=_auth(petra)
            ).status_code
            == 200
        )
        found = client.get(
            self.UNIT, params={"name": "Finance / Treasury", "responsibilities": "quarterly tax"}, headers=_auth(petra)
        ).json()
        assert [r["text"] for r in found["responsibilities"]] == ["Quarterly tax filing"]
        assert found["responsibility_count"] == 1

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


def _groups_world(tmp_path, monkeypatch, pg_engine, sections: dict | None = None) -> SimpleNamespace:
    from src.repositories import user_group_members_repo, user_groups_repo, users_repo
    from src.service_accounts import own_group_name

    client, admin_token = _client(tmp_path, monkeypatch, pg_engine)
    _seed_directory(client, admin_token)
    users_repo().create(id="gone1", email="gone@test.com", name="Gone")
    users_repo().update("gone1", active=False)
    groups, members = user_groups_repo(), user_group_members_repo()

    def make(name, description, who, created_by="test"):
        group = groups.create(name=name, description=description, created_by=created_by)
        for user_id in who:
            members.add_member(user_id, group["id"], source="admin", added_by="test")
        return group["id"]

    ids = SimpleNamespace(
        finance=make("Finance", "Finance team", ["admin1", "analyst1", "petra1", "loner1", "gone1"]),
        guests=make("Guests", "Guests", ["petra1"]),
        secret=make("Secret", "Secret", ["analyst1"]),
        okta=make("okta:00gsales", "Sales EMEA", ["analyst1"], created_by="system:okta-sync"),
        svc=make(own_group_name("bot"), "Bot", ["analyst1"]),
    )
    everyone = groups.ensure_system("Everyone", "System: everyone")
    members.add_member("analyst1", everyone["id"], source="admin", added_by="test")
    ids.everyone = everyone["id"]
    _set_switches(
        tmp_path,
        sections={"people": {"hidden_groups": ["Guests"], "unlisted_groups": ["Secret"]}, **(sections or {})},
    )
    return SimpleNamespace(
        client=client,
        admin=_auth(admin_token),
        analyst=_auth(create_access_token("analyst1", "analyst@test.com")),
        petra=_auth(create_access_token("petra1", "petra@test.com")),
        ids=ids,
    )


def _card_groups(world, email, headers):
    card = world.client.get("/api/directory/person", params={"email": email}, headers=headers)
    assert card.status_code == 200, card.text
    return card.json()


class TestPeopleGroups:
    def test_a_card_lists_the_persons_groups_with_label_and_origin(self, tmp_path, monkeypatch, pg_engine):
        world = _groups_world(tmp_path, monkeypatch, pg_engine)
        card = _card_groups(world, "analyst@test.com", world.petra)
        assert [(g["label"], g["origin"]) for g in card["groups"]] == [("Finance", "agnes"), ("Sales EMEA", "okta")]
        assert all(
            set(g) == {"id", "label", "origin", "unlisted", "unit_path", "include_below"} for g in card["groups"]
        )
        loner = _card_groups(world, "loner@test.com", world.analyst)
        assert loner["in_directory"] is False
        assert [g["label"] for g in loner["groups"]] == ["Finance"]
        boss = _card_groups(world, "admin@test.com", world.analyst)
        assert "Admin" in [g["label"] for g in boss["groups"]]
        _set_switches(tmp_path, people=False)
        assert "groups" not in _card_groups(world, "analyst@test.com", world.petra)

    def test_an_unlisted_group_is_off_every_card_but_marked_for_an_admin(self, tmp_path, monkeypatch, pg_engine):
        world = _groups_world(tmp_path, monkeypatch, pg_engine)
        own = _card_groups(world, "analyst@test.com", world.analyst)
        assert "Secret" not in [g["label"] for g in own["groups"]]
        seen = _card_groups(world, "analyst@test.com", world.admin)
        assert [(g["label"], g["unlisted"]) for g in seen["groups"] if g["label"] == "Secret"] == [("Secret", True)]
        _set_switches(tmp_path, sections={"people": {"unlisted_groups": [world.ids.okta]}})
        by_id = _card_groups(world, "analyst@test.com", world.analyst)
        assert [g["label"] for g in by_id["groups"]] == ["Finance", "Secret"]
        _set_switches(tmp_path, sections={"people": {"unlisted_groups": ["Nope"]}})
        unknown = _card_groups(world, "analyst@test.com", world.analyst)
        assert [g["label"] for g in unknown["groups"]] == ["Finance", "Sales EMEA", "Secret"]

    def test_protected_groups_on_a_card_are_for_a_super_admin_only(self, tmp_path, monkeypatch, pg_engine):
        from app.auth.super_admin import add_super_admin_member

        world = _groups_world(
            tmp_path,
            monkeypatch,
            pg_engine,
            sections={
                "people": {"hidden_groups": [], "unlisted_groups": []},
                "access": {"super_admin_enabled": True, "super_admins": ["admin@test.com"]},
            },
        )
        add_super_admin_member("petra1", "super_admin", "test")
        petra_seen = _card_groups(world, "petra@test.com", world.analyst)
        assert "Super admin" not in [g["label"] for g in petra_seen["groups"]]
        admin_seen = _card_groups(world, "admin@test.com", world.analyst)
        assert "Content admin" not in [g["label"] for g in admin_seen["groups"]]
        by_admin = _card_groups(world, "petra@test.com", world.admin)
        assert "Super admin" in [g["label"] for g in by_admin["groups"]]

    def test_an_agent_session_reads_groups_as_a_person(self, tmp_path, monkeypatch, pg_engine):
        from app.auth.dependencies import get_current_user
        from app.auth.session_principal import AgentPrincipal

        world = _groups_world(tmp_path, monkeypatch, pg_engine)
        world.client.app.dependency_overrides[get_current_user] = lambda: AgentPrincipal(
            session_id="s-groups",
            agent_id="ag-groups",
            owner_user_id="admin1",
            owner_email="admin@test.com",
            intersection={},
        )
        try:
            card = world.client.get("/api/directory/person", params={"email": "analyst@test.com"})
        finally:
            world.client.app.dependency_overrides.pop(get_current_user, None)
        assert card.status_code == 200, card.text
        groups = card.json()["groups"]
        assert [g["label"] for g in groups] == ["Finance", "Sales EMEA"]
        assert not any(g["unlisted"] for g in groups)

    GROUPS = "/api/directory/groups"

    def _by_label(self, world, headers, label):
        rows = world.client.get(self.GROUPS, params={"limit": 200}, headers=headers).json()["data"]
        return next(r for r in rows if r["label"] == label)

    def test_groups_list_counts_people_without_hidden_or_deactivated_accounts(self, tmp_path, monkeypatch, pg_engine):
        world = _groups_world(tmp_path, monkeypatch, pg_engine)
        response = world.client.get(self.GROUPS, params={"limit": 200}, headers=world.analyst)
        assert response.status_code == 200, response.text
        body = response.json()
        assert set(body) == {"data", "has_more", "next_cursor", "total"}
        labels = [r["label"] for r in body["data"]]
        assert {"Admin", "Finance", "Guests", "Sales EMEA"} <= set(labels)
        assert not {"Everyone", "svc:bot", "Secret"} & set(labels)
        counts = {r["label"]: r["member_count"] for r in body["data"]}
        assert (counts["Admin"], counts["Finance"], counts["Guests"], counts["Sales EMEA"]) == (1, 3, 0, 1)
        only = world.client.get(self.GROUPS, params={"q": "finance team"}, headers=world.analyst).json()
        assert [r["label"] for r in only["data"]] == ["Finance"]
        first = world.client.get(self.GROUPS, params={"limit": 1}, headers=world.analyst).json()
        assert len(first["data"]) == 1 and first["has_more"] is True
        second = world.client.get(
            self.GROUPS, params={"limit": 1, "cursor": first["next_cursor"]}, headers=world.analyst
        ).json()
        assert [r["label"] for r in second["data"]] == [sorted(labels, key=str.casefold)[1]]

    def test_a_group_page_lists_its_members_a_page_at_a_time(self, tmp_path, monkeypatch, pg_engine):
        world = _groups_world(tmp_path, monkeypatch, pg_engine)
        url = f"{self.GROUPS}/{world.ids.finance}"
        body = world.client.get(url, headers=world.analyst).json()
        assert (body["label"], body["origin"], body["member_count"]) == ("Finance", "agnes", 3)
        members = {m["email"]: m for m in body["members"]["data"]}
        assert list(members) == ["admin@test.com", "analyst@test.com", "loner@test.com"]
        analyst = members["analyst@test.com"]
        assert (analyst["title"], analyst["unit_path"], analyst["status"]) == (
            "Controller",
            ["Finance", "Controlling"],
            "active",
        )
        assert analyst["in_directory"] is True and analyst["has_photo"] is False
        assert members["loner@test.com"]["in_directory"] is False
        paged = world.client.get(url, params={"limit": 2}, headers=world.analyst).json()["members"]
        assert paged["has_more"] is True
        rest = world.client.get(url, params={"limit": 2, "cursor": paged["next_cursor"]}, headers=world.analyst).json()
        assert [m["email"] for m in rest["members"]["data"]] == ["loner@test.com"]
        found = world.client.get(url, params={"q": "controller"}, headers=world.analyst).json()["members"]
        assert [m["email"] for m in found["data"]] == ["analyst@test.com"]
        guests = world.client.get(f"{self.GROUPS}/{world.ids.guests}", headers=world.analyst)
        assert guests.status_code == 200
        assert guests.json()["member_count"] == 0 and guests.json()["members"]["data"] == []

    def test_a_group_of_more_than_a_page_comes_back_whole_in_one_call(self, tmp_path, monkeypatch, pg_engine):
        from src.repositories import user_group_members_repo, users_repo

        world = _groups_world(tmp_path, monkeypatch, pg_engine)
        for n in range(150):
            users_repo().create(id=f"crowd{n}", email=f"crowd{n:03d}@test.com", name=f"Crowd {n:03d}")
            user_group_members_repo().add_member(f"crowd{n}", world.ids.finance, source="admin", added_by="test")
        url = f"{self.GROUPS}/{world.ids.finance}"
        body = world.client.get(url, params={"limit": 2000}, headers=world.analyst).json()
        members = body["members"]
        assert body["member_count"] == members["total"] == len(members["data"]) == 153
        assert members["has_more"] is False
        assert len({m["email"] for m in members["data"]}) == 153
        assert len(world.client.get(url, headers=world.analyst).json()["members"]["data"]) == 100
        assert world.client.get(url, params={"limit": 2001}, headers=world.analyst).status_code == 422

    def test_unlisted_excluded_and_unknown_groups_answer_the_same_404(self, tmp_path, monkeypatch, pg_engine):
        world = _groups_world(tmp_path, monkeypatch, pg_engine)
        ids = world.ids
        answers = [
            world.client.get(f"{self.GROUPS}/{gid}", headers=world.analyst)
            for gid in (ids.secret, ids.everyone, ids.svc, "nope")
        ]
        assert {r.status_code for r in answers} == {404}
        assert len({r.text for r in answers}) == 1
        assert answers[0].json()["detail"]["error"] == "people_group_not_found"
        assert "Secret" not in [r["label"] for r in world.client.get(self.GROUPS, headers=world.analyst).json()["data"]]
        seen = world.client.get(f"{self.GROUPS}/{ids.secret}", headers=world.admin)
        assert seen.status_code == 200 and seen.json()["unlisted"] is True
        assert self._by_label(world, world.admin, "Secret")["unlisted"] is True
        assert world.client.get(f"{self.GROUPS}/{ids.everyone}", headers=world.admin).status_code == 404

    def test_the_group_page_refuses_hidden_groups_the_same_way(self, tmp_path, monkeypatch, pg_engine):
        world = _groups_world(tmp_path, monkeypatch, pg_engine)
        ids = world.ids

        def page(headers, gid):
            error = world.client.get(f"/api/page-data/refusal?path=/people/groups/{gid}", headers=headers).json()[
                "error"
            ]
            return error and {k: v for k, v in error.items() if k not in ("path", "request_id")}

        refused = [page(world.analyst, gid) for gid in (ids.secret, ids.everyone, "nope")]
        assert {r["code"] for r in refused} == {404}
        assert len({json.dumps(r, sort_keys=True) for r in refused}) == 1
        assert page(world.analyst, ids.finance) is None
        assert page(world.admin, ids.secret) is None
        assert page(world.admin, ids.everyone)["code"] == 404
        _set_switches(tmp_path, people=False)
        off = [page(world.analyst, gid) for gid in (ids.finance, ids.secret, "nope")]
        assert off[0] is None or off[0]["code"] != 200
        assert len({json.dumps(r, sort_keys=True) for r in off}) == 1

    def test_the_super_admin_group_is_shown_only_to_a_super_admin(self, tmp_path, monkeypatch, pg_engine):
        from app.auth.super_admin import add_super_admin_member

        world = _groups_world(
            tmp_path,
            monkeypatch,
            pg_engine,
            sections={
                "people": {"hidden_groups": [], "unlisted_groups": []},
                "access": {"super_admin_enabled": True, "super_admins": ["admin@test.com"]},
            },
        )
        add_super_admin_member("petra1", "super_admin", "test")
        listed = world.client.get(self.GROUPS, params={"limit": 200}, headers=world.analyst).json()["data"]
        assert not {"Super admin", "Content admin"} & {r["label"] for r in listed}
        from src.repositories import user_group_members_repo

        seen = self._by_label(world, world.admin, "Super admin")
        user_group_members_repo().add_member("analyst1", seen["id"], source="google_sync", added_by="test")
        seen = self._by_label(world, world.admin, "Super admin")
        assert seen["member_count"] == 2
        assert world.client.get(f"{self.GROUPS}/{seen['id']}", headers=world.analyst).status_code == 404
        page = world.client.get(f"{self.GROUPS}/{seen['id']}", headers=world.admin).json()
        assert [m["email"] for m in page["members"]["data"]] == ["admin@test.com", "petra@test.com"]

    LINES = "/api/directory/reporting-lines"

    def _lens(self, world, headers, gid, **params):
        return world.client.get(
            self.LINES, params={"highlight": "access_group", "access_group": gid, **params}, headers=headers
        )

    def test_the_group_lens_marks_members_and_counts_them_below(self, tmp_path, monkeypatch, pg_engine):
        world = _groups_world(tmp_path, monkeypatch, pg_engine)
        body = self._lens(world, world.analyst, world.ids.finance, depth=1).json()
        top = next(n for n in body["nodes"] if n["email"] == "admin@test.com")
        assert top["highlight_match"] is True and top["highlight_below"] == 1
        assert body["highlight_total"] == 2
        narrowed = self._lens(world, world.analyst, world.ids.finance, depth=1, unit="Finance / Controlling").json()
        assert narrowed["highlight_total"] == 1
        revealed = self._lens(world, world.analyst, world.ids.finance, depth=0, reveal="true").json()
        assert revealed["highlight_revealed"] == 2

    def test_the_group_lens_unites_several_groups_and_refuses_one_that_is_not_shown(
        self, tmp_path, monkeypatch, pg_engine
    ):
        from src.repositories import user_group_members_repo, user_groups_repo

        world = _groups_world(tmp_path, monkeypatch, pg_engine)
        solo = user_groups_repo().create(name="Solo", description="Solo", created_by="test")["id"]
        user_group_members_repo().add_member("admin1", solo, source="admin", added_by="test")
        total = lambda gids: world.client.get(  # noqa: E731
            self.LINES,
            params={"highlight": "access_group", "access_group": gids, "depth": 1},
            headers=world.analyst,
        )
        assert total([world.ids.okta]).json()["highlight_total"] == 1
        assert total([solo]).json()["highlight_total"] == 1
        assert total([world.ids.okta, solo]).json()["highlight_total"] == 2
        assert total([world.ids.finance, world.ids.okta]).json()["highlight_total"] == 2
        assert total([world.ids.okta, world.ids.secret]).status_code == 404
        assert total([f"g{i}" for i in range(9)]).json()["detail"]["error"] == "reporting_lines_access_group_too_many"

    def test_the_group_lens_refuses_unlisted_unknown_and_missing_groups(self, tmp_path, monkeypatch, pg_engine):
        world = _groups_world(tmp_path, monkeypatch, pg_engine)
        reference = world.client.get(f"{self.GROUPS}/nope", headers=world.analyst)
        for gid in (world.ids.secret, "nope"):
            refused = self._lens(world, world.analyst, gid)
            assert refused.status_code == 404 and refused.json() == reference.json()
        missing = world.client.get(self.LINES, params={"highlight": "access_group"}, headers=world.analyst)
        assert missing.status_code == 422
        assert missing.json()["detail"]["error"] == "reporting_lines_access_group_required"
        stray = world.client.get(
            self.LINES, params={"highlight": "leads", "access_group": world.ids.finance}, headers=world.analyst
        )
        assert stray.status_code == 422
        assert stray.json()["detail"]["error"] == "reporting_lines_access_group_without_lens"
        assert self._lens(world, world.admin, world.ids.secret).status_code == 200


def test_the_mcp_group_tools_read_as_the_person_and_leave_unlisted_groups_out(tmp_path, monkeypatch, pg_engine):
    import asyncio
    from urllib.parse import urlsplit

    import httpx

    pytest.importorskip("mcp", reason="mcp package not installed")
    from app.api import mcp_http
    from app.api.mcp import foundation_tools

    world = _groups_world(tmp_path, monkeypatch, pg_engine)

    class _Client:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def get(self, url, headers=None, params=None, timeout=None):
            answer = world.client.get(urlsplit(url).path, params=params, headers=world.analyst)
            return httpx.Response(answer.status_code, json=answer.json(), request=httpx.Request("GET", url))

    monkeypatch.setattr(foundation_tools, "_self_call_client", lambda: _Client())
    reset = mcp_http._current_token.set("test-token")
    try:
        listed = asyncio.run(mcp_http.mcp.call_tool("directory_groups", {}))
        text = str(listed)
        assert "Finance" in text and "Secret" not in text
        with pytest.raises(Exception, match="people_group_not_found"):
            asyncio.run(mcp_http.mcp.call_tool("directory_group", {"group_id": world.ids.secret}))
    finally:
        mcp_http._current_token.reset(reset)


class TestAbsences:
    URL = "/api/admin/directory/sources/hr/absences"

    def test_the_agnes_absences_table_reads_the_live_rows_and_follows_the_people_switch(
        self, tmp_path, monkeypatch, pg_engine
    ):
        import sqlalchemy as sa

        from connectors.internal.registry import ensure_internal_package_seeded, ensure_internal_tables_registered
        from src.repositories import users_repo

        client, admin_token = _client(tmp_path, monkeypatch, pg_engine)
        _seed_directory(client, admin_token)
        only_here = _import(
            client, admin_token, [{"email": "dora@test.com", "name": "Dora", "title": "Clerk"}], "payroll"
        )
        assert only_here.status_code == 200, only_here.text
        users_repo().create(id="solo1", email="solo@test.com", name="Solo")
        with pg_engine.begin() as conn:
            conn.execute(
                sa.text(
                    "INSERT INTO users (id, email, name, created_at) "
                    "VALUES ('solo2', 'Solo@test.com', 'Solo Later', now() + interval '1 day')"
                )
            )
        alias = client.post(
            "/api/admin/directory/people/solo@test.com/aliases",
            json={"email": "solo.hr@test.com"},
            headers=_auth(admin_token),
        )
        assert alias.status_code == 200, alias.text
        ensure_internal_package_seeded(newly_registered=ensure_internal_tables_registered())
        day = self._day
        stored = client.put(
            self.URL,
            json={
                "rows": [
                    {"email": "petra@test.com", "start_date": day(3), "end_date": day(4), "end_half_day": True},
                    {"email": "solo.hr@test.com", "start_date": day(5), "end_date": day(5)},
                    {"email": "dora@test.com", "start_date": day(6), "end_date": day(6)},
                ]
            },
            headers=_auth(admin_token),
        )
        assert stored.status_code == 200, stored.text
        sql = (
            "SELECT email, name, start_date, end_date, start_half_day, end_half_day FROM agnes_absences ORDER BY email"
        )
        dora = ["dora@test.com", "Dora", day(6), day(6), False, False]
        petra = ["petra@test.com", "Petra", day(3), day(4), False, True]
        solo = ["solo@test.com", "Solo", day(5), day(5), False, False]

        def rows():
            resp = client.post("/api/query", json={"sql": sql}, headers=_auth(admin_token))
            assert resp.status_code == 200, resp.text
            return resp.json()["rows"]

        assert rows() == [dora, petra, solo]
        analyst = create_access_token("analyst1", "analyst@test.com")
        as_analyst = client.post("/api/query", json={"sql": sql}, headers=_auth(analyst))
        assert as_analyst.status_code == 200, as_analyst.text
        assert as_analyst.json()["rows"] == [dora, petra, solo]
        from src.workflows.data_sources import identities_in_scope, run_named_query

        named = list(identities_in_scope(sql).values())
        result, _ = run_named_query(sql, named, dict(users_repo().get_by_id("admin1")), max_rows=100, max_bytes=100000)
        assert result.rows == [dora, petra, solo]
        from app.api.query import internal_scope_revision
        from src.repositories import table_registry_repo

        stamp = table_registry_repo().get("agnes_absences")["registered_at"]
        ensure_internal_tables_registered()
        assert table_registry_repo().get("agnes_absences")["registered_at"] == stamp
        reader = dict(users_repo().get_by_id("analyst1"))
        revision = internal_scope_revision(reader, "agnes_absences", None)
        _set_people_switch(tmp_path, False)
        assert rows() == []
        assert internal_scope_revision(reader, "agnes_absences", None) != revision
        _set_people_switch(tmp_path, True)
        assert rows() == [dora, petra, solo]
        hidden = client.patch(
            "/api/admin/directory/people/dora@test.com", json={"hidden": True}, headers=_auth(admin_token)
        )
        assert hidden.status_code == 200, hidden.text
        assert rows() == [petra, solo]
        assert internal_scope_revision(reader, "agnes_absences", None) != revision

    @staticmethod
    def _day(offset: int) -> str:
        from src.directory.absences import today

        return (today() + timedelta(days=offset)).isoformat()

    def test_an_import_stores_what_the_source_sends_and_a_range_replaces_only_its_overlap(
        self, tmp_path, monkeypatch, pg_engine
    ):
        import sqlalchemy as sa

        client, admin_token = _client(tmp_path, monkeypatch, pg_engine)
        _seed_directory(client, admin_token)
        day = self._day
        with pg_engine.begin() as conn:
            conn.execute(
                sa.text(
                    "INSERT INTO directory_absences (source, person_id, start_date, end_date) "
                    "SELECT 'payroll', id, CAST(:s AS date), CAST(:e AS date) FROM directory_people "
                    "WHERE lower(primary_email) = 'petra@test.com'"
                ),
                [{"s": day(-500), "e": day(-490)}],
            )
        first = client.put(
            self.URL,
            json={
                "rows": [
                    {"email": "Petra@Test.com", "start_date": day(-400), "end_date": day(-395), "reason": "Dentist"},
                    {"email": "analyst@test.com", "start_date": day(10), "end_date": day(12)},
                    {"email": "admin@test.com", "start_date": day(200), "end_date": day(205)},
                    {"email": "nobody@test.com", "start_date": day(1), "end_date": day(2)},
                    {"email": "admin@test.com", "start_date": day(1), "end_date": day(1), "status": "Pending"},
                ]
            },
            headers=_auth(admin_token),
        )
        assert first.status_code == 200, first.text
        counts = ("received", "stored", "outside_range", "not_approved", "unmatched", "removed")
        assert {k: first.json()[k] for k in counts} == dict(zip(counts, (5, 3, 0, 1, 1, 0), strict=True))
        assert first.json()["unmatched_emails"] == ["nobody@test.com"]

        def stored():
            with pg_engine.connect() as conn:
                return sorted(
                    (r[0], r[1], r[2].isoformat())
                    for r in conn.execute(
                        sa.text(
                            "SELECT a.source, lower(p.primary_email), a.start_date FROM directory_absences a "
                            "JOIN directory_people p ON p.id = a.person_id"
                        )
                    ).all()
                )

        everything = sorted(
            [
                ("hr", "petra@test.com", day(-400)),
                ("hr", "analyst@test.com", day(10)),
                ("hr", "admin@test.com", day(200)),
                ("payroll", "petra@test.com", day(-500)),
            ]
        )
        assert stored() == everything
        ranged = {
            "rows": [
                {"email": "analyst@test.com", "start_date": day(20), "end_date": day(21)},
                {"email": "petra@test.com", "start_date": day(-300), "end_date": day(-299)},
            ],
            "from_date": day(-30),
            "to_date": day(60),
        }
        dry = client.put(self.URL, json={**ranged, "dry_run": True}, headers=_auth(admin_token)).json()
        assert (dry["dry_run"], dry["stored"], dry["removed"], dry["outside_range"]) == (True, 1, 1, 1)
        assert stored() == everything
        done = client.put(self.URL, json=ranged, headers=_auth(admin_token)).json()
        assert (done["from_date"], done["to_date"], done["stored"], done["removed"]) == (day(-30), day(60), 1, 1)
        assert stored() == sorted(
            [
                ("hr", "petra@test.com", day(-400)),
                ("hr", "analyst@test.com", day(20)),
                ("hr", "admin@test.com", day(200)),
                ("payroll", "petra@test.com", day(-500)),
            ]
        )
        whole = client.put(self.URL, json={"rows": []}, headers=_auth(admin_token)).json()
        assert whole["removed"] == 3
        assert stored() == [("payroll", "petra@test.com", day(-500))]

    def test_people_shows_who_is_away_today_and_who_is_away_soon(self, tmp_path, monkeypatch, pg_engine):
        client, admin_token = _client(tmp_path, monkeypatch, pg_engine)
        _seed_directory(client, admin_token)
        day = self._day
        r = client.put(
            self.URL,
            json={
                "rows": [
                    {"email": "petra@test.com", "start_date": day(-1), "end_date": day(2)},
                    {"email": "petra@test.com", "start_date": day(3), "end_date": day(4), "end_half_day": True},
                    {"email": "analyst@test.com", "start_date": day(5), "end_date": day(7)},
                ]
            },
            headers=_auth(admin_token),
        )
        assert r.status_code == 200, r.text
        analyst = _auth(create_access_token("analyst1", "analyst@test.com"))
        card = client.get("/api/directory/person", params={"email": "petra@test.com"}, headers=analyst).json()
        assert card["away"] == {
            "start_date": day(-1),
            "end_date": day(4),
            "start_half_day": False,
            "end_half_day": True,
            "today": True,
        }
        lines = client.get(
            "/api/directory/reporting-lines", params={"depth": 2, "highlight": "away"}, headers=analyst
        ).json()
        nodes = {n["email"]: n for n in lines["nodes"]}
        assert lines["highlight_total"] == 1
        assert nodes["petra@test.com"]["highlight_match"] and not nodes["analyst@test.com"]["highlight_match"]
        assert nodes["analyst@test.com"]["away"]["today"] is False
        listed = client.get("/api/directory/people", params={"view": "away"}, headers=analyst).json()
        assert [row["key"] for row in listed["data"]] == ["petra@test.com"]
        assert listed["view_counts"]["away"] == 1
        _set_switches(tmp_path, people=False)
        plain = client.get("/api/directory/person", params={"email": "petra@test.com"}, headers=analyst).json()
        assert "away" not in plain

    def test_halves_of_one_day_make_a_whole_day_and_a_stretch_keeps_its_first_day(
        self, tmp_path, monkeypatch, pg_engine
    ):
        client, admin_token = _client(tmp_path, monkeypatch, pg_engine)
        _seed_directory(client, admin_token)
        day = self._day
        rows = [
            {"email": "analyst@test.com", "start_date": day(1), "end_date": day(1), "end_half_day": True},
            {"email": "analyst@test.com", "start_date": day(1), "end_date": day(1), "start_half_day": True},
            {"email": "petra@test.com", "start_date": day(-5), "end_date": day(-1)},
            {"email": "petra@test.com", "start_date": day(0), "end_date": day(2)},
        ]
        assert client.put(self.URL, json={"rows": rows}, headers=_auth(admin_token)).status_code == 200
        viewer = _auth(create_access_token("analyst1", "analyst@test.com"))
        mine = client.get("/api/directory/person", params={"email": "analyst@test.com"}, headers=viewer).json()
        assert (mine["away"]["start_half_day"], mine["away"]["end_half_day"]) == (False, False)
        petra = client.get("/api/directory/person", params={"email": "petra@test.com"}, headers=viewer).json()
        assert (petra["away"]["start_date"], petra["away"]["end_date"]) == (day(-5), day(2))

    def test_a_range_lists_each_persons_absences_and_who_is_away_in_it(self, tmp_path, monkeypatch, pg_engine):
        client, admin_token = _client(tmp_path, monkeypatch, pg_engine)
        _seed_directory(client, admin_token)
        day = self._day
        rows = [
            {"email": "petra@test.com", "start_date": day(20), "end_date": day(22)},
            {"email": "petra@test.com", "start_date": day(23), "end_date": day(25)},
            {"email": "analyst@test.com", "start_date": day(40), "end_date": day(41)},
            {"email": "analyst@test.com", "start_date": day(60), "end_date": day(60)},
            {"email": "analyst@test.com", "start_date": day(61), "end_date": day(61), "start_half_day": True},
            {"email": "analyst@test.com", "start_date": day(61), "end_date": day(62)},
            *(
                {"email": "admin@test.com", "start_date": day(first), "end_date": day(first + 29)}
                for first in (100, 130, 160, 190)
            ),
            {"email": "admin@test.com", "start_date": "0001-01-01", "end_date": day(1)},
            {"email": "analyst@test.com", "start_date": "9999-12-20", "end_date": "9999-12-31"},
            *(
                {"email": "analyst@test.com", "start_date": day(500 + 2 * n), "end_date": day(500 + 2 * n)}
                for n in range(51)
            ),
        ]
        assert client.put(self.URL, json={"rows": rows}, headers=_auth(admin_token)).status_code == 200
        viewer = _auth(create_access_token("analyst1", "analyst@test.com"))
        wide = client.get(
            "/api/directory/people", params={"away_from": day(55), "away_to": day(140)}, headers=viewer
        ).json()
        stretches = {row["key"]: row["absences"] for row in wide["data"]}
        assert stretches["analyst@test.com"] == [
            {"start_date": day(60), "end_date": day(62), "start_half_day": False, "end_half_day": False}
        ]
        assert stretches["admin@test.com"] == [
            {"start_date": day(100), "end_date": day(219), "start_half_day": False, "end_half_day": False}
        ]
        many = client.get(
            "/api/directory/people", params={"away_from": day(500), "away_to": day(700)}, headers=viewer
        ).json()
        analyst = next(row for row in many["data"] if row["key"] == "analyst@test.com")
        assert len(analyst["absences"]) == 50 and analyst["absences_truncated"] is True
        assert analyst["absences"][0]["start_date"] == day(500)
        edges = client.get(
            "/api/directory/people", params={"away_from": "9999-12-25", "away_to": "9999-12-31"}, headers=viewer
        ).json()
        assert {row["key"]: row["absences"] for row in edges["data"]}["analyst@test.com"][0]["end_date"] == "9999-12-31"
        earliest = client.get(
            "/api/directory/people", params={"away_from": "0001-01-01", "away_to": "0001-01-05"}, headers=viewer
        )
        assert earliest.status_code == 200
        today_view = {
            row["key"]: row["away"] for row in client.get("/api/directory/people", headers=viewer).json()["data"]
        }
        assert today_view["admin@test.com"]["start_date"] == "0001-01-01" and today_view["admin@test.com"]["today"]
        week = {"away_from": day(18), "away_to": day(30)}
        everyone = client.get("/api/directory/people", params=week, headers=viewer).json()
        absences = {row["key"]: row["absences"] for row in everyone["data"]}
        assert absences["petra@test.com"] == [
            {"start_date": day(20), "end_date": day(25), "start_half_day": False, "end_half_day": False}
        ]
        assert absences["analyst@test.com"] == []
        assert everyone["view_counts"]["away"] == 1
        away = client.get("/api/directory/people", params={**week, "view": "away"}, headers=viewer).json()
        assert [row["key"] for row in away["data"]] == ["petra@test.com"]
        plain = client.get("/api/directory/people", headers=viewer).json()["data"]
        assert all(row.get("absences") is None and row.get("absences_truncated") is None for row in plain)
        for bad in (
            {"away_from": day(1)},
            {"away_from": day(10), "away_to": day(1)},
            {"away_from": day(0), "away_to": day(400)},
        ):
            refused = client.get("/api/directory/people", params=bad, headers=viewer)
            assert refused.status_code == 422 and refused.json()["detail"]["error"] == "away_range_invalid"

    def test_several_highlights_light_up_together_and_count_each_person_once(self, tmp_path, monkeypatch, pg_engine):
        client, admin_token = _client(tmp_path, monkeypatch, pg_engine)
        _seed_directory(client, admin_token)
        day = self._day
        r = client.put(
            self.URL,
            json={
                "rows": [
                    {"email": "admin@test.com", "start_date": day(-1), "end_date": day(1)},
                    {"email": "petra@test.com", "start_date": day(-1), "end_date": day(1)},
                ]
            },
            headers=_auth(admin_token),
        )
        assert r.status_code == 200, r.text
        analyst = _auth(create_access_token("analyst1", "analyst@test.com"))
        lines = client.get(
            "/api/directory/reporting-lines",
            params=[("depth", 2), ("highlight", "away"), ("highlight", "leads")],
            headers=analyst,
        ).json()
        nodes = {n["email"]: n for n in lines["nodes"]}
        assert lines["highlight_total"] == 2 and lines["highlights"] == ["leads", "away"]
        assert nodes["admin@test.com"]["highlight_lenses"] == ["leads", "away"]
        assert nodes["admin@test.com"]["highlight_below"] == 1
        assert nodes["petra@test.com"]["highlight_lenses"] == ["away"]
        assert nodes["analyst@test.com"]["highlight_lenses"] == [] and not nodes["analyst@test.com"]["highlight_match"]
        mixed = client.get(
            "/api/directory/reporting-lines", params=[("highlight", "my_unit"), ("highlight", "leads")], headers=analyst
        )
        assert (
            mixed.status_code == 422 and mixed.json()["detail"]["error"] == "reporting_lines_highlight_not_combinable"
        )
        refused = client.get(
            "/api/directory/reporting-lines",
            params=[("highlight", "leads"), ("highlight", "needs_fixing")],
            headers=analyst,
        )
        assert refused.status_code == 403
        listed = client.get(
            "/api/directory/people", params=[("view", "away"), ("view", "leads")], headers=analyst
        ).json()
        assert {row["key"]: row["matched_views"] for row in listed["data"]} == {
            "admin@test.com": ["leads", "away"],
            "petra@test.com": ["away"],
        }
        assert listed["total"] == 2 and listed["views"] == ["leads", "away"]
        loner = _auth(create_access_token("loner1", "loner@test.com"))
        nowhere = client.get("/api/directory/people", params={"view": "my_unit"}, headers=loner).json()
        assert nowhere["view_unavailable"] == "not_in_directory" and nowhere["views"] == []
        plain = client.get("/api/directory/people", headers=analyst).json()
        assert all(row["matched_views"] == [] for row in plain["data"])
        everyone = client.get(
            "/api/directory/people", params=[("view", "everyone"), ("view", "leads")], headers=analyst
        )
        assert everyone.status_code == 422 and everyone.json()["detail"]["error"] == "people_view_not_combinable"
