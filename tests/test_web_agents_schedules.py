"""`/agents/schedules` (the Schedules tab on /agents) — what the caller has scheduled, and how it has gone.

Three contracts:

  1. **The page.** Gated like /agents, server-rendered, one row per schedule
     across every agent the caller owns.
  2. **The four states it can be in.** Empty, loaded, outcomes-unavailable and
     failed are four different facts, and the whole reason `macros/_state.html`
     exists is that collapsing any of them into "nothing here" is a lie. The
     one that matters most is outcomes-unavailable, because the honest render
     of that as an empty column would read as "nothing ran".
  3. **The assembly behind it** (`app.services.agent_activity`), which the API
     serves from too — so the page and `GET /api/v1/agent-schedules` cannot
     drift apart.
"""

from __future__ import annotations

import re
from pathlib import Path
from datetime import UTC, datetime, timedelta
from typing import ClassVar

import pytest
from fastapi.testclient import TestClient

NOW = datetime(2026, 3, 15, 12, 0, 0, tzinfo=UTC)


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


@pytest.fixture
def admin_cookie(web_client):
    from argon2 import PasswordHasher

    from src.db import get_system_db
    from src.repositories.users import UserRepository
    from tests.helpers.auth import grant_admin

    conn = get_system_db()
    UserRepository(conn).create(
        id="admin1", email="admin@test.com", name="Admin", password_hash=PasswordHasher().hash("AdminPass1!")
    )
    grant_admin(conn, "admin1")
    conn.close()
    resp = web_client.post("/auth/token", json={"email": "admin@test.com", "password": "AdminPass1!"})
    assert resp.status_code == 200, resp.text
    return {"access_token": resp.json()["access_token"]}


def _agent(agent_id: str, name: str, slug: str, owner: str = "admin1", status: str = "ready") -> None:
    """A finished agent by default.

    `status` is explicit because the REPOSITORY defaults it to 'draft' while
    the create API defaults it to 'ready' — so an agent made the short way here
    is a draft, which is not the shape almost any of these tests is about. A
    draft's schedules do not run (`_dispatch_if_due`) and the view says so,
    which is exactly one test's subject and no other's.
    """
    from src.repositories import agents_repo

    agents_repo().create(id=agent_id, owner_user_id=owner, name=name, slug=slug, status=status)


def _schedule(sid: str, agent_id: str, name: str, schedule: str = "daily 06:00", enabled: bool = True) -> None:
    from src.repositories import agent_schedules_repo

    agent_schedules_repo().create(id=sid, agent_id=agent_id, name=name, schedule=schedule, prompt="do the thing")
    if not enabled:
        agent_schedules_repo().update(sid, enabled=False)


def _get(web_client, admin_cookie) -> str:
    resp = web_client.get("/_legacy/agents/schedules", cookies=admin_cookie)
    assert resp.status_code == 200, resp.text
    return resp.text


class TestThePage:
    def test_it_is_gated_like_the_builder(self, web_client, admin_cookie, monkeypatch):
        """Agent profiles off → bounced home, not 403: the same contract
        /agents itself has, so a direct URL hit cannot reach a surface the
        instance has switched off."""
        import app.web.router as wr
        from app.web import spa

        monkeypatch.setattr(wr, "get_agent_profiles_enabled", lambda: False)
        monkeypatch.setitem(spa.GUARDS, "agent_profiles", lambda: False)
        for path in ("/agents/schedules", "/_legacy/agents/schedules"):
            resp = web_client.get(path, cookies=admin_cookie, follow_redirects=False)
            assert resp.status_code == 302, path
            assert resp.headers["location"] == "/", path

    def test_the_canonical_path_serves_the_spa_shell_and_legacy_the_jinja_page(self, web_client, admin_cookie):
        spa = web_client.get("/agents/schedules", cookies=admin_cookie)
        legacy = web_client.get("/_legacy/agents/schedules", cookies=admin_cookie)
        assert spa.status_code == legacy.status_code == 200
        assert 'id="agnes-spa"' in spa.text and 'id="agnes-bootstrap"' in spa.text
        assert 'id="agnes-spa"' not in legacy.text

    def test_both_tabs_are_offered_and_this_one_is_current(self, web_client, admin_cookie):
        html = _get(web_client, admin_cookie)
        assert 'href="/agents"' in html
        assert 'href="/agents/schedules"' in html
        # The strip is one macro used by both pages, so neither can end up with
        # no tab marked.
        assert re.search(r'href="/agents/schedules"[^>]*aria-selected="true"', html) or re.search(
            r'is-active[^>]*href="/agents/schedules"', html
        ), "the Activity tab does not mark itself current"

    def test_one_row_per_schedule_across_every_agent(self, web_client, admin_cookie):
        _agent("a1", "Delivery Health", "delivery-health")
        _agent("a2", "Pipeline Watch", "pipeline-watch")
        _schedule("s1", "a1", "revenue-reconciliation")
        _schedule("s2", "a2", "nightly-sweep")

        html = _get(web_client, admin_cookie)

        assert html.count('class="act-row') == 2
        assert "revenue-reconciliation" in html and "nightly-sweep" in html
        # Each row names the agent it belongs to — the fact the per-agent
        # schedules page never had to state.
        assert "Delivery Health" in html and "Pipeline Watch" in html

    def test_another_owners_schedule_never_appears(self, web_client, admin_cookie):
        from src.db import get_system_db
        from src.repositories.users import UserRepository

        conn = get_system_db()
        UserRepository(conn).create(id="other1", email="other@test.com", name="Other")
        conn.close()
        _agent("a9", "Theirs", "theirs", owner="other1")
        _schedule("s9", "a9", "not-yours")

        assert "not-yours" not in _get(web_client, admin_cookie)

    def test_a_paused_schedule_reads_as_paused_and_promises_no_next_run(self, web_client, admin_cookie):
        _agent("a1", "Scout", "scout")
        _schedule("s1", "a1", "stale-table-check", enabled=False)

        html = _get(web_client, admin_cookie)

        assert "act-row--paused" in html
        assert "Paused" in html


class TestTheFourStates:
    def test_no_schedules_is_empty_not_an_empty_table(self, web_client, admin_cookie):
        """`empty`, not `nothing_found`: no query ran, the collection itself is
        empty. Different states, different copy."""
        html = _get(web_client, admin_cookie)

        assert "No schedules yet" in html
        assert 'data-state-kind="empty"' in html
        assert 'class="act-row' not in html

    def test_empty_with_no_agents_leads_to_building_one(self, web_client, admin_cookie):
        """A schedule belongs to an agent. With none to put it on, the one door
        is the builder's New agent — and the copy says why."""
        html = _get(web_client, admin_cookie)

        assert "start by building one" in html
        assert 'href="/agents?new=1"' in html
        assert "Create an agent" in html
        assert "act-empty-agent" not in html

    def test_empty_with_one_agent_leads_straight_to_its_schedules(self, web_client, admin_cookie):
        """One agent: no choosing, the button lands on that agent's builder open
        at its Schedules section — the same deep link a row's agent name uses."""
        _agent("a1", "Delivery Health", "delivery-health")

        html = _get(web_client, admin_cookie)

        assert "Add a schedule to Delivery Health" in html
        assert 'href="/agents?open=a1&amp;section=schedules"' in html
        assert "act-empty-agent" not in html

    def test_empty_with_several_agents_offers_each_as_a_door(self, web_client, admin_cookie):
        """Several agents: one chip per agent, ready ones first, a draft marked
        as such — so nobody has to guess which card hides the schedule form."""
        _agent("a1", "Weekly Digest", "weekly-digest", status="draft")
        _agent("a2", "Delivery Health", "delivery-health")
        _agent("a3", "Revenue QA", "revenue-qa")

        html = _get(web_client, admin_cookie)

        assert html.count('class="act-empty-agent"') == 3
        assert 'href="/agents?open=a2&amp;section=schedules"' in html
        assert html.index("Delivery Health") < html.index("Revenue QA") < html.index("Weekly Digest")
        assert "act-empty-agent__draft" in html
        # The generic "go find it yourself" button is gone: the chips ARE the action.
        assert "Create an agent" not in html

    def test_unavailable_outcomes_are_blocked_never_an_empty_column(self, web_client, admin_cookie):
        """THE state this page exists to get right. `agent_runs` is
        Postgres-only, so on the frozen DuckDB backend no outcome is readable.
        Rendering that as a blank Last-run column would say "nothing ran" —
        false, and the alarming reading of a false statement."""
        _agent("a1", "Delivery Health", "delivery-health")
        _schedule("s1", "a1", "revenue-reconciliation")

        html = _get(web_client, admin_cookie)

        assert 'data-state-kind="blocked"' in html, (
            "an instance that cannot record runs must SAY so, not render an empty outcome column"
        )
        assert "can’t show how these runs went" in html

    def test_a_failed_read_is_failed_never_empty(self, web_client, admin_cookie, monkeypatch):
        """A caught exception must not fall through into "you have nothing
        scheduled" — the exact collapse `macros/_state.html` was built to end."""
        import app.services.agent_activity as svc

        def boom(*a, **k):
            raise RuntimeError("no")

        monkeypatch.setattr(svc, "owner_schedules", boom)

        html = _get(web_client, admin_cookie)

        assert 'data-state-kind="failed"' in html
        assert "No schedules yet" not in html


class TestTheAssembly:
    """`app.services.agent_activity.owner_schedules` — shared with the API."""

    def test_next_run_is_computed_not_stored(self, web_client, admin_cookie):
        from app.services.agent_activity import owner_schedules

        _agent("a1", "Delivery Health", "delivery-health")
        _schedule("s1", "a1", "revenue-reconciliation", schedule="cron 0 7 * * 1-5")

        row = owner_schedules("admin1", now=NOW).rows[0]

        assert row["next_run_at"] is not None
        assert datetime.fromisoformat(row["next_run_at"]) > NOW

    def test_a_paused_schedule_has_no_next_run(self, web_client, admin_cookie):
        """None by construction — a paused schedule HAS no next run, and
        printing one would be a promise nothing intends to keep."""
        from app.services.agent_activity import owner_schedules

        _agent("a1", "Scout", "scout")
        _schedule("s1", "a1", "stale-table-check", enabled=False)

        assert owner_schedules("admin1", now=NOW).rows[0]["next_run_at"] is None

    def test_dispatch_status_is_never_called_an_outcome(self, web_client, admin_cookie):
        """`enqueued`/`backlogged`/`failed_enqueue` says whether Agnes QUEUED a
        job. A schedule that queues cleanly every night while failing every
        night is healthy under that name and broken under the truth."""
        from app.services.agent_activity import owner_schedules

        _agent("a1", "Delivery Health", "delivery-health")
        _schedule("s1", "a1", "revenue-reconciliation")

        row = owner_schedules("admin1", now=NOW).rows[0]

        assert "last_dispatch_status" in row
        assert "last_status" not in row

    def test_the_agent_mark_matches_the_one_in_chat(self, web_client, admin_cookie):
        """Same monogram rule as the chat list and the rail. An agent reading
        as "DH" in one place and something else in another is two agents as far
        as a reader is concerned."""
        from app.chat.agent_display import initials
        from app.services.agent_activity import owner_schedules

        _agent("a1", "Delivery Health", "delivery-health")
        _schedule("s1", "a1", "revenue-reconciliation")

        row = owner_schedules("admin1", now=NOW).rows[0]

        assert row["agent_initials"] == initials("Delivery Health") == "DH"

    def test_outcomes_missing_does_not_take_the_schedules_down(self, web_client, admin_cookie, monkeypatch):
        """The schedules are the half of this view that always exists. Showing
        them without outcomes beats showing nothing."""
        import app.services.agent_activity as svc

        def boom():
            raise RuntimeError("runs backend is having a day")

        monkeypatch.setattr(svc, "agent_runs_repo", boom)
        _agent("a1", "Delivery Health", "delivery-health")
        _schedule("s1", "a1", "revenue-reconciliation")

        result = svc.owner_schedules("admin1", now=NOW)

        assert len(result.rows) == 1
        assert result.runs_available is False


