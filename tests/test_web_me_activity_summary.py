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

import re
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
    monkeypatch.setattr("src.repositories.get_system_db", lambda: c)
    yield c
    c.close()


def _seed_user(conn, uid, email, name=None):
    conn.execute(
        "INSERT INTO users (id, email, name, active, onboarded) VALUES (?, ?, ?, TRUE, TRUE)",
        [uid, email, name],
    )


def _seed_session(conn, *, session_file, username, user_id, started_at, user_messages=0, distinct_tools=0):
    conn.execute(
        """
        INSERT INTO usage_session_summary
          (session_file, session_id, username, user_id, started_at, ended_at,
           user_messages, distinct_tools, processor_version)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, 2)
        """,
        [session_file, session_file, username, user_id, started_at, started_at, user_messages, distinct_tools],
    )


def _seed_group(conn, gid, name, is_system=False):
    conn.execute("INSERT INTO user_groups (id, name, is_system) VALUES (?, ?, ?)", [gid, name, is_system])


def _seed_membership(conn, user_id, group_id, source="admin"):
    conn.execute(
        "INSERT INTO user_group_members (user_id, group_id, source) VALUES (?, ?, ?)",
        [user_id, group_id, source],
    )


class TestResolvePeriodDays:
    def test_missing_defaults_to_thirty(self):
        assert act.resolve_period_days(None) == 30

    def test_valid_choices_pass_through(self):
        assert act.resolve_period_days("7") == 7
        assert act.resolve_period_days("90") == 90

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

    def test_page_says_sessions_are_waiting_not_fresh_start(self, seeded_app, tmp_path, monkeypatch):
        self._drop_upload(tmp_path, monkeypatch, "analyst1")
        resp = seeded_app["client"].get("/me/activity", headers=_auth(seeded_app["analyst_token"]))
        assert resp.status_code == 200
        assert "waiting to be processed" in resp.text
        assert "A fresh start" not in resp.text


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
    def test_reached_when_active_days_meets_threshold(self):
        rows = act._milestone_rows(active_days=10, period_days=30)
        by_threshold = {r["threshold"]: r for r in rows}
        assert by_threshold[5]["state"] == "reached"
        assert by_threshold[10]["state"] == "reached"
        assert by_threshold[20]["state"] == "remaining"
        assert by_threshold[20]["remaining"] == 10

    def test_threshold_exceeding_the_period_is_too_far(self):
        """10 and 20 active days cannot happen inside a 7-day window; 5
        still can, so it stays a normal countdown."""
        rows = act._milestone_rows(active_days=3, period_days=7)
        by_threshold = {r["threshold"]: r for r in rows}
        assert by_threshold[5]["state"] == "remaining"
        assert by_threshold[10]["state"] == "too_far"
        assert by_threshold[20]["state"] == "too_far"

    def test_remaining_counts_down_to_the_threshold(self):
        rows = act._milestone_rows(active_days=2, period_days=30)
        by_threshold = {r["threshold"]: r for r in rows}
        assert by_threshold[5]["state"] == "remaining"
        assert by_threshold[5]["remaining"] == 3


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

    def test_a_repository_failure_degrades_to_zeros_rather_than_raising(self, monkeypatch):
        monkeypatch.setattr(act, "usage_repo", lambda: (_ for _ in ()).throw(RuntimeError("boom")))
        strip = act.build_activity_strip("u1", 30)
        assert strip["active_days"] == 0
        assert strip["sessions"] == 0


