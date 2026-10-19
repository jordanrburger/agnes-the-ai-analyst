"""The single-source invariant of the scheduled-agents UX work, end to end on
Postgres: every surface that says how many schedules need you says the SAME
number — the agent cards on /agents, the attention API
and the owner-wide schedules API. A regression in any one predicate shows up
here as one surface disagreeing with the rest."""

from __future__ import annotations

import json
import re
import uuid
from datetime import UTC, datetime, timedelta

import pytest

pytestmark = pytest.mark.pg_only


@pytest.fixture
def pg_env(seeded_app_both):
    if seeded_app_both["backend"] == "duckdb":
        pytest.skip("run outcomes are Postgres-only")
    return seeded_app_both


def _run(runs, rid, agent, sid, status, hours, **kw):
    runs.open_run(
        id=rid,
        agent_id=agent,
        owner_user_id="analyst1",
        trigger_kind=kw.pop("kind", "schedule"),
        prompt="p",
        trigger_ref=sid,
        started_at=datetime.now(UTC) - timedelta(hours=hours),
        **kw,
    )
    runs.close_run(rid, status, error_code="boom" if status == "failed" else None)


def test_every_surface_says_the_same_number(pg_env):
    from src.repositories import agent_runs_repo, agent_schedules_repo, agents_repo

    a1, a2 = str(uuid.uuid4()), str(uuid.uuid4())
    agents_repo().create(id=a1, owner_user_id="analyst1", name="Delivery Health", slug="dh", status="ready")
    agents_repo().create(id=a2, owner_user_id="analyst1", name="Pipeline Watch", slug="pw", status="ready")
    s = agent_schedules_repo()
    for sid, agent in (("s_many", a1), ("s_mixed", a1), ("s_healed", a2), ("s_now", a2), ("s_ok", a2)):
        s.create(id=sid, agent_id=agent, name=sid, schedule="every 1h", prompt="p")
    r = agent_runs_repo()
    for i in range(4):  # one schedule failing repeatedly: ONE problem
        _run(r, f"many_{i}", a1, "s_many", "failed", 10 - i)
    _run(r, "mixed_q", a1, "s_mixed", "needs_input", 3)  # a question counts
    _run(r, "healed_bad", a2, "s_healed", "failed", 5)  # …but a later success clears it (D1)
    _run(r, "healed_ok", a2, "s_healed", "succeeded", 1)
    _run(r, "now_bad", a2, "s_now", "failed", 2, triggered_by_user_id="analyst1")  # Run now: not news (D5)
    _run(r, "ok", a2, "s_ok", "succeeded", 1)
    _run(r, "chat_bad", a1, None, "failed", 1, kind="chat")  # a chat turn never counts

    client, headers = pg_env["client"], {"Authorization": f"Bearer {pg_env['analyst_token']}"}
    cookies = {"access_token": pg_env["analyst_token"]}
    expected = 2  # s_many, s_mixed

    api = client.get("/api/v1/agent-runs/attention", headers=headers).json()["count"]
    owner_wide = client.get("/api/v1/agent-schedules", headers=headers).json()
    agents_html = client.get("/_legacy/agents", cookies=cookies).text

    assert api == expected
    assert owner_wide["attention_total"] == expected
    assert sum(1 for row in owner_wide["data"] if row["attention_count"]) == expected
    cards = re.search(r'<script type="application/json" id="ag-attention-data">(.*?)</script>', agents_html)
    assert cards and sum(json.loads(cards.group(1)).values()) == expected, "agent cards"
    assert f"{expected} schedules need you" in agents_html, "the /agents notice"
    index = client.get("/api/v1/agents/index", headers=headers).json()["agents"]
    listed = {a["id"] for a in index if a["asking"] or a["failed"] or a["stuck"]}
    assert listed == {a1, a2}, "the agents the list marks"
    inbox = client.get("/api/notifications", params={"section": "needs_you"}, headers=headers).json()["items"]
    assert [i for i in inbox if i["kind"] == "agent_schedule_attention"] == [], "agent problems stay off the Inbox"
    assert client.get("/api/notifications/unread-count", headers=headers).json()["needs_you"] == 0


def test_transferring_an_agent_moves_its_problems_to_the_new_owner(pg_env):
    from src.repositories import agent_runs_repo, agent_schedules_repo, agents_repo

    agent = str(uuid.uuid4())
    agents_repo().create(id=agent, owner_user_id="analyst1", name="Churn watch", slug="cw", status="ready")
    agent_schedules_repo().create(id="s_churn", agent_id=agent, name="s_churn", schedule="every 1h", prompt="p")
    _run(agent_runs_repo(), "churn_bad", agent, "s_churn", "failed", 2)

    client = pg_env["client"]
    analyst = {"Authorization": f"Bearer {pg_env['analyst_token']}"}
    admin = {"Authorization": f"Bearer {pg_env['admin_token']}"}
    assert client.get("/api/v1/agent-runs/attention", headers=analyst).json()["count"] == 1
    moved = client.post(
        f"/api/admin/agents/{agent}/transfer-ownership", json={"new_owner_user_id": "admin1"}, headers=admin
    )
    assert moved.status_code == 200, moved.text

    assert client.get("/api/v1/agent-runs/attention", headers=analyst).json()["count"] == 0
    assert client.get("/api/v1/agent-runs/attention", headers=admin).json()["count"] == 1