class TestALapsedConnectionIsSaidBeforeTheRun:
    """A scheduled run runs as its owner. When the owner's sign-in to a
    per-user source has lapsed, every schedule of an agent that reaches it is
    about to fail (or answer without that data) with nobody present — and a
    tool call refused for it need not even fail the run, so this cannot be
    diagnosed afterwards. The page says it up front, with the fix."""

    JIRA_LAPSED: ClassVar[dict] = {
        "id": "src_jira",
        "name": "Jira",
        "auth_kind": "oauth",
        "stored": True,
        "has_secret": False,
    }
    GITHUB_OK: ClassVar[dict] = {
        "id": "src_gh",
        "name": "GitHub",
        "auth_kind": "oauth",
        "stored": True,
        "has_secret": True,
    }
    NEVER: ClassVar[dict] = {
        "id": "src_never",
        "name": "Linear",
        "auth_kind": "oauth",
        "stored": False,
        "has_secret": False,
    }

    def test_an_agent_reaching_everything_reports_every_lapsed_connection(self, web_client, admin_cookie):
        from app.services.agent_activity import owner_schedules

        _agent("a1", "Delivery Health", "dh")
        _schedule("s1", "a1", "morning-check")

        result = owner_schedules("admin1", now=NOW, connections=[self.JIRA_LAPSED, self.GITHUB_OK, self.NEVER])

        assert [(c["name"], c["affected"]) for c in result.lapsed_connections] == [("Jira", 1)]
        issues = result.rows[0]["connection_issues"]
        assert [(c["name"], c["kind"]) for c in issues] == [("Jira", "expired")], (
            "a working connection and a never-connected one are not warnings for an agent on 'all'"
        )
        assert issues[0]["href"] == "/me/connections?source=src_jira"

    def test_an_agent_on_selected_connections_reports_only_its_own(self, web_client, admin_cookie):
        from app.services.agent_activity import owner_schedules
        from src.repositories import agents_repo

        _agent("a1", "Delivery Health", "dh")
        agents_repo().update("a1", connections_mode="selected")
        agents_repo().set_scope("a1", [("connection", "src_never")])
        _schedule("s1", "a1", "morning-check")

        result = owner_schedules("admin1", now=NOW, connections=[self.JIRA_LAPSED, self.NEVER])

        assert result.lapsed_connections == [], (
            "Jira lapsed, but no schedule about to run reaches it — a card saying "
            "'its schedules will fail' over '(0 schedules)' warns about nothing"
        )
        assert [(c["name"], c["kind"]) for c in result.rows[0]["connection_issues"]] == [("Linear", "not_connected")], (
            "the agent chose Linear by name and never connected it; Jira is not in its scope"
        )

    def test_a_lapsed_connection_only_a_paused_schedule_reaches_is_not_a_warning(self, web_client, admin_cookie):
        from app.services.agent_activity import owner_schedules

        _agent("a1", "Delivery Health", "dh")
        _schedule("s1", "a1", "morning-check", enabled=False)

        result = owner_schedules("admin1", now=NOW, connections=[self.JIRA_LAPSED])

        assert result.lapsed_connections == [], "nothing is about to run into it"
        assert [c["name"] for c in result.rows[0]["connection_issues"]] == ["Jira"], (
            "the row still knows, for the moment the schedule is resumed"
        )

    def test_no_connections_means_no_warning(self, web_client, admin_cookie):
        from app.services.agent_activity import owner_schedules

        _agent("a1", "Delivery Health", "dh")
        _schedule("s1", "a1", "morning-check")

        result = owner_schedules("admin1", now=NOW, connections=None)
        assert result.lapsed_connections == [] and result.rows[0]["connection_issues"] == []

    def test_the_page_says_it_at_the_top_on_the_row_and_in_the_filter(self, web_client, admin_cookie, monkeypatch):
        import app.services.agent_activity as svc

        def fake(owner_user_id, *, now=None, connections=None):
            base = {
                "id": "s1",
                "agent_id": "a1",
                "agent_name": "Delivery Health",
                "agent_slug": "dh",
                "agent_is_default": False,
                "name": "morning-check",
                "schedule": "daily 06:00",
                "prompt": "p",
                "enabled": True,
                "last_run_at": None,
            }
            issue = {
                "id": "src_jira",
                "name": "Jira",
                "auth_kind": "oauth",
                "kind": "expired",
                "href": "/me/connections?source=src_jira",
                "affected": 1,
            }
            return svc.OwnerSchedules(
                rows=[svc._row(base, None, (), [issue], now=NOW)],
                runs_available=True,
                lapsed_connections=[issue],
            )

        monkeypatch.setattr(svc, "owner_schedules", fake)
        html = _get(web_client, admin_cookie)

        assert "Your connection to Jira has expired" in html, "no card at the top"
        assert "Jira (1 schedule)" in html, "the notice does not say how much a Reconnect fixes"
        assert 'href="/me/connections?source=src_jira"' in html, "the fix is not one click away"
        assert "Connection to Jira expired" in html, "the Next run cell promised a run that will fail"
        assert "|connection" in html and 'value="connection"' in html, "not findable through the Show filter"
        assert "act-narrative" not in html, "the summary sentence is back"
        assert 'class="act-conn-note__fix"' not in html, (
            "the card above already carries Reconnect; repeating it on every row made one lapsed "
            "sign-in read as many problems"
        )

    def test_a_connection_never_set_up_keeps_its_link_on_the_row(self, web_client, admin_cookie, monkeypatch):
        """The card lists LAPSED sign-ins only, so a `not_connected` issue has
        no fix anywhere else on the page: the row keeps a Connect link."""
        import app.services.agent_activity as svc

        def fake(owner_user_id, *, now=None, connections=None):
            base = {
                "id": "s1",
                "agent_id": "a1",
                "agent_name": "Delivery Health",
                "agent_slug": "dh",
                "agent_is_default": False,
                "name": "morning-check",
                "schedule": "daily 06:00",
                "prompt": "p",
                "enabled": True,
                "last_run_at": None,
            }
            issue = {
                "id": "src_linear",
                "name": "Linear",
                "auth_kind": "oauth",
                "kind": "not_connected",
                "href": "/me/connections?source=src_linear",
            }
            return svc.OwnerSchedules(
                rows=[svc._row(base, None, (), [issue], now=NOW)],
                runs_available=True,
                lapsed_connections=[],
            )

        monkeypatch.setattr(svc, "owner_schedules", fake)
        html = _get(web_client, admin_cookie)

        assert 'id="act-conn-card"' not in html
        assert "Linear not connected" in html
        assert '<a class="act-conn-note__fix" href="/me/connections?source=src_linear">Connect</a>' in html

    def test_several_expired_at_once_read_as_one_card_and_one_line(self, web_client, admin_cookie, monkeypatch):
        import app.services.agent_activity as svc

        def fake(owner_user_id, *, now=None, connections=None):
            base = {
                "id": "s1",
                "agent_id": "a1",
                "agent_name": "Delivery Health",
                "agent_slug": "dh",
                "agent_is_default": False,
                "name": "morning-check",
                "schedule": "daily 06:00",
                "prompt": "p",
                "enabled": True,
                "last_run_at": None,
            }
            jira = {
                "id": "src_jira",
                "name": "Jira",
                "auth_kind": "oauth",
                "kind": "expired",
                "href": "/me/connections?source=src_jira",
                "affected": 1,
            }
            snow = {
                "id": "src_snow",
                "name": "Snowflake",
                "auth_kind": "oauth",
                "kind": "expired",
                "href": "/me/connections?source=src_snow",
                "affected": 1,
            }
            return svc.OwnerSchedules(
                rows=[svc._row(base, None, (), [jira, snow], now=NOW)],
                runs_available=True,
                lapsed_connections=[jira, snow],
            )

        monkeypatch.setattr(svc, "owner_schedules", fake)
        html = _get(web_client, admin_cookie)

        assert html.count('id="act-conn-card"') == 1, "one card, however many connections"
        assert "2 connections have expired" in html
        assert "Jira (1 schedule) · Snowflake (1 schedule)" in html, "each connection is named with its count"
        assert 'href="/me/connections"' in html, "several lapsed: the button goes to My connections as a whole"
        assert "2 connections expired" in html, "the row should say how many, on one line"
        assert "Connection to Jira expired" not in html, "the row must not stack one line per connection"

    def test_the_script_leaves_reconnect_to_the_card(self):
        """Reconnect lives on the card above the table. Not the row menu (it
        acts on the schedule) and not a failed run's line (that run failed for
        its own reason; a fix beside it implies a cause nobody established)."""
        from pathlib import Path

        js = Path("app/web/static/js/agent_schedules.js").read_text(encoding="utf-8")
        assert 'id: "reconnect"' not in js
        assert "act-run-fix" not in js


class TestTheBadgeCountsSchedules:
    """One schedule failing nightly against one dead token is one problem."""

    def test_a_noisy_schedule_cannot_hide_another_ones_failures(self, web_client, admin_cookie, monkeypatch):
        """The run LIST the page fetches is capped and ordered newest-first
        across the owner, so a schedule failing every five minutes can fill it
        entirely. The rows and the tab must still count from the unbounded
        per-schedule query — the rail badge says 2, and the page has to show
        the second one, however old its failures are."""
        import app.services.agent_activity as svc
        from src.repositories import agent_runs_pg

        _agent("a1", "Delivery Health", "dh")
        _schedule("s_noisy", "a1", "every-five-minutes", schedule="every 5m")
        _schedule("s_quiet", "a1", "weekly-digest", schedule="daily 06:00")

        class FakeRuns:
            def latest_for_trigger(self, kind, ref):
                return None

            def list_attention_for_owner(self, owner, *, limit=50):
                # The window is all the noisy schedule's runs; the quiet one's
                # week-old failure is past it.
                return [
                    {"id": f"r{i}", "trigger_ref": "s_noisy", "status": "failed", "started_at": "2026-09-24T00:00:00Z"}
                    for i in range(limit)
                ]

            def count_attention_by_schedule(self, owner):
                return {"s_noisy": 500, "s_quiet": 1}

            def count_runs_by_schedule(self, owner):
                return {"s_noisy": 900, "s_quiet": 40}

            def attention_span_by_schedule(self, owner):
                return {}

        monkeypatch.setattr(svc, "agent_runs_repo", lambda: FakeRuns())
        monkeypatch.setattr(agent_runs_pg, "MAX_LIMIT", 200, raising=False)

        result = svc.owner_schedules("admin1", now=NOW)

        by_id = {r["id"]: r for r in result.rows}
        assert result.attention_total == 2, "two schedules asking — what the rail badge says"
        assert by_id["s_quiet"]["attention_count"] == 1, "the quiet schedule's row is still marked"
        assert by_id["s_noisy"]["attention_count"] == 500
        assert by_id["s_noisy"]["run_count"] == 900, "the opened row can say how many runs are behind the few it shows"
        assert len(by_id["s_noisy"]["attention_run_ids"]) == 200, "the ids a client can dismiss are the capped list's"
        assert [r["id"] for r in result.rows][:2] == ["s_noisy", "s_quiet"] or [r["id"] for r in result.rows][:2] == [
            "s_quiet",
            "s_noisy",
        ], "both sit in the needs-you band"

    def test_the_assembly_counts_schedules_with_something_asking(self, web_client, admin_cookie, monkeypatch):
        import app.services.agent_activity as svc

        class FakeRuns:
            def count_attention_by_schedule(self, owner):
                out = {}
                for r in self.list_attention_for_owner(owner, limit=10**6):
                    out[r["trigger_ref"]] = out.get(r["trigger_ref"], 0) + 1
                return out

            def count_runs_by_schedule(self, owner):
                return self.count_attention_by_schedule(owner)

            def attention_span_by_schedule(self, owner):
                return {}

            def latest_for_trigger(self, kind, ref):
                return None

            def list_attention_for_owner(self, owner, *, limit=50):
                return [
                    {
                        "id": "r1",
                        "status": "failed",
                        "acknowledged_at": None,
                        "trigger_kind": "schedule",
                        "trigger_ref": "s1",
                    },
                    {
                        "id": "r2",
                        "status": "failed",
                        "acknowledged_at": None,
                        "trigger_kind": "schedule",
                        "trigger_ref": "s1",
                    },
                    {
                        "id": "r3",
                        "status": "failed",
                        "acknowledged_at": None,
                        "trigger_kind": "schedule",
                        "trigger_ref": "s2",
                    },
                ]

        monkeypatch.setattr(svc, "agent_runs_repo", lambda: FakeRuns())
        _agent("a1", "Delivery Health", "dh")
        _schedule("s1", "a1", "morning-check")
        _schedule("s2", "a1", "evening-check")

        result = svc.owner_schedules("admin1", now=NOW)
        assert result.attention_total == 2, "three runs, two schedules — the badge counts problems"
        assert {r["id"]: r["attention_count"] for r in result.rows} == {"s1": 2, "s2": 1}

    def test_the_script_moves_the_number_per_schedule(self):
        from pathlib import Path

        js = Path("app/web/static/js/agent_schedules.js").read_text(encoding="utf-8")
        body = js[js.index("function noteRowDismissed") :]
        body = body[: body.index("\n  }\n")]
        # The decrement sits INSIDE the "row has nothing left asking" branch.
        assert body.index("if (!remaining) {") < body.index("setAttentionTotal(attentionTotal() - 1)")
        shared = Path("app/web/static/js/components/run_status.js").read_text(encoding="utf-8")
        assert "schedule needs you" in shared and "schedules need you" in shared