class TestBuildActivityLeaderboard:
    def test_returns_none_when_the_switch_is_off(self, monkeypatch):
        monkeypatch.delenv("AGNES_ACTIVITY_LEADERBOARD", raising=False)
        assert act.build_activity_leaderboard("u1", 30) is None

    def test_empty_state_when_no_one_has_a_session_in_the_window(self, conn, monkeypatch):
        monkeypatch.setenv("AGNES_ACTIVITY_LEADERBOARD", "1")
        result = act.build_activity_leaderboard("u1", 30)
        assert result == {"state": "empty", "rows": [], "teams": []}

    def test_unavailable_state_on_a_read_failure(self, monkeypatch):
        monkeypatch.setenv("AGNES_ACTIVITY_LEADERBOARD", "1")
        monkeypatch.setattr(act, "usage_repo", lambda: (_ for _ in ()).throw(RuntimeError("boom")))
        result = act.build_activity_leaderboard("u1", 30)
        assert result["state"] == "unavailable"
        assert result["rows"] == []
        assert result["teams"] == []

    def test_ranking_ties_share_a_rank_and_the_next_rank_skips(self, conn, monkeypatch):
        monkeypatch.setenv("AGNES_ACTIVITY_LEADERBOARD", "1")
        now = datetime.now(UTC)
        for uid, days_active in [("u1", 3), ("u2", 3), ("u3", 1)]:
            _seed_user(conn, uid, f"{uid}@example.com", uid.upper())
        # u1 and u2 tie at 3 active days (3 distinct session dates each);
        # u3 has 1.
        for i in range(3):
            day = datetime.now(UTC) - timedelta(days=i)
            _seed_session(conn, session_file=f"u1-{i}.jsonl", username="u1@example.com", user_id="u1", started_at=day)
            _seed_session(conn, session_file=f"u2-{i}.jsonl", username="u2@example.com", user_id="u2", started_at=day)
        _seed_session(conn, session_file="u3-0.jsonl", username="u3@example.com", user_id="u3", started_at=now)

        result = act.build_activity_leaderboard("u3", 30)
        assert result["state"] == "ready"
        ranks = {r["user_id"]: r["rank"] for r in result["rows"]}
        assert ranks["u1"] == 1
        assert ranks["u2"] == 1
        assert ranks["u3"] == 3  # next distinct value skips to its position

    def test_top_count_reports_tied_places_past_ten(self, conn, monkeypatch):
        """Twelve people tied at one active day all hold rank 1 — the board
        draws twelve rows under a "top 10" heading, so it reports the count
        for the heading to say so."""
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
            for d in range(10 - i if i < 10 else 1):
                day = datetime.now(UTC) - timedelta(days=d)
                _seed_session(
                    conn, session_file=f"{uid}-{d}.jsonl", username=f"{uid}@example.com", user_id=uid, started_at=day
                )

        caller = "u10"  # the least active — falls outside the top 10
        result = act.build_activity_leaderboard(caller, 30)
        assert result["state"] == "ready"
        assert len(result["rows"]) == 11  # top 10 + the caller appended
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

    def test_team_rollup_covers_named_groups_and_a_no_team_bucket(self, conn, monkeypatch):
        monkeypatch.setenv("AGNES_ACTIVITY_LEADERBOARD", "1")
        _seed_user(conn, "u1", "u1@example.com", "U1")
        _seed_user(conn, "u2", "u2@example.com", "U2")  # in the team, inactive
        _seed_user(conn, "u3", "u3@example.com", "U3")  # no team
        _seed_group(conn, "g1", "Data Team")
        _seed_group(conn, "gsys", "Admin", is_system=True)
        _seed_membership(conn, "u1", "g1")
        _seed_membership(conn, "u2", "g1")
        _seed_session(
            conn, session_file="u1.jsonl", username="u1@example.com", user_id="u1", started_at=datetime.now(UTC)
        )
        _seed_session(
            conn, session_file="u3.jsonl", username="u3@example.com", user_id="u3", started_at=datetime.now(UTC)
        )

        result = act.build_activity_leaderboard("u1", 30)
        teams = {t["name"]: t for t in result["teams"]}
        assert "Admin" not in teams  # system groups are excluded
        assert teams["Data Team"]["members"] == 2
        assert teams["Data Team"]["active_members"] == 1  # u2 never showed up
        assert teams["Data Team"]["participation_pct"] == 50
        assert teams["No team"]["members"] == 1
        assert teams["No team"]["active_members"] == 1


# ---------------------------------------------------------------------------
# Page-level rendering — through the real route.
# ---------------------------------------------------------------------------


