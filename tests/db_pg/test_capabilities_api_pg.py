from __future__ import annotations

import pytest
import yaml

pytestmark = pytest.mark.pg_only


def _set_switches(
    tmp_path,
    *,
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


class TestAgentLedUnits:
    def _node(self, nodes, path):
        for node in nodes:
            if node["unit_path"] == path:
                return node
            if node["unit_path"] == path[: len(node["unit_path"])]:
                found = self._node(node["children"], path)
                if found is not None:
                    return found
        return None

    def test_a_lead_creates_renames_and_removes_its_unit_with_undo(self, tmp_path, monkeypatch, pg_engine):
        import uuid

        from src.repositories import agents_repo
        from tests.db_pg.test_people_api_pg import TestAgentPlace, _auth

        place = TestAgentPlace()
        world = place._world(tmp_path, monkeypatch, pg_engine)
        ids = world.ids
        ids["P"] = str(uuid.uuid4())
        agents_repo().create(
            id=ids["P"], owner_user_id="analyst1", name="Personal", slug="personal-p", status="ready", is_default=True
        )
        controlling = ["Finance", "Controlling"]
        desk_path = [*controlling, "Refunds desk"]

        def change(key, patch):
            return place._change(world, key, patch)

        def tree():
            return world.client.get("/api/directory/units", headers=_auth(world.owner)).json()["units"]

        def accountability(key):
            return world.client.get(f"/api/v1/agents/{ids[key]}", headers=_auth(world.owner)).json()["accountability"]

        led = change("A", {"leads_unit": "  Refunds desk "})
        assert led.status_code == 201 and led.json()["status"] == "applied", led.text
        assert (led.json()["changes"][0]["label"], led.json()["changes"][0]["after"]) == ("Leads unit", "Refunds desk")

        taken = change("C", {"leads_unit": "refunds DESK"})
        assert taken.status_code == 409 and taken.json()["detail"]["code"] == "agent_unit_name_taken", taken.text
        place._refused(change("A", {"leads_unit": "x" * 81}), "agent_unit_name_invalid")
        place._refused(change("P", {"leads_unit": "Inbox"}), "agent_unit_lead_invalid", "lead_default")
        place._refused(change("C", {"unit_path": desk_path}), "agent_unit_unknown")

        for key in ("B", "C"):
            under = change(key, {"parent_agent_id": ids["A"]})
            assert under.status_code == 201 and under.json()["status"] == "applied", under.text

        units = tree()
        desk = self._node(units, desk_path)
        assert desk is not None and desk["kind"] == "agent_led"
        assert (desk["lead"]["id"], desk["accountable"]["user_id"]) == (ids["A"], "analyst1")
        assert (desk["member_count"], desk["agent_count"]) == (0, 2)
        assert self._node(units, controlling)["agent_count"] == 3
        member = accountability("B")
        assert (member["unit_path"], member["unit_source"]) == (desk_path, "agent_led")
        lead = accountability("A")
        assert lead["unit_path"] == controlling
        assert (lead["leads_unit"]["name"], lead["leads_unit"]["agent_count"]) == ("Refunds desk", 2)

        renamed = change("A", {"leads_unit": "Refunds"})
        assert renamed.status_code == 201, renamed.text
        assert self._node(tree(), [*controlling, "Refunds"])["unit_id"] == desk["unit_id"]

        removed = change("A", {"leads_unit": None})
        assert removed.status_code == 201 and removed.json()["status"] == "applied", removed.text
        assert self._node(tree(), [*controlling, "Refunds"]) is None
        assert accountability("B")["unit_source"] == "owner"

        undone = world.client.post(
            f"/api/v1/agent-settings-changes/{removed.json()['id']}/undo", headers=_auth(world.owner)
        )
        assert undone.status_code == 200 and undone.json()["status"] == "undone", undone.text
        back = self._node(tree(), [*controlling, "Refunds"])
        assert back is not None and (back["kind"], back["agent_count"]) == ("agent_led", 2)

        _set_switches(tmp_path, people=False)
        off = change("A", {"leads_unit": "Elsewhere"})
        assert off.status_code == 409 and off.json()["detail"]["error"] == "people_disabled", off.text


class TestCapabilities:
    MINE = "/api/directory/me/capabilities"
    FIND = "/api/directory/capabilities"

    @pytest.fixture
    def world(self, tmp_path, monkeypatch, pg_engine):
        from app.auth.jwt import create_access_token
        from src.repositories import users_repo

        from ._parity_sweep_util import build_seeded_client

        client, _admin_token = build_seeded_client("pg", tmp_path, monkeypatch, pg_engine)
        _set_switches(tmp_path)
        for user_id, email, name in (
            ("petra1", "petra@test.com", "Petra"),
            ("carl1", "carl@test.com", "Carl"),
            ("dana1", "dana@test.com", "Dana"),
        ):
            users_repo().create(id=user_id, email=email, name=name)
        tokens = {
            key: {"Authorization": f"Bearer {create_access_token(uid, email)}"}
            for key, uid, email in (
                ("a", "analyst1", "analyst@test.com"),
                ("b", "petra1", "petra@test.com"),
                ("c", "carl1", "carl@test.com"),
                ("d", "dana1", "dana@test.com"),
            )
        }
        return {"client": client, "tmp_path": tmp_path, "auth": tokens}

    def _confirmed(self, holder_id: str, name: str) -> str:
        from datetime import UTC, datetime

        from src.repositories import capabilities_repo, capability_evidence_repo

        now = datetime.now(UTC)
        row = capabilities_repo().create(
            {
                "holder_kind": "person",
                "holder_id": holder_id,
                "name": name,
                "state": "confirmed",
                "confirmed_by_holder_at": now,
                "last_evidence_at": now,
            }
        )
        capability_evidence_repo().record(
            {
                "evidence_key": f"key-{row['id']}",
                "capability_id": row["id"],
                "holder_kind": "person",
                "holder_id": holder_id,
                "kind": "help_recorded",
                "ref": "ref",
                "receiver_user_id": "analyst1",
                "receiver_confirmed_at": now,
                "occurred_at": now,
            }
        )
        return row["id"]

    def test_declare_refusals_and_the_search_ranking(self, world):
        from app.auth.jwt import create_access_token
        from src.repositories import agents_repo

        client, auth = world["client"], world["auth"]
        declared = client.post(self.MINE, json={"name": "  Stripe reconciliation "}, headers=auth["a"])
        assert declared.status_code == 201, declared.text
        body = declared.json()
        assert (body["state"], body["mine"], body["name"]) == ("declared", True, "Stripe reconciliation")
        assert body["holder_agreed_at"] is not None

        def refused(response, status, code):
            assert response.status_code == status, response.text
            detail = response.json()["detail"]
            assert (detail.get("error") or detail.get("code")) == code

        refused(
            client.post(self.MINE, json={"name": "stripe RECONCILIATION"}, headers=auth["a"]),
            409,
            "capability_name_taken",
        )
        refused(client.post(self.MINE, json={"name": "x" * 81}, headers=auth["a"]), 400, "capability_name_invalid")
        agents_repo().create(id="ag_petra", owner_user_id="petra1", name="Petra bot", slug="petra-bot", status="ready")
        refused(
            client.post(self.MINE, json={"name": "Payouts", "agent_id": "ag_petra"}, headers=auth["a"]),
            403,
            "capability_holder_forbidden",
        )
        sandbox = create_access_token(
            "analyst1", "analyst@test.com", extra_claims={"scope": "chat", "chat_session_id": "sess-1"}
        )
        blocked = client.post(self.MINE, json={"name": "Sneaky"}, headers={"Authorization": f"Bearer {sandbox}"})
        assert blocked.status_code == 403
        assert blocked.json()["detail"]["code"] in ("person_credential_required", "sandbox_credential_not_allowed")

        jd = client.put(
            "/api/directory/me/job-description",
            json={"responsibilities": [{"text": "Stripe payouts"}]},
            headers=auth["b"],
        )
        assert jd.status_code == 200, jd.text
        self._confirmed("carl1", "Stripe reconciliation")

        rows = client.get("/api/directory/people", params={"q": "stripe"}, headers=auth["d"]).json()["data"]
        assert [r["key"] for r in rows] == ["carl@test.com", "petra@test.com", "analyst@test.com"]
        assert (rows[0]["matched_capability"], rows[0]["capabilities"][0]["state"]) == (0, "confirmed")
        assert rows[0]["capabilities"][0]["confirmations"] == 1
        assert (rows[1]["matched_responsibility"], rows[1]["matched_capability"]) == (0, None)
        assert rows[2]["capabilities"][0]["state"] == "declared"

        found = client.get(self.FIND, params={"q": "stripe"}, headers=auth["d"]).json()
        assert [i["holder"]["person"]["user_id"] for i in found["data"]] == ["carl1", "analyst1"]
        assert all(i["topic"] is None and i["kinds"] == [] and not i["mine"] for i in found["data"])

        card = client.get("/api/directory/person", params={"email": "carl@test.com"}, headers=auth["d"]).json()
        assert [c["name"] for c in card["capabilities"]] == ["Stripe reconciliation"]

    def test_an_agents_capability_reaches_only_who_may_run_it_and_retires(self, world):
        from src.repositories import agents_repo, resource_grants_repo, user_group_members_repo, user_groups_repo

        client, auth = world["client"], world["auth"]
        agents_repo().create(id="ag_x", owner_user_id="analyst1", name="Refund bot", slug="refund-bot", status="ready")
        group = user_groups_repo().create("Refund readers", created_by="admin1")
        user_group_members_repo().add_member("petra1", group["id"], "admin", "admin1")
        resource_grants_repo().create(group["id"], "agent", "ag_x", assigned_by="admin1")
        made = client.post(self.MINE, json={"name": "Refund triage", "agent_id": "ag_x"}, headers=auth["a"])
        assert made.status_code == 201, made.text
        cap_id = made.json()["id"]
        assert made.json()["holder"]["accountable"]["user_id"] == "analyst1"

        def holders(who: str) -> list[str]:
            items = client.get(self.FIND, params={"q": "refund"}, headers=auth[who]).json()["data"]
            return [i["id"] for i in items]

        assert (holders("a"), holders("b"), holders("d")) == ([cap_id], [cap_id], [])
        page = client.get("/api/v1/agents/ag_x", headers=auth["a"]).json()
        assert [c["id"] for c in page["capabilities"]] == [cap_id]

        retired = client.delete(f"{self.MINE}/{cap_id}", headers=auth["a"])
        assert (retired.status_code, retired.json()["state"]) == (200, "retired")
        assert holders("a") == []
        again = client.delete(f"{self.MINE}/{cap_id}", headers=auth["a"])
        assert (again.status_code, again.json()["detail"]["reason"]) == (409, "retired")
        mine = client.get(self.MINE, headers=auth["a"]).json()
        assert [(i["id"], i["state"]) for i in mine["data"]] == [(cap_id, "retired")]
        assert client.delete(f"{self.MINE}/{cap_id}", headers=auth["b"]).status_code == 404

        _set_switches(world["tmp_path"], people=False)
        for method, path in (
            ("get", self.FIND),
            ("get", self.MINE),
            ("post", self.MINE),
            ("put", f"{self.MINE}/{cap_id}"),
            ("delete", f"{self.MINE}/{cap_id}"),
        ):
            kwargs = {"json": {"name": "x"}} if method in ("post", "put") else {}
            r = getattr(client, method)(path, headers=auth["a"], **kwargs)
            assert (r.status_code, r.json()["detail"]["error"]) == (409, "people_disabled"), path
        assert "capabilities" not in client.get("/api/v1/agents/ag_x", headers=auth["a"]).json()

    def _as_agent(self, client, agent_id: str, call):
        from app.auth.dependencies import get_current_user
        from app.auth.session_principal import AgentPrincipal

        client.app.dependency_overrides[get_current_user] = lambda: AgentPrincipal(
            session_id=f"sess-{agent_id}",
            agent_id=agent_id,
            owner_user_id="analyst1",
            owner_email="analyst@test.com",
            intersection={},
        )
        try:
            return call()
        finally:
            client.app.dependency_overrides.pop(get_current_user, None)

    def test_an_agent_session_sees_only_its_own_agents_capability_details(self, world):
        from datetime import UTC, datetime

        import sqlalchemy as sa

        from src.db_pg import get_engine
        from src.repositories import agents_repo, capabilities_repo, capability_evidence_repo

        client, auth = world["client"], world["auth"]
        with get_engine().begin() as conn:
            for node, level, parent in (
                ("theme1", "theme", None),
                ("cat1", "category", "theme1"),
                ("t1", "topic", "cat1"),
            ):
                conn.execute(
                    sa.text(
                        "INSERT INTO session_taxonomy_nodes (id, level, parent_id, name, status, created_at, updated_at) "
                        "VALUES (:id, :level, :parent, :name, 'active', now(), now())"
                    ),
                    {"id": node, "level": level, "parent": parent, "name": node},
                )
        now = datetime.now(UTC)
        made: dict[tuple[str, str], str] = {}
        for agent_id in ("ag_a", "ag_b"):
            agents_repo().create(
                id=agent_id, owner_user_id="analyst1", name=agent_id, slug=agent_id.replace("_", "-"), status="ready"
            )
            for state in ("declared", "proposed"):
                row = capabilities_repo().create(
                    {
                        "holder_kind": "agent",
                        "holder_id": agent_id,
                        "name": f"Refunds {state} {agent_id}",
                        "topic_id": "t1",
                        "state": state,
                        "confirmed_by_holder_at": now if state == "declared" else None,
                    }
                )
                capability_evidence_repo().record(
                    {
                        "evidence_key": f"key-{row['id']}",
                        "capability_id": row["id"],
                        "holder_kind": "agent",
                        "holder_id": agent_id,
                        "kind": "help_recorded",
                        "ref": "ref",
                        "receiver_user_id": "petra1",
                        "receiver_confirmed_at": now,
                        "occurred_at": now,
                    }
                )
                made[(agent_id, state)] = row["id"]

        mine, sibling, found = self._as_agent(
            client,
            "ag_a",
            lambda: (
                client.get(self.MINE),
                client.get(self.MINE, params={"agent_id": "ag_b"}),
                client.get(self.FIND, params={"q": "refunds"}),
            ),
        )
        assert {i["id"] for i in mine.json()["data"]} == {made[("ag_a", "declared")], made[("ag_a", "proposed")]}
        assert all(
            i["mine"] and i["topic"]["id"] == "t1" and i["kinds"] == ["help_recorded"] for i in mine.json()["data"]
        )
        assert (sibling.status_code, sibling.json()["detail"]["error"]) == (403, "capability_holder_forbidden")
        seen = {i["id"]: i for i in found.json()["data"]}
        assert set(seen) == {made[("ag_a", "declared")], made[("ag_b", "declared")]}
        assert (seen[made[("ag_a", "declared")]]["topic"] or {}).get("id") == "t1"
        other = seen[made[("ag_b", "declared")]]
        assert (other["mine"], other["topic"], other["kinds"]) == (False, None, [])

        own = client.get(self.MINE, headers=auth["a"]).json()["data"]
        assert {i["id"] for i in own} == set(made.values())
        owner_found = {
            i["id"]: i for i in client.get(self.FIND, params={"q": "refunds"}, headers=auth["a"]).json()["data"]
        }
        assert owner_found[made[("ag_b", "declared")]]["kinds"] == ["help_recorded"]
        assert owner_found[made[("ag_b", "declared")]]["mine"] is True

    def test_an_agent_session_reads_a_persons_job_description_and_capabilities(self, world):
        from src.repositories import agents_repo

        client, auth = world["client"], world["auth"]
        written = client.put(
            "/api/directory/me/job-description",
            json={"text": "I reconcile Stripe.", "responsibilities": [{"text": "Stripe payouts"}]},
            headers=auth["c"],
        )
        assert written.status_code == 200, written.text
        self._confirmed("carl1", "Stripe reconciliation")
        agents_repo().create(id="ag_a", owner_user_id="analyst1", name="Agent A", slug="agent-a", status="ready")

        card = self._as_agent(
            client, "ag_a", lambda: client.get("/api/directory/person", params={"email": "carl@test.com"})
        )
        assert card.status_code == 200, card.text
        body = card.json()
        assert body["job_description"] == "I reconcile Stripe."
        assert [r["text"] for r in body["responsibilities"]] == ["Stripe payouts"]
        assert [c["name"] for c in body["capabilities"]] == ["Stripe reconciliation"]
        assert body["is_self"] is False

        own = self._as_agent(client, "ag_a", lambda: client.get("/api/directory/person")).json()
        assert own["is_self"] is True
        assert [a["id"] for a in own["agents"]] == ["ag_a"]


EVIDENCE = "/api/v1/capability-evidence"
HELP = "/api/v1/help-records"


def _auth(user_id: str, email: str) -> dict:
    from app.auth.jwt import create_access_token

    return {"Authorization": f"Bearer {create_access_token(user_id, email)}"}


class TestCapabilityEvidence:
    @pytest.fixture
    def world(self, tmp_path, monkeypatch, pg_engine):
        from src.repositories import agents_repo, users_repo

        from ._parity_sweep_util import build_seeded_client

        client, _admin = build_seeded_client("pg", tmp_path, monkeypatch, pg_engine)
        _set_switches(tmp_path, sections={"capabilities": {"propose_after": 3}})
        for user_id, name in (
            ("owner1", "Olga Owner"),
            ("petra1", "Petra Svobodová"),
            ("karel1", "Karel Novák"),
            ("third1", "Third Person"),
            ("p1", "First Helped"),
            ("p2", "Second Helped"),
            ("p3", "Third Helped"),
        ):
            users_repo().create(id=user_id, email=f"{user_id}@test.com", name=name)
        agents_repo().create(
            id="agent1", owner_user_id="owner1", name="Payout checker", slug="payout-checker", status="ready"
        )
        return client, tmp_path, pg_engine

    def _sql(self, engine, statement: str, **params) -> None:
        import sqlalchemy as sa

        with engine.begin() as conn:
            conn.execute(sa.text(statement), params)

    def _declare(self, holder_kind: str, holder_id: str, name: str) -> str:
        from datetime import UTC, datetime

        from src.repositories import capabilities_repo

        row = capabilities_repo().create(
            {
                "holder_kind": holder_kind,
                "holder_id": holder_id,
                "name": name,
                "state": "declared",
                "confirmed_by_holder_at": datetime.now(UTC),
                "created_by_user_id": holder_id if holder_kind == "person" else "owner1",
            }
        )
        return row["id"]

    def _answered_question(self, engine, question_id: str, addressee: str) -> None:
        self._sql(
            engine,
            "INSERT INTO agent_tasks (id, agent_id, owner_user_id, subject_id, subject_label, topic_session_id, "
            "origin_prompt) VALUES (:t, 'agent1', 'owner1', :t, :t, :t, 'p')",
            t=f"task_{question_id}",
        )
        self._sql(
            engine,
            "INSERT INTO agent_questions (id, task_id, agent_id, asked_by_run_id, addressee_user_id, question_text, "
            "tried_text, state, remind_at, expires_at, answered_at, answer_text) VALUES (:q, :t, 'agent1', :r, :a, "
            "'Which payout file is the SECRET one?', 'tried', 'answered', now(), now() + interval '1 day', now(), "
            "'the SECRET answer')",
            q=question_id,
            t=f"task_{question_id}",
            r=f"run_{question_id}",
            a=addressee,
        )

    def _evidence_items(self, user_id: str) -> list[dict]:
        from src.repositories import notifications_inbox_repo

        rows = notifications_inbox_repo().list_for_user(user_id, limit=100)
        return [r for r in rows if r["kind"] == "capability_evidence"]

    def test_an_answered_question_is_asked_once_confirmed_and_a_decline_is_stored_once(self, world):
        from app.worker.kinds_capability_evidence import run_capability_evidence
        from src.repositories import capabilities_repo, capability_evidence_repo

        client, _tmp, engine = world
        petra_cap = self._declare("person", "petra1", "Payout questions")
        self._declare("person", "karel1", "Ledger fixes")
        self._answered_question(engine, "q1", "petra1")
        self._answered_question(engine, "q2", "karel1")

        assert run_capability_evidence({})["asked"] == 2
        assert run_capability_evidence({})["asked"] == 0
        items = self._evidence_items("owner1")
        assert len(items) == 2
        owner = _auth("owner1", "owner1@test.com")
        needs_you = client.get("/api/notifications", params={"section": "needs_you"}, headers=owner).json()
        in_needs_you = sorted(i["target_id"] for i in needs_you["items"] if i["kind"] == "capability_evidence")
        assert in_needs_you == sorted(i["target_id"] for i in items)

        asks = {i["target_id"]: client.get(f"{EVIDENCE}/{i['target_id']}", headers=owner).json() for i in items}
        [petra_key] = [k for k, a in asks.items() if a["holder"]["person"]["user_id"] == "petra1"]
        [karel_key] = [k for k in asks if k != petra_key]
        ask = asks[petra_key]
        assert ask["kind"] == "question_answered" and ask["state"] == "open"
        assert "Petra Svobodová" in ask["summary"] and "SECRET" not in str(ask)
        assert [c["id"] for c in ask["choices"]] == [petra_cap]
        assert ask["suggested_capability_id"] == petra_cap

        stranger = client.get(f"{EVIDENCE}/{petra_key}", headers=_auth("third1", "third1@test.com"))
        assert stranger.status_code == 404
        assert stranger.json()["detail"]["error"] == "capability_evidence_not_found"

        confirmed = client.post(f"{EVIDENCE}/{petra_key}/confirm", json={}, headers=owner)
        assert confirmed.status_code == 200, confirmed.text
        assert confirmed.json()["state"] == "confirmed"
        again = client.post(f"{EVIDENCE}/{petra_key}/confirm", json={}, headers=owner)
        assert again.status_code == 409 and again.json()["detail"]["error"] == "capability_evidence_decided"
        assert capabilities_repo().get(petra_cap)["state"] == "confirmed"
        assert confirmed.json()["choices"][0]["confirmations"] == 1
        assert {i["target_id"]: i["resolved_at"] is not None for i in self._evidence_items("owner1")}[petra_key]

        declined = client.post(f"{EVIDENCE}/{karel_key}/decline", headers=owner)
        assert declined.status_code == 200 and declined.json()["state"] == "declined"
        assert client.post(f"{EVIDENCE}/{karel_key}/decline", headers=owner).status_code == 409
        stored = capability_evidence_repo().get_by_key(karel_key)
        assert stored["receiver_declined_at"] is not None and stored["receiver_confirmed_at"] is None
        assert run_capability_evidence({})["asked"] == 0

    def test_an_older_ask_still_opens_after_many_newer_pieces_of_work_B13(self, world):
        from app.worker.kinds_capability_evidence import run_capability_evidence
        from src.people.evidence import ASKED_KINDS, DEFAULT_CAP, PERSON_KINDS

        client, _tmp, engine = world
        self._declare("person", "petra1", "Payout questions")
        self._answered_question(engine, "q-old", "petra1")
        assert run_capability_evidence({})["asked"] == 1
        [key] = [i["target_id"] for i in self._evidence_items("owner1")]
        for n in range(DEFAULT_CAP // len(ASKED_KINDS) + 1):
            self._answered_question(engine, f"q-new-{n}", "karel1")
        ask = client.get(f"{EVIDENCE}/{key}", headers=_auth("owner1", "owner1@test.com"))
        assert ask.status_code == 200, ask.text
        assert ask.json()["holder"]["person"]["user_id"] == "petra1"
        for n in range(DEFAULT_CAP // len(PERSON_KINDS) + 1):
            self._answered_question(engine, f"q-petra-{n}", "petra1")
        same = client.get(f"{EVIDENCE}/{key}", headers=_auth("owner1", "owner1@test.com"))
        assert same.status_code == 200, same.text

    def _topic(self, engine, node_id: str, name: str, threads: list[str]) -> None:
        for node, level, parent, label in (
            ("theme1", "theme", None, "Money"),
            ("cat1", "category", "theme1", "Payments"),
            (node_id, "topic", "cat1", name),
        ):
            self._sql(
                engine,
                "INSERT INTO session_taxonomy_nodes (id, level, parent_id, name, status, created_at, updated_at) "
                "VALUES (:id, :level, :parent, :name, 'active', now(), now())",
                id=node,
                level=level,
                parent=parent,
                name=label,
            )
        self._sql(
            engine,
            "INSERT INTO session_topic_runs (id, created_at, completed_at, status) "
            "VALUES ('run1', now(), now(), 'active')",
        )
        self._sql(
            engine,
            "INSERT INTO session_topics (run_id, topic_id, size, centroid, provisional_name, node_id, is_misc) "
            "VALUES ('run1', 1, 3, ARRAY[0.0]::real[], 'cluster', :node, false)",
            node=node_id,
        )
        for thread in threads:
            self._sql(
                engine,
                "INSERT INTO session_topic_assignments (run_id, source, thread_id, topic_id, assigned_at) "
                "VALUES ('run1', 'chat', :th, 1, now())",
                th=thread,
            )

    def _confirmed_help(self, engine, record_id: str, helped: str, session_id: str) -> None:
        self._sql(
            engine,
            "INSERT INTO help_records (id, helper_user_id, helped_user_id, agent_id, session_id, what, state, "
            "decided_at) VALUES (:id, 'owner1', :helped, 'agent1', :s, 'Sorted a refund', 'confirmed', now())",
            id=record_id,
            helped=helped,
            s=session_id,
        )

    def test_confirmed_help_on_one_topic_proposes_once_and_a_dismissal_holds(self, world):
        from app.worker.kinds_capability_evidence import run_capability_evidence
        from src.repositories import capabilities_repo, notifications_inbox_repo

        _client, _tmp, engine = world
        self._topic(engine, "topic_refunds", "Refund disputes", ["s1", "s2", "s3"])
        for n, helped in enumerate(("p1", "p2", "p3"), start=1):
            self._confirmed_help(engine, f"hr{n}", helped, f"s{n}")

        assert run_capability_evidence({})["proposed"] == 1
        owned = capabilities_repo().for_holders([("person", "owner1"), ("agent", "agent1")], ("proposed",))
        [proposal] = owned[("person", "owner1")]
        assert ("agent", "agent1") not in owned
        assert (proposal["name"], proposal["topic_id"], proposal["proposal_evidence_count"]) == (
            "Refund disputes",
            "topic_refunds",
            3,
        )
        rows = notifications_inbox_repo().list_for_user("owner1", limit=50)
        assert [r["target_id"] for r in rows if r["kind"] == "capability_proposal"] == [proposal["id"]]

        capabilities_repo().update(proposal["id"], expect_states=("proposed",), state="dismissed")
        assert run_capability_evidence({})["proposed"] == 0

    def test_accepting_a_proposal_links_the_confirmed_help_and_resolves_its_notification(self, world):
        from app.worker.kinds_capability_evidence import run_capability_evidence
        from src.repositories import capabilities_repo, help_records_repo, notifications_inbox_repo

        client, _tmp, engine = world
        self._topic(engine, "topic_refunds", "Refund disputes", ["s1", "s2", "s3"])
        for n, helped in enumerate(("p1", "p2", "p3"), start=1):
            self._confirmed_help(engine, f"hr{n}", helped, f"s{n}")
        assert run_capability_evidence({})["proposed"] == 1
        [proposal] = capabilities_repo().for_holders([("person", "owner1")], ("proposed",))[("person", "owner1")]

        accepted = client.put(
            f"/api/directory/me/capabilities/{proposal['id']}",
            json={"accept": True},
            headers=_auth("owner1", "owner1@test.com"),
        )
        assert accepted.status_code == 200, accepted.text
        assert {help_records_repo().get(f"hr{n}")["capability_id"] for n in (1, 2, 3)} == {proposal["id"]}
        assert accepted.json()["state"] == "confirmed"
        rows = notifications_inbox_repo().list_for_user("owner1", limit=50)
        [notice] = [r for r in rows if r["kind"] == "capability_proposal"]
        assert notice["resolved_at"] is not None

    def test_a_help_record_links_a_capability_and_the_switch_closes_everything(self, world):
        from app.auth.dependencies import get_current_user
        from app.auth.session_principal import AgentPrincipal
        from app.worker.kinds_capability_evidence import run_capability_evidence
        from src.repositories import capabilities_repo, help_records_repo

        client, tmp_path, _engine = world
        payouts = self._declare("person", "owner1", "Payouts")
        client.app.dependency_overrides[get_current_user] = lambda: AgentPrincipal(
            session_id="sess1",
            agent_id="agent1",
            owner_user_id="owner1",
            owner_email="owner1@test.com",
            intersection={},
            caller_user_id="p1",
            caller_email="p1@test.com",
        )
        try:
            named = client.post(HELP, json={"what": "Reconciled payouts", "capability": " PAYOUTS "})
            unknown = client.post(HELP, json={"what": "Fixed a report", "capability": "Nothing like it"})
        finally:
            client.app.dependency_overrides.pop(get_current_user, None)
        assert named.status_code == 201, named.text
        assert named.json()["capability"]["id"] == payouts
        assert unknown.status_code == 201 and unknown.json()["capability"] is None

        p1 = _auth("p1", "p1@test.com")
        decide = f"{HELP}/{unknown.json()['id']}/decide"
        bad = client.post(decide, json={"decision": "confirm", "capability_id": "cap_x"}, headers=p1)
        assert bad.status_code == 400 and bad.json()["detail"]["error"] == "capability_evidence_choice_invalid"
        kept = client.post(f"{HELP}/{named.json()['id']}/decide", json={"decision": "confirm"}, headers=p1)
        assert kept.status_code == 200 and kept.json()["capability"]["id"] == payouts
        assert capabilities_repo().get(payouts)["state"] == "confirmed"

        other = client.post(decide, json={"decision": "confirm", "new_capability": "Refund disputes"}, headers=p1)
        assert other.status_code == 200, other.text
        assert other.json()["capability"] is None
        created = capabilities_repo().get(help_records_repo().get(unknown.json()["id"])["capability_id"])
        assert (created["name"], created["state"], created["holder_id"]) == ("Refund disputes", "proposed", "owner1")
        owner_view = client.get(HELP, params={"as": "helper"}, headers=_auth("owner1", "owner1@test.com"))
        shown = {i["id"]: i["capability"] for i in owner_view.json()["data"]}
        assert shown[unknown.json()["id"]]["id"] == created["id"]
        helped_view = client.get(HELP, params={"as": "helped"}, headers=p1)
        assert {i["id"]: i["capability"] for i in helped_view.json()["data"]}[unknown.json()["id"]] is None

        _set_switches(tmp_path, people=False)
        owner = _auth("owner1", "owner1@test.com")
        assert client.get(f"{EVIDENCE}/ev_x", headers=owner).status_code == 409
        for action in ("confirm", "decline"):
            off = client.post(f"{EVIDENCE}/ev_x/{action}", json={}, headers=owner)
            assert off.status_code == 409 and off.json()["detail"]["error"] == "people_disabled"
        assert run_capability_evidence({}) == {"skipped": "people_disabled"}

    def test_hiding_the_only_confirmed_help_record_returns_the_capability_to_declared(self, world):
        from src.repositories import capabilities_repo

        client, _tmp, engine = world
        payouts = self._declare("person", "owner1", "Payouts")
        self._confirmed_help(engine, "hr_only", "p1", "s1")
        self._sql(engine, "UPDATE help_records SET capability_id = :c WHERE id = 'hr_only'", c=payouts)
        from src.people.capabilities import recompute

        assert recompute(payouts)["state"] == "confirmed"
        hidden = client.post(f"{HELP}/hr_only/decide", json={"decision": "hide"}, headers=_auth("p1", "p1@test.com"))
        assert hidden.status_code == 200, hidden.text
        row = capabilities_repo().get(payouts)
        assert row["state"] == "declared" and row["last_evidence_at"] is None