class TestTheToolbar:
    """The shared `.fbar` toolbar (/chats, /library) on the schedules table:
    search over name, agent and prompt; a Show facet on the row's states; an
    Agent facet only when there is a second agent to tell apart; four sort
    orders with needs-you rows pinned on top. Client-side, off the row's
    data-* attributes, like its siblings."""

    def test_the_bar_and_its_three_controls_render(self, web_client, admin_cookie):
        _agent("a1", "Delivery Health", "dh")
        _schedule("s1", "a1", "morning-check")

        html = _get(web_client, admin_cookie)

        for needle in (
            'id="act-search"',
            'id="act-filter-btn"',
            'id="act-filter-menu"',
            'id="act-sort"',
            'id="act-count"',
            'id="act-chips"',
            'id="act-noresults"',
            "js/filter_toolbar.js",
        ):
            assert needle in html, f"toolbar piece {needle} missing"
        assert "1 schedule<" in html, "the count line does not state the total"

    def test_a_row_carries_what_the_toolbar_reads(self, web_client, admin_cookie):
        _agent("a1", "Delivery Health", "dh")
        _schedule("s1", "a1", "morning-check")

        html = _get(web_client, admin_cookie)
        row = html[html.index('class="act-row') :]
        row = row[: row.index("<td>")]

        assert 'data-item-id="s1"' in row, "the row and its runs panel cannot travel together through a sort"
        assert 'data-search="morning-check delivery health do the thing"' in row, "search must cover the prompt"
        assert 'data-state="all|never"' in row, "every row carries `all` so the resting option matches"
        assert 'data-agent="dh"' in row
        assert 'data-name="morning-check"' in row
        assert 'data-parent-id="s1"' in html, "the runs panel must follow its row"

    def test_a_covered_failure_is_findable_under_both_states(self, web_client, admin_cookie, monkeypatch):
        """A newest run that succeeded over an older unseen failure is both
        `succeeded` and `attention` — the Show facet must find it under either."""
        TestTheAttentionTrailEnds()._with_run(
            monkeypatch,
            TestEveryUnseenFailureIsFindable.LATEST_SUCCESS,
            older=[TestEveryUnseenFailureIsFindable.OLDER_FAILURE],
        )
        html = _get(web_client, admin_cookie)
        assert 'data-state="all|attention|succeeded"' in html
        assert 'data-attn="1"' in html, "needs-you rows are the sort's pinFirst"

    def test_the_agent_facet_appears_only_with_two_agents(self, web_client, admin_cookie):
        _agent("a1", "Delivery Health", "dh")
        _schedule("s1", "a1", "morning-check")
        assert 'data-cat="agent"' not in _get(web_client, admin_cookie), "one agent is nothing to filter by"

        _agent("a2", "Scout", "scout")
        _schedule("s2", "a2", "stale-tables")
        html = _get(web_client, admin_cookie)
        assert 'data-cat="agent"' in html
        assert 'data-facet="agent" value="dh"' in html and 'data-facet="agent" value="scout"' in html

    def test_an_empty_state_option_is_not_offered(self, web_client, admin_cookie):
        """An option whose only effect is to empty the list is a dead end, not a
        filter — the same rule /chats applies to its own menu."""
        _agent("a1", "Delivery Health", "dh")
        _schedule("s1", "a1", "morning-check")

        html = _get(web_client, admin_cookie)
        menu = html[html.index('id="act-filter-menu"') : html.index("fbar-menu__foot")]
        assert 'value="all"' in menu and 'value="never"' in menu
        assert 'value="failed"' not in menu, "nothing has failed, so Failed must not be offered"

    def test_the_engine_is_wired_the_way_the_table_needs(self):
        from pathlib import Path

        js = Path("app/web/static/js/agent_schedules.js").read_text(encoding="utf-8")
        body = js[js.index("function wireToolbar") :]
        body = body[: body.index("\n  }\n")]
        assert 'pinFirst: "data-attn"' in body, "needs-you rows must stay on top through every sort"
        assert 'whenEmpty: ["all"]' in body, "the Show facet must rest on the whole list"
        assert "panel.hidden = row.hidden ||" in body, "a hidden schedule's runs panel must go with it"
        assert 'noun: "schedule"' in body


class TestTheClientScript:
    """Structural, in the style of the other JS guards here — these pin the two
    decisions a later edit is most likely to undo."""

    @staticmethod
    def _js() -> str:
        from pathlib import Path

        return (Path(__file__).resolve().parents[1] / "app" / "web" / "static" / "js" / "agent_schedules.js").read_text(
            encoding="utf-8"
        )

    def test_a_failed_run_is_not_offered_a_transcript_link(self):
        """A run that failed never got far enough to write a conversation, so
        it gets no link — and no grey "No transcript" either, which repeated on
        every such line made a history read as a list of things missing."""
        js = self._js()
        assert "\"No transcript\")" not in js, "the empty slot is back as a label"
        assert "if (run.session_id)" in js, "the link must be conditional on a transcript existing"

    def test_a_next_run_in_the_past_reads_overdue_not_ago(self):
        """ "Next run: 2d ago" contradicts itself. Only the Next run cell is
        marked, so a Last run time in the past still reads "2d ago"."""
        js = self._js()
        assert 'node.hasAttribute("data-act-next") && overdue(node, iso)' in js
        assert '"Overdue"' in js and '"Due now"' in js

    def test_a_failed_fetch_is_not_rendered_as_an_empty_history(self):
        """An empty history and an unreachable one are different facts, and the
        quiet one is the misleading one."""
        js = self._js()
        assert "Couldn’t load this schedule’s runs" in js

    def test_run_history_is_fetched_per_schedule_not_per_agent(self):
        js = self._js()
        assert "trigger_kind=schedule&trigger_ref=" in js


def test_the_page_and_the_api_serve_the_same_assembly(web_client, admin_cookie):
    """One implementation, two surfaces. Building it twice is how the /chats
    agent column and the rail's list came to disagree about a deleted agent.

    Proven by driving both with the same seeded owner and comparing what
    comes back — which rows, in which order, and which are paused — rather
    than by checking that two functions mention the same name."""
    import re

    _agent("a1", "Delivery Health", "dh")
    _agent("a2", "Weekly Digest", "wd", status="draft")
    _schedule("s_live", "a1", "morning-check")
    _schedule("s_paused", "a1", "stale-table-check", enabled=False)
    _schedule("s_draft", "a2", "digest")

    html = _get(web_client, admin_cookie)
    api = web_client.get("/api/v1/agent-schedules", headers={"Authorization": f"Bearer {admin_cookie['access_token']}"})
    assert api.status_code == 200, api.text
    body = api.json()

    page_ids = re.findall(r'class="act-row[^"]*"[^>]*data-item-id="([^"]+)"', html)
    assert page_ids == [r["id"] for r in body["data"]], "same rows, same order"
    page_paused = {
        i
        for i in page_ids
        if f'data-item-id="{i}"' in html and re.search(rf'data-item-id="{i}"[^>]*data-state="[^"]*\|paused', html)
    }
    assert page_paused == {r["id"] for r in body["data"] if not r["enabled"]}
    assert str(body["attention_total"]) == re.search(r'data-attention-total="(\d+)"', html).group(1)


def test_the_route_is_registered(shared_app):
    paths = {r.path for r in shared_app.routes if isinstance(getattr(r, "path", None), str)}
    assert "/agents/schedules" in paths


class TestTheRailBadge:
    """ "A failure has to find you."

    Nobody was watching when a nightly run failed, and nothing else on the
    screen would ever mention it. The badge is the only thing that does.
    """

    def _rail(self, web_client, admin_cookie) -> str:
        return web_client.get("/agents", cookies=admin_cookie).text

    def test_no_badge_when_nothing_needs_you(self, web_client, admin_cookie):
        assert "rail-i-attn" not in self._rail(web_client, admin_cookie)

    def test_the_count_is_shown_not_a_dot(self, web_client, admin_cookie, monkeypatch):
        """ "Three things broke" and "one thing broke" are different mornings,
        and a dot makes them look the same."""
        import app.web.router as wr

        monkeypatch.setattr(wr, "_agent_attention_count", lambda user: 3)

        html = self._rail(web_client, admin_cookie)

        assert "rail-i-attn" in html
        assert ">3<" in html

    def test_a_big_count_does_not_stretch_the_row(self, web_client, admin_cookie, monkeypatch):
        import app.web.router as wr

        monkeypatch.setattr(wr, "_agent_attention_count", lambda user: 42)

        assert ">9+<" in self._rail(web_client, admin_cookie)

    def test_the_rail_row_goes_to_the_same_place_either_way(self, web_client, admin_cookie, monkeypatch):
        """A rail row whose target moves with state is a row you cannot learn.
        The badge's promise is kept one step in, by the notice on /agents.

        (This replaces a test that could not fail: both its branches matched
        strings every rail page contains.)"""
        import re

        import app.web.router as wr

        def rail_href(html: str) -> str:
            m = re.search(r'<a class="rail-i[^"]*" href="([^"]+)"[^>]*>\s*<svg[^>]*><rect x="4" y="8"', html)
            assert m, "could not find the Agents rail row"
            return m.group(1)

        monkeypatch.setattr(wr, "_agent_attention_count", lambda user: 0)
        assert rail_href(self._rail(web_client, admin_cookie)) == "/agents"

        monkeypatch.setattr(wr, "_agent_attention_count", lambda user: 3)
        assert rail_href(self._rail(web_client, admin_cookie)) == "/agents"

    def test_the_count_is_repeated_on_the_activity_tab(self, web_client, admin_cookie, monkeypatch):
        """The trail: rail badge → the tab that answers it → the row itself.

        The rail's badge says "1" beside the word Agents, which is a number
        with no referent — 1 of what. Repeating it on the Activity TAB is what
        makes it legible: the count sits against the word it counts, one step
        from the rows it points at. This is also one of the two doors
        `DYNAMIC_CHROME_LINKS` exempts from the textual link sweep, so the tab
        has to be proven to render here.
        """
        import app.web.router as wr

        monkeypatch.setattr(wr, "_agent_attention_count", lambda user: 2)

        html = self._rail(web_client, admin_cookie)

        assert "tab-strip__count" in html
        assert "2 schedules need you" in html, "the bare digit has no accessible name"
        assert 'href="/agents/schedules"' in html

    def test_no_count_on_the_tab_when_nothing_is_waiting(self, web_client, admin_cookie):
        assert "tab-strip__count" not in self._rail(web_client, admin_cookie)

    def test_the_page_the_badge_lands_on_says_what_it_counts(self, web_client, admin_cookie, monkeypatch):
        """Decision D2 (scheduled-agents UX plan): the badge keeps landing on
        /agents, so /agents has to say what the number is and hand the reader
        straight to it. This REVERSES an earlier round that removed a banner
        here; that banner moved the page as it came and went and left the
        reader to find the row. This one is server-rendered (it changes only
        on a page load — Dismiss happens on the Schedules tab) and its Review
        opens the Schedules tab already on "Needs you"."""
        import app.web.router as wr

        monkeypatch.setattr(wr, "_agent_attention_count", lambda user: 2)

        html = self._rail(web_client, admin_cookie)

        assert 'id="ag-attention-notice"' in html
        assert "2 schedules need you" in html
        assert 'href="/agents/schedules?show=attention"' in html

    def test_no_notice_when_nothing_needs_you(self, web_client, admin_cookie):
        assert 'id="ag-attention-notice"' not in self._rail(web_client, admin_cookie)

    def test_each_card_is_told_its_share(self, web_client, admin_cookie, monkeypatch):
        """The notice says how many; the cards say WHICH agent. The map rides
        to the page as JSON the card renderer reads."""
        import app.services.agent_activity as svc

        monkeypatch.setattr(svc, "attention_by_agent", lambda owner: {"a1": 2})

        html = self._rail(web_client, admin_cookie)

        assert '<script type="application/json" id="ag-attention-data">{"a1": 2}</script>' in html

    def test_the_badge_is_named_for_a_screen_reader(self, web_client, admin_cookie, monkeypatch):
        """The badge itself is aria-hidden — a bare "3" read aloud is noise —
        so the row's own label has to carry it."""
        import app.web.router as wr

        monkeypatch.setattr(wr, "_agent_attention_count", lambda user: 1)

        html = self._rail(web_client, admin_cookie)

        assert "1 schedule needs you" in html


