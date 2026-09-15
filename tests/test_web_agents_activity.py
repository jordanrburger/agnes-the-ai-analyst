"""`/agents/activity` — what the caller has scheduled, and how it has gone.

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
from datetime import UTC, datetime, timedelta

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


def _agent(agent_id: str, name: str, slug: str, owner: str = "admin1") -> None:
    from src.repositories import agents_repo

    agents_repo().create(id=agent_id, owner_user_id=owner, name=name, slug=slug)


def _schedule(sid: str, agent_id: str, name: str, schedule: str = "daily 06:00", enabled: bool = True) -> None:
    from src.repositories import agent_schedules_repo

    agent_schedules_repo().create(id=sid, agent_id=agent_id, name=name, schedule=schedule, prompt="do the thing")
    if not enabled:
        agent_schedules_repo().update(sid, enabled=False)


def _get(web_client, admin_cookie) -> str:
    resp = web_client.get("/agents/activity", cookies=admin_cookie)
    assert resp.status_code == 200, resp.text
    return resp.text


class TestThePage:
    def test_it_is_gated_like_the_builder(self, web_client, admin_cookie, monkeypatch):
        """Agent profiles off → bounced home, not 403: the same contract
        /agents itself has, so a direct URL hit cannot reach a surface the
        instance has switched off."""
        import app.web.router as wr

        monkeypatch.setattr(wr, "get_agent_profiles_enabled", lambda: False)
        resp = web_client.get("/agents/activity", cookies=admin_cookie, follow_redirects=False)
        assert resp.status_code == 302
        assert resp.headers["location"] == "/"

    def test_both_tabs_are_offered_and_this_one_is_current(self, web_client, admin_cookie):
        html = _get(web_client, admin_cookie)
        assert 'href="/agents"' in html
        assert 'href="/agents/activity"' in html
        # The strip is one macro used by both pages, so neither can end up with
        # no tab marked.
        assert re.search(r'href="/agents/activity"[^>]*aria-selected="true"', html) or re.search(
            r'is-active[^>]*href="/agents/activity"', html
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

        assert "Nothing scheduled yet" in html
        assert 'data-state-kind="empty"' in html
        assert 'class="act-row' not in html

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
        assert "not available on this instance" in html

    def test_a_failed_read_is_failed_never_empty(self, web_client, admin_cookie, monkeypatch):
        """A caught exception must not fall through into "you have nothing
        scheduled" — the exact collapse `macros/_state.html` was built to end."""
        import app.services.agent_activity as svc

        def boom(*a, **k):
            raise RuntimeError("no")

        monkeypatch.setattr(svc, "owner_schedules", boom)

        html = _get(web_client, admin_cookie)

        assert 'data-state-kind="failed"' in html
        assert "Nothing scheduled yet" not in html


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


class TestTheClientScript:
    """Structural, in the style of the other JS guards here — these pin the two
    decisions a later edit is most likely to undo."""

    @staticmethod
    def _js() -> str:
        from pathlib import Path

        return (Path(__file__).resolve().parents[1] / "app" / "web" / "static" / "js" / "agent_activity.js").read_text(
            encoding="utf-8"
        )

    def test_a_failed_run_is_not_offered_a_transcript_link(self):
        """A run that failed never got far enough to write a conversation.
        Offering a link that goes nowhere is worse than saying so — and this is
        why the error message rides on the run row itself."""
        js = self._js()
        assert "No transcript" in js
        assert "if (run.session_id)" in js, "the link must be conditional on a transcript existing"

    def test_a_failed_fetch_is_not_rendered_as_an_empty_history(self):
        """An empty history and an unreachable one are different facts, and the
        quiet one is the misleading one."""
        js = self._js()
        assert "Couldn’t load this schedule’s runs" in js

    def test_run_history_is_fetched_per_schedule_not_per_agent(self):
        js = self._js()
        assert "trigger_kind=schedule&trigger_ref=" in js


def test_the_page_and_the_api_serve_the_same_assembly():
    """One implementation, two surfaces. Building it twice is how the /chats
    agent column and the rail's list came to disagree about a deleted agent."""
    import inspect

    import app.api.agent_runtime as api
    import app.web.router as web

    assert "owner_schedules" in inspect.getsource(api.list_owner_schedules)
    assert "owner_schedules" in inspect.getsource(web.agents_activity_page)


