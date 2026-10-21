from __future__ import annotations

import json
import re
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def web_client(tmp_path, monkeypatch, shared_app):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("TESTING", "1")
    monkeypatch.setenv("JWT_SECRET_KEY", "test-secret-key-min-32-characters!!")
    for sub in ("state", "analytics", "extracts"):
        (tmp_path / sub).mkdir()
    from src.db import close_system_db

    close_system_db()
    yield TestClient(shared_app)
    close_system_db()


def _login(client: TestClient, user_id: str, email: str, *, admin: bool = False) -> dict:
    from argon2 import PasswordHasher

    from src.db import get_system_db
    from src.repositories.users import UserRepository
    from tests.helpers.auth import grant_admin

    conn = get_system_db()
    UserRepository(conn).create(
        id=user_id, email=email, name=user_id.title(), password_hash=PasswordHasher().hash("Pass1234!")
    )
    if admin:
        grant_admin(conn, user_id)
    conn.close()
    resp = client.post("/auth/token", json={"email": email, "password": "Pass1234!"})
    assert resp.status_code == 200, resp.text
    return {"access_token": resp.json()["access_token"]}


def _agent(agent_id: str, name: str, owner: str, status: str = "ready", **extra) -> None:
    from src.repositories import agents_repo

    agents_repo().create(id=agent_id, owner_user_id=owner, name=name, slug=agent_id, status=status, **extra)


def test_index_lists_the_callers_agents_as_cards(web_client):
    cookie = _login(web_client, "dana", "dana@test.com")
    _agent("close-checker", "Close checker", "dana")
    _agent("scratch", "Scratch", "dana", status="draft")

    resp = web_client.get("/api/v1/agents/index", cookies=cookie)

    assert resp.status_code == 200, resp.text
    body = resp.json()
    by_id = {a["id"]: a for a in body["agents"]}
    assert by_id["close-checker"]["status"] == "ready"
    assert by_id["scratch"]["status"] == "draft"
    assert by_id["close-checker"]["mine"] is True
    assert by_id["close-checker"]["editable"] is True
    assert by_id["close-checker"]["ownership"]["kind"] == "mine"
    assert {"attention_total", "chat_enabled", "can_chat", "is_admin"} <= body.keys()


def test_index_carries_each_agents_last_run_state(web_client, monkeypatch):
    from app.services import agent_activity

    cookie = _login(web_client, "dana", "dana@test.com")
    _agent("churn", "Churn watch", "dana")
    _agent("digest", "Digest", "dana")
    rows = [
        {"agent_id": "churn", "last_run": {"status": "running"}, "attention_count": 0},
        {"agent_id": "digest", "last_run": {"status": "failed"}, "attention_count": 1},
    ]
    monkeypatch.setattr(agent_activity, "owner_schedules", lambda *a, **k: type("Owner", (), {"rows": rows})())

    agents = {a["id"]: a for a in web_client.get("/api/v1/agents/index", cookies=cookie).json()["agents"]}

    assert agents["churn"]["running"] is True
    assert agents["digest"]["running"] is False
    assert agents["digest"]["failed"] is True
    assert agents["churn"]["failed"] is False
    assert agents["digest"]["attention"] == 1
    assert agents["churn"]["attention"] == 0


def test_a_failure_the_owner_marked_handled_is_not_failed(web_client, monkeypatch):
    from app.services import agent_activity

    cookie = _login(web_client, "dana", "dana@test.com")
    _agent("handled", "Handled", "dana")
    _agent("manual", "Manual", "dana")
    rows = [
        {
            "agent_id": "handled",
            "last_run": {"status": "failed", "acknowledged_at": "2026-10-10T08:00:00+00:00"},
            "attention_count": 0,
        },
        {"agent_id": "manual", "last_run": {"status": "failed", "acknowledged_at": None}, "attention_count": 0},
    ]
    monkeypatch.setattr(agent_activity, "owner_schedules", lambda *a, **k: type("Owner", (), {"rows": rows})())

    agents = {a["id"]: a for a in web_client.get("/api/v1/agents/index", cookies=cookie).json()["agents"]}

    assert agents["handled"]["failed"] is False
    assert agents["manual"]["failed"] is True


