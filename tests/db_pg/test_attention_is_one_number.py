"""The single-source invariant of the scheduled-agents UX work, end to end on
Postgres: every surface that says how many schedules need you says the SAME
number — the rail badge, the Schedules tab's count, the Needs-you panel's
lines, the rows carrying a dot, the agent cards on /agents, the attention API
and the owner-wide schedules API. A regression in any one predicate shows up
here as one surface disagreeing with the rest."""

from __future__ import annotations

import json
import re
import uuid
from datetime import UTC, datetime, timedelta

import pytest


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
    schedules_html = client.get("/_legacy/agents/schedules", cookies=cookies).text
    agents_html = client.get("/agents", cookies=cookies).text

    assert api == expected
    assert owner_wide["attention_total"] == expected
    assert sum(1 for row in owner_wide["data"] if row["attention_count"]) == expected
    assert schedules_html.count('data-needs-schedule="') == expected, "Needs-you panel lines"
    assert schedules_html.count('data-needs-attention="1"') == expected, "rows with a dot"
    assert re.search(r'class="rail-i-attn"[^>]*>\s*' + str(expected) + r'\s*<', schedules_html), "rail badge"
    assert f'data-attention-total="{expected}"' in schedules_html, "the Schedules tab's own number"
    cards = re.search(r'<script type="application/json" id="ag-attention-data">(.*?)</script>', agents_html)
    assert cards and sum(json.loads(cards.group(1)).values()) == expected, "agent cards"
    assert f"{expected} schedules need you" in agents_html, "the /agents notice"