class TestTheAttentionCount:
    def test_it_is_zero_rather_than_wrong_when_it_cannot_be_read(self, web_client, monkeypatch):
        """A badge is a claim that something needs you. One that might be wrong
        is worse than none — it teaches the reader to ignore the real one. So
        every failure mode answers 0, including the ordinary
        `RequiresPostgresBackend` on a DuckDB-backed instance."""
        import app.web.router as wr

        def boom():
            raise RuntimeError("no runs backend")

        monkeypatch.setattr("src.repositories.agent_runs_repo", boom)

        assert wr._agent_attention_count({"id": "admin1"}) == 0

    def test_no_badge_for_a_signed_out_caller(self, web_client):
        import app.web.router as wr

        assert wr._agent_attention_count(None) == 0

    def test_no_badge_when_agent_profiles_are_off(self, web_client, monkeypatch):
        import app.web.router as wr

        monkeypatch.setattr(wr, "get_agent_profiles_enabled", lambda: False)

        assert wr._agent_attention_count({"id": "admin1"}) == 0


class TestWhatTheQaPassFound:
    """Regressions found by walking the page as a user, each with the reason it
    was wrong rather than just the assertion that it is now right."""

    def _html(self, web_client, admin_cookie) -> str:
        _agent("a1", "Delivery Health", "delivery-health")
        _schedule("s1", "a1", "revenue-reconciliation")
        return _get(web_client, admin_cookie)

    def test_the_unavailable_notice_keeps_its_explanation(self, web_client, admin_cookie):
        """`compact=True` hides `.state-panel__text` outright (state_panel.css),
        so the panel showed a bare warning title — no reason, and none of the
        reassurance that the schedules still run."""
        html = self._html(web_client, admin_cookie)

        assert "doesn’t keep a record of what each run did" in html, (
            "the explanation is hidden again — a bare warning title is worse than no panel"
        )
        assert "Postgres" not in html, "user-facing copy names the database again"

    def test_the_table_uses_the_scrolling_wrapper_that_has_a_cue(self, web_client, admin_cookie):
        """`.data-table-wrap` carries `overflow-x` AND is what
        `table_scroll_cue.js` decorates with an edge cue. A page-local wrapper
        had the overflow and no cue, so at a narrow window the table was cut
        mid-column with nothing anywhere near the cut to say so."""
        assert 'class="data-table-wrap' in self._html(web_client, admin_cookie)

    def test_the_dispatch_status_is_said_in_words(self, web_client, admin_cookie):
        """ "Queued: enqueued" is the database's vocabulary talking to itself,
        and `failed_enqueue` names a mechanism no reader has reason to know."""
        from src.repositories import agent_schedules_repo

        html = self._html(web_client, admin_cookie)
        assert "Queued: enqueued" not in html
        assert "failed_enqueue" not in html

        agent_schedules_repo().record_dispatch_result("s1", "failed_enqueue")
        assert "Could not queue" in _get(web_client, admin_cookie)

    def test_a_schedule_that_never_fired_says_so(self, web_client, admin_cookie):
        assert "Hasn’t run yet" in self._html(web_client, admin_cookie)


class TestTheRowMenuIsUsable:
    """The actions are the reason someone opens this page — pausing a schedule
    that failed overnight is the whole point — so they cannot be conditional on
    anything else working."""

    @staticmethod
    def _js() -> str:
        from pathlib import Path

        return (Path(__file__).resolve().parents[1] / "app" / "web" / "static" / "js" / "agent_schedules.js").read_text(
            encoding="utf-8"
        )

    def test_the_menu_is_wired_before_the_expand_guard(self):
        """It used to sit after `if (!btn || btn.disabled) return;`, so on an
        instance that cannot show run outcomes — where the disclosure button is
        disabled — every row silently lost Pause, Resume and Open agent too.
        "Cannot expand" and "has no actions" are different facts."""
        js = self._js()
        menu_at = js.index("slot.appendChild(menu)")
        guard_at = js.index("if (!btn || btn.disabled) return;")
        assert menu_at < guard_at, (
            "the row menu is wired after the expand guard again — it disappears "
            "entirely on an instance without run outcomes"
        )

    def test_the_page_styles_the_trigger_it_borrows(self):
        """`chat_row_menu.js` styles none of its trigger on purpose — its own
        header says the button "stays with the row styles … where it can
        inherit each host's sizing". A host that forgets renders a 4px sliver
        with a zero-width icon in unthemed black."""
        from pathlib import Path

        css = (
            Path(__file__).resolve().parents[1] / "app" / "web" / "static" / "css" / "agent_schedules.css"
        ).read_text(encoding="utf-8")
        assert ".act-actions .chat-rowmenu-btn" in css
        assert ".act-actions .chat-rowmenu-btn svg" in css


class TestThePageRendersARecordedRun:
    """The feature's HAPPY path, which nothing covered.

    `agent_runs` is Postgres-only, so every test here runs on a backend where
    `last_run` is always None — and the one PG smoke test seeds no schedules.
    The page therefore shipped raising `TypeError: 'datetime.datetime' object
    is not subscriptable` on any Postgres instance the moment a schedule had
    run once: the repo hands back real `datetime`s, the API path serialised
    them on the way out, and the PAGE consumed the raw row and sliced it like
    a string.

    These drive the render with a datetime-bearing run directly, so the gap
    cannot reopen on a machine that has no Postgres.
    """

    def _rows(self, monkeypatch, run):
        import app.services.agent_activity as svc

        def fake(owner_user_id, *, now=None, connections=None):
            base = {
                "id": "s1",
                "agent_id": "a1",
                "agent_name": "Delivery Health",
                "agent_slug": "delivery-health",
                "name": "revenue-reconciliation",
                "schedule": "daily 06:00",
                "prompt": "p",
                "enabled": True,
                "last_run_at": datetime(2026, 3, 15, 6, 0, tzinfo=UTC),
                "last_status": "enqueued",
                "last_job_id": "job_1",
            }
            return svc.OwnerSchedules(rows=[svc._row(base, run, now=NOW)], runs_available=True)

        monkeypatch.setattr(svc, "owner_schedules", fake)

    def test_a_run_with_real_datetimes_renders(self, web_client, admin_cookie, monkeypatch):
        self._rows(
            monkeypatch,
            {
                "id": "run_1",
                "status": "succeeded",
                "summary": "August revenue reconciles to within 0.2%.",
                "session_id": "chat_x",
                "started_at": datetime(2026, 3, 15, 6, 0, tzinfo=UTC),
                "finished_at": datetime(2026, 3, 15, 6, 3, tzinfo=UTC),
                "duration_ms": 180000,
                "cost_usd": 0.11,
                "acknowledged_at": None,
            },
        )

        html = _get(web_client, admin_cookie)

        assert "Succeeded" in html
        assert "2026-03-15 06:00 UTC" in html, "the run's timestamp did not render"

    def test_a_failed_run_renders_its_outcome(self, web_client, admin_cookie, monkeypatch):
        self._rows(
            monkeypatch,
            {
                "id": "run_2",
                "status": "failed",
                "summary": None,
                "session_id": None,
                "error_message": "warehouse unreachable",
                "started_at": datetime(2026, 3, 15, 6, 0, tzinfo=UTC),
                "duration_ms": 1200,
                "cost_usd": 0.04,
                "acknowledged_at": None,
            },
        )

        html = _get(web_client, admin_cookie)

        assert "Failed" in html
        # No summary sentence any more — the Show filter carries the count.
        assert 'data-opt-count="failed">1<' in html, "the Show filter did not count the failure"


class TestTheServiceHandsBackOneShape:
    """The API and the page consume the SAME rows. They diverged once — the API
    re-serialised, the page did not — and the page is what broke."""

    def test_timestamps_are_strings(self, web_client, admin_cookie):
        import app.services.agent_activity as svc

        run = {"id": "r", "status": "succeeded", "started_at": datetime(2026, 3, 15, 6, 0, tzinfo=UTC)}
        row = svc._row(
            {
                "id": "s",
                "agent_id": "a",
                "name": "n",
                "schedule": "daily 06:00",
                "prompt": "p",
                "enabled": True,
                "last_run_at": None,
            },
            run,
            now=NOW,
        )

        assert isinstance(row["last_run"]["started_at"], str)
        assert row["last_run"]["started_at"].startswith("2026-03-15T06:00")

    def test_a_listing_never_ships_the_prompt_or_outcome_of_a_run(self, web_client, admin_cookie):
        """Those belong to the per-run detail read. A schedule listing that
        carried every run's prompt would be both wide and expensive."""
        import app.services.agent_activity as svc

        run = {
            "id": "r",
            "status": "succeeded",
            "prompt": "secret",
            "outcome_json": {"a": 1},
            "started_at": datetime(2026, 3, 15, 6, 0, tzinfo=UTC),
        }
        row = svc._row(
            {
                "id": "s",
                "agent_id": "a",
                "name": "n",
                "schedule": "daily 06:00",
                "prompt": "p",
                "enabled": True,
                "last_run_at": None,
            },
            run,
            now=NOW,
        )

        assert "prompt" not in row["last_run"]
        assert "outcome_json" not in row["last_run"]

    def test_needs_attention_is_derived_not_copied(self, web_client, admin_cookie):
        import app.services.agent_activity as svc

        base = {
            "id": "s",
            "agent_id": "a",
            "name": "n",
            "schedule": "daily 06:00",
            "prompt": "p",
            "enabled": True,
            "last_run_at": None,
        }
        failed = svc._row(
            base,
            {"id": "r", "status": "failed", "acknowledged_at": None, "started_at": datetime(2026, 3, 15, tzinfo=UTC)},
            now=NOW,
        )
        seen = svc._row(
            base,
            {
                "id": "r",
                "status": "failed",
                "acknowledged_at": datetime(2026, 3, 15, tzinfo=UTC),
                "started_at": datetime(2026, 3, 15, tzinfo=UTC),
            },
            now=NOW,
        )

        assert failed["last_run"]["needs_attention"] is True
        assert seen["last_run"]["needs_attention"] is False