def test_index_tells_a_question_from_a_failure_waiting_on_the_owner(web_client, monkeypatch):
    from app.services import agent_activity

    cookie = _login(web_client, "dana", "dana@test.com")
    _agent("asks", "Asks", "dana")
    _agent("fails", "Fails", "dana")
    _agent("both", "Both", "dana")
    failing = {"last_status": "failed", "all_failed": True}
    asking = {"last_status": "needs_input", "all_failed": False}
    rows = [
        {"agent_id": "asks", "last_run": {"status": "needs_input"}, "attention_count": 1, "attention_summary": asking},
        {
            "agent_id": "fails",
            "last_run": {"status": "running"},
            "attention_count": 3,
            "attention_summary": failing,
        },
        {"agent_id": "both", "last_run": {"status": "succeeded"}, "attention_count": 1, "attention_summary": asking},
        {"agent_id": "both", "last_run": {"status": "failed"}, "attention_count": 1, "attention_summary": failing},
    ]
    monkeypatch.setattr(agent_activity, "owner_schedules", lambda *a, **k: type("Owner", (), {"rows": rows})())

    agents = {a["id"]: a for a in web_client.get("/api/v1/agents/index", cookies=cookie).json()["agents"]}

    assert (agents["asks"]["asking"], agents["asks"]["failed"]) == (1, False)
    assert (agents["fails"]["asking"], agents["fails"]["failed"], agents["fails"]["running"]) == (0, True, True)
    assert (agents["both"]["asking"], agents["both"]["failed"], agents["both"]["attention"]) == (1, True, 2)


def _share(agent_id: str, member: str) -> None:
    from src.repositories import resource_grants_repo, user_group_members_repo, user_groups_repo

    grp = user_groups_repo().create(name=f"share-{agent_id}-{member}", created_by="dana")
    user_group_members_repo().add_member(member, grp["id"], source="admin", added_by="dana")
    resource_grants_repo().create(grp["id"], "agent", agent_id, assigned_by="dana")


class _HealthRepo:
    def __init__(self, found):
        self.found = found
        self.calls = []

    def schedule_health_for_agents(self, agent_ids, *, since):
        self.calls.append(sorted(agent_ids))
        return {a: v for a, v in self.found.items() if a in agent_ids}


class TestOwnerRunStatus:
    def test_a_recipient_never_sees_the_owners_run_status(self, web_client, monkeypatch):
        from datetime import UTC, datetime, timedelta

        from app.services import agent_activity

        dana = _login(web_client, "dana", "dana@test.com")
        tomas = _login(web_client, "tomas", "tomas@test.com")
        _agent("close", "Close checker", "dana")
        _share("close", "tomas")
        started = datetime.now(UTC) - timedelta(hours=7)
        repo = _HealthRepo(
            {
                "close": {
                    "runs": 1,
                    "failed": 0,
                    "last_run_at": started,
                    "last_status": "running",
                    "oldest_active_at": started,
                }
            }
        )
        monkeypatch.setattr(agent_activity, "agent_runs_repo", lambda: repo)

        mine = {a["id"]: a for a in web_client.get("/api/v1/agents/index", cookies=dana).json()["agents"]}
        theirs = {a["id"]: a for a in web_client.get("/api/v1/agents/index", cookies=tomas).json()["agents"]}

        assert mine["close"]["stuck"] is True
        assert theirs["close"]["stuck"] is False
        assert "owner_health" not in theirs["close"]
        assert repo.calls == [["close"]]


def test_a_recipient_can_tell_the_owner_runs_it_on_a_schedule(web_client):
    from src.repositories import agent_schedules_repo

    dana = _login(web_client, "dana", "dana@test.com")
    tomas = _login(web_client, "tomas", "tomas@test.com")
    _agent("close", "Close checker", "dana")
    _share("close", "tomas")
    agent_schedules_repo().create(id="s1", agent_id="close", name="Weekdays", schedule="daily 06:00", prompt="p")
    agent_schedules_repo().create(id="s2", agent_id="close", name="Old", schedule="daily 07:00", prompt="p")
    agent_schedules_repo().update("s2", enabled=False)

    mine = {a["id"]: a for a in web_client.get("/api/v1/agents/index", cookies=dana).json()["agents"]}
    theirs = {a["id"]: a for a in web_client.get("/api/v1/agents/index", cookies=tomas).json()["agents"]}

    assert mine["close"]["counts"]["schedules"] == 2
    assert theirs["close"]["counts"]["schedules"] == 1