class TestMeActivityPageRendering:
    def test_the_strip_renders_for_a_seeded_user(self, seeded_app):
        from src.db import get_system_db

        conn = get_system_db()
        now = datetime.now(UTC)
        _seed_session(
            conn,
            session_file="p.jsonl",
            username="analyst@test.com",
            user_id="analyst1",
            started_at=now,
            user_messages=4,
            distinct_tools=2,
        )
        conn.close()

        resp = seeded_app["client"].get("/me/activity", headers=_auth(seeded_app["analyst_token"]))
        assert resp.status_code == 200
        text = resp.text
        assert "Your activity" in text
        assert 'class="stat-card__value">1<' in text  # active days
        assert "data-prompts-total>4<" in text
        # Every number carries a line on what it means, and the period's
        # date range sits beside the heading.
        assert "Out of the last 30 days" in text
        assert 'class="act-range"' in text

    def test_days_query_param_validation(self, seeded_app):
        client = seeded_app["client"]
        headers = _auth(seeded_app["analyst_token"])
        resp = client.get("/me/activity?days=999", headers=headers)
        assert resp.status_code == 200
        # An invalid value falls back to the default (30 days marked active),
        # rather than 500ing or silently accepting an arbitrary window.
        assert re.search(r'class="act-seg__item is-active"[^>]*>30 days</a>', resp.text)
        assert 'data-days="30"' in resp.text

        for days in (7, 30, 90):
            resp = client.get(f"/me/activity?days={days}", headers=headers)
            assert resp.status_code == 200
            assert re.search(rf'class="act-seg__item is-active"[^>]*>{days} days</a>', resp.text)
            # ONE period for the whole page: the lede, the strip and the
            # record section all name the same window.
            assert f"in the last {days} days" in resp.text
            assert f'data-days="{days}"' in resp.text

    def test_view_param_selects_the_open_view_and_is_validated(self, seeded_app):
        """`?view=` (and the older `?tab=`) opens that detail view; anything
        unknown falls back to Sessions rather than echoing caller text."""
        client = seeded_app["client"]
        headers = _auth(seeded_app["analyst_token"])
        resp = client.get("/me/activity?view=tokens", headers=headers)
        assert resp.status_code == 200
        assert 'data-view="tokens"' in resp.text.split('class="activity-page"', 1)[1][:80]
        assert re.search(
            r'id="panel-tokens"[^>]*class="[^"]*is-active|class="act-view is-active" id="panel-tokens"', resp.text
        )
        # Period links keep the reader's view.
        assert 'href="/me/activity?days=7&view=tokens"' in resp.text
        resp = client.get("/me/activity?tab=queries", headers=headers)
        assert 'class="act-view is-active" id="panel-queries"' in resp.text
        resp = client.get("/me/activity?view=<script>", headers=headers)
        assert resp.status_code == 200
        assert "<script>" not in resp.text.split('class="activity-page"', 1)[1][:200]
        assert 'class="act-view is-active" id="panel-sessions"' in resp.text

    def test_one_view_control_inside_the_record_card_no_tab_strip_between_cards(self, seeded_app):
        resp = seeded_app["client"].get("/me/activity", headers=_auth(seeded_app["analyst_token"]))
        text = resp.text
        # The old page-level tab strip is gone …
        assert 'class="act-head-tabs"' not in text
        assert "<details" not in text.split('class="activity-page"', 1)[1]
        # … and the four views are real links inside the record card's head.
        record = text.split('class="dsec act-record"', 1)[1]
        for v, label in (
            ("sessions", "Sessions"),
            ("tokens", "Tokens &amp; cost"),
            ("queries", "Data you read"),
            ("sync", "Workspace syncs"),
        ):
            assert f'href="/me/activity?days=30&view={v}#act-record">{label}</a>' in record, v
        assert "The record behind the numbers" in text
        # No account chrome left over from the profile-menu days (the rail's
        # own account menu still links the profile — that is chrome, not page).
        head = text.split('class="act-head"', 1)[1].split('class="activity-page"', 1)[0]
        assert "Your account" not in head
        assert 'href="/me/profile"' not in head

    def test_chart_axis_does_not_repeat_the_max_as_its_midpoint(self, seeded_app):
        """A busiest day of 1 put "1" at both the top and the half-height
        tick ("1, 1, 0"). Half of an odd maximum is not a count, so the
        middle tick is left blank then."""
        from src.db import get_system_db

        conn = get_system_db()
        _seed_session(
            conn, session_file="ax.jsonl", username="analyst@test.com", user_id="analyst1", started_at=datetime.now(UTC)
        )
        conn.close()
        text = seeded_app["client"].get("/me/activity?days=7", headers=_auth(seeded_app["analyst_token"])).text
        axis = text.split('id="act-chart-sessions"', 1)[1].split('class="act-chart__bars"', 1)[0]
        assert "<span>1</span><span></span><span>0</span>" in axis

    def test_view_links_land_on_the_record_card(self, seeded_app):
        text = seeded_app["client"].get("/me/activity", headers=_auth(seeded_app["analyst_token"])).text
        assert 'id="act-record"' in text
        views = text.split('class="act-seg act-views"', 1)[1].split("</nav>", 1)[0]
        assert views.count("#act-record\"") == views.count("<a ") > 0

    def test_strip_draws_a_sessions_per_day_chart_whose_bars_answer_on_hover(self, seeded_app):
        from src.db import get_system_db

        conn = get_system_db()
        _seed_session(
            conn,
            session_file="r.jsonl",
            username="analyst@test.com",
            user_id="analyst1",
            started_at=datetime.now(UTC),
            user_messages=3,
        )
        conn.close()

        resp = seeded_app["client"].get("/me/activity?days=7", headers=_auth(seeded_app["analyst_token"]))
        text = resp.text
        chart = text.split('id="act-chart-sessions"', 1)[1].split('class="act-sr"', 1)[0]
        # One track per day of the period; each carries the label and value the
        # hover tip shows, and the tip element lives in the chart.
        assert chart.count('class="act-chart__track"') == 7
        assert 'data-label="' in chart and 'data-value="1"' in chart
        assert 'class="act-tip"' in chart
        # The same numbers, as a table for screen readers — and no
        # collapsible chrome to reach them.
        assert 'class="act-sr"' in text
        assert "<details" not in text.split('class="activity-page"', 1)[1]

    def test_the_toolkit_lists_tools_and_data_when_present(self, seeded_app, monkeypatch):
        from app.services import activity_summary

        class _Repo:
            def summary_active_days_by_user(self, since, user_id=None):
                return [
                    {
                        "user_id": user_id,
                        "active_days": 2,
                        "sessions": 3,
                        "prompts": 6,
                        "prompted_sessions": 3,
                        "tools_used": 4,
                    }
                ]

            def adoption_user_top_tools(self, since, user_id, username, limit=10):
                return [{"tool_name": "mcp__agnes__query", "invocations": 9}, {"tool_name": "Read", "invocations": 4}]

        class _Audit:
            def query(self, **kw):
                return ([{"resource": "table:orders"}, {"resource": "table:orders"}, {"resource": "adhoc"}], None)

        monkeypatch.setattr(activity_summary, "usage_repo", lambda: _Repo())
        monkeypatch.setattr(activity_summary, "audit_repo", lambda: _Audit())
        strip = activity_summary.build_activity_strip("analyst1", 30, username="analyst")
        assert strip["tools_explored"] == 2
        assert strip["top_tools"][0] == {"name": "agnes · query", "count": 9}
        assert strip["top_resources"] == [{"name": "orders", "count": 2}, {"name": "Ad-hoc SQL", "count": 1}]
        # "Distinct tables": ad-hoc SQL is a target the list names, not a table.
        assert strip["distinct_resources"] == 1

        resp = seeded_app["client"].get("/me/activity", headers=_auth(seeded_app["analyst_token"]))
        text = resp.text
        assert "Your go-to toolkit" in text
        assert "agnes · query" in text and 'title="orders"' in text

    def test_leaderboard_table_runs_edge_to_edge_and_names_the_team_under_the_person(self, seeded_app, monkeypatch):
        monkeypatch.setenv("AGNES_ACTIVITY_LEADERBOARD", "1")
        from src.db import get_system_db

        conn = get_system_db()
        _seed_session(
            conn, session_file="e.jsonl", username="analyst@test.com", user_id="analyst1", started_at=datetime.now(UTC)
        )
        _seed_group(conn, "g9", "Growth")
        _seed_membership(conn, "analyst1", "g9")
        conn.close()

        text = seeded_app["client"].get("/me/activity", headers=_auth(seeded_app["analyst_token"])).text
        board = text.split('id="act-lb-h"', 1)[1].split("</section>", 1)[0]
        assert 'class="dsec act-flush"' in text
        assert 'class="act-person"' in board and 'class="act-avatar"' in board
        assert '<span class="act-person__team">Growth</span>' in board
        assert 'class="act-rank act-rank--podium"' in board  # rank 1 is a podium place
        assert "This celebrates showing up, not output." in board

    def test_community_section_absent_entirely_when_switch_is_off(self, seeded_app):
        resp = seeded_app["client"].get("/me/activity", headers=_auth(seeded_app["analyst_token"]))
        assert resp.status_code == 200
        assert "A little friendly competition" not in resp.text
        assert "Better together" not in resp.text

    def test_community_section_shows_no_email_or_prompt_text_for_another_user(self, seeded_app, monkeypatch):
        monkeypatch.setenv("AGNES_ACTIVITY_LEADERBOARD", "1")
        from src.db import get_system_db

        conn = get_system_db()
        now = datetime.now(UTC)
        _seed_session(
            conn, session_file="v.jsonl", username="viewer@test.com", user_id="viewer1", started_at=now, user_messages=1
        )
        conn.close()

        resp = seeded_app["client"].get("/me/activity", headers=_auth(seeded_app["analyst_token"]))
        assert resp.status_code == 200
        text = resp.text
        assert "A little friendly competition" in text
        # The other person's identity is a display name, never their raw email.
        assert "viewer@test.com" not in text
        assert "Viewer" in text
        # The community payload carries only aggregate counts — no per-session
        # row (and therefore no session identifier) for anyone but the caller.
        assert "v.jsonl" not in text

    def test_ready_leaderboard_marks_the_caller_you_and_shows_team_roll_up(self, seeded_app, monkeypatch):
        monkeypatch.setenv("AGNES_ACTIVITY_LEADERBOARD", "1")
        from src.db import get_system_db

        conn = get_system_db()
        now = datetime.now(UTC)
        _seed_session(conn, session_file="a.jsonl", username="analyst@test.com", user_id="analyst1", started_at=now)
        _seed_group(conn, "g1", "Data Team")
        _seed_membership(conn, "analyst1", "g1")
        conn.close()

        resp = seeded_app["client"].get("/me/activity", headers=_auth(seeded_app["analyst_token"]))
        assert resp.status_code == 200
        text = resp.text
        assert "act-lb-you-badge" in text
        assert "Data Team" in text
        assert "Better together" in text


class TestLeaderboardAudit:
    """`GET /me/activity` declares `usage.leaderboard_view` and is in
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
        resp = seeded_app["client"].get("/me/activity", headers=_auth(seeded_app["analyst_token"]))
        assert resp.status_code == 200
        assert self._rows() == []

    def test_switch_on_with_nobody_active_writes_no_row(self, seeded_app, monkeypatch):
        monkeypatch.setenv("AGNES_ACTIVITY_LEADERBOARD", "1")
        resp = seeded_app["client"].get("/me/activity", headers=_auth(seeded_app["analyst_token"]))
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
        resp = seeded_app["client"].get("/me/activity", headers=_auth(seeded_app["analyst_token"]))
        assert resp.status_code == 200
        rows = self._rows()
        assert len(rows) == 1, rows
        assert rows[0]["user_id"] == "analyst1"
        assert rows[0]["resource"] == "activity_leaderboard"