class TestTheOrderTheRowsArriveIn:
    """Creation order answers no question anybody arrives with. On a stack of
    twenty it put the only failure below the fold of a page whose own lede says
    it is where you find out what happened."""

    def _rows(self, **runs):
        import app.services.agent_activity as svc

        out = []
        for i, (name, run, enabled, nxt) in enumerate(runs["spec"]):
            base = {
                "id": f"s{i}",
                "agent_id": "a1",
                "agent_name": "Delivery Health",
                "agent_slug": "dh",
                "agent_is_default": False,
                "name": name,
                "schedule": "daily 06:00",
                "prompt": "p",
                "enabled": enabled,
                "last_run_at": None,
            }
            row = svc._row(base, run, now=NOW)
            row["next_run_at"] = nxt
            out.append(row)
        return sorted(out, key=svc._order)

    def test_a_failure_comes_first_and_a_quiet_paused_schedule_last(self):
        ok = {"id": "r", "status": "succeeded", "trigger_kind": "schedule", "started_at": datetime(2026, 3, 15, tzinfo=UTC)}
        bad = {"id": "r", "status": "failed", "trigger_kind": "schedule", "started_at": datetime(2026, 3, 15, tzinfo=UTC)}
        seen = {**bad, "acknowledged_at": datetime(2026, 3, 15, 1, tzinfo=UTC)}
        order = [
            r["name"]
            for r in self._rows(
                spec=[
                    ("healthy", ok, True, "2026-03-15T13:00"),
                    ("paused-and-seen", seen, False, None),
                    ("broken", bad, True, "2026-03-15T20:00"),
                    ("never-run", None, True, "2026-03-15T12:30"),
                ]
            )
        ]

        assert order[0] == "broken", "the failure is not first"
        assert order[-1] == "paused-and-seen", "a paused schedule outranks a live one"

    def test_a_failure_nobody_has_seen_outranks_being_paused(self):
        """The reader arrives from the rail badge, which counts exactly these
        rows. Sinking one because its schedule is paused puts the thing they
        were sent to find underneath the things that are fine — and paused
        BECAUSE it broke is the likeliest order of events."""
        ok = {"id": "r", "status": "succeeded", "trigger_kind": "schedule", "started_at": datetime(2026, 3, 15, tzinfo=UTC)}
        bad = {"id": "r", "status": "failed", "trigger_kind": "schedule", "started_at": datetime(2026, 3, 15, tzinfo=UTC)}
        order = [
            r["name"]
            for r in self._rows(
                spec=[
                    ("healthy", ok, True, "2026-03-15T13:00"),
                    ("paused-and-asking", bad, False, None),
                ]
            )
        ]

        assert order[0] == "paused-and-asking"

    def test_within_a_band_the_soonest_runs_first(self):
        order = [
            r["name"]
            for r in self._rows(
                spec=[
                    ("later", None, True, "2026-03-16T09:00"),
                    ("sooner", None, True, "2026-03-15T13:00"),
                    ("no-estimate", None, True, None),
                ]
            )
        ]

        assert order == ["sooner", "later", "no-estimate"], (
            "a schedule with no estimate must sort last of its band, not first"
        )


class TestWhatAndWhose:
    """Two things a person reading a failed row could not learn without leaving
    the page: what the schedule was asking the agent to do, and how to get to
    the agent. The name is a label the owner chose; the prompt is the actual
    instruction. And the agent's name looked like the way to the agent and was
    plain text."""

    def test_the_opened_row_leads_with_the_prompt(self, web_client, admin_cookie):
        _agent("a1", "Delivery Health", "dh")
        _schedule("s1", "a1", "morning-check")

        html = _get(web_client, admin_cookie)

        assert "Asks the agent to" in html
        assert "do the thing" in html, "the schedule's prompt is nowhere on the page"

    def test_the_agent_name_is_a_link_to_its_builder_at_the_schedules(self, web_client, admin_cookie):
        _agent("a1", "Delivery Health", "dh")
        _schedule("s1", "a1", "morning-check")

        html = _get(web_client, admin_cookie)

        assert 'class="act-agent" href="/agents?open=a1&amp;section=schedules"' in html
        # …and it is NOT inside the disclosure button: a link inside a button
        # is markup nothing can operate.
        button = html[html.index('class="act-open"') : html.index("</button>", html.index('class="act-open"'))]
        assert "act-agent" not in button


class TestTheCardKnowsAboutSchedules:
    """A schedule is the surface where an agent acts with nobody watching. A
    card that listed "web chat" but not "2 schedules" could not tell a passive
    agent from an autonomous one."""

    def test_the_listing_counts_schedules_per_agent_in_one_read(self, web_client, admin_cookie):
        _agent("a1", "Delivery Health", "dh")
        _agent("a2", "Scout", "scout")
        _schedule("s1", "a1", "morning-check")
        _schedule("s2", "a1", "evening-check")

        r = web_client.get("/api/v1/agents", headers={"Authorization": f"Bearer {admin_cookie['access_token']}"})
        assert r.status_code == 200, r.text
        by_slug = {row["slug"]: row for row in r.json()["data"]}

        assert by_slug["dh"]["card"]["counts"]["schedules"] == 2
        assert by_slug["scout"]["card"]["counts"]["schedules"] == 0

    def test_a_single_row_read_keeps_the_figure(self, web_client, admin_cookie):
        """The builder re-renders a card from `GET /agents/{id}` after a save;
        a card that lost its count there would flicker between two truths."""
        _agent("a1", "Delivery Health", "dh")
        _schedule("s1", "a1", "morning-check")

        r = web_client.get("/api/v1/agents/a1", headers={"Authorization": f"Bearer {admin_cookie['access_token']}"})
        assert r.status_code == 200, r.text
        assert r.json()["card"]["counts"]["schedules"] == 1

    def test_the_card_says_it_in_the_footprint_line(self):
        from pathlib import Path

        js = Path("app/web/templates/agents.html").read_text(encoding="utf-8")
        body = js[js.index("function agentCounts") :]
        body = body[: body.index("\n  }\n")]
        assert "'schedules'" in body and "c.schedules" in body


class TestTheAttentionTrailEnds:
    """…on the row, which is the only place the count can mean anything."""

    def _with_run(self, monkeypatch, run, *, older=()):
        """One schedule with `run` as its newest run, plus `older` unseen
        failures — the set `list_attention_for_owner` would hand the assembly,
        which is what the row's mark and the badge are both built from."""
        import app.services.agent_activity as svc
        from src.agent_runs import needs_attention

        def fake(owner_user_id, *, now=None, connections=None):
            base = {
                "id": "s1",
                "agent_id": "a1",
                "agent_name": "Delivery Health",
                "agent_slug": "dh",
                "agent_is_default": False,
                "name": "revenue-reconciliation",
                "schedule": "daily 06:00",
                "prompt": "p",
                "enabled": True,
                "last_run_at": None,
            }
            asking = [r for r in [run, *older] if r and needs_attention(r)]
            return svc.OwnerSchedules(
                rows=[svc._row(base, run, asking, now=NOW)],
                runs_available=True,
                attention_total=len(asking),
            )

        monkeypatch.setattr(svc, "owner_schedules", fake)

    def test_an_unacknowledged_failure_marks_its_row(self, web_client, admin_cookie, monkeypatch):
        self._with_run(
            monkeypatch,
            {
                "id": "run_1",
                "status": "failed",
                "acknowledged_at": None,
                "started_at": datetime(2026, 3, 15, 6, 0, tzinfo=UTC),
            },
        )

        html = _get(web_client, admin_cookie)

        assert "act-row--attn" in html, "the count points at no row"
        assert 'data-needs-attention="1"' in html
        assert 'data-attention-run-ids="run_1"' in html, "the row cannot be dismissed without its run ids"

    def test_an_acknowledged_failure_stays_failed_but_stops_asking(self, web_client, admin_cookie, monkeypatch):
        """Acknowledging is about the reader, not about rewriting what the run
        did — so the status is untouched and only the mark clears."""
        self._with_run(
            monkeypatch,
            {
                "id": "run_1",
                "status": "failed",
                "acknowledged_at": datetime(2026, 3, 15, 9, 0, tzinfo=UTC),
                "started_at": datetime(2026, 3, 15, 6, 0, tzinfo=UTC),
            },
        )

        html = _get(web_client, admin_cookie)

        assert "Failed" in html
        assert "act-row--attn" not in html


class TestEveryUnseenFailureIsFindable:
    """The badge counts EVERY unacknowledged failure; the page used to mark
    only a schedule's newest run. The first person to use it dismissed one
    failure, watched the sidebar keep saying "1", and could find nothing in
    the table to click — the remaining failure's schedule had succeeded since,
    so its row read "Succeeded" with no mark on it. These pin the four places
    that failure has to surface: the row, its Last run cell, the opening
    sentence, and the opened history.
    """

    OLDER_FAILURE: ClassVar[dict] = {
        "id": "run_old",
        "status": "failed",
        "acknowledged_at": None,
        "trigger_kind": "schedule",
        "trigger_ref": "s1",
        "agent_id": "a1",
        "error_message": "warehouse unreachable",
        "started_at": datetime(2026, 3, 12, 6, 0, tzinfo=UTC),
    }
    LATEST_SUCCESS: ClassVar[dict] = {
        "id": "run_new",
        "status": "succeeded",
        "acknowledged_at": None,
        "trigger_kind": "schedule",
        "trigger_ref": "s1",
        "agent_id": "a1",
        "summary": "All good.",
        "started_at": datetime(2026, 3, 15, 6, 0, tzinfo=UTC),
    }

    def test_the_assembly_counts_a_failure_the_newest_run_has_covered(self, web_client, admin_cookie, monkeypatch):
        """`owner_schedules` groups the owner's whole attention set by the
        schedule that caused each run — the same read the badge is built from,
        so the two cannot disagree about what needs the reader."""
        import app.services.agent_activity as svc

        class FakeRuns:
            def count_attention_by_schedule(self, owner):
                out = {}
                for r in self.list_attention_for_owner(owner, limit=10**6):
                    out[r["trigger_ref"]] = out.get(r["trigger_ref"], 0) + 1
                return out

            def count_runs_by_schedule(self, owner):
                return self.count_attention_by_schedule(owner)

            def attention_span_by_schedule(self, owner):
                return {}

            def latest_for_trigger(self, kind, ref):
                return dict(TestEveryUnseenFailureIsFindable.LATEST_SUCCESS)

            def list_attention_for_owner(self, owner, *, limit=50):
                return [dict(TestEveryUnseenFailureIsFindable.OLDER_FAILURE)]

        monkeypatch.setattr(svc, "agent_runs_repo", lambda: FakeRuns())
        _agent("a1", "Delivery Health", "dh")
        _schedule("s1", "a1", "revenue-reconciliation")

        result = svc.owner_schedules("admin1", now=NOW)
        row = result.rows[0]

        assert row["last_run"]["status"] == "succeeded"
        assert row["attention_count"] == 1
        assert row["attention_run_ids"] == ["run_old"]
        assert result.attention_total == 1

    def test_such_a_row_is_marked_and_says_what_is_hidden_behind_succeeded(self, web_client, admin_cookie, monkeypatch):
        TestTheAttentionTrailEnds()._with_run(monkeypatch, self.LATEST_SUCCESS, older=[self.OLDER_FAILURE])

        html = _get(web_client, admin_cookie)

        assert "act-row--attn" in html, "a Succeeded row hiding an unseen failure carried no mark"
        assert 'data-attention-run-ids="run_old"' in html
        assert "1 earlier needs you" in html, "the Last run cell claimed all was well"
        assert 'data-attention-total="1"' in html, "the page does not carry the number the badge shows"

    def test_such_a_row_sorts_first(self, web_client, admin_cookie):
        import app.services.agent_activity as svc

        base = {
            "id": "x",
            "agent_id": "a1",
            "agent_name": "A",
            "agent_slug": "a",
            "name": "n",
            "schedule": "daily 06:00",
            "prompt": "p",
            "enabled": True,
            "last_run_at": None,
        }
        healthy = svc._row({**base, "id": "healthy"}, self.LATEST_SUCCESS, (), now=NOW)
        covered = svc._row({**base, "id": "covered"}, self.LATEST_SUCCESS, [self.OLDER_FAILURE], now=NOW)

        assert [r["id"] for r in sorted([healthy, covered], key=svc._order)] == ["covered", "healthy"]

    def test_the_api_carries_the_badges_number(self, web_client, admin_cookie, monkeypatch):
        import app.services.agent_activity as svc

        monkeypatch.setattr(
            svc,
            "owner_schedules",
            lambda owner, *, now=None, connections=None: svc.OwnerSchedules(
                rows=[], runs_available=True, attention_total=0
            ),
        )
        r = web_client.get(
            "/api/v1/agent-schedules", headers={"Authorization": f"Bearer {admin_cookie['access_token']}"}
        )
        assert r.status_code == 200, r.text
        assert r.json()["attention_total"] == 0


