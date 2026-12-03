"""``/me/activity``'s "Your activity" strip and the switch-gated "A little
friendly competition" community section (design 2026-09-23 §3.6, Task C).

Both are server-rendered from ``app.services.activity_summary`` — no new
``/api/*`` endpoint. This file covers the module's pure logic directly
(fast, no HTTP) and the page's actual rendering through ``seeded_app``
(the four scenarios that only show up in the template: switch-off means no
section at all, no email/prompt-text leakage for another user, the period
selector, and the real HTML shape of the leaderboard + team roll-up).
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import duckdb
import pytest

from app.services import activity_summary as act
from src.db import _SYSTEM_SCHEMA


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


# ---------------------------------------------------------------------------
# Direct module tests — a real DuckDB connection seeded by hand, factories
# pointed at it via monkeypatch (same technique as tests/test_home_stats.py).
# ---------------------------------------------------------------------------


@pytest.fixture
def conn(tmp_path, monkeypatch):
    db_path = tmp_path / "system.duckdb"
    c = duckdb.connect(str(db_path))
    c.execute(_SYSTEM_SCHEMA)
    monkeypatch.setattr("src.repositories.get_system_db", lambda: c.cursor())
    yield c
    c.close()


def _seed_user(conn, uid, email, name=None):
    conn.execute(
        "INSERT INTO users (id, email, name, active, onboarded) VALUES (?, ?, ?, TRUE, TRUE)",
        [uid, email, name],
    )


def _seed_session(
    conn, *, session_file, username, user_id, started_at, user_messages=0, distinct_tools=0, input_tokens=0
):
    conn.execute(
        """
        INSERT INTO usage_session_summary
          (session_file, session_id, username, user_id, started_at, ended_at,
           user_messages, distinct_tools, input_tokens, processor_version)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 2)
        """,
        [
            session_file,
            session_file,
            username,
            user_id,
            started_at,
            started_at,
            user_messages,
            distinct_tools,
            input_tokens,
        ],
    )


def _upsert_session(session_file, username, user_id, input_tokens=0):
    from src.repositories import usage_repo

    now = datetime.now(UTC)
    usage_repo().upsert_summary(
        {
            "session_file": session_file,
            "session_id": session_file,
            "username": username,
            "user_id": user_id,
            "started_at": now,
            "ended_at": now,
            "active_seconds": 0,
            "wall_seconds": 0,
            "user_messages": 0,
            "tool_calls": 0,
            "tool_errors": 0,
            "mcp_calls": 0,
            "subagent_dispatches": 0,
            "distinct_tools": 0,
            "primary_model": "claude-x",
            "input_tokens": input_tokens,
            "output_tokens": 0,
            "cache_read_tokens": 0,
            "cache_creation_tokens": 0,
        },
        processor_version=2,
    )


def _seed_group(conn, gid, name, is_system=False):
    conn.execute("INSERT INTO user_groups (id, name, is_system) VALUES (?, ?, ?)", [gid, name, is_system])


def _seed_membership(conn, user_id, group_id, source="admin"):
    conn.execute(
        "INSERT INTO user_group_members (user_id, group_id, source) VALUES (?, ?, ?)",
        [user_id, group_id, source],
    )


class TestResolvePeriodDays:
    def test_unrecognised_value_falls_back_to_default(self):
        assert act.resolve_period_days("14") == 30
        assert act.resolve_period_days("not-a-number") == 30
        assert act.resolve_period_days("-5") == 30


class TestPeriodStart:
    """One calendar-day boundary for every read on the page: the window is
    today plus the ``period_days - 1`` days before it, opening at 00:00 UTC —
    exactly the dates the rhythm chart draws, so no session can be counted
    on a day the chart has no bar for (Devin Review on #2756)."""

    def test_opens_at_midnight_utc_on_the_first_charted_day(self):
        start = act.period_start(7)
        today = datetime.now(UTC).date()
        assert start.tzinfo is UTC
        assert (start.hour, start.minute, start.second, start.microsecond) == (0, 0, 0, 0)
        assert start.date() == today - timedelta(days=6)

    def test_one_day_window_is_today_alone(self):
        assert act.period_start(1).date() == datetime.now(UTC).date()

    def test_window_spans_the_month_boundary(self, monkeypatch):
        from app.services import usage_stats

        class _FrozenDatetime(datetime):
            @classmethod
            def now(cls, tz=None):
                return datetime(2026, 10, 1, 3, 0, tzinfo=tz)

        monkeypatch.setattr(usage_stats, "datetime", _FrozenDatetime)
        assert usage_stats.period_start(30) == datetime(2026, 9, 2, tzinfo=UTC)
        assert usage_stats.period_start(1) == datetime(2026, 10, 1, tzinfo=UTC)

    def test_chart_dates_are_exactly_the_window(self, conn):
        _seed_user(conn, "u1", "dev@example.com")
        strip = act.build_activity_strip("u1", 30)
        assert len(strip["daily"]) == 30
        assert strip["daily"][0]["day"] == act.period_start(30).date().isoformat()
        assert strip["daily"][-1]["day"] == datetime.now(UTC).date().isoformat()

    def test_a_session_on_the_windows_first_day_is_counted_and_charted(self, conn):
        _seed_user(conn, "u1", "dev@example.com")
        first_day_evening = act.period_start(7) + timedelta(hours=20)
        _seed_session(conn, session_file="fd.jsonl", username="dev", user_id="u1", started_at=first_day_evening)
        strip = act.build_activity_strip("u1", 7)
        assert strip["sessions"] == 1
        assert strip["active_days"] == 1
        assert strip["daily"][0]["sessions"] == 1
        assert sum(d["sessions"] for d in strip["daily"]) == strip["sessions"]


class TestPendingSessions:
    """An uploaded session the usage processor has not indexed yet is in the
    Sessions view already, so the strip reports it as waiting instead of
    calling the period empty (Devin Review on #2756)."""

    def _drop_upload(self, tmp_path, monkeypatch, user_id, name="pend.jsonl"):
        base = tmp_path / "sessions"
        (base / user_id).mkdir(parents=True, exist_ok=True)
        (base / user_id / name).write_text("{}\n")
        monkeypatch.setenv("AGNES_SESSION_DATA_DIR", str(base))
        return base

    def test_pending_uploads_are_counted_separately(self, conn, tmp_path, monkeypatch):
        _seed_user(conn, "u1", "dev@example.com")
        self._drop_upload(tmp_path, monkeypatch, "u1")
        strip = act.build_activity_strip("u1", 30, username="dev")
        assert strip["sessions"] == 0
        assert strip["pending_sessions"] == 1

    def test_a_processed_upload_is_not_pending(self, conn, tmp_path, monkeypatch):
        _seed_user(conn, "u1", "dev@example.com")
        self._drop_upload(tmp_path, monkeypatch, "u1", name="done.jsonl")
        _seed_session(conn, session_file="u1/done.jsonl", username="dev", user_id="u1", started_at=datetime.now(UTC))
        strip = act.build_activity_strip("u1", 30, username="dev")
        assert strip["sessions"] == 1
        assert strip["pending_sessions"] == 0


class TestToolkitIsAccountScoped:
    def test_top_tools_read_never_matches_on_the_email_local_part(self, monkeypatch):
        """Two accounts can share a local part (alice@a.example, alice@b.example);
        a personal panel must key on the account id alone (Devin Review on #2756)."""
        seen = {}

        class _Repo:
            def summary_active_days_by_user(self, since, user_id=None):
                return []

            def adoption_user_top_tools(self, since, user_id, username, limit=10):
                seen["user_id"], seen["username"] = user_id, username
                return []

        class _Audit:
            def query(self, **kw):
                return ([], None)

        monkeypatch.setattr(act, "usage_repo", lambda: _Repo())
        monkeypatch.setattr(act, "audit_repo", lambda: _Audit())
        act.build_activity_strip("u-alice", 30, username="alice")
        assert seen["user_id"] == "u-alice"
        assert seen["username"] != "alice"


class TestResourcesSampled:
    def test_flag_set_only_when_the_bounded_read_fills_up(self, monkeypatch):
        class _Repo:
            def summary_active_days_by_user(self, since, user_id=None):
                return []

            def adoption_user_top_tools(self, since, user_id, username, limit=10):
                return []

        class _Audit:
            def __init__(self, n):
                self.n = n

            def query(self, **kw):
                return ([{"resource": f"table:t{i}"} for i in range(self.n)], None)

        monkeypatch.setattr(act, "usage_repo", lambda: _Repo())
        monkeypatch.setattr(act, "audit_repo", lambda: _Audit(act._QUERY_EVENTS_SCAN_LIMIT))
        assert act.build_activity_strip("u1", 30)["resources_sampled"] is True
        monkeypatch.setattr(act, "audit_repo", lambda: _Audit(3))
        assert act.build_activity_strip("u1", 30)["resources_sampled"] is False


class TestDistinctTables:
    def test_multi_table_targets_count_each_table_and_adhoc_counts_none(self):
        from collections import Counter

        by_resource = Counter({"table:orders,customers": 3, "table:orders": 1, "adhoc": 5, "events": 1})
        assert act._distinct_tables(by_resource) == {"orders", "customers", "events"}

    def test_strip_reports_tables_not_query_targets(self, conn):
        from src.repositories import audit_repo

        _seed_user(conn, "u1", "dev@example.com")
        audit_repo().log(user_id="u1", action="query.local", resource="table:orders,customers")
        audit_repo().log(user_id="u1", action="query.local", resource="table:orders")
        audit_repo().log(user_id="u1", action="query.local", resource="adhoc")

        strip = act.build_activity_strip("u1", 30)
        assert strip["distinct_resources"] == 2
        # The toolkit list still speaks per target, which is what it labels.
        assert {r["name"] for r in strip["top_resources"]} == {"orders, customers", "orders", "Ad-hoc SQL"}


class TestMilestones:
    def test_threshold_exceeding_the_period_is_too_far(self):
        """10 and 20 active days cannot happen inside a 7-day window; 5
        still can, so it stays a normal countdown."""
        rows = act._milestone_rows(active_days=3, period_days=7)
        by_threshold = {r["threshold"]: r for r in rows}
        assert by_threshold[5]["state"] == "remaining"
        assert by_threshold[10]["state"] == "too_far"
        assert by_threshold[20]["state"] == "too_far"


class TestBuildActivityStrip:
    def test_strip_reports_the_seeded_users_own_numbers(self, conn):
        _seed_user(conn, "u1", "dev@example.com", "Dev")
        now = datetime.now(UTC)
        _seed_session(
            conn,
            session_file="a.jsonl",
            username="dev@example.com",
            user_id="u1",
            started_at=now,
            user_messages=5,
            distinct_tools=2,
        )
        _seed_session(
            conn,
            session_file="b.jsonl",
            username="dev@example.com",
            user_id="u1",
            started_at=now,
            user_messages=0,
            distinct_tools=0,
        )

        strip = act.build_activity_strip("u1", 30)
        assert strip["days"] == 30
        assert strip["active_days"] == 1
        assert strip["sessions"] == 2
        assert strip["tools_per_session"] == 1.0
        assert strip["prompts"]["total"] == 5
        assert strip["prompts"]["prompted_sessions"] == 1
        # 5 prompts over the ONE session that contains a prompt, as the card says.
        assert strip["prompts"]["per_session"] == 5.0

    def test_a_user_with_no_sessions_gets_the_zero_shape_not_an_error(self, conn):
        strip = act.build_activity_strip("nobody", 30)
        assert strip["active_days"] == 0
        assert strip["sessions"] == 0
        assert strip["prompts"]["total"] == 0
        assert strip["prompts"]["per_session"] is None

    def test_distinct_resources_counts_distinct_query_targets(self, conn):
        from src.repositories import audit_repo

        _seed_user(conn, "u1", "dev@example.com")
        audit_repo().log(user_id="u1", action="query.local", resource="orders")
        audit_repo().log(user_id="u1", action="query.local", resource="orders")
        audit_repo().log(user_id="u1", action="query.remote", resource="events")

        strip = act.build_activity_strip("u1", 30)
        assert strip["distinct_resources"] == 2


def _join_leaderboard_refresh() -> None:
    import threading

    for thread in threading.enumerate():
        if thread.name == "leaderboard-refresh":
            thread.join(timeout=30)


class TestBuildActivityLeaderboard:
    def test_empty_state_when_no_one_has_a_session_in_the_window(self, conn, monkeypatch):
        monkeypatch.setenv("AGNES_ACTIVITY_LEADERBOARD", "1")
        result = act.build_activity_leaderboard("u1", 30)
        assert result == {"state": "empty", "rows": [], "teams": []}

    def test_ranking_ties_share_a_rank_and_the_next_rank_skips(self, conn, monkeypatch):
        monkeypatch.setenv("AGNES_ACTIVITY_LEADERBOARD", "1")
        now = datetime.now(UTC)
        for uid in ("u1", "u2", "u3"):
            _seed_user(conn, uid, f"{uid}@example.com", uid.upper())
        for i in range(3):
            day = now - timedelta(days=i)
            _seed_session(
                conn,
                session_file=f"u1-{i}.jsonl",
                username="u1@example.com",
                user_id="u1",
                started_at=day,
                input_tokens=100,
            )
            _seed_session(
                conn,
                session_file=f"u2-{i}.jsonl",
                username="u2@example.com",
                user_id="u2",
                started_at=day,
                input_tokens=100,
            )
        _seed_session(
            conn, session_file="u3-0.jsonl", username="u3@example.com", user_id="u3", started_at=now, input_tokens=100
        )

        result = act.build_activity_leaderboard("u3", 30)
        assert result["state"] == "ready"
        ranks = {r["user_id"]: r["rank"] for r in result["rows"]}
        assert ranks["u1"] == 1
        assert ranks["u2"] == 1
        assert ranks["u3"] == 3
        mine = next(r for r in result["rows"] if r["user_id"] == "u3")
        assert (mine["tokens"], mine["prompts"], mine["active_days"]) == (100, 0, 1)

    def test_the_rows_are_shared_until_a_refresh_for_the_next_day_replaces_them(self, conn, monkeypatch):
        from app.services import usage_stats

        monkeypatch.setenv("AGNES_ACTIVITY_LEADERBOARD", "1")
        now = datetime.now(UTC)
        for uid in ("u1", "u2"):
            _seed_user(conn, uid, f"{uid}@example.com", uid.upper())
        _seed_session(conn, session_file="u1.jsonl", username="u1@example.com", user_id="u1", started_at=now)
        assert [r["user_id"] for r in act.build_activity_leaderboard("u1", 30)["rows"]] == ["u1"]

        _seed_session(conn, session_file="u2.jsonl", username="u2@example.com", user_id="u2", started_at=now)
        assert [r["user_id"] for r in act.build_activity_leaderboard("u2", 30)["rows"]] == ["u1"]

        class _Tomorrow(datetime):
            @classmethod
            def now(cls, tz=None):
                return now + timedelta(days=1)

        monkeypatch.setattr(usage_stats, "datetime", _Tomorrow)
        assert [r["user_id"] for r in act.build_activity_leaderboard("u2", 30)["rows"]] == ["u1"]
        _join_leaderboard_refresh()
        assert {r["user_id"] for r in act.build_activity_leaderboard("u2", 30)["rows"]} == {"u1", "u2"}

    def test_stale_rows_are_served_while_one_refresh_recomputes_them(self, conn, monkeypatch):
        import json

        from app.coordination import coordination

        monkeypatch.setenv("AGNES_ACTIVITY_LEADERBOARD", "1")
        now = datetime.now(UTC)
        for uid in ("u1", "u2"):
            _seed_user(conn, uid, f"{uid}@example.com", uid.upper())
        _seed_session(conn, session_file="u1.jsonl", username="u1@example.com", user_id="u1", started_at=now)
        assert [r["user_id"] for r in act.build_activity_leaderboard("u1", 30)["rows"]] == ["u1"]

        _seed_session(conn, session_file="u2.jsonl", username="u2@example.com", user_id="u2", started_at=now)
        key = act._leaderboard_rows_key(30)
        entry = json.loads(coordination().kv_get(key))
        coordination().kv_set(key, json.dumps({**entry, "computed_at": 0}), ttl_s=60)

        assert [r["user_id"] for r in act.build_activity_leaderboard("u2", 30)["rows"]] == ["u1"]
        _join_leaderboard_refresh()
        assert {r["user_id"] for r in act.build_activity_leaderboard("u2", 30)["rows"]} == {"u1", "u2"}

    def test_seat_tokens_add_to_telemetry_tokens_and_a_failing_seat_read_changes_nothing(self, conn, monkeypatch):
        monkeypatch.setenv("AGNES_ACTIVITY_LEADERBOARD", "1")
        for uid in ("u1", "u2", "u3", "u4"):
            _seed_user(conn, uid, f"{uid}@example.com", uid.upper())
        for uid in ("u1", "u2"):
            _seed_session(
                conn,
                session_file=f"{uid}.jsonl",
                username=f"{uid}@example.com",
                user_id=uid,
                started_at=datetime.now(UTC),
                input_tokens=100,
            )
        plain = act.build_activity_leaderboard("u1", 30)["rows"]
        base = {r["user_id"]: r for r in plain}
        seat = {
            "u1@example.com": {"tokens": 40, "days": 9},
            "u3@example.com": {"tokens": 7, "days": 2},
            "u4@example.com": {"tokens": 0, "days": 0},
            "nobody@example.com": {"tokens": 5, "days": 1},
        }
        board = act.build_activity_leaderboard("u1", 30, lambda: seat)
        rows = {r["user_id"]: r for r in board["rows"]}
        assert set(rows) == {"u1", "u2", "u3"}
        assert board["with_seat"] is True
        assert act.build_activity_leaderboard("u1", 30)["with_seat"] is False
        assert (rows["u1"]["tokens"], rows["u1"]["seat_tokens"], rows["u1"]["enterprise"]) == (
            base["u1"]["tokens"] + 40,
            40,
            True,
        )
        assert rows["u1"]["active_days"] == 9
        assert (rows["u2"]["tokens"], rows["u2"]["enterprise"]) == (base["u2"]["tokens"], False)
        assert (rows["u3"]["tokens"], rows["u3"]["prompts"], rows["u3"]["active_days"]) == (7, 0, 2)

        def failing():
            raise RuntimeError("seat read failed")

        assert act.build_activity_leaderboard("u1", 30, failing)["rows"] == plain

        monkeypatch.setattr(act, "_LEADERBOARD_TOP_N", 1)
        hidden = act.build_activity_leaderboard("u1", 30, lambda: {"u3@example.com": {"tokens": 7, "days": 2}})
        assert "u3" not in {r["user_id"] for r in hidden["rows"]}
        assert hidden["with_seat"] is True

    def test_top_count_reports_tied_places_past_ten(self, conn, monkeypatch):
        monkeypatch.setenv("AGNES_ACTIVITY_LEADERBOARD", "1")
        day = datetime.now(UTC)
        for i in range(12):
            uid = f"t{i}"
            _seed_user(conn, uid, f"{uid}@example.com", uid.upper())
            _seed_session(conn, session_file=f"{uid}.jsonl", username=f"{uid}@example.com", user_id=uid, started_at=day)
        result = act.build_activity_leaderboard("t0", 30)
        assert result["top_count"] == 12

    def test_caller_appears_even_when_outside_the_top_ten(self, conn, monkeypatch):
        monkeypatch.setenv("AGNES_ACTIVITY_LEADERBOARD", "1")
        for i in range(11):
            uid = f"u{i}"
            _seed_user(conn, uid, f"{uid}@example.com", uid.upper())
            _seed_session(
                conn,
                session_file=f"{uid}.jsonl",
                username=f"{uid}@example.com",
                user_id=uid,
                started_at=datetime.now(UTC),
                input_tokens=(11 - i) * 100,
            )

        caller = "u10"
        result = act.build_activity_leaderboard(caller, 30)
        assert result["state"] == "ready"
        assert len(result["rows"]) == 11
        mine = [r for r in result["rows"] if r["user_id"] == caller]
        assert len(mine) == 1
        assert mine[0]["is_me"] is True

    def test_display_name_falls_back_to_email_local_part_never_raw_email(self, conn, monkeypatch):
        monkeypatch.setenv("AGNES_ACTIVITY_LEADERBOARD", "1")
        _seed_user(conn, "u1", "nomeaname@example.com", name=None)
        _seed_session(
            conn, session_file="a.jsonl", username="nomeaname@example.com", user_id="u1", started_at=datetime.now(UTC)
        )

        result = act.build_activity_leaderboard("someone-else", 30)
        row = result["rows"][0]
        assert row["display_name"] == "nomeaname"
        assert "@" not in row["display_name"]

    def test_teams_under_five_members_are_pooled_into_other(self, conn, monkeypatch):
        monkeypatch.setenv("AGNES_ACTIVITY_LEADERBOARD", "1")
        _seed_group(conn, "gsys", "Admin", is_system=True)
        for team, size, tokens in (("Data", 5, 100), ("Sales", 3, 30), ("Ops", 4, 40)):
            _seed_group(conn, team, team)
            for i in range(size):
                uid = f"{team}{i}"
                _seed_user(conn, uid, f"{uid}@example.com", uid)
                _seed_membership(conn, uid, team)
            _seed_session(
                conn,
                session_file=f"{team}.jsonl",
                username=f"{team}0@example.com",
                user_id=f"{team}0",
                started_at=datetime.now(UTC),
                input_tokens=tokens,
            )

        teams = {t["name"]: t for t in act.build_activity_leaderboard("Data0", 30)["teams"]}
        assert set(teams) == {"Data", act.OTHER_TEAM}
        assert (teams["Data"]["members"], teams["Data"]["active_members"], teams["Data"]["tokens"]) == (5, 1, 100)
        other = teams[act.OTHER_TEAM]
        assert (other["members"], other["active_members"], other["tokens"], other["participation_pct"]) == (
            7,
            2,
            70,
            29,
        )
        assert act.pooled_small_teams([("Pair", ["p1", "p2"])]) == []

    def test_other_leaves_out_people_a_shown_team_already_counts(self):
        data = ["a", "b", "c", "d", "e"]
        teams = [("Data", data), ("Pilot", ["a", "b", "c", "d"]), ("Solo", ["f"])]
        assert act.pooled_small_teams(teams) == [("Data", data)]
        teams.append(("Ops", ["g", "h", "i", "j"]))
        assert act.pooled_small_teams(teams) == [("Data", data), (act.OTHER_TEAM, ["f", "g", "h", "i", "j"])]


def _seed_skill_event(conn, n, skill, source, ref_id, user_id, occurred_at, username=None):
    conn.execute(
        "INSERT INTO usage_events (id, session_id, session_file, username, event_type, skill_name, source, ref_id,"
        " occurred_at, processor_version, user_id) VALUES (?, 's', 's.jsonl', ?, 'tool_use', ?, ?, ?, ?, 2, ?)",
        [f"e{n}", username or user_id, skill, source, ref_id, occurred_at, user_id],
    )


def _skills_switch(monkeypatch, on: bool) -> None:
    from app import switches

    real = switches.switch_value
    monkeypatch.setattr(switches, "switch_value", lambda name: on if name == "activity_skills" else real(name))


class TestBuildActivitySkills:
    def test_switch_off_returns_none(self, conn, monkeypatch):
        monkeypatch.delenv("AGNES_ACTIVITY_LEADERBOARD", raising=False)
        _skills_switch(monkeypatch, True)
        assert act.build_activity_skills(30) is None
        monkeypatch.setenv("AGNES_ACTIVITY_LEADERBOARD", "1")
        _skills_switch(monkeypatch, False)
        assert act.build_activity_skills(30) is None

    def test_only_skills_three_people_used_are_listed(self, conn, monkeypatch):
        monkeypatch.setenv("AGNES_ACTIVITY_LEADERBOARD", "1")
        _skills_switch(monkeypatch, True)
        now = datetime.now(UTC).replace(tzinfo=None)
        people = {
            "solo-watch": [("u1", None)] * 5,
            "pair-poll": [("u1", None), ("u2", None), ("u2", None)],
            "legacy-pair": [("u1", None), (None, "u1@example.com"), ("u2", None)],
            "shared-plan": [("u1", None), ("u2", None), ("u3", None)],
        }
        events = [(skill, uid, name) for skill, ids in people.items() for uid, name in ids]
        for n, (skill, uid, name) in enumerate(events):
            _seed_skill_event(conn, n, skill, "builtin", None, uid, now, username=name)

        result = act.build_activity_skills(30)

        assert [(r["skill"], r["users"]) for r in result["top_skills"]] == [("shared-plan", 3)]

    def test_authors_come_from_the_store_or_the_marketplace_and_unknown_otherwise(self, conn, monkeypatch):
        monkeypatch.setenv("AGNES_ACTIVITY_LEADERBOARD", "1")
        _skills_switch(monkeypatch, True)
        monkeypatch.setattr(act, "_SKILLS_MIN_USERS", 1)
        now = datetime.now(UTC).replace(tzinfo=None)
        old = now - timedelta(days=60)
        _seed_user(conn, "u1", "alice@example.com", "Alice")
        _seed_user(conn, "u2", "bob@example.com", "Bob")
        for mid, name in (("mk", "Team Market"), ("mk2", "Other Market")):
            conn.execute(
                "INSERT INTO marketplace_registry (id, name, url, registered_at) VALUES (?, ?, 'https://x', ?)",
                [mid, name, old],
            )
        for mid, plugin, author, created in (
            ("mk", "grpn", None, old),
            ("mk", "shared", "Dana", old),
            ("mk2", "shared", "Eve", old),
            ("mk", "fresh", "Carol", now - timedelta(days=1)),
        ):
            conn.execute(
                "INSERT INTO marketplace_plugins (marketplace_id, name, author_name, created_at) VALUES (?, ?, ?, ?)",
                [mid, plugin, author, created],
            )
        history = (
            f'[{{"n": 1, "created_at": "{(now - timedelta(days=2)).isoformat()}", "created_by": "u1"}},'
            f' {{"n": 2, "created_at": "{(now - timedelta(days=1)).isoformat()}", "created_by": "u2"}},'
            f' {{"n": 3, "created_at": "{(now - timedelta(hours=6)).isoformat()}", "created_by": "u2",'
            f' "submission_id": "sub-rejected"}}]'
        )
        conn.execute(
            "INSERT INTO store_submissions (id, entity_id, submitter_id, type, name, status, created_at, updated_at)"
            " VALUES ('sub-rejected', 'e1', 'u2', 'skill', 'xlsx', 'blocked_llm', ?, ?)",
            [now, now],
        )
        conn.execute(
            "INSERT INTO store_entities (id, owner_user_id, owner_username, type, name, version, visibility_status,"
            " title, synthetic_name, created_at, updated_at)"
            " VALUES ('e3', 'u2', 'bob', 'skill', 'old__archived__1700000000', 'h1', 'archived', 'Old',"
            " 'old__archived__1700000000-by-bob', ?, ?)",
            [old, old],
        )
        conn.execute(
            "INSERT INTO store_entities (id, owner_user_id, owner_username, type, name, version, visibility_status,"
            " version_no, version_history, title, synthetic_name, created_at, updated_at)"
            " VALUES ('e1', 'u1', 'alice', 'skill', 'xlsx', 'h2', 'approved', 2, ?, 'Xlsx', 'xlsx-by-alice', ?, ?)",
            [history, now - timedelta(days=2), now - timedelta(days=1)],
        )
        conn.execute(
            "INSERT INTO store_entities (id, owner_user_id, owner_username, type, name, version, visibility_status,"
            " title, synthetic_name, created_at, updated_at)"
            " VALUES ('e2', 'u2', 'bob', 'skill', 'secret', 'h1', 'hidden', 'Secret', 'secret-by-bob', ?, ?)",
            [now, now],
        )
        events = [
            ("grpn:design", "curated", "grpn", "u1", now),
            ("grpn:design", "curated", "grpn", "u2", now),
            ("grpn:design", "builtin", None, "u2", now),
            ("grpn:design", "curated", "grpn", "u1", now - timedelta(days=40)),
            ("flea:xlsx-by-alice", "flea", None, "u2", now),
            ("flea:old-by-bob", "flea", None, "u1", now),
            ("shared:x", "curated", "shared", "u1", now),
            ("mystery", "builtin", None, "u1", now),
        ]
        for n, event in enumerate(events):
            _seed_skill_event(conn, n, *event)

        result = act.build_activity_skills(30)

        assert result["state"] == "ready"
        skills = {r["skill"]: (r["author"], r["invocations"], r["users"]) for r in result["top_skills"]}
        assert skills == {
            "grpn:design": ("Team Market", 3, 2),
            "flea:xlsx-by-alice": ("Alice", 1, 1),
            "flea:old-by-bob": ("Bob", 1, 1),
            "shared:x": ("Unknown", 1, 1),
            "mystery": ("Unknown", 1, 1),
        }
        contributors = {r["author"]: (r["new"], r["updates"]) for r in result["contributors"]}
        assert contributors == {"Alice": (1, 0), "Bob": (0, 1)}
        assert sum(w["new"] for w in result["weeks"]) == 1
        assert sum(w["updates"] for w in result["weeks"]) == 1

    def test_the_section_is_cached_per_period_until_its_key_is_dropped(self, conn, monkeypatch):
        from app.coordination import coordination

        monkeypatch.setenv("AGNES_ACTIVITY_LEADERBOARD", "1")
        _skills_switch(monkeypatch, True)
        now = datetime.now(UTC).replace(tzinfo=None)

        def seed(skill, base):
            for n, uid in enumerate(("u1", "u2", "u3")):
                _seed_skill_event(conn, base + n, skill, "builtin", None, uid, now)

        seed("first-skill", 0)
        first = act.build_activity_skills(30)
        assert [r["skill"] for r in first["top_skills"]] == ["first-skill"]

        seed("second-skill", 10)
        assert act.build_activity_skills(30) == first

        coordination().kv_delete(act._skills_key(30))
        assert {r["skill"] for r in act.build_activity_skills(30)["top_skills"]} == {"first-skill", "second-skill"}


def _seed_prewarm_usage(conn):
    now = datetime.now(UTC)
    for n, uid in enumerate(("u1", "u2", "u3")):
        _seed_user(conn, uid, f"{uid}@example.com", uid.upper())
        for day in range(n + 1):
            _seed_session(
                conn,
                session_file=f"{uid}-{day}.jsonl",
                username=f"{uid}@example.com",
                user_id=uid,
                started_at=now - timedelta(days=day),
            )
        _seed_skill_event(conn, n, "shared-plan", "builtin", None, uid, now.replace(tzinfo=None))


def _computed_at(key):
    import json

    from app.coordination import coordination

    raw = coordination().kv_get(key)
    return None if raw is None else json.loads(raw)["computed_at"]


class TestPrewarmActivityCache:
    def test_prewarmed_entries_give_the_same_sections_and_requests_do_not_recompute(self, conn, monkeypatch):
        from app.coordination import coordination

        monkeypatch.setenv("AGNES_ACTIVITY_LEADERBOARD", "1")
        _skills_switch(monkeypatch, True)
        _seed_prewarm_usage(conn)
        inline = {d: (act.build_activity_leaderboard("u1", d), act.build_activity_skills(d)) for d in (7, 30, 90)}
        for d in (7, 30, 90):
            coordination().kv_delete(act._leaderboard_rows_key(d))
            coordination().kv_delete(act._skills_key(d))

        assert act.prewarm_activity_cache() == {"attempted": 6}
        stamps = {k: _computed_at(k) for d in (7, 30, 90) for k in (act._leaderboard_rows_key(d), act._skills_key(d))}
        assert None not in stamps.values()
        prewarmed = {d: (act.build_activity_leaderboard("u1", d), act.build_activity_skills(d)) for d in (7, 30, 90)}

        assert prewarmed == inline
        assert {k: _computed_at(k) for k in stamps} == stamps

    def test_young_entries_are_skipped_and_old_ones_replaced(self, conn, monkeypatch):
        import json

        from app.coordination import coordination

        monkeypatch.setenv("AGNES_ACTIVITY_LEADERBOARD", "1")
        _skills_switch(monkeypatch, True)
        _seed_prewarm_usage(conn)
        act.prewarm_activity_cache()
        key = act._leaderboard_rows_key(30)
        fresh_stamp = _computed_at(act._skills_key(30))
        entry = json.loads(coordination().kv_get(key))
        coordination().kv_set(key, json.dumps({**entry, "computed_at": 0}), ttl_s=60)

        assert act.prewarm_activity_cache() == {"attempted": 1}
        assert _computed_at(key) > 0
        assert _computed_at(act._skills_key(30)) == fresh_stamp

    def test_switches_limit_what_is_written(self, conn, monkeypatch):
        _seed_prewarm_usage(conn)
        monkeypatch.delenv("AGNES_ACTIVITY_LEADERBOARD", raising=False)
        _skills_switch(monkeypatch, True)
        assert act.prewarm_activity_cache() == {"attempted": 0}
        assert _computed_at(act._leaderboard_rows_key(30)) is None

        monkeypatch.setenv("AGNES_ACTIVITY_LEADERBOARD", "1")
        _skills_switch(monkeypatch, False)
        assert act.prewarm_activity_cache() == {"attempted": 3}
        assert _computed_at(act._leaderboard_rows_key(30)) is not None
        assert _computed_at(act._skills_key(30)) is None

    def test_a_held_lease_is_skipped_and_the_job_lease_is_released(self, conn, monkeypatch):
        from app.coordination import coordination

        monkeypatch.setenv("AGNES_ACTIVITY_LEADERBOARD", "1")
        _skills_switch(monkeypatch, False)
        _seed_prewarm_usage(conn)
        held = act._leaderboard_rows_key(30)
        assert coordination().lease_acquire(f"{held}:refresh", "other", ttl_s=60)

        assert act.prewarm_activity_cache() == {"attempted": 2}
        assert _computed_at(held) is None
        probe = f"{act._leaderboard_rows_key(7)}:refresh"
        assert coordination().lease_acquire(probe, "probe", ttl_s=60)
        coordination().lease_release(probe, "probe")
        coordination().lease_release(f"{held}:refresh", "other")

    def test_a_failing_compute_does_not_stop_the_others_and_releases_its_lease(self, conn, monkeypatch):
        from app.coordination import coordination

        monkeypatch.setenv("AGNES_ACTIVITY_LEADERBOARD", "1")
        _skills_switch(monkeypatch, True)
        _seed_prewarm_usage(conn)

        def _boom(since):
            raise RuntimeError("boom")

        monkeypatch.setattr(act, "_compute_activity_skills", _boom)

        assert act.prewarm_activity_cache() == {"attempted": 6}
        assert _computed_at(act._leaderboard_rows_key(90)) is not None
        assert _computed_at(act._skills_key(90)) is None
        probe = f"{act._skills_key(90)}:refresh"
        assert coordination().lease_acquire(probe, "probe", ttl_s=60)
        coordination().lease_release(probe, "probe")


# ---------------------------------------------------------------------------
# Page-level rendering — through the real route.
# ---------------------------------------------------------------------------


class TestMeActivityPageRendering:
    def test_community_section_absent_entirely_when_switch_is_off(self, seeded_app):
        resp = seeded_app["client"].get("/api/me/stats/summary", headers=_auth(seeded_app["analyst_token"]))
        assert resp.status_code == 200
        assert "A little friendly competition" not in resp.text
        assert "Better together" not in resp.text

    def test_upload_only_says_whether_the_viewer_holds_a_telemetry_token(self, seeded_app, monkeypatch):
        from app import switches
        from src.repositories import access_token_repo

        client, headers = seeded_app["client"], _auth(seeded_app["analyst_token"])

        def read():
            summary = client.get("/api/me/stats/summary", headers=headers).json()
            me = client.get("/api/me", headers=headers).json()
            return summary["upload_only"], me["telemetry"]["off_notice"]

        assert read() == (None, False)
        real = switches.switch_value
        monkeypatch.setattr(switches, "switch_value", lambda name: name == "telemetry_off_notice" or real(name))
        assert read() == (True, True)
        access_token_repo().create(
            id="tel1", user_id="analyst1", name="telemetry", token_hash="h1", prefix="p1", scopes="telemetry"
        )
        assert read() == (False, True)


class TestLeaderboardAudit:
    """`GET /api/me/stats/summary` declares `usage.leaderboard_view` and is in
    READ_SELF_AUDITING, so the ONLY writer is the handler — and it writes only
    when other people's rows actually rendered. A default instance (switch off)
    must not accumulate audit rows claiming a cross-user read that never
    happened (found by the RBAC review, 2026-09-23)."""

    def _rows(self):
        from src.repositories import audit_repo

        rows, _ = audit_repo().query(action="usage.leaderboard_view", limit=20)
        return rows

    def test_switch_off_writes_no_leaderboard_audit_row(self, seeded_app, monkeypatch):
        monkeypatch.delenv("AGNES_ACTIVITY_LEADERBOARD", raising=False)
        resp = seeded_app["client"].get("/api/me/stats/summary", headers=_auth(seeded_app["analyst_token"]))
        assert resp.status_code == 200
        assert self._rows() == []

    def test_switch_on_with_nobody_active_writes_no_row(self, seeded_app, monkeypatch):
        monkeypatch.setenv("AGNES_ACTIVITY_LEADERBOARD", "1")
        resp = seeded_app["client"].get("/api/me/stats/summary", headers=_auth(seeded_app["analyst_token"]))
        assert resp.status_code == 200
        assert self._rows() == []

    def test_a_rendered_leaderboard_writes_exactly_one_row(self, seeded_app, monkeypatch):
        monkeypatch.setenv("AGNES_ACTIVITY_LEADERBOARD", "1")
        from src.db import get_system_db

        conn = get_system_db()
        _seed_session(
            conn, session_file="lb.jsonl", username="viewer@test.com", user_id="viewer1", started_at=datetime.now(UTC)
        )
        conn.close()
        resp = seeded_app["client"].get("/api/me/stats/summary", headers=_auth(seeded_app["analyst_token"]))
        assert resp.status_code == 200
        rows = self._rows()
        assert len(rows) == 1, rows
        assert rows[0]["user_id"] == "analyst1"
        assert rows[0]["resource"] == "activity_leaderboard"


class TestSelfCache:
    @pytest.fixture(autouse=True)
    def _clean_store(self):
        from app.coordination import reset_coordination_for_tests

        reset_coordination_for_tests()
        yield
        reset_coordination_for_tests()

    @staticmethod
    def _seed(user_id="analyst1", n=1, start=0):
        for i in range(start, start + n):
            _upsert_session(f"{user_id}-{i}.jsonl", f"{user_id}@test.com", user_id, input_tokens=100)

    def test_a_second_call_inside_the_fresh_window_is_served_from_the_store(self, seeded_app):
        client, headers = seeded_app["client"], _auth(seeded_app["analyst_token"])
        self._seed(n=1)
        assert client.get("/api/me/stats/tokens?days=30", headers=headers).json()["totals"]["sessions"] == 1
        assert client.get("/api/me/stats/summary?days=30", headers=headers).json()["strip"]["sessions"] == 1
        self._seed(n=1, start=1)
        assert client.get("/api/me/stats/tokens?days=30", headers=headers).json()["totals"]["sessions"] == 1
        assert client.get("/api/me/stats/summary?days=30", headers=headers).json()["strip"]["sessions"] == 1

    def test_dropping_the_user_entries_shows_a_newly_written_session(self, seeded_app):
        client, headers = seeded_app["client"], _auth(seeded_app["analyst_token"])
        self._seed(n=1)
        assert client.get("/api/me/stats/tokens?days=30", headers=headers).json()["totals"]["sessions"] == 1
        assert client.get("/api/me/stats/summary?days=30", headers=headers).json()["strip"]["sessions"] == 1
        self._seed(n=1, start=1)
        act.drop_user_activity_cache("analyst1")
        assert client.get("/api/me/stats/tokens?days=30", headers=headers).json()["totals"]["sessions"] == 2
        assert client.get("/api/me/stats/summary?days=30", headers=headers).json()["strip"]["sessions"] == 2

    def test_another_user_never_sees_this_users_entry(self, seeded_app):
        client = seeded_app["client"]
        self._seed(user_id="analyst1", n=3)
        mine = client.get("/api/me/stats/tokens?days=30", headers=_auth(seeded_app["analyst_token"]))
        other = client.get("/api/me/stats/tokens?days=30", headers=_auth(seeded_app["viewer_token"]))
        assert mine.json()["totals"]["sessions"] == 3
        assert other.json()["totals"]["sessions"] == 0

    def test_view_as_reads_live_and_writes_nothing(self, seeded_app, monkeypatch):
        from app.api import me_stats

        client, headers = seeded_app["client"], _auth(seeded_app["analyst_token"])
        monkeypatch.setattr(me_stats, "is_view_as", lambda user: True)
        self._seed(n=1)
        assert client.get("/api/me/stats/tokens?days=30", headers=headers).json()["totals"]["sessions"] == 1
        self._seed(n=1, start=1)
        assert client.get("/api/me/stats/tokens?days=30", headers=headers).json()["totals"]["sessions"] == 2
        assert client.get("/api/me/stats/summary?days=30", headers=headers).json()["strip"]["sessions"] == 2
        monkeypatch.setattr(me_stats, "is_view_as", lambda user: False)
        self._seed(n=1, start=2)
        assert client.get("/api/me/stats/tokens?days=30", headers=headers).json()["totals"]["sessions"] == 3

    def test_each_summary_call_still_writes_its_own_audit_row(self, seeded_app, monkeypatch):
        from src.repositories import audit_repo

        monkeypatch.setenv("AGNES_ACTIVITY_LEADERBOARD", "1")
        _upsert_session("lb.jsonl", "viewer@test.com", "viewer1")
        client, headers = seeded_app["client"], _auth(seeded_app["analyst_token"])
        client.get("/api/me/stats/summary?days=30", headers=headers)
        client.get("/api/me/stats/summary?days=30", headers=headers)
        rows, _ = audit_repo().query(action="usage.leaderboard_view", limit=20)
        assert len(rows) == 2

    def test_days_outside_the_picker_choices_are_never_cached(self, seeded_app):
        client, headers = seeded_app["client"], _auth(seeded_app["analyst_token"])
        self._seed(n=1)
        assert client.get("/api/me/stats/tokens?days=45", headers=headers).json()["totals"]["sessions"] == 1
        self._seed(n=1, start=1)
        assert client.get("/api/me/stats/tokens?days=45", headers=headers).json()["totals"]["sessions"] == 2

    @pytest.mark.parametrize(
        ("repo", "name"),
        [
            ("usage", "summary_active_days_by_user"),
            ("audit", "query"),
            ("usage", "adoption_user_top_tools"),
            ("usage", "summary_activity_by_day"),
        ],
    )
    def test_a_strip_with_a_failed_read_is_not_cached(self, seeded_app, monkeypatch, repo, name):
        from app.coordination import coordination
        from src.repositories import audit_repo, usage_repo

        self._seed()
        cls = type(usage_repo() if repo == "usage" else audit_repo())

        def boom(self, *a, **kw):
            raise RuntimeError("read failed")

        with monkeypatch.context() as m:
            m.setattr(cls, name, boom)
            degraded = act.build_cached_activity_strip("analyst1", 30)
        key = "activity:strip:analyst1:30"
        assert coordination().kv_get(key) is None
        assert degraded["days"] == 30
        healthy = act.build_cached_activity_strip("analyst1", 30)
        assert healthy["sessions"] == 1
        assert coordination().kv_get(key) is not None

    def test_dropping_with_the_store_down_does_not_raise(self, monkeypatch):
        class Down:
            def kv_set(self, key, value, *, ttl_s):
                raise RuntimeError("down")

        monkeypatch.setattr(act, "coordination", lambda: Down())
        assert act.drop_user_activity_cache("analyst1") is None

    def test_a_compute_that_started_before_a_drop_is_never_served(self):
        calls = []

        def compute():
            calls.append(1)
            if len(calls) == 1:
                act.drop_user_activity_cache("analyst1")
            return {"n": len(calls)}

        assert act._cached_self("strip", "analyst1", 30, compute) == {"n": 1}
        assert act._cached_self("strip", "analyst1", 30, compute) == {"n": 2}
        assert act._cached_self("strip", "analyst1", 30, compute) == {"n": 2}

    def test_days_outside_the_picker_choices_write_no_entry(self, seeded_app):
        from app.coordination import coordination

        self._seed(n=1)
        seeded_app["client"].get("/api/me/stats/tokens?days=14", headers=_auth(seeded_app["analyst_token"]))
        assert coordination().kv_get("activity:tokens:analyst1:14") is None

    def test_view_as_writes_no_entry(self, seeded_app, monkeypatch):
        from app.api import me_stats
        from app.coordination import coordination

        monkeypatch.setattr(me_stats, "is_view_as", lambda user: True)
        self._seed(n=1)
        client, headers = seeded_app["client"], _auth(seeded_app["analyst_token"])
        client.get("/api/me/stats/tokens?days=30", headers=headers)
        client.get("/api/me/stats/summary?days=30", headers=headers)
        assert coordination().kv_get("activity:tokens:analyst1:30") is None
        assert coordination().kv_get("activity:strip:analyst1:30") is None

    def test_a_failed_tokens_read_is_not_cached(self, seeded_app, monkeypatch):
        from app.coordination import coordination
        from src.repositories import usage_repo

        def boom(self, *a, **kw):
            raise RuntimeError("read failed")

        with monkeypatch.context() as m:
            m.setattr(type(usage_repo()), "activity_token_groups", boom)
            with pytest.raises(RuntimeError):
                act.build_cached_tokens("analyst1", 30)
        assert coordination().kv_get("activity:tokens:analyst1:30") is None

    def test_a_processed_session_drops_the_users_entries(self, seeded_app, monkeypatch):
        from app.coordination import coordination
        from services.session_pipeline.runner import process_single_session

        monkeypatch.setenv("SESSION_DATA_DIR", str(seeded_app["env"]["data_dir"] / "user_sessions"))
        folder = seeded_app["env"]["data_dir"] / "user_sessions" / "analyst1"
        folder.mkdir(parents=True)
        (folder / "p.jsonl").write_text(
            '{"type":"user","uuid":"u1","sessionId":"s1","timestamp":"2026-08-31T10:00:00.000Z",'
            '"message":{"role":"user","content":"hi"}}\n'
            '{"type":"assistant","uuid":"a1","parentUuid":"u1","sessionId":"s1","timestamp":"2026-08-31T10:00:05.000Z",'
            '"message":{"role":"assistant","model":"claude-opus-5","content":[{"type":"text","text":"x"}],'
            '"usage":{"input_tokens":1,"output_tokens":1}}}\n'
        )
        assert coordination().kv_get("activity:dropped:analyst1") is None
        assert process_single_session("analyst1", "p.jsonl")
        assert coordination().kv_get("activity:dropped:analyst1") is not None

    def test_purging_a_session_drops_the_owners_entries(self, seeded_app):
        from app.coordination import coordination
        from src.session_purge import purge_session_files

        purge_session_files(["analyst1/gone.jsonl"])
        assert coordination().kv_get("activity:dropped:analyst1") is not None
