"""Adoption dashboard endpoints — behaviour + dual-backend parity.

Every assertion runs twice via ``seeded_app_both`` (DuckDB and Postgres),
so this doubles as the cross-engine contract test for the new
``adoption_*`` repository methods: the HTTP layer reads them through
``usage_repo()`` (the backend factory), and identical assertions must
hold on both engines.

Seeds go through ``usage_repo()`` so the write lands on whichever backend
the parametrized fixture selected. Data is timestamped a few days back so
it falls inside the 7d/30d windows (and the 30-day trend series) but
outside the 24h window — which lets us assert the window toggle actually
re-scopes.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone


def _h(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _when() -> datetime:
    # 3 days ago: inside 7d/30d + the 30-entry trend series, outside 24h.
    return datetime.now(timezone.utc) - timedelta(days=3)


def _event(*, username, user_id=None, tool_name=None, skill_name=None, is_error=False, occurred_at=None) -> dict:
    eid = uuid.uuid4().hex
    return {
        "id": eid,
        "session_id": f"sess-{eid[:8]}",
        "session_file": f"{username}/{eid[:8]}.jsonl",
        "username": username,
        "user_id": user_id,
        "event_uuid": None,
        "parent_uuid": None,
        "event_type": "tool_use",
        "tool_name": tool_name,
        "skill_name": skill_name,
        "subagent_type": None,
        "command_name": None,
        "is_error": is_error,
        "source": "claude_code",
        "ref_id": None,
        "model": "claude-x",
        "cwd": None,
        "occurred_at": occurred_at or _when(),
    }


def _summary(*, session_file, username, user_id=None, **over) -> dict:
    when = over.get("started_at", _when())
    return {
        "session_file": session_file,
        "session_id": session_file.split("/", 1)[-1],
        "username": username,
        "user_id": user_id,
        "started_at": when,
        "ended_at": when,
        "active_seconds": over.get("active_seconds", 0),
        "wall_seconds": over.get("wall_seconds", 0),
        "user_messages": over.get("user_messages", 0),
        "assistant_messages": 0,
        "tool_calls": over.get("tool_calls", 0),
        "tool_errors": over.get("tool_errors", 0),
        "mcp_calls": over.get("mcp_calls", 0),
        "subagent_dispatches": over.get("subagent_dispatches", 0),
        "skill_invocations": over.get("skill_invocations", 0),
        "input_tokens": over.get("input_tokens", 0),
        "output_tokens": over.get("output_tokens", 0),
        "cache_read_tokens": 0,
        "cache_creation_tokens": 0,
        "primary_model": over.get("primary_model", "claude-x"),
    }


def _seed_overall(repo) -> None:
    """Two users. alice: 1h active, 5 skills, 10 prompts, 1500 tokens;
    bob: 0.5h active, 2 skills, 4 prompts, 300 tokens."""
    repo.upsert_summary(
        _summary(
            session_file="alice@test.com/s1.jsonl",
            username="alice@test.com",
            active_seconds=3600,
            wall_seconds=7200,
            user_messages=10,
            skill_invocations=5,
            tool_calls=10,
            tool_errors=1,
            mcp_calls=5,
            subagent_dispatches=1,
            input_tokens=1000,
            output_tokens=500,
            primary_model="claude-opus",
        ),
        processor_version=1,
    )
    repo.upsert_summary(
        _summary(
            session_file="bob@test.com/s2.jsonl",
            username="bob@test.com",
            active_seconds=1800,
            wall_seconds=3600,
            user_messages=4,
            skill_invocations=2,
            tool_calls=4,
            tool_errors=0,
            input_tokens=200,
            output_tokens=100,
            primary_model="claude-haiku",
        ),
        processor_version=1,
    )
    repo.upsert_events(
        [
            _event(username="alice@test.com", tool_name="Bash", skill_name="grpn:foo"),
            _event(username="alice@test.com", tool_name="Read", skill_name="grpn:foo"),
            _event(username="bob@test.com", tool_name="Read", skill_name="bar"),
        ],
        processor_version=1,
    )


# ---------------------------------------------------------------------------
# /api/admin/adoption/kpis
# ---------------------------------------------------------------------------


def test_adoption_kpis(seeded_app_both):
    from src.repositories import usage_repo

    _seed_overall(usage_repo())

    r = seeded_app_both["client"].get(
        "/api/admin/adoption/kpis?window=7d",
        headers=_h(seeded_app_both["admin_token"]),
    )
    assert r.status_code == 200, r.text
    b = r.json()
    assert b["window"] == "7d"
    assert b["active_users"] == 2
    assert b["active_seconds"] == 5400
    assert b["active_hours"] == 1.5  # 5400 / 3600
    assert b["wall_hours"] == 3.0  # 10800 / 3600
    assert b["sessions"] == 2
    assert b["prompts"] == 14
    assert b["skill_invocations"] == 7
    assert b["distinct_skills"] == 2  # grpn:foo + bar (from events)
    assert b["tokens"] == 1800
    # ALL calls: alice 10 native + 5 MCP + 1 subagent, bob 4 native.
    assert b["tool_calls"] == 20
    assert b["tool_errors"] == 1


def test_adoption_kpis_excludes_synthetic_sessions(seeded_app_both):
    """Adoption KPIs and the digest's session KPI must agree.

    The digest renders BOTH in one report. If only one filters the `<synthetic>`
    processing artifact, the report shows two different numbers under two tiles
    both labelled "Sessions". Regression guard for that divergence.
    """
    from src.repositories import usage_repo

    repo = usage_repo()
    _seed_overall(repo)
    # the artifact: synthetic modal model, no tool calls, no active time
    repo.upsert_summary(
        _summary(
            session_file="ghost@test.com/s9.jsonl",
            username="ghost@test.com",
            active_seconds=0,
            wall_seconds=0,
            user_messages=1,
            skill_invocations=0,
            tool_calls=0,
            tool_errors=0,
            input_tokens=0,
            output_tokens=0,
            primary_model="<synthetic>",
        ),
        processor_version=1,
    )
    # synthetic-DOMINATED but real: must still count (primary_model is only the
    # MOST FREQUENT model, not a session type)
    repo.upsert_summary(
        _summary(
            session_file="carol@test.com/s10.jsonl",
            username="carol@test.com",
            active_seconds=600,
            wall_seconds=900,
            user_messages=3,
            skill_invocations=1,
            tool_calls=9,
            tool_errors=0,
            input_tokens=50,
            output_tokens=25,
            primary_model="<synthetic>",
        ),
        processor_version=1,
    )

    b = (
        seeded_app_both["client"]
        .get(
            "/api/admin/adoption/kpis?window=7d",
            headers=_h(seeded_app_both["admin_token"]),
        )
        .json()
    )
    # alice + bob + carol. ghost is the artifact and is excluded.
    assert b["sessions"] == 3
    assert b["active_users"] == 3
    # ghost's single synthetic user_message must not inflate prompts either
    assert b["prompts"] == 17  # 10 + 4 + 3, not 18


def test_adoption_kpis_window_rescopes(seeded_app_both):
    """24h window excludes data seeded 3 days ago."""
    from src.repositories import usage_repo

    _seed_overall(usage_repo())

    r = seeded_app_both["client"].get(
        "/api/admin/adoption/kpis?window=24h",
        headers=_h(seeded_app_both["admin_token"]),
    )
    assert r.status_code == 200, r.text
    b = r.json()
    assert b["active_users"] == 0
    assert b["sessions"] == 0
    assert b["active_hours"] == 0.0


def test_adoption_kpis_empty_window_is_zeroed(seeded_app_both):
    """No data at all → all-zero payload, never a 404/500."""
    r = seeded_app_both["client"].get(
        "/api/admin/adoption/kpis?window=30d",
        headers=_h(seeded_app_both["admin_token"]),
    )
    assert r.status_code == 200, r.text
    b = r.json()
    assert b["active_users"] == 0 and b["sessions"] == 0 and b["tokens"] == 0


def test_adoption_kpis_forbids_non_admin(seeded_app_both):
    r = seeded_app_both["client"].get(
        "/api/admin/adoption/kpis",
        headers=_h(seeded_app_both["analyst_token"]),
    )
    assert r.status_code == 403, r.text


# ---------------------------------------------------------------------------
# /api/admin/adoption/series
# ---------------------------------------------------------------------------


def test_adoption_series(seeded_app_both):
    from src.repositories import usage_repo

    _seed_overall(usage_repo())

    r = seeded_app_both["client"].get(
        "/api/admin/adoption/series",
        headers=_h(seeded_app_both["admin_token"]),
    )
    assert r.status_code == 200, r.text
    b = r.json()
    assert len(b["days"]) == 30
    # Every day carries the full metric set (zero-filled).
    for d in b["days"]:
        assert set(d) >= {
            "day",
            "active_users",
            "active_hours",
            "wall_hours",
            "sessions",
            "prompts",
            "tokens",
            "skill_invocations",
        }
    # The seeded day (3 days ago) shows both users active + 2 sessions.
    assert any(d["active_users"] == 2 for d in b["days"])
    assert sum(d["sessions"] for d in b["days"]) == 2


# ---------------------------------------------------------------------------
# /api/admin/adoption/top-users  +  /top-skills
# ---------------------------------------------------------------------------


def test_adoption_top_users(seeded_app_both):
    from src.repositories import usage_repo

    _seed_overall(usage_repo())

    r = seeded_app_both["client"].get(
        "/api/admin/adoption/top-users?window=7d",
        headers=_h(seeded_app_both["admin_token"]),
    )
    assert r.status_code == 200, r.text
    rows = r.json()["rows"]
    assert [x["username"] for x in rows] == ["alice@test.com", "bob@test.com"]
    assert rows[0]["active_hours"] == 1.0  # 3600s
    assert rows[1]["active_hours"] == 0.5  # 1800s
    # Rows carry the keys the UI links/renders on.
    for x in rows:
        assert "user_id" in x and "username" in x and "last_active" in x


def test_adoption_top_users_returns_everyone_past_100(seeded_app_both):
    from src.repositories import usage_repo, users_repo

    repo = usage_repo()
    people = 105
    for i in range(people):
        users_repo().create(id=f"p{i}", email=f"p{i}@test.com", name=f"P {i}")
        repo.upsert_summary(
            _summary(
                session_file=f"p{i}/s.jsonl",
                username=f"p{i}",
                user_id=f"p{i}",
                active_seconds=10 * (i + 1),
                user_messages=i + 1,
                input_tokens=1000 + i,
                output_tokens=7,
            ),
            processor_version=1,
        )
    client, admin = seeded_app_both["client"], _h(seeded_app_both["admin_token"])

    r = client.get("/api/admin/adoption/top-users?window=30d&limit=2000", headers=admin)
    assert r.status_code == 200, r.text
    rows = r.json()["rows"]
    assert [x["user_id"] for x in rows] == [f"p{i}" for i in reversed(range(people))]
    for row in rows[100:]:
        kpis = client.get(f"/api/admin/adoption/users/{row['user_id']}/kpis?window=30d", headers=admin).json()
        assert (row["tokens"], row["prompts"]) == (kpis["tokens"], kpis["prompts"])
    assert client.get("/api/admin/adoption/top-users?window=30d", headers=admin).json()["rows"] == rows[:10]
    assert client.get("/api/admin/adoption/top-users?limit=2001", headers=admin).status_code == 422


def test_adoption_top_users_folds_username_only_sessions_into_the_person(seeded_app_both):
    from src.repositories import usage_repo

    repo = usage_repo()
    repo.upsert_summary(
        _summary(
            session_file="analyst/linked.jsonl",
            username="analyst",
            user_id="analyst1",
            active_seconds=1800,
            user_messages=4,
            input_tokens=1000,
            output_tokens=100,
        ),
        processor_version=1,
    )
    repo.upsert_summary(
        _summary(
            session_file="analyst/legacy.jsonl",
            username="analyst",
            active_seconds=1800,
            user_messages=3,
            input_tokens=200,
            output_tokens=20,
        ),
        processor_version=1,
    )
    client, admin = seeded_app_both["client"], _h(seeded_app_both["admin_token"])

    rows = client.get("/api/admin/adoption/top-users?window=7d", headers=admin).json()["rows"]
    kpis = client.get("/api/admin/adoption/users/analyst1/kpis?window=7d", headers=admin).json()
    assert [(r["user_id"], r["username"]) for r in rows] == [("analyst1", "analyst")]
    assert (rows[0]["tokens"], rows[0]["prompts"], rows[0]["active_hours"]) == (1320, 7, 1.0)
    assert (rows[0]["tokens"], rows[0]["prompts"]) == (kpis["tokens"], kpis["prompts"])
    assert rows[0]["cost_usd"] == kpis["cost_usd"]


def test_adoption_top_users_enriched_from_users_table(seeded_app_both):
    """Rows carry the real users-table identity (name/email/registered) so
    the UI renders the same person as /admin/users. Resolution is by
    user_id; an unmatched session identity is registered=False."""
    from src.repositories import usage_repo

    repo = usage_repo()
    # Matches the seeded analyst1 / analyst@test.com / "Analyst" user by id.
    repo.upsert_summary(
        _summary(
            session_file="analyst/s1.jsonl",
            username="analyst",
            user_id="analyst1",
            active_seconds=3600,
        ),
        processor_version=1,
    )
    # No matching user — username is not a local-part of any registered email.
    repo.upsert_summary(
        _summary(
            session_file="ghost/s2.jsonl",
            username="ghost",
            user_id=None,
            active_seconds=60,
        ),
        processor_version=1,
    )

    r = seeded_app_both["client"].get(
        "/api/admin/adoption/top-users?window=7d",
        headers=_h(seeded_app_both["admin_token"]),
    )
    assert r.status_code == 200, r.text
    rows = {x["username"]: x for x in r.json()["rows"]}
    assert rows["analyst"]["registered"] is True
    assert rows["analyst"]["name"] == "Analyst"
    assert rows["analyst"]["email"] == "analyst@test.com"
    assert rows["ghost"]["registered"] is False
    assert rows["ghost"]["name"] is None and rows["ghost"]["email"] is None
    assert rows["analyst"]["upload_only"] is None


def test_adoption_marks_people_without_a_telemetry_token(seeded_app_both, monkeypatch):
    from app import switches
    from src.repositories import access_token_repo, usage_repo

    real = switches.switch_value
    monkeypatch.setattr(switches, "switch_value", lambda name: name == "telemetry_off_notice" or real(name))
    usage_repo().upsert_summary(
        _summary(session_file="analyst/s1.jsonl", username="analyst", user_id="analyst1", active_seconds=3600),
        processor_version=1,
    )
    usage_repo().upsert_summary(
        _summary(session_file="ghost/s2.jsonl", username="ghost", user_id=None, active_seconds=60),
        processor_version=1,
    )
    client, admin = seeded_app_both["client"], _h(seeded_app_both["admin_token"])

    def marks():
        rows = client.get("/api/admin/adoption/top-users?window=7d", headers=admin).json()["rows"]
        mine = client.get("/api/admin/adoption/users/analyst1/kpis?window=7d", headers=admin).json()
        return {x["username"]: x["upload_only"] for x in rows}, mine["upload_only"]

    assert marks() == ({"analyst": True, "ghost": None}, True)
    access_token_repo().create(
        id="tel1", user_id="analyst1", name="telemetry", token_hash="h1", prefix="p1", scopes="telemetry"
    )
    assert marks() == ({"analyst": False, "ghost": None}, False)
    access_token_repo().revoke("tel1")
    assert marks() == ({"analyst": True, "ghost": None}, True)
    past = datetime.now(timezone.utc) - timedelta(days=1)
    access_token_repo().create(
        id="tel2", user_id="analyst1", name="old", token_hash="h2", prefix="p2", scopes="telemetry", expires_at=past
    )
    access_token_repo().create(id="gen1", user_id="analyst1", name="cli", token_hash="h3", prefix="p3")
    assert marks() == ({"analyst": True, "ghost": None}, True)


def test_adoption_top_users_local_part_fallback(seeded_app_both):
    """Legacy rows without a user_id resolve by matching the username
    against the email local-part — but only when it is unambiguous."""
    from src.repositories import usage_repo, users_repo

    # Two users sharing the local-part "dup" → ambiguous, must NOT resolve.
    users_repo().create(id="d1", email="dup@a.com", name="Dup A")
    users_repo().create(id="d2", email="dup@b.com", name="Dup B")
    repo = usage_repo()
    repo.upsert_summary(
        _summary(
            session_file="analyst/s1.jsonl",
            username="analyst",
            user_id=None,
            active_seconds=3600,
        ),
        processor_version=1,
    )
    repo.upsert_summary(
        _summary(
            session_file="dup/s2.jsonl",
            username="dup",
            user_id=None,
            active_seconds=60,
        ),
        processor_version=1,
    )

    r = seeded_app_both["client"].get(
        "/api/admin/adoption/top-users?window=7d",
        headers=_h(seeded_app_both["admin_token"]),
    )
    assert r.status_code == 200, r.text
    rows = {x["username"]: x for x in r.json()["rows"]}
    # Unique local-part "analyst" → resolves to analyst@test.com.
    assert rows["analyst"]["registered"] is True
    assert rows["analyst"]["email"] == "analyst@test.com"
    assert (rows["analyst"]["user_id"], rows["analyst"]["cost_usd"]) == ("analyst1", None)
    # Ambiguous local-part "dup" → left unresolved.
    assert rows["dup"]["registered"] is False
    assert rows["dup"]["email"] is None


def test_adoption_top_skills(seeded_app_both):
    from src.repositories import usage_repo

    _seed_overall(usage_repo())

    r = seeded_app_both["client"].get(
        "/api/admin/adoption/top-skills?window=7d",
        headers=_h(seeded_app_both["admin_token"]),
    )
    assert r.status_code == 200, r.text
    by = {x["skill_name"]: x for x in r.json()["rows"]}
    assert by["grpn:foo"]["invocations"] == 2
    assert by["grpn:foo"]["distinct_users"] == 1
    assert by["bar"]["invocations"] == 1


# ---------------------------------------------------------------------------
# Per-user drill-down — /users/{id}/...
# ---------------------------------------------------------------------------


def _seed_for_analyst(repo) -> None:
    when = _when()
    repo.upsert_summary(
        _summary(
            session_file="renamed/s9.jsonl",
            username="renamed",
            user_id="analyst1",
            started_at=when,
            active_seconds=7200,
            wall_seconds=9000,
            user_messages=20,
            tool_calls=50,
            tool_errors=3,
            mcp_calls=8,
            subagent_dispatches=2,
            primary_model="claude-opus",
        ),
        processor_version=1,
    )
    repo.upsert_summary(
        _summary(
            session_file="analyst/legacy.jsonl",
            username="analyst",
            started_at=when,
            active_seconds=1800,
            user_messages=2,
            tool_calls=3,
            input_tokens=400,
            output_tokens=50,
            primary_model="claude-haiku",
        ),
        processor_version=1,
    )
    repo.upsert_summary(
        _summary(
            session_file="analyst/former.jsonl",
            username="analyst",
            user_id="former-analyst",
            started_at=when,
            active_seconds=3600,
            user_messages=15,
            tool_calls=12,
            input_tokens=1000,
            primary_model="claude-former",
        ),
        processor_version=1,
    )
    repo.upsert_events(
        [
            _event(
                username="renamed",
                user_id="analyst1",
                tool_name="Bash",
                skill_name="grpn:foo",
                occurred_at=when,
            ),
            _event(username="renamed", user_id="analyst1", tool_name="Bash", occurred_at=when),
            _event(username="renamed", user_id="analyst1", tool_name="Edit", occurred_at=when),
            _event(username="analyst", tool_name="Legacy", skill_name="grpn:legacy", occurred_at=when),
            _event(
                username="analyst",
                user_id="former-analyst",
                tool_name="Former",
                skill_name="grpn:former",
                occurred_at=when,
            ),
        ],
        processor_version=1,
    )

def test_adoption_user_kpis(seeded_app_both):
    from src.repositories import usage_repo

    _seed_for_analyst(usage_repo())

    r = seeded_app_both["client"].get(
        "/api/admin/adoption/users/analyst1/kpis?window=7d",
        headers=_h(seeded_app_both["admin_token"]),
    )
    assert r.status_code == 200, r.text
    b = r.json()
    assert b["user_id"] == "analyst1"
    assert b["email"] == "analyst@test.com"
    assert b["active_hours"] == 2.5
    assert b["sessions"] == 2
    assert b["prompts"] == 22
    assert b["tool_calls"] == 63
    assert b["tool_errors"] == 3
    assert b["distinct_tools"] == 3
    assert b["distinct_skills"] == 2
    assert b["active_days"] == 1
    assert b["cost_unpriced_sessions"] == 1
    assert b["cost_unpriced_tokens"] == 450
    assert {model["model"]: model["count"] for model in b["models"]} == {"claude-opus": 1, "claude-haiku": 1}


def test_adoption_user_series_and_top(seeded_app_both):
    from src.repositories import usage_repo

    _seed_for_analyst(usage_repo())
    client, hdr = seeded_app_both["client"], _h(seeded_app_both["admin_token"])

    s = client.get("/api/admin/adoption/users/analyst1/series", headers=hdr)
    assert s.status_code == 200, s.text
    days = s.json()["days"]
    assert len(days) == 30
    assert sum(day["sessions"] for day in days) == 2
    assert sum(day["prompts"] for day in days) == 22
    assert sum(day["tool_calls"] for day in days) == 63
    assert sum(day["skill_invocations"] for day in days) == 2

    tools = client.get("/api/admin/adoption/users/analyst1/top-tools?window=7d", headers=hdr)
    assert tools.status_code == 200, tools.text
    assert {row["tool_name"]: row["invocations"] for row in tools.json()["rows"]} == {
        "Bash": 2,
        "Edit": 1,
        "Legacy": 1,
    }

    skills = client.get("/api/admin/adoption/users/analyst1/top-skills?window=7d", headers=hdr)
    assert skills.status_code == 200, skills.text
    assert {row["skill_name"]: row["invocations"] for row in skills.json()["rows"]} == {
        "grpn:foo": 1,
        "grpn:legacy": 1,
    }


def test_adoption_user_unknown_id_404(seeded_app_both):
    r = seeded_app_both["client"].get(
        "/api/admin/adoption/users/nope/kpis",
        headers=_h(seeded_app_both["admin_token"]),
    )
    assert r.status_code == 404, r.text


def test_adoption_user_forbids_non_admin(seeded_app_both):
    r = seeded_app_both["client"].get(
        "/api/admin/adoption/users/analyst1/kpis",
        headers=_h(seeded_app_both["analyst_token"]),
    )
    assert r.status_code == 403, r.text


def _at(days_ago: int) -> datetime:
    today = datetime.now(timezone.utc).date()
    return datetime.combine(today - timedelta(days=days_ago), datetime.min.time(), timezone.utc) + timedelta(hours=12)


def _day(days_ago: int) -> str:
    return (datetime.now(timezone.utc).date() - timedelta(days=days_ago)).isoformat()


_REPORT_FIELDS = ("input_tokens", "output_tokens", "cache_read_tokens", "cache_write_tokens", "tokens", "prompts")


def test_adoption_usage_matches_top_users_and_kpis(seeded_app_both):
    import pytest

    from src.repositories import usage_repo, users_repo

    repo = usage_repo()
    for uid, name in (("u1", "ana"), ("u2", "ben"), ("u3", "cy")):
        users_repo().create(id=uid, email=f"{name}@test.com", name=name.title())
    sessions = (
        ("ana/a.jsonl", "ana", "u1", 2, 1000, 100, 4),
        ("ana/legacy.jsonl", "ana", None, 3, 200, 20, 3),
        ("ben/b.jsonl", "ben", "u2", 10, 300, 30, 2),
        ("ben/c.jsonl", "ben", "u2", 1, 50, 5, 1),
        ("cy/legacy.jsonl", "cy", None, 4, 80, 8, 1),
    )
    for session_file, username, user_id, days_ago, input_tokens, output_tokens, prompts in sessions:
        repo.upsert_summary(
            _summary(
                session_file=session_file,
                username=username,
                user_id=user_id,
                started_at=_at(days_ago),
                active_seconds=60,
                user_messages=prompts,
                input_tokens=input_tokens,
                output_tokens=output_tokens,
            ),
            processor_version=1,
        )
    client, admin = seeded_app_both["client"], _h(seeded_app_both["admin_token"])

    for window, days in (("7d", 7), ("30d", 30)):
        since = _day(days - 1)
        report = client.get(f"/api/admin/adoption/usage?since={since}", headers=admin)
        assert report.status_code == 200, report.text
        people = {r["user_id"]: r for r in report.json()["rows"]}
        top = client.get(f"/api/admin/adoption/top-users?window={window}&limit=2000", headers=admin).json()["rows"]
        assert set(people) == {r["user_id"] for r in top}
        for row in top:
            mine = people[row["user_id"]]
            kpis = client.get(f"/api/admin/adoption/users/{row['user_id']}/kpis?window={window}", headers=admin).json()
            expected = (row["tokens"], row["prompts"], row["sessions"], row["cost_usd"])
            assert (mine["tokens"], mine["prompts"], mine["sessions"], mine["cost_usd"]) == expected
            assert (kpis["tokens"], kpis["prompts"], kpis["sessions"]) == expected[:3]
            assert kpis["cost_usd"] == (0.0 if expected[3] is None else expected[3])
            assert mine["tokens"] == sum(mine[f] for f in _REPORT_FIELDS[:4])
        days_rows = client.get(f"/api/admin/adoption/usage?since={since}&by=day", headers=admin).json()["rows"]
        for uid, mine in people.items():
            theirs = [r for r in days_rows if r["user_id"] == uid]
            for field in (*_REPORT_FIELDS, "sessions"):
                assert sum(r[field] for r in theirs) == mine[field], (window, uid, field)
            assert sum(r["cost_usd"] or 0 for r in theirs) == pytest.approx(mine["cost_usd"] or 0, abs=1e-5)
    assert people["u1"]["tokens"] == 1320 and people["u1"]["sessions"] == 2
    assert (people["u3"]["tokens"], people["u3"]["cost_usd"]) == (88, None)


def test_adoption_usage_attributes_sessions_at_the_range_edges(state_backend, seeded_app_both):
    from src.repositories import usage_repo, usage_turns_repo

    repo = usage_repo()
    repo.upsert_summary(
        _summary(
            session_file="plain/b.jsonl",
            username="plain",
            user_id="p1",
            started_at=_at(3),
            input_tokens=50,
            user_messages=2,
        )
        | {"ended_at": _at(1)},
        processor_version=1,
    )
    repo.upsert_summary(
        _summary(session_file="plain/c.jsonl", username="plain", user_id="p1", started_at=_at(1), input_tokens=70),
        processor_version=1,
    )
    turns = ((7, 100), (4, 200), (3, 300), (1, 400))
    repo.upsert_summary(
        _summary(
            session_file="span/a.jsonl",
            username="span",
            user_id="s1",
            started_at=_at(7),
            input_tokens=sum(tokens for _, tokens in turns),
            user_messages=len(turns),
        )
        | {"ended_at": _at(1)},
        processor_version=1,
    )
    if state_backend == "pg":
        usage_turns_repo().insert_batch(
            {
                "session_file": "span/a.jsonl",
                "session_id": "a.jsonl",
                "user_id": "s1",
                "turn_uuid": f"t{days_ago}",
                "model": "claude-x",
                "input_tokens": tokens,
                "occurred_at": _at(days_ago),
                "prompts": 1,
            }
            for days_ago, tokens in turns
        )
    client, admin = seeded_app_both["client"], _h(seeded_app_both["admin_token"])
    query = f"/api/admin/adoption/usage?since={_day(5)}&until={_day(2)}"

    body = client.get(query + "&by=day", headers=admin).json()
    assert (body["since"], body["until"], body["by"]) == (_day(5), _day(2), "day")
    days = [(r["user_id"], r["day"], r["tokens"], r["prompts"], r["sessions"]) for r in body["rows"]]
    plain = [("p1", _day(3), 50, 2, 1)]
    spanning = [("s1", _day(4), 200, 1, 0), ("s1", _day(3), 300, 1, 0)]
    assert sorted(days) == sorted(plain + spanning if state_backend == "pg" else plain)
    first = client.get(query + "&by=day&limit=1", headers=admin).json()
    assert (first["next_cursor"] is None) == (len(days) == 1)
    if first["next_cursor"]:
        rest = client.get(query + f"&by=day&after={first['next_cursor']}", headers=admin).json()
        assert (first["rows"] + rest["rows"], rest["next_cursor"]) == (body["rows"], None)
        assert client.get(query + f"&after={first['next_cursor']}", headers=admin).status_code == 422
    people = {r["user_id"]: r["tokens"] for r in client.get(query, headers=admin).json()["rows"]}
    assert people == ({"p1": 50, "s1": 500} if state_backend == "pg" else {"p1": 50})


def test_adoption_usage_rejects_bad_ranges(seeded_app_both, monkeypatch):
    import threading

    from app.api import admin_adoption

    client, admin = seeded_app_both["client"], _h(seeded_app_both["admin_token"])
    assert client.get(f"/api/admin/adoption/usage?since={_day(1)}&until={_day(2)}", headers=admin).status_code == 422
    assert client.get(f"/api/admin/adoption/usage?since={_day(1)}&until={_day(-1)}", headers=admin).status_code == 422
    assert client.get("/api/admin/adoption/usage?since=2026-13-01", headers=admin).status_code == 422
    assert client.get(f"/api/admin/adoption/usage?since={_day(91)}", headers=admin).status_code == 200
    assert client.get(f"/api/admin/adoption/usage?since={_day(92)}", headers=admin).status_code == 422
    assert client.get(f"/api/admin/adoption/usage?since={_day(1)}&after=x", headers=admin).status_code == 422
    monkeypatch.setattr(admin_adoption, "_USAGE_BUILDS", threading.BoundedSemaphore(1))
    admin_adoption._USAGE_BUILDS.acquire()
    assert client.get(f"/api/admin/adoption/usage?since={_day(1)}", headers=admin).status_code == 429
    analyst = _h(seeded_app_both["analyst_token"])
    assert client.get(f"/api/admin/adoption/usage?since={_day(1)}", headers=analyst).status_code == 403
    monkeypatch.setattr(admin_adoption, "_USAGE_BUILDS", threading.BoundedSemaphore(1))
    switch = {"sections": {"features": {"adoption_usage_export": False}}}
    assert client.post("/api/admin/server-config", json=switch, headers=admin).status_code == 200
    off = client.get(f"/api/admin/adoption/usage?since={_day(1)}", headers=admin)
    assert (off.status_code, off.json()["detail"]["error"]) == (404, "adoption_usage_export_disabled")
    switch["sections"]["features"]["adoption_usage_export"] = True
    assert client.post("/api/admin/server-config", json=switch, headers=admin).status_code == 200
    assert client.get(f"/api/admin/adoption/usage?since={_day(1)}", headers=admin).status_code == 200