class TestDismissMovesEveryCount:
    """The rail badge, the tab count and the opening sentence are three
    statements of one number. The first user to Dismiss watched the tab
    change and the sidebar not — a number pointing at nothing until the next
    page load."""

    @staticmethod
    def _js() -> str:
        from pathlib import Path

        return (Path(__file__).resolve().parents[1] / "app" / "web" / "static" / "js" / "agent_schedules.js").read_text(
            encoding="utf-8"
        )

    def test_one_setter_moves_the_rail_the_tab_and_the_sentence(self):
        js = self._js()
        body = js[js.index("function setAttentionTotal") :]
        body = body[: body.index("\n  }\n")]
        # The page keeps its own number and hands the three restatements to
        # the ONE shared setter the builder uses too (components/run_status.js).
        assert "window.runStatus.setAttentionCount(n)" in body
        from pathlib import Path

        shared = Path("app/web/static/js/components/run_status.js").read_text(encoding="utf-8")
        setter = shared[shared.index("function setAttentionCount") :]
        setter = setter[: setter.index("\n  }\n")]
        for needle in (".rail-i-attn", ".tab-strip__count", "nav-agents"):
            assert needle in setter, f"setAttentionCount no longer moves {needle}"

    def test_every_dismiss_goes_through_it(self):
        """Both doors — the row menu and the opened history — settle a run
        through `noteRowDismissed`, which is the only caller of the setter."""
        js = self._js()
        body = js[js.index("function noteRowDismissed") :]
        body = body[: body.index("\n  }\n")]
        assert "setAttentionTotal(attentionTotal() - 1)" in body
        assert js.count("setAttentionTotal(attentionTotal() - 1)") == 1, "a second caller moves the counts by hand"

    def test_the_row_menu_dismisses_every_run_the_row_counts(self):
        """One of two cleared and the dot left on is a control that looks like
        it worked — so the row's Dismiss is ONE request for the whole schedule
        (it can no longer half-succeed across a dropped connection), and the
        badge takes the server's own count afterwards."""
        js = self._js()
        body = js[js.index("function dismissRow") :]
        body = body[: body.index("\n  }\n")]
        assert "acknowledgeAttention(row.dataset.scheduleId)" in body
        assert "settleRowDismissed(row)" in body and "setAttentionTotal(res.count)" in body
        assert "reduce(" not in body, "back to one request per run"
        settle = js[js.index("function settleRowDismissed") :]
        settle = settle[: settle.index("\n  }\n")]
        assert "askingIds(row)" in settle and "noteRowDismissed(row, id)" in settle
        assert '"/api/v1/agent-runs/attention/acknowledge"' in js

    def test_older_unseen_failures_are_fetched_by_id(self):
        """A failure six successes ago is off the recent-runs page and still
        counted; it has to be reachable from the row that counts it."""
        js = self._js()
        assert "function loadOlderAsking" in js
        assert "older than the runs below" in js


class TestTheRowMenuFollowsTheRow:
    @staticmethod
    def _js() -> str:
        from pathlib import Path

        return (Path(__file__).resolve().parents[1] / "app" / "web" / "static" / "js" / "agent_schedules.js").read_text(
            encoding="utf-8"
        )

    def test_actions_are_read_at_open_time_not_build_time(self):
        """Both of them follow the row's live state — Dismiss disappears once
        dismissed, Pause becomes Resume — so a snapshot taken when the menu was
        built goes on offering the action that was just taken. The shared
        component reads a FUNCTION at open time for exactly this reason, which
        is what its own note about `opts.session` says."""
        js = self._js()
        assert "actions: function ()" in js, (
            "the row menu hands over a snapshot again — it will keep offering Dismiss "
            "on a row that has just been dismissed"
        )

    def test_dismiss_is_on_the_row_not_only_inside_the_history(self):
        """The reader came here because something needs them. On an instance
        with no run history the disclosure is disabled, so a Dismiss living
        only inside it could never be reached at all."""
        js = self._js()
        assert 'id: "dismiss"' in js

    def test_dismissing_clears_the_tab_count_too(self):
        """The count and the row dots are the same set. A number that outlives
        what it counted sends the reader back to a page with nothing to find."""
        from pathlib import Path

        js = self._js()
        assert "window.runStatus.setAttentionCount(n)" in js
        shared = Path("app/web/static/js/components/run_status.js").read_text(encoding="utf-8")
        assert "tab-strip__count" in shared


class TestADraftAgentsSchedules:
    """A draft is unfinished by its author's own say-so, and `status` toggles
    both ways — so a Ready agent carrying schedules can be switched back. The
    sweep refuses to dispatch it (`app.api.agent_schedules._dispatch_if_due`);
    what these pin is that the VIEW says so, rather than showing a confident
    next run for something that is not going to happen.
    """

    def test_it_has_no_next_run(self, web_client, admin_cookie):
        from app.services.agent_activity import owner_schedules

        _agent("a1", "Pipeline Watch", "pipeline-watch", status="draft")
        _schedule("s1", "a1", "hourly-check", schedule="cron 0 7 * * 1-5")

        row = owner_schedules("admin1", now=NOW).rows[0]

        assert row["agent_is_draft"] is True
        assert row["next_run_at"] is None

    def test_the_schedules_own_switch_is_still_on(self, web_client, admin_cookie):
        """The two must not collapse: one is "you paused this", the other is
        "the agent isn't finished", and they have different fixes. A reader
        sent to the row's own toggle would find it already on."""
        from app.services.agent_activity import owner_schedules

        _agent("a1", "Pipeline Watch", "pipeline-watch", status="draft")
        _schedule("s1", "a1", "hourly-check")

        row = owner_schedules("admin1", now=NOW).rows[0]

        assert row["enabled"] is True
        assert row["agent_is_draft"] is True

    def test_a_ready_agents_schedule_is_untouched(self, web_client, admin_cookie):
        from app.services.agent_activity import owner_schedules

        _agent("a1", "Delivery Health", "delivery-health", status="ready")
        _schedule("s1", "a1", "revenue-reconciliation", schedule="cron 0 7 * * 1-5")

        row = owner_schedules("admin1", now=NOW).rows[0]

        assert row["agent_is_draft"] is False
        assert row["next_run_at"] is not None

    def test_it_sinks_below_the_schedules_that_will_run(self, web_client, admin_cookie):
        """Same band as paused, for the same reason: it is not going to run, so
        it is never the answer to "what is happening"."""
        from app.services.agent_activity import owner_schedules

        _agent("draft", "Pipeline Watch", "pipeline-watch", status="draft")
        _agent("live", "Delivery Health", "delivery-health", status="ready")
        _schedule("s1", "draft", "hourly-check")
        _schedule("s2", "live", "revenue-reconciliation")

        order = [r["id"] for r in owner_schedules("admin1", now=NOW).rows]

        assert order == ["s2", "s1"]

    def test_the_page_says_why_instead_of_a_time(self, web_client, admin_cookie):
        _agent("a1", "Pipeline Watch", "pipeline-watch", status="draft")
        _schedule("s1", "a1", "hourly-check")

        html = _get(web_client, admin_cookie)

        assert "Agent is a draft" in html
        # …and names the fix, not just the fact.
        assert "Mark it Ready" in html
        assert "still a draft" in html

    def test_the_lede_counts_them_apart_from_paused(self, web_client, admin_cookie):
        """Two different holds with two different fixes. Counting them together
        would send half the readers to the wrong control."""
        _agent("draft", "Pipeline Watch", "pipeline-watch", status="draft")
        _agent("live", "Delivery Health", "delivery-health", status="ready")
        _schedule("s1", "draft", "hourly-check")
        _schedule("s2", "live", "paused-one", enabled=False)

        html = _get(web_client, admin_cookie)

        # The Show filter counts them apart — there is no summary sentence.
        assert 'data-opt-count="paused">1<' in html
        assert 'data-opt-count="draft">1<' in html


class TestTheOpenedRowAgreesWithTheRowAboveIt:
    """The collapsed row's Last run column and the opened body's history are
    two reads. When they disagree the page must not assert the more alarming
    one — "hasn't run yet" printed under a row that just said "Succeeded 4d
    ago" leaves the reader with no way to tell which half to believe."""

    @staticmethod
    def _js() -> str:
        from pathlib import Path

        return (Path(__file__).resolve().parents[1] / "app" / "web" / "static" / "js" / "agent_schedules.js").read_text(
            encoding="utf-8"
        )

    def test_the_row_carries_whether_it_has_a_run(self, web_client, admin_cookie, monkeypatch):
        import app.services.agent_activity as svc

        _agent("a1", "Delivery Health", "delivery-health")
        _schedule("s1", "a1", "revenue-reconciliation")
        real = svc.owner_schedules

        def with_run(owner, *, now=None, connections=None):
            out = real(owner, now=now)
            for row in out.rows:
                row["last_run"] = {"id": "run_1", "status": "succeeded", "needs_attention": False}
            return out

        monkeypatch.setattr(svc, "owner_schedules", with_run)
        assert 'data-has-run="1"' in _get(web_client, admin_cookie)

    def test_a_schedule_with_no_run_carries_nothing(self, web_client, admin_cookie):
        _agent("a1", "Delivery Health", "delivery-health")
        _schedule("s1", "a1", "revenue-reconciliation")

        assert "data-has-run" not in _get(web_client, admin_cookie)

    def test_an_empty_history_under_a_run_is_not_called_never_run(self):
        js = self._js()
        assert "hadRun" in js, "the opened body ignores what the row already said"
        assert "though it has run" in js


class TestPauseAndResumeFollowTheSwitch:
    """Not the dimming. A row held back because its agent is a draft is dormant
    with its switch still ON — offering "Resume" there names a control that
    would set `enabled: true` on something already enabled and change nothing
    the reader can see, while implying it fixes the row."""

    @staticmethod
    def _js() -> str:
        from pathlib import Path

        return (Path(__file__).resolve().parents[1] / "app" / "web" / "static" / "js" / "agent_schedules.js").read_text(
            encoding="utf-8"
        )

    def test_the_row_states_its_own_switch(self, web_client, admin_cookie):
        _agent("draft", "Pipeline Watch", "pipeline-watch", status="draft")
        _schedule("s1", "draft", "held-by-draft")
        _schedule("s2", "draft", "actually-paused", enabled=False)

        html = _get(web_client, admin_cookie)

        assert 'data-enabled="1"' in html, "an enabled schedule does not say so"
        assert 'data-enabled="0"' in html, "a paused schedule does not say so"

    def test_a_draft_held_row_is_dimmed_but_still_enabled(self, web_client, admin_cookie):
        """Both facts on the same row, which is the whole point: it is not
        running AND nobody paused it."""
        _agent("draft", "Pipeline Watch", "pipeline-watch", status="draft")
        _schedule("s1", "draft", "held-by-draft")

        html = _get(web_client, admin_cookie)

        assert "act-row--paused" in html
        assert 'data-enabled="1"' in html

    def test_the_menu_reads_the_switch_not_the_dimming(self):
        js = self._js()
        assert 'row.dataset.enabled === "0"' in js
        assert 'paused = row.classList.contains("act-row--paused")' not in js, (
            "the menu is back to reading the dimming, so a draft-held row offers Resume"
        )


