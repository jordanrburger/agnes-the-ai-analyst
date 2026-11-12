from __future__ import annotations

import pytest
import sqlalchemy as sa
from hypothesis import strategies as st
from hypothesis.stateful import RuleBasedStateMachine, invariant, precondition, rule, run_state_machine_as_test

from tests.db_pg._stateful import STATEFUL_SETTINGS
from tests.db_pg.test_artifacts_api_pg import _auth, _skip_unless_pg

pytestmark = pytest.mark.pg_only

OUTCOMES = ("accepted", "accepted", "accepted", "rejected", "deferred")


@pytest.fixture(autouse=True)
def _artifacts_env(monkeypatch):
    from tests.artifacts.fakes import FakeObjectStore

    store = FakeObjectStore()
    monkeypatch.setattr("src.artifacts.store.artifacts_object_store", lambda: store)
    monkeypatch.setenv("AGNES_ARTIFACTS_ENABLED", "1")
    monkeypatch.setenv("AGNES_ARTIFACTS_HOST", "hub.agnes.example.com")
    monkeypatch.setenv("AGNES_ARTIFACTS_EXTERNAL_ACCESS", "allow")


class DecisionLifecycle(RuleBasedStateMachine):
    client = None
    headers = None
    engine = None

    def __init__(self) -> None:
        super().__init__()
        made = self.client.post(
            "/api/artifacts", json={"markdown": "# Doc\n\nv1", "title": "Doc"}, headers=self.headers
        )
        assert made.status_code == 201, made.text
        self.artifact_id = made.json()["id"]
        self.decisions: dict[str, dict] = {}
        self.live_versions = {1}
        self.final = False
        self.counter = 0

    def _url(self, suffix: str = "") -> str:
        return f"/api/artifacts/{self.artifact_id}{suffix}"

    def _rows(self) -> dict[str, dict]:
        with self.engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "SELECT id, supersedes_id, outcome, version_number, title FROM artifact_decisions "
                        "WHERE artifact_id = :a"
                    ),
                    {"a": self.artifact_id},
                )
                .mappings()
                .all()
            )
        return {r["id"]: dict(r) for r in rows}

    def _successor(self, decision_id: str) -> str | None:
        return next((i for i, d in self.decisions.items() if d["supersedes_id"] == decision_id), None)

    def _supersede_refusal(self, own_id: str | None, target_id: str | None) -> bool:
        if target_id is None:
            return False
        if target_id == own_id:
            return True
        target = self.decisions.get(target_id)
        if target is None or target["outcome"] != "accepted":
            return True
        successor = self._successor(target_id)
        if successor is not None and successor != own_id:
            return True
        cursor = target_id
        seen = set()
        while cursor is not None and cursor not in seen:
            if own_id is not None and cursor == own_id:
                return True
            seen.add(cursor)
            cursor = self.decisions[cursor]["supersedes_id"] if cursor in self.decisions else None
        return False

    def _pick(self, data) -> str:
        index = data.draw(st.integers(0, 10_000))
        ordered = list(self.decisions) + ["adc_missing"]
        return ordered[index % len(ordered)]

    def _checked(self, response, refused: bool, before: dict) -> None:
        if refused:
            assert 400 <= response.status_code < 500, response.text
            assert self._rows() == before
        else:
            assert response.status_code in (200, 201, 204), response.text

    @rule(
        data=st.data(),
        outcome=st.sampled_from(OUTCOMES),
        version=st.one_of(st.none(), st.integers(1, 6)),
        supersede=st.booleans(),
    )
    def create(self, data, outcome, version, supersede) -> None:
        target = self._pick(data) if supersede else None
        refused = (version is not None and version not in self.live_versions) or self._supersede_refusal(None, target)
        before = self._rows()
        response = self.client.post(
            self._url("/decisions"),
            json={"title": "D", "outcome": outcome, "version_number": version, "supersedes_id": target},
            headers=self.headers,
        )
        self._checked(response, refused, before)
        if not refused:
            self.decisions[response.json()["id"]] = {
                "outcome": outcome,
                "supersedes_id": target,
                "version_number": version,
            }

    @rule(data=st.data(), outcome=st.sampled_from(OUTCOMES))
    def update_outcome(self, data, outcome) -> None:
        decision_id = self._pick(data)
        known = decision_id in self.decisions
        refused = not known or (outcome != "accepted" and self._successor(decision_id) is not None)
        before = self._rows()
        response = self.client.patch(
            self._url(f"/decisions/{decision_id}"), json={"outcome": outcome}, headers=self.headers
        )
        self._checked(response, refused, before)
        if not refused:
            self.decisions[decision_id]["outcome"] = outcome

    def _superseded_ids(self) -> list[str]:
        return [i for i in self.decisions if self._successor(i) is not None]

    def _open_heads(self) -> list[str]:
        return [i for i, d in self.decisions.items() if d["outcome"] == "accepted" and self._successor(i) is None]

    @rule(index=st.integers(0, 10_000))
    def supersede_an_accepted_head(self, index) -> None:
        heads = self._open_heads()
        if not heads:
            response = self.client.post(self._url("/decisions"), json={"title": "Seed"}, headers=self.headers)
            assert response.status_code == 201, response.text
            self.decisions[response.json()["id"]] = {
                "outcome": "accepted",
                "supersedes_id": None,
                "version_number": None,
            }
            return
        target = heads[index % len(heads)]
        response = self.client.post(
            self._url("/decisions"), json={"title": "Newer", "supersedes_id": target}, headers=self.headers
        )
        assert response.status_code == 201, response.text
        self.decisions[response.json()["id"]] = {
            "outcome": "accepted",
            "supersedes_id": target,
            "version_number": None,
        }

    @precondition(lambda self: bool(self._superseded_ids()))
    @rule(index=st.integers(0, 10_000), outcome=st.sampled_from(("rejected", "deferred")))
    def change_outcome_of_a_superseded_decision(self, index, outcome) -> None:
        superseded = self._superseded_ids()
        decision_id = superseded[index % len(superseded)]
        before = self._rows()
        response = self.client.patch(
            self._url(f"/decisions/{decision_id}"), json={"outcome": outcome}, headers=self.headers
        )
        self._checked(response, True, before)

    @rule(data=st.data(), supersede=st.booleans())
    def update_supersedes(self, data, supersede) -> None:
        decision_id = self._pick(data)
        target = self._pick(data) if supersede else None
        refused = decision_id not in self.decisions or self._supersede_refusal(decision_id, target)
        before = self._rows()
        response = self.client.patch(
            self._url(f"/decisions/{decision_id}"), json={"supersedes_id": target}, headers=self.headers
        )
        self._checked(response, refused, before)
        if not refused:
            self.decisions[decision_id]["supersedes_id"] = target

    @rule(
        data=st.data(),
        title=st.sampled_from(["New title", "", "   "]),
        version=st.one_of(st.none(), st.integers(1, 6)),
    )
    def update_other_fields(self, data, title, version) -> None:
        decision_id = self._pick(data)
        refused = (
            decision_id not in self.decisions
            or not title.strip()
            or (version is not None and version not in self.live_versions)
        )
        before = self._rows()
        response = self.client.patch(
            self._url(f"/decisions/{decision_id}"),
            json={"title": title, "version_number": version, "statement": "s"},
            headers=self.headers,
        )
        self._checked(response, refused, before)
        if not refused:
            self.decisions[decision_id]["version_number"] = version

    @rule(data=st.data())
    def delete_decision(self, data) -> None:
        decision_id = self._pick(data)
        known = decision_id in self.decisions
        response = self.client.delete(self._url(f"/decisions/{decision_id}"), headers=self.headers)
        assert response.status_code == (204 if known else 404), response.text
        if known:
            del self.decisions[decision_id]
            for other in self.decisions.values():
                if other["supersedes_id"] == decision_id:
                    other["supersedes_id"] = None

    @rule(number=st.integers(1, 6))
    def delete_version(self, number) -> None:
        head = max(self.live_versions)
        refused = self.final or number not in self.live_versions or number == head or len(self.live_versions) <= 1
        before = self._rows()
        response = self.client.delete(self._url(f"/versions/{number}"), headers=self.headers)
        self._checked(response, refused, before)
        if not refused:
            self.live_versions.discard(number)
            for decision in self.decisions.values():
                if decision["version_number"] == number:
                    decision["version_number"] = None

    @rule()
    def publish_version(self) -> None:
        self.counter += 1
        head = max(self.live_versions)
        response = self.client.post(
            self._url("/versions"),
            json={"markdown": f"# Doc\n\nrevision {self.counter}", "base_version": head},
            headers=self.headers,
        )
        if self.final:
            assert 400 <= response.status_code < 500, response.text
            return
        assert response.status_code == 201, response.text
        self.live_versions.add(response.json()["number"])

    @rule(final=st.booleans())
    def set_final(self, final) -> None:
        response = self.client.patch(self._url(), json={"status": "final" if final else "draft"}, headers=self.headers)
        assert response.status_code == 200, response.text
        self.final = final

    @invariant()
    def store_matches_model_and_is_consistent(self) -> None:
        rows = self._rows()
        assert set(rows) == set(self.decisions)
        successors: dict[str, int] = {}
        for row in rows.values():
            parent = row["supersedes_id"]
            assert row["version_number"] == self.decisions[row["id"]]["version_number"]
            assert row["outcome"] == self.decisions[row["id"]]["outcome"]
            assert parent == self.decisions[row["id"]]["supersedes_id"]
            if parent is not None:
                assert parent in rows
                successors[parent] = successors.get(parent, 0) + 1
                assert rows[parent]["outcome"] == "accepted"
            if row["version_number"] is not None:
                assert row["version_number"] in self.live_versions
        assert all(count == 1 for count in successors.values())
        for start in rows:
            seen = set()
            cursor = start
            while cursor is not None:
                assert cursor not in seen
                seen.add(cursor)
                cursor = rows[cursor]["supersedes_id"]


@pytest.mark.timeout(180)
def test_decision_lifecycle_holds_its_invariants(state_backend, seeded_app_both, pg_engine):
    _skip_unless_pg(state_backend)
    machine = type(
        "BoundDecisionLifecycle",
        (DecisionLifecycle,),
        {
            "client": seeded_app_both["client"],
            "headers": _auth(seeded_app_both["analyst_token"]),
            "engine": pg_engine,
        },
    )
    run_state_machine_as_test(machine, settings=STATEFUL_SETTINGS)