def test_the_stuck_threshold_matches_the_client():
    from pathlib import Path

    from src.agent_runs import STUCK_AFTER

    timing = json.loads(
        (Path(__file__).resolve().parents[1] / "web/src/features/agent-schedules/runTiming.json").read_text()
    )
    assert timing["stuck_after_minutes"] * 60 == STUCK_AFTER.total_seconds()


def test_index_does_not_show_someone_elses_private_agent(web_client):
    cookie = _login(web_client, "dana", "dana@test.com")
    _login(web_client, "finn", "finn@test.com")
    _agent("finns", "Finn's private agent", "finn")

    ids = [a["id"] for a in web_client.get("/api/v1/agents/index", cookies=cookie).json()["agents"]]

    assert "finns" not in ids


def test_index_requires_a_session(web_client):
    assert web_client.get("/api/v1/agents/index").status_code in (401, 403)


def test_ingredient_labels_fall_back_to_a_readable_name():
    from app.api.agents_admin import _ingredient_label

    assert _ingredient_label("curated-analytics-skills/sql-helper") == "Sql helper"
    assert _ingredient_label("pkg_finance_ledger") == "Pkg finance ledger"


class TestBuilderAddress:
    def test_the_builder_has_its_own_address(self, web_client):
        cookie = _login(web_client, "dana", "dana@test.com")

        resp = web_client.get("/agents/build?open=x", cookies=cookie)

        assert resp.status_code == 200
        viewer = re.search(r'<script type="application/json" id="ag-viewer">(.*?)</script>', resp.text)
        assert viewer is not None
        assert json.loads(viewer.group(1))["builder_only"] is True

    def test_the_legacy_list_is_not_builder_only(self, web_client):
        cookie = _login(web_client, "dana", "dana@test.com")

        resp = web_client.get("/_legacy/agents", cookies=cookie)

        assert resp.status_code == 200
        viewer = re.search(r'<script type="application/json" id="ag-viewer">(.*?)</script>', resp.text)
        assert viewer is not None
        assert json.loads(viewer.group(1))["builder_only"] is False

    def test_the_list_address_serves_the_spa_shell(self, web_client):
        cookie = _login(web_client, "dana", "dana@test.com")

        resp = web_client.get("/agents", cookies=cookie)

        assert resp.status_code == 200
        assert 'id="agnes-spa"' in resp.text
        assert 'id="ag-viewer"' not in resp.text

    def test_a_builder_link_on_the_list_address_lands_on_the_builder(self, web_client):
        cookie = _login(web_client, "dana", "dana@test.com")

        resp = web_client.get("/agents?new=1", cookies=cookie, follow_redirects=False)

        assert resp.status_code in (302, 307)
        assert resp.headers["location"] == "/agents/build?new=1"


class TestOldLinksReachTheBuilder:
    @pytest.mark.parametrize(
        ("query", "target"),
        [
            ({"open": "a1", "section": "schedules"}, "/agents/build?open=a1&section=schedules"),
            ({"new": "1"}, "/agents/build?new=1"),
            ({"template": "t9"}, "/agents/build?template=t9"),
        ],
    )
    def test_builder_links_redirect(self, query, target):
        from app.web.spa import REDIRECTS

        assert REDIRECTS["agents_builder"](SimpleNamespace(query_params=query), None) == target

    @pytest.mark.parametrize(
        "query", [{}, {"q": "close"}, {"open": "a1"}, {"open": "a1", "share": "1"}, {"from_template": "1"}]
    )
    def test_list_links_stay_on_the_list(self, query):
        from app.web.spa import REDIRECTS

        assert REDIRECTS["agents_builder"](SimpleNamespace(query_params=query), None) is None