class TestEditScheduleLandsOnSchedules:
    """The row menu has always SENT `&section=schedules`; nothing read it, so
    the item named a section and then dropped the reader on Identity, five
    collapsed sections above the one they asked for — the exact hunt the
    parameter exists to remove."""

    @staticmethod
    def _page() -> str:
        from pathlib import Path

        return (Path(__file__).resolve().parents[1] / "app" / "web" / "templates" / "agents.html").read_text(
            encoding="utf-8"
        )

    @staticmethod
    def _js() -> str:
        from pathlib import Path

        return (Path(__file__).resolve().parents[1] / "app" / "web" / "static" / "js" / "agent_schedules.js").read_text(
            encoding="utf-8"
        )

    def test_the_menu_still_asks_for_the_section(self):
        assert "&section=schedules" in self._js()

    def test_the_builder_reads_it(self):
        page = self._page()
        assert "params.get('section')" in page
        assert "params.delete('section')" in page, "the param survives into the address bar"
        assert "var openOpts = wantSection ? { section: wantSection, tool: wantTool } : undefined;" in page
        assert "openBuilder(openId, openOpts)" in page

    def test_edit_opens_that_schedule_not_just_its_section(self):
        """The row menu names ONE schedule; the builder opens its edit form."""
        js = self._js()
        assert '"&section=schedules&schedule="' in js
        page = self._page()
        assert "params.get('schedule')" in page and "params.delete('schedule')" in page
        assert "if (opts && opts.schedule) focus = startScheduleEdit(opts.schedule);" in page

    def test_save_sends_only_what_changed(self):
        page = self._page()
        save = page[page.index("function saveScheduleEdit") :]
        save = save[: save.index("\n  }\n")]
        assert "if (next[k] !== o[k]) body[k] = next[k];" in save
        assert "method: 'PATCH'" in save

    def test_an_unknown_section_is_ignored_not_thrown(self):
        """A stale link opens the builder plainly rather than erroring."""
        assert "hasOwnProperty.call(collapsed, opts.section)" in self._page()

    def test_the_named_section_is_brought_into_view(self):
        page = self._page()
        assert "pendingSection" in page
        assert "scrollIntoView" in page
        assert "prefers-reduced-motion" in page, "the scroll ignores a reduced-motion preference"


class TestTheNeedsYouPanel:
    """One line per schedule the badge counts, above the table — the answer to
    "clearing failures one by one is too much clicking". Built from the SAME
    rows as the table (`attention_summary` is set exactly when
    `attention_count` is), so its lines, the dotted rows, the tab count and
    the rail badge are one number."""

    @staticmethod
    def _asking(rid, sid, status="failed", *, hours, msg="warehouse unreachable", reason=None):
        return {
            "id": rid,
            "status": status,
            "acknowledged_at": None,
            "trigger_kind": "schedule",
            "trigger_ref": sid,
            "agent_id": "a1",
            "error_message": msg if status == "failed" else None,
            "attention_reason": reason,
            "started_at": NOW - timedelta(hours=hours),
        }

    def _page(self, web_client, admin_cookie, monkeypatch, specs):
        """`specs`: [(schedule_id, name, [asking runs])]."""
        import app.services.agent_activity as svc

        def fake(owner_user_id, *, now=None, connections=None):
            rows = []
            for sid, name, runs in specs:
                base = {
                    "id": sid,
                    "agent_id": "a1",
                    "agent_name": "Delivery Health",
                    "agent_slug": "delivery-health",
                    "agent_is_default": False,
                    "name": name,
                    "schedule": "every 1h",
                    "prompt": "p",
                    "enabled": True,
                    "last_run_at": None,
                }
                span = (runs[-1]["started_at"], runs[0]["started_at"]) if runs else None
                rows.append(
                    svc._row(base, runs[0] if runs else None, runs, (), now=NOW,
                             attention_count=len(runs), attention_span=span)
                )
            return svc.OwnerSchedules(
                rows=rows, runs_available=True, attention_total=sum(1 for r in rows if r["attention_count"])
            )

        monkeypatch.setattr(svc, "owner_schedules", fake)
        return _get(web_client, admin_cookie)

    def test_no_panel_when_nothing_is_asking(self, web_client, admin_cookie, monkeypatch):
        html = self._page(web_client, admin_cookie, monkeypatch, [("s1", "morning", [])])
        assert 'id="act-needs"' not in html

    def test_one_line_per_schedule_however_many_runs(self, web_client, admin_cookie, monkeypatch):
        seven = [self._asking(f"r{i}", "s1", hours=i + 1) for i in range(7)]
        html = self._page(
            web_client, admin_cookie, monkeypatch, [("s1", "Hourly freshness", seven), ("s2", "calm", [])]
        )
        assert html.count('data-needs-schedule="') == 1
        assert "Failed 7 times" in html and "data-act-since" in html
        assert '<span data-needs-count>1</span> <span data-needs-noun>schedule needs</span> you' in html
        # One number: the panel's lines equal the rows carrying the dot.
        assert html.count('data-needs-schedule="') == html.count('data-needs-attention="1"')

    def test_a_mix_of_failures_and_questions_is_not_called_failed(self, web_client, admin_cookie, monkeypatch):
        runs = [
            self._asking("r1", "s1", "needs_input", hours=1, reason="Include the archived sources?"),
            self._asking("r2", "s1", hours=3),
        ]
        html = self._page(web_client, admin_cookie, monkeypatch, [("s1", "lineage", runs)])
        assert "2 runs need you" in html and "failed 2 times" not in html
        # The NEWEST run's own words: here, the question.
        assert "Include the archived sources?" in html

    def test_a_single_problem_says_what_happened_and_when(self, web_client, admin_cookie, monkeypatch):
        html = self._page(
            web_client, admin_cookie, monkeypatch, [("s1", "morning", [self._asking("r1", "s1", hours=2)])]
        )
        assert "Failed <time" in html and "data-act-when" in html
        assert "warehouse unreachable" in html

    def test_the_message_is_escaped(self, web_client, admin_cookie, monkeypatch):
        run = self._asking("r1", "s1", hours=1, msg="<img src=x onerror=alert(1)>")
        html = self._page(web_client, admin_cookie, monkeypatch, [("s1", "morning", [run])])
        assert "<img src=x onerror" not in html
        assert "&lt;img src=x onerror=alert(1)&gt;" in html

    def test_more_than_five_wait_behind_show_more(self, web_client, admin_cookie, monkeypatch):
        specs = [(f"s{i}", f"sched {i}", [self._asking(f"r{i}", f"s{i}", hours=i + 1)]) for i in range(7)]
        html = self._page(web_client, admin_cookie, monkeypatch, specs)
        assert html.count('data-needs-schedule="') == 7
        assert html.count("data-needs-overflow") == 2
        assert "Show 2 more" in html
        assert "Dismiss all" in html


class TestTheNeedsYouPanelScript:
    @staticmethod
    def _js() -> str:
        from pathlib import Path

        return (Path(__file__).resolve().parents[1] / "app" / "web" / "static" / "js" / "agent_schedules.js").read_text(
            encoding="utf-8"
        )

    def test_every_dismiss_door_removes_the_line(self):
        """The line, the row menu and a run inside the opened history all end
        in `noteRowDismissed`; that is where the panel line goes, so no door
        can leave the panel claiming a schedule nobody is asked about."""
        js = self._js()
        note = js[js.index("function noteRowDismissed") :]
        note = note[: note.index("\n  }\n")]
        assert "removeNeedsLine(row.dataset.scheduleId)" in note

    def test_dismiss_all_is_one_request_and_asks_first(self):
        js = self._js()
        wire = js[js.index("function wireNeeds") :]
        wire = wire[: wire.index("\n  }\n")]
        assert "acknowledgeAttention(null)" in wire
        assert "window.confirm(" in wire
        assert "setAttentionTotal(res.count)" in wire

    def test_since_times_are_hydrated(self):
        js = self._js()
        assert 'querySelectorAll("time[data-act-when], time[data-act-since]")' in js


class TestTheCardCountsAddUpToTheBadge:
    """`attention_by_agent` splits the badge's own per-schedule count by agent,
    so the cards on /agents sum to the rail's number."""

    def _patch(self, monkeypatch, counts, schedules, *, raise_=None):
        import app.services.agent_activity as svc

        class Runs:
            def count_attention_by_schedule(self, owner):
                if raise_:
                    raise raise_
                return counts

        class Schedules:
            def list_for_owner(self, owner):
                return schedules

        monkeypatch.setattr(svc, "agent_runs_repo", lambda: Runs())
        monkeypatch.setattr(svc, "agent_schedules_repo", lambda: Schedules())
        return svc

    def test_schedules_are_counted_per_agent(self, monkeypatch):
        svc = self._patch(
            monkeypatch,
            {"s1": 7, "s2": 1, "s3": 2},
            [
                {"id": "s1", "agent_id": "a1"},
                {"id": "s2", "agent_id": "a1"},
                {"id": "s3", "agent_id": "a2"},
                {"id": "s4", "agent_id": "a2"},
            ],
        )
        out = svc.attention_by_agent("u1")
        assert out == {"a1": 2, "a2": 1}, "schedules, not runs: seven failures of s1 are one"
        assert sum(out.values()) == 3

    def test_unanswerable_means_no_marks(self, monkeypatch):
        from src.repositories import RequiresPostgresBackend

        svc = self._patch(monkeypatch, {}, [], raise_=RequiresPostgresBackend("agent_runs"))
        assert svc.attention_by_agent("u1") == {}
        svc = self._patch(monkeypatch, {}, [], raise_=RuntimeError("boom"))
        assert svc.attention_by_agent("u1") == {}


class TestAShowLinkOpensTheRightView:
    @staticmethod
    def _js() -> str:
        from pathlib import Path

        return (Path(__file__).resolve().parents[1] / "app" / "web" / "static" / "js" / "agent_schedules.js").read_text(
            encoding="utf-8"
        )

    def test_the_url_wins_over_the_remembered_view(self):
        js = self._js()
        wire = js[js.index("  function wire() {") :]
        assert wire.index("restoreView();") < wire.index("applyUrlView();"), "the link must be applied last"
        apply = js[js.index("function applyUrlView") :]
        apply = apply[: apply.index("\n  }\n")]
        assert 'get("show")' in apply and 'toolbar.setFacet("state"' in apply
        assert "if (!opt) return;" in apply, "an unknown value must not leave an empty filter"


