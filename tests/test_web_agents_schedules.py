"""`/agents/schedules` (the Schedules tab on /agents) — what the caller has scheduled, and how it has gone.

Three contracts:

  1. **The page.** Gated like /agents, one row per schedule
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
from datetime import UTC, datetime
from pathlib import Path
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


class TestThePage:
    def test_it_is_gated_like_the_builder(self, web_client, admin_cookie, monkeypatch):
        """Agent profiles off → bounced home, not 403: the same contract
        /agents itself has, so a direct URL hit cannot reach a surface the
        instance has switched off."""
        import app.web.router as wr
        from app.web import spa

        monkeypatch.setattr(wr, "get_agent_profiles_enabled", lambda: False)
        monkeypatch.setitem(spa.GUARDS, "agent_profiles", lambda: False)
        for path in ("/agents/schedules",):
            resp = web_client.get(path, cookies=admin_cookie, follow_redirects=False)
            assert resp.status_code == 302, path
            assert resp.headers["location"] == "/", path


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

        js = Path("app/web/templates/agents.html").read_text(encoding="utf-8")
        body = js[js.index("function agentCounts") :]
        body = body[: body.index("\n  }\n")]
        assert "'schedules'" in body and "c.schedules" in body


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


class TestEditScheduleLandsOnSchedules:
    """The row menu has always SENT `&section=schedules`; nothing read it, so
    the item named a section and then dropped the reader on Identity, five
    collapsed sections above the one they asked for — the exact hunt the
    parameter exists to remove."""

    @staticmethod
    def _page() -> str:

        return (Path(__file__).resolve().parents[1] / "app" / "web" / "templates" / "agents.html").read_text(
            encoding="utf-8"
        )

    @staticmethod
    def _js() -> str:

        return (Path(__file__).resolve().parents[1] / "app" / "web" / "static" / "js" / "agent_schedules.js").read_text(
            encoding="utf-8"
        )


    def test_the_builder_reads_it(self):
        page = self._page()
        assert "params.get('section')" in page
        assert "params.delete('section')" in page, "the param survives into the address bar"
        assert "var openOpts = wantSection ? { section: wantSection, tool: wantTool } : undefined;" in page
        assert "openBuilder(openId, openOpts)" in page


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


class TestNewScheduleFromTheSchedulesTab:
    """"New schedule" on the toolbar: a door into the builder's one form —
    straight in with one agent, a pick of agents with several."""

    def test_the_builder_focuses_the_add_form(self):
        page = (Path(__file__).resolve().parents[1] / "app" / "web" / "templates" / "agents.html").read_text(
            encoding="utf-8"
        )
        assert "params.get('new_schedule')" in page and "params.delete('new_schedule')" in page
        assert "else if (opts && opts.newSchedule) focus = true;" in page


class TestRunNowOnBothPages:
    @staticmethod
    def _read(rel: str) -> str:

        return (Path(__file__).resolve().parents[1] / rel).read_text(encoding="utf-8")


    def test_the_builder_rows_offer_it(self):
        page = self._read("app/web/templates/agents.html")
        assert "data-ag-sch-run=" in page
        assert "t.hasAttribute('data-ag-sch-run')" in page
        run = page[page.index("function runScheduleNow") :]
        run = run[: run.index("\n  }\n")]
        assert "/runs'" in run and "loadSchedules(a).then(refreshSchedulesRows)" in run