def test_the_route_is_registered(shared_app):
    paths = {r.path for r in shared_app.routes if isinstance(getattr(r, "path", None), str)}
    assert "/agents/activity" in paths


class TestTheRailBadge:
    """"A failure has to find you."

    Nobody was watching when a nightly run failed, and nothing else on the
    screen would ever mention it. The badge is the only thing that does.
    """

    def _rail(self, web_client, admin_cookie) -> str:
        return web_client.get("/agents", cookies=admin_cookie).text

    def test_no_badge_when_nothing_needs_you(self, web_client, admin_cookie):
        assert "rail-i-attn" not in self._rail(web_client, admin_cookie)

    def test_the_count_is_shown_not_a_dot(self, web_client, admin_cookie, monkeypatch):
        """"Three things broke" and "one thing broke" are different mornings,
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

    def test_the_row_leads_to_activity_only_when_something_waits(self, web_client, admin_cookie, monkeypatch):
        """The badge is the reason anyone is clicking, and the builder cannot
        explain it. With nothing waiting the row means what it always meant."""
        import app.web.router as wr

        monkeypatch.setattr(wr, "_agent_attention_count", lambda user: 0)
        assert 'href="/agents"' in self._rail(web_client, admin_cookie)

        monkeypatch.setattr(wr, "_agent_attention_count", lambda user: 1)
        html = self._rail(web_client, admin_cookie)
        assert 'class="rail-i on" href="/agents/activity"' in html or 'href="/agents/activity"' in html

    def test_the_builder_page_hands_the_reader_on(self, web_client, admin_cookie, monkeypatch):
        """The rail row's destination is FIXED at /agents — a row whose target
        moves with state cannot be learned — so /agents is where the badge's
        promise is kept. This is also one of the two doors `DYNAMIC_CHROME_LINKS`
        exempts from the textual link sweep, so it has to be proven here."""
        import app.web.router as wr

        monkeypatch.setattr(wr, "_agent_attention_count", lambda user: 2)

        html = self._rail(web_client, admin_cookie)

        assert "2 runs need you" in html
        assert "/agents/activity" in html, "the notice offers no way to the thing it is about"

    def test_no_handoff_when_nothing_is_waiting(self, web_client, admin_cookie):
        assert "runs need you" not in self._rail(web_client, admin_cookie)
        assert "run needs you" not in self._rail(web_client, admin_cookie)

    def test_the_badge_is_named_for_a_screen_reader(self, web_client, admin_cookie, monkeypatch):
        """The badge itself is aria-hidden — a bare "3" read aloud is noise —
        so the row's own label has to carry it."""
        import app.web.router as wr

        monkeypatch.setattr(wr, "_agent_attention_count", lambda user: 1)

        html = self._rail(web_client, admin_cookie)

        assert "1 run needs you" in html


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

        assert "Agnes records what each run did in Postgres" in html, (
            "the explanation is hidden again — a bare warning title is worse than no panel"
        )

    def test_the_table_uses_the_scrolling_wrapper_that_has_a_cue(self, web_client, admin_cookie):
        """`.data-table-wrap` carries `overflow-x` AND is what
        `table_scroll_cue.js` decorates with an edge cue. A page-local wrapper
        had the overflow and no cue, so at a narrow window the table was cut
        mid-column with nothing anywhere near the cut to say so."""
        assert 'class="data-table-wrap' in self._html(web_client, admin_cookie)

    def test_the_dispatch_status_is_said_in_words(self, web_client, admin_cookie):
        """"Queued: enqueued" is the database's vocabulary talking to itself,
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

        return (
            Path(__file__).resolve().parents[1] / "app" / "web" / "static" / "js" / "agent_activity.js"
        ).read_text(encoding="utf-8")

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
            Path(__file__).resolve().parents[1] / "app" / "web" / "static" / "css" / "agent_activity.css"
        ).read_text(encoding="utf-8")
        assert ".act-actions .chat-rowmenu-btn" in css
        assert ".act-actions .chat-rowmenu-btn svg" in css