class TestNewScheduleFromTheSchedulesTab:
    """"New schedule" on the toolbar: a door into the builder's one form —
    straight in with one agent, a pick of agents with several."""

    def _page(self, web_client, admin_cookie, monkeypatch, agents):
        import app.services.agent_activity as svc

        base = {
            "id": "s1", "agent_id": "a1", "agent_name": "Default", "agent_slug": "default",
            "agent_is_default": True, "name": "Morning", "schedule": "daily 06:00", "prompt": "p",
            "enabled": True, "last_run_at": None,
        }
        monkeypatch.setattr(
            svc, "owner_schedules",
            lambda owner_user_id, *, now=None, connections=None: svc.OwnerSchedules(
                rows=[svc._row(base, None, (), (), now=NOW)], runs_available=True
            ),
        )
        monkeypatch.setattr(svc, "owner_agents", lambda owner: agents)
        return _get(web_client, admin_cookie)

    _A = {"id": "a1", "name": "Delivery Health", "status": "ready", "kind": "named", "initials": "DH"}
    _B = {"id": "a2", "name": "Default", "status": "ready", "kind": "default", "initials": ""}
    _C = {"id": "a3", "name": "Weekly Digest", "status": "draft", "kind": "named", "initials": "WD"}

    def test_one_agent_is_still_a_choice_with_a_new_agent(self, web_client, admin_cookie, monkeypatch):
        """Always a menu: besides the agent there is, a schedule can be for an
        agent that does not exist yet."""
        html = self._page(web_client, admin_cookie, monkeypatch, [self._A])
        menu = html[html.index('id="act-new-menu"') :]
        assert 'href="/agents?open=a1&amp;new_schedule=1"' in menu
        assert 'href="/agents?new=1"' in menu and "Build a new agent" in menu

    def test_it_is_the_librarys_primary_button(self, web_client, admin_cookie, monkeypatch):
        html = self._page(web_client, admin_cookie, monkeypatch, [self._A])
        btn = html[html.index('id="act-new-btn"') - 120 :]
        btn = btn[: btn.index("</button>")]
        assert 'class="cc-btn cc-btn--primary act-new"' in btn and "+ New schedule" in btn
        assert "css/catalog_card.css" in html

    def test_several_agents_are_a_choice_with_drafts_marked(self, web_client, admin_cookie, monkeypatch):
        html = self._page(web_client, admin_cookie, monkeypatch, [self._A, self._B, self._C])
        assert 'id="act-new-menu"' in html
        for aid in ("a1", "a2", "a3"):
            assert f'href="/agents?open={aid}&amp;new_schedule=1"' in html
        menu = html[html.index('id="act-new-menu"') :]
        menu = menu[: menu.index("</div>\n    </div>")]
        assert "Draft" in menu

    def test_the_default_agent_is_called_by_the_brand(self, web_client, admin_cookie, monkeypatch):
        """Its stored name is the word "Default", which no other surface shows —
        the card and the conversation list say the instance's short brand."""
        html = self._page(web_client, admin_cookie, monkeypatch, [self._A, self._B])
        menu = html[html.index('id="act-new-menu"') :]
        assert '<span class="act-new-agent__name">Default</span>' not in menu
        row = html[html.index('class="act-agent"') :]
        assert not row[: row.index("</a>")].endswith(">Default")

    def test_no_agents_means_no_button(self, web_client, admin_cookie, monkeypatch):
        html = self._page(web_client, admin_cookie, monkeypatch, [])
        assert "act-new" not in html

    def test_a_click_on_the_label_does_not_close_what_it_opened(self):
        """The button holds a label and a caret, so a mouse click's target is
        one of THEM: an outside-click check comparing the target to the button
        itself closed the menu in the same click that opened it (keyboard, whose
        target is the button, worked — which is how it shipped unnoticed)."""
        from pathlib import Path

        js = (Path(__file__).resolve().parents[1] / "app/web/static/js/agent_schedules.js").read_text(encoding="utf-8")
        wire = js[js.index("function wireNewSchedule") :]
        wire = wire[: wire.index("\n  }\n")]
        assert "!btn.contains(e.target)" in wire and "e.target !== btn" not in wire

    def test_the_builder_focuses_the_add_form(self):
        from pathlib import Path

        page = (Path(__file__).resolve().parents[1] / "app" / "web" / "templates" / "agents.html").read_text(
            encoding="utf-8"
        )
        assert "params.get('new_schedule')" in page and "params.delete('new_schedule')" in page
        assert "else if (opts && opts.newSchedule) focus = true;" in page


class TestRunNowOnBothPages:
    @staticmethod
    def _read(rel: str) -> str:
        from pathlib import Path

        return (Path(__file__).resolve().parents[1] / rel).read_text(encoding="utf-8")

    def test_the_schedules_row_menu_offers_it_and_follows_the_run(self):
        js = self._read("app/web/static/js/agent_schedules.js")
        assert 'id: "run-now"' in js and 'label: "Run now"' in js
        run = js[js.index("function runNow") :]
        run = run[: run.index("\n  }\n")]
        assert '"/runs"' in run and "followRun(" in run and "paintLastRun(row" in run
        assert "res.status === 409" in run, "a second press must say it is already running"

    def test_the_builder_rows_offer_it(self):
        page = self._read("app/web/templates/agents.html")
        assert "data-ag-sch-run=" in page
        assert "t.hasAttribute('data-ag-sch-run')" in page
        run = page[page.index("function runScheduleNow") :]
        run = run[: run.index("\n  }\n")]
        assert "/runs'" in run and "loadSchedules(a).then(refreshSchedulesRows)" in run


class TestOneStatusVocabulary:
    def test_the_server_cell_and_the_shared_script_colour_a_status_alike(self):
        """The Last run cell is server-rendered from a Jinja map; everything
        drawn later (the opened history, the builder) goes through
        components/run_status.js. The two must agree pair for pair."""
        import json
        import re
        from pathlib import Path

        tpl = Path("app/web/templates/agents_schedules.html").read_text(encoding="utf-8")
        m = re.search(r"set tone = (\{.*?\})\.get\(st", tpl, re.S)
        assert m, "the Jinja tone map moved"
        jinja = json.loads(m.group(1).replace("'", '"'))
        js = Path("app/web/static/js/components/run_status.js").read_text(encoding="utf-8")
        block = js[js.index("var TONE = {") : js.index("};", js.index("var TONE = {"))]
        shared = dict(re.findall(r"(\w+): \"(\w+)\"", block))
        assert jinja == shared


class TestEveryFailureSaysWhatFixesIt:
    def _page(self, web_client, admin_cookie, monkeypatch, code):
        import app.services.agent_activity as svc

        run = {
            "id": "r1", "status": "failed", "acknowledged_at": None, "trigger_kind": "schedule",
            "trigger_ref": "s1", "agent_id": "a1", "error_code": code, "error_message": "boom",
            "started_at": NOW - timedelta(hours=1),
        }
        base = {
            "id": "s1", "agent_id": "a1", "agent_name": "Delivery Health", "agent_slug": "dh",
            "agent_is_default": False, "name": "Morning", "schedule": "daily 06:00", "prompt": "p",
            "enabled": True, "last_run_at": None,
        }
        monkeypatch.setattr(
            svc, "owner_schedules",
            lambda owner_user_id, *, now=None, connections=None: svc.OwnerSchedules(
                rows=[svc._row(base, run, [run], (), now=NOW, attention_count=1,
                               attention_span=(run["started_at"], run["started_at"]))],
                runs_available=True, attention_total=1,
            ),
        )
        return _get(web_client, admin_cookie)

    def test_a_fixable_cause_links_to_the_builder_section(self, web_client, admin_cookie, monkeypatch):
        html = self._page(web_client, admin_cookie, monkeypatch, "run_budget_exhausted")
        assert '<a class="act-fix" href="/agents?open=a1&amp;section=execution" title="Raise the run budget">Raise the run budget<svg' in html

    def test_a_passing_cause_offers_run_now(self, web_client, admin_cookie, monkeypatch):
        html = self._page(web_client, admin_cookie, monkeypatch, "rate_limit")
        assert 'data-needs-run-now="s1"' in html and "the model was busy" in html

    def test_the_button_says_the_verb_and_the_reason_stays_beside_it(self, web_client, admin_cookie, monkeypatch):
        """The line already shows the run's own message, so the button is the
        verb alone; the full "Try again — …" sentence is its tooltip."""
        html = self._page(web_client, admin_cookie, monkeypatch, "rate_limit")
        btn = html[html.index('data-needs-run-now="s1"') :]
        btn = btn[: btn.index("</button>")]
        assert btn.rstrip().endswith("Try again") and 'title="Try again — the model was busy.' in html

    def test_the_line_shows_what_kind_of_problem_it_is(self, web_client, admin_cookie, monkeypatch):
        html = self._page(web_client, admin_cookie, monkeypatch, "rate_limit")
        assert 'class="act-needs__item act-needs__item--failed"' in html and 'href="#circle-x"' in html

    def test_a_question_nothing_can_answer_is_not_a_dead_end(self, web_client, admin_cookie, monkeypatch):
        """A `needs_input` run with no conversation has nowhere to be answered;
        the card offers the schedule's prompt instead of only Dismiss."""
        import app.services.agent_activity as svc

        run = {
            "id": "r1", "status": "needs_input", "acknowledged_at": None, "trigger_kind": "schedule",
            "trigger_ref": "s1", "agent_id": "a1", "attention_reason": "Include archived sources?",
            "started_at": NOW - timedelta(hours=1),
        }
        base = {
            "id": "s1", "agent_id": "a1", "agent_name": "Delivery Health", "agent_slug": "dh",
            "agent_is_default": False, "name": "Morning", "schedule": "daily 06:00", "prompt": "p",
            "enabled": True, "last_run_at": None,
        }
        monkeypatch.setattr(
            svc, "owner_schedules",
            lambda owner_user_id, *, now=None, connections=None: svc.OwnerSchedules(
                rows=[svc._row(base, run, [run], (), now=NOW, attention_count=1,
                               attention_span=(run["started_at"], run["started_at"]))],
                runs_available=True, attention_total=1,
            ),
        )
        html = _get(web_client, admin_cookie)
        assert 'href="/agents?open=a1&amp;section=schedules&amp;schedule=s1&amp;focus=prompt"' in html
        assert "Edit the prompt" in html and "Answer in chat" not in html, "no conversation, so no chat to answer in"
        assert 'act-needs__item--question' in html

    def test_the_history_shows_what_a_waiting_run_is_waiting_about(self):
        js = (Path(__file__).resolve().parents[1] / "app/web/static/js/agent_schedules.js").read_text(encoding="utf-8")
        assert "run.summary || run.error_message || run.attention_reason" in js
        assert 'run.status === "needs_input" && run.asks_owner && run.agent_id' in js and "Edit the prompt →" in js
        assert '"&focus=prompt"' in js and '"Answer in chat →"' in js
        assert "It stays failed." not in js

    def test_an_admin_cause_links_an_admin_to_the_setting(self, web_client, admin_cookie, monkeypatch):
        """The viewer IS an admin, so "Needs an admin" would be a dead end."""
        html = self._page(web_client, admin_cookie, monkeypatch, "daily_budget")
        assert 'href="/admin/server-config#cfg-s-chat"' in html and "Raise the daily budget" in html
        assert 'data-viewer-admin="1"' in html

    def test_an_admin_cause_is_said_without_a_link_to_everyone_else(self):
        tpl = (Path(__file__).resolve().parents[1] / "app/web/templates/agents_schedules.html").read_text(encoding="utf-8")
        branch = tpl[tpl.index("{%- elif a.fix and _viewer_admin -%}") :]
        branch = branch[: branch.index("{%- endif -%}")]
        assert '<span class="act-fix act-fix--note" title="{{ a.fix.label }}">' in branch and "Needs an admin" in branch
        assert "'member' not in (dev_preview_on | default([]))" in tpl, "the member preview must see the member view"

    def test_a_question_with_a_conversation_offers_both_answers(self, web_client, admin_cookie, monkeypatch):
        """The chat answers THIS run; the prompt answers every run after it."""
        import app.services.agent_activity as svc

        run = {
            "id": "r1", "status": "needs_input", "acknowledged_at": None, "trigger_kind": "schedule",
            "trigger_ref": "s1", "agent_id": "a1", "attention_reason": "EU or US?", "session_id": "chat_1",
            "started_at": NOW - timedelta(hours=1),
        }
        base = {
            "id": "s1", "agent_id": "a1", "agent_name": "Delivery Health", "agent_slug": "dh",
            "agent_is_default": False, "name": "Morning", "schedule": "daily 06:00", "prompt": "p",
            "enabled": False, "last_run_at": None,
        }
        monkeypatch.setattr(
            svc, "owner_schedules",
            lambda owner_user_id, *, now=None, connections=None: svc.OwnerSchedules(
                rows=[svc._row(base, run, [run], (), now=NOW, attention_count=1,
                               attention_span=(run["started_at"], run["started_at"]))],
                runs_available=True, attention_total=1,
            ),
        )
        html = _get(web_client, admin_cookie)
        line = html[html.index('data-needs-schedule="s1"') :]
        line = line[: line.index("</li>")]
        assert 'href="/chat?session=chat_1"' in line and "Answer in chat" in line
        assert "focus=prompt" in line and "Edit the prompt" in line
        assert line.index("Answer in chat") < line.index("Edit the prompt")
        assert '<span class="act-needs__tag"' in line and ">Paused<" in line, "a paused schedule says so"


class TestRunNowOnlyWhereARunCanBeRecorded:
    def test_the_page_tells_the_script_when_run_history_is_missing(self, web_client, admin_cookie):
        """The web tests run on the DuckDB backend, which records no runs:
        Run now would always answer 501 there, so the menu must not offer it."""
        _agent("a1", "Delivery Health", "delivery-health")
        _schedule("s1", "a1", "Morning")
        html = _get(web_client, admin_cookie)
        assert 'data-runs-available="0"' in html
        js = (Path(__file__).resolve().parents[1] / "app/web/static/js/agent_schedules.js").read_text(encoding="utf-8")
        assert "runsAvailable()\n          ? {\n              id: \"run-now\"" in js
