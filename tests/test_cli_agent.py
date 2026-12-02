"""CLI tests for `agnes agent` — profile CRUD, scope, token minting, ask (Task 11).

Mocks the HTTP layer:
patch ``cli.commands.agent.api_{get,post,put,delete}`` with a MagicMock
response, invoke via Typer's CliRunner, assert method/path/payload +
rendering (table and ``--json``).
"""

from __future__ import annotations

import json
from unittest.mock import MagicMock, patch

import pytest
import typer

from cli.main import app
from tests._cli import CliRunner

runner = CliRunner()


@pytest.fixture(autouse=True)
def tmp_config(tmp_path, monkeypatch):
    monkeypatch.setenv("AGNES_CONFIG_DIR", str(tmp_path / "config"))
    (tmp_path / "config").mkdir()
    yield tmp_path


def _resp(status_code=200, json_data=None, text=""):
    r = MagicMock()
    r.status_code = status_code
    r.json.return_value = json_data if json_data is not None else {}
    r.text = text
    return r


_AGENT_ROW = {
    "id": "ag_1",
    "slug": "research",
    "name": "Research",
    "description": None,
    "model": "claude-x",
    "token_budget_monthly": 1000,
    "plugins_mode": "selected",
    "connections_mode": "selected",
    "tables_mode": "selected",
    "memory_mode": "selected",
    "memory_write_mode": "off",
    "is_default": False,
    "created_at": "2026-07-01",
    "updated_at": "2026-07-01",
}


class TestShow:
    def test_show_warns_about_a_policied_table_in_scope(self):
        row = dict(
            _AGENT_ROW,
            policied_tables_in_scope=["tbl_orders"],
            policied_tables=[
                {
                    "table_id": "tbl_orders",
                    "name": "orders",
                    "access_policy": True,
                    "policy": {"applies": True, "rows_visible": 2, "reason": "ok", "note": None},
                }
            ],
        )
        with patch(
            "cli.commands.agent.api_get",
            return_value=_resp(200, {"data": [row], "has_more": False, "next_cursor": None}),
        ):
            result = runner.invoke(app, ["agent", "show", "research"])
        assert result.exit_code == 0
        assert "runs this agent with your access" in result.output
        assert "orders (table) — only the 2 rows you can see" in result.output


class TestToken:
    def test_token_prints_secret_once_with_warning(self):
        with (
            patch(
                "cli.commands.agent.api_get",
                return_value=_resp(200, {"data": [_AGENT_ROW], "has_more": False, "next_cursor": None}),
            ),
            patch(
                "cli.commands.agent.api_post",
                return_value=_resp(
                    200,
                    {
                        "id": "tok_1",
                        "name": "ci",
                        "prefix": "abcd1234",
                        "agent_id": "ag_1",
                        "token": "agent-pat-secret-value",
                        "expires_at": "2026-10-01",
                        "created_at": "2026-07-01",
                    },
                ),
            ) as m,
        ):
            result = runner.invoke(app, ["agent", "token", "research", "--name", "ci"])
        assert result.exit_code == 0
        assert m.call_args.args[0] == "/api/v1/agents/ag_1/tokens"
        assert m.call_args.kwargs["json"] == {"name": "ci", "expires_in_days": 90}
        assert "agent-pat-secret-value" in result.output
        assert "ONCE" in result.output

    def test_token_expires_days_zero_means_never(self):
        with (
            patch(
                "cli.commands.agent.api_get",
                return_value=_resp(200, {"data": [_AGENT_ROW], "has_more": False, "next_cursor": None}),
            ),
            patch(
                "cli.commands.agent.api_post",
                return_value=_resp(
                    200,
                    {"id": "tok_1", "name": "ci", "prefix": "x", "agent_id": "ag_1", "token": "t", "expires_at": None},
                ),
            ) as m,
        ):
            result = runner.invoke(app, ["agent", "token", "research", "--name", "ci", "--expires-days", "0"])
        assert result.exit_code == 0
        assert m.call_args.kwargs["json"] == {"name": "ci", "expires_in_days": None}

    def test_token_raw_prints_only_secret(self):
        with (
            patch(
                "cli.commands.agent.api_get",
                return_value=_resp(200, {"data": [_AGENT_ROW], "has_more": False, "next_cursor": None}),
            ),
            patch(
                "cli.commands.agent.api_post",
                return_value=_resp(
                    200,
                    {
                        "id": "tok_1",
                        "name": "ci",
                        "prefix": "abcd1234",
                        "agent_id": "ag_1",
                        "token": "agent-pat-secret-value",
                        "expires_at": "2026-10-01",
                        "created_at": "2026-07-01",
                    },
                ),
            ),
        ):
            result = runner.invoke(app, ["agent", "token", "research", "--name", "ci", "--raw"])
        assert result.exit_code == 0
        # stdout is the bare secret, nothing else
        assert result.stdout.strip() == "agent-pat-secret-value"
        # the one-time warning went to stderr, not stdout
        assert "agent-pat-secret-value" not in result.stderr
        assert "shown ONCE" in result.stderr


class TestDelete:
    def test_delete_requires_confirm_without_yes(self):
        with (
            patch(
                "cli.commands.agent.api_get",
                return_value=_resp(200, {"data": [_AGENT_ROW], "has_more": False, "next_cursor": None}),
            ),
            patch("cli.commands.agent.api_delete") as m,
        ):
            result = runner.invoke(app, ["agent", "delete", "research"], input="n\n")
        m.assert_not_called()
        assert result.exit_code != 0


class TestAsk:
    @pytest.fixture(autouse=True)
    def _no_discovery(self):
        with patch("cli.commands.agent._list_accessible_agents", return_value=None):
            yield

    def test_ask_poll_budget_shrinks_by_time_spent_on_sync_post(self):
        """The sync POST can itself consume part of `--timeout` before
        returning 202 — the poll that follows must get only what's left,
        not the full budget again (that would let total wall-clock time
        run to ~2x `--timeout`)."""
        from cli.commands import agent as agent_mod

        with (
            patch.object(agent_mod, "api_post", return_value=_resp(202, {"job_id": "job_1"})),
            # First call = `start` at top of ask(); second = elapsed check on
            # the 202 path. Simulates the sync POST taking 45s of a 100s
            # budget. Patching the module-level `time` name (not the global
            # stdlib module) so this can't be perturbed by unrelated
            # `time.monotonic()` calls elsewhere in the process.
            patch.object(agent_mod, "time") as m_time,
            patch.object(
                agent_mod,
                "_poll_job",
                return_value={"status": "completed", "result": {"answer": "ok"}},
            ) as m_poll,
        ):
            m_time.monotonic.side_effect = [0.0, 45.0]
            result = runner.invoke(app, ["agent", "ask", "research", "q", "--timeout", "100"])
        assert result.exit_code == 0
        assert m_poll.call_args.args[0] == "job_1"
        # 100 (total) - 45 (already spent) = 55, not the full 100 again.
        assert m_poll.call_args.args[1] == 55

    def test_ask_timeout_reports_the_whole_wait_budget(self):
        import itertools

        from cli.commands import agent as agent_mod

        job_queued = {"id": "job_1", "status": "queued", "result": None, "error": None}
        with (
            patch.object(agent_mod, "api_post", return_value=_resp(202, {"job_id": "job_1"})),
            patch.object(agent_mod, "api_get", return_value=_resp(200, job_queued)),
            patch.object(agent_mod, "time") as m_time,
        ):
            m_time.monotonic.side_effect = itertools.chain([0.0, 149.0, 149.0, 149.0], itertools.repeat(150.0))
            result = runner.invoke(app, ["agent", "ask", "research", "q", "--timeout", "150"])
        assert result.exit_code == 1
        assert "Wait budget exhausted (--timeout=150s) waiting for job job_1 (status=queued)" in result.output
        assert "Timed out after 1s" not in result.output
        assert "not cancelled" in result.output


class TestSchedule:
    """`agnes agent schedule list|add|remove|enable|disable` — CLI surface
    for `/api/v1/agents/{slug}/schedules[/{schedule_id}]` (agent-schedules
    design). Slug-keyed like webhooks; `remove`/`enable`/`disable` resolve a
    schedule name to id via one `list` round trip first."""

    _SCHEDULE_ROW = {
        "id": "sched_1",
        "agent_id": "ag_1",
        "name": "morning-briefing",
        "schedule": "cron 0 7 * * 1-5",
        "prompt": "invoke the briefing skill",
        "enabled": True,
        "last_run_at": None,
        "last_status": None,
        "last_job_id": None,
        "created_at": "2026-08-17",
        "updated_at": "2026-08-17",
    }

    _SKILLS_RESP = {
        "skills": [
            {
                "marketplace_id": "mp1",
                "plugin_name": "scout",
                "skill_name": "scout-briefing",
                "name": "Scout Briefing",
                "description": "Prepare the morning briefing.",
                "invocation": None,
                "body": "...",
            },
            {
                "marketplace_id": "mp1",
                "plugin_name": "housekeeping",
                "skill_name": "cleanup",
                "name": "Cleanup",
                "description": "",
                "invocation": None,
                "body": "...",
            },
            {
                "marketplace_id": "mp2",
                "plugin_name": "other-plugin",
                "skill_name": "cleanup",
                "name": "Cleanup",
                "description": "Different plugin, same skill name.",
                "invocation": None,
                "body": "...",
            },
        ]
    }

    def test_schedule_add_skill_ambiguous_lists_qualified_names(self):
        """Two plugins ship a skill named 'cleanup' — the bare name must not
        silently pick one."""
        with patch("cli.commands.agent.api_get", return_value=_resp(200, self._SKILLS_RESP)):
            result = runner.invoke(
                app,
                ["agent", "schedule", "add", "research", "--name", "n", "--schedule", "every 1h", "--skill", "cleanup"],
            )
        assert result.exit_code == 1
        assert "ambiguous" in result.output
        assert "housekeeping:cleanup" in result.output
        assert "other-plugin:cleanup" in result.output


class TestTimeoutDriftGuard:
    def test_cli_ask_timeout_constants_match_server_defaults(self):
        """The CLI's `_DEFAULT_ASK_TIMEOUT_S`/`_MAX_ASK_TIMEOUT_S` are kept in
        manual sync with `app.api.agent_runtime`'s `_DEFAULT_TIMEOUT_S`/
        `_MAX_TIMEOUT_S` (per the module docstring in `cli/commands/agent.py`)
        since the CLI has no import-time dependency on the FastAPI router.
        This test is the tripwire for that manual sync drifting."""
        from app.api import agent_runtime
        from cli.commands import agent as agent_mod

        assert agent_mod._DEFAULT_ASK_TIMEOUT_S == agent_runtime._DEFAULT_TIMEOUT_S
        assert agent_mod._MAX_ASK_TIMEOUT_S == agent_runtime._MAX_TIMEOUT_S


_SHARED_ID = "11111111-2222-3333-4444-555555555555"


class TestSlugResolution:
    def _rows(self, *rows):
        return _resp(200, {"data": list(rows), "has_more": False, "next_cursor": None})

    def test_shared_agent_resolves_by_the_owners_slug(self):
        shared = {
            "id": _SHARED_ID,
            "slug": _SHARED_ID,
            "owner_slug": "senga-buyer",
            "name": "Buyer",
            "mine": False,
            "owner_name": "Eve",
        }
        with (
            patch("cli.commands.agent.api_get", return_value=self._rows(shared)),
            patch("cli.commands.agent.api_post", return_value=_resp(200, {"answer": "ok"})) as m_post,
        ):
            result = runner.invoke(app, ["agent", "ask", "senga-buyer", "q"])
        assert result.exit_code == 0
        assert m_post.call_args.args[0] == f"/api/v1/agents/{_SHARED_ID}/responses"

    def test_owned_slug_wins_over_a_shared_collision_with_a_note(self):
        own = {"id": "ag_1", "slug": "reporter", "name": "Reporter", "mine": True}
        shared = {"id": _SHARED_ID, "slug": "reporter", "name": "Reporter 2", "mine": False, "owner_name": "Eve"}
        with (
            patch("cli.commands.agent.api_get", return_value=self._rows(own, shared)),
            patch("cli.commands.agent.api_post", return_value=_resp(200, {"answer": "ok"})) as m_post,
        ):
            result = runner.invoke(app, ["agent", "ask", "reporter", "q"])
        assert result.exit_code == 0
        assert m_post.call_args.args[0] == "/api/v1/agents/reporter/responses"
        assert _SHARED_ID in result.output

    def test_several_shared_matches_without_an_owned_one_are_ambiguous(self):
        one = {"id": _SHARED_ID, "slug": "reporter", "name": "Reporter 2", "mine": False, "owner_name": "Eve"}
        two = {"id": "ag_other", "slug": "reporter", "name": "Reporter 3", "mine": False, "owner_name": "Bob"}
        with (
            patch("cli.commands.agent.api_get", return_value=self._rows(one, two)),
            patch("cli.commands.agent.api_post") as m_post,
        ):
            result = runner.invoke(app, ["agent", "ask", "reporter", "q"])
        assert result.exit_code == 2
        m_post.assert_not_called()
        assert _SHARED_ID in result.output and "ag_other" in result.output and "Eve" in result.output

    def test_refused_listing_falls_back_to_raw_argument(self):
        with (
            patch("cli.commands.agent.api_get", return_value=_resp(403, {"detail": {"code": "agent_pat_not_allowed"}})),
            patch("cli.commands.agent.api_post", return_value=_resp(200, {"answer": "ok"})) as m_post,
        ):
            result = runner.invoke(app, ["agent", "ask", "reporter", "q"])
        assert result.exit_code == 0
        assert m_post.call_args.args[0] == "/api/v1/agents/reporter/responses"

    def test_listing_follows_pagination(self):
        from cli.commands.agent import _list_accessible_agents

        page1 = _resp(200, {"data": [{"id": "a"}], "has_more": True, "next_cursor": "c1"})
        page2 = _resp(200, {"data": [{"id": "b"}], "has_more": False, "next_cursor": None})
        with patch("cli.commands.agent.api_get", side_effect=[page1, page2]) as m_get:
            rows = _list_accessible_agents()
        assert [r["id"] for r in rows] == ["a", "b"]
        assert m_get.call_args.kwargs["params"] == {"cursor": "c1"}


class TestAskBackgroundAndJob:
    @pytest.fixture(autouse=True)
    def _no_discovery(self):
        with patch("cli.commands.agent._list_accessible_agents", return_value=None):
            yield

    def test_ask_always_sends_and_prints_an_idempotency_key(self):
        with patch("cli.commands.agent.api_post", return_value=_resp(200, {"answer": "ok"})) as m:
            result = runner.invoke(app, ["agent", "ask", "research", "q"])
        key = m.call_args.kwargs["headers"]["Idempotency-Key"]
        assert key and key in result.output

    def test_wait_timeout_says_run_keeps_going(self):
        job = {"id": "job_9", "status": "running"}
        with (
            patch("cli.commands.agent.api_get", return_value=_resp(200, job)),
            patch("cli.commands.agent.time.sleep"),
        ):
            result = runner.invoke(app, ["agent", "job", "job_9", "--wait", "--timeout", "1"])
        assert result.exit_code == 1
        assert "not cancelled" in result.output
        assert "Timed out after 1s waiting for job job_9 (status=running)" in result.output
        assert "Wait budget exhausted" not in result.output


class TestRetryAndCancelSafety:
    @pytest.fixture(autouse=True)
    def _no_discovery(self):
        with patch("cli.commands.agent._list_accessible_agents", return_value=None):
            yield

    def test_retry_after_lost_response_sends_identical_body_and_key(self):
        import httpx

        sent = []

        def post(path, **kwargs):
            sent.append((path, kwargs["json"], kwargs["headers"]["Idempotency-Key"]))
            if len(sent) == 1:
                raise httpx.ReadTimeout("lost response")
            return _resp(200, {"answer": "ok"})

        with patch("cli.commands.agent.api_post", side_effect=post):
            first = runner.invoke(app, ["agent", "ask", "research", "q", "--idempotency-key", "k-7", "--timeout", "30"])
            second = runner.invoke(
                app, ["agent", "ask", "research", "q", "--idempotency-key", "k-7", "--timeout", "30"]
            )
        assert first.exit_code != 0
        assert second.exit_code == 0
        assert len(sent) == 2
        assert sent[0] == sent[1]
        assert sent[0][2] == "k-7"

    def test_job_wait_timeout_makes_no_cancel_call(self):
        job = {"id": "job_9", "status": "running"}
        with (
            patch("cli.commands.agent.api_get", return_value=_resp(200, job)),
            patch("cli.commands.agent.api_post") as m_post,
            patch("cli.commands.agent.api_delete") as m_delete,
            patch("cli.commands.agent.time.sleep"),
        ):
            result = runner.invoke(app, ["agent", "job", "job_9", "--wait", "--timeout", "1"])
        assert result.exit_code == 1
        assert "not cancelled" in result.output
        m_post.assert_not_called()
        m_delete.assert_not_called()

    def test_ctrl_c_while_polling_makes_no_cancel_call_and_names_the_job(self):
        with (
            patch("cli.commands.agent.api_get", side_effect=KeyboardInterrupt),
            patch("cli.commands.agent.api_post") as m_post,
            patch("cli.commands.agent.api_delete") as m_delete,
        ):
            result = runner.invoke(app, ["agent", "job", "job_9", "--wait", "--timeout", "30"])
        assert result.exit_code != 0
        assert "job_9" in result.output
        assert "not cancelled" in result.output
        m_post.assert_not_called()
        m_delete.assert_not_called()

    def test_ctrl_c_during_the_poll_sleep_names_the_job_and_does_not_cancel(self):
        job = {"id": "job_9", "status": "running"}
        with (
            patch("cli.commands.agent.api_get", return_value=_resp(200, job)),
            patch("cli.commands.agent.api_delete") as m_delete,
            patch("cli.commands.agent.time.sleep", side_effect=KeyboardInterrupt),
        ):
            result = runner.invoke(app, ["agent", "job", "job_9", "--wait", "--timeout", "30"])
        assert result.exit_code != 0
        assert "job_9" in result.output
        assert "not cancelled" in result.output
        m_delete.assert_not_called()


class TestSlugInputHygiene:
    def _rows(self, *rows):
        return _resp(200, {"data": list(rows), "has_more": False, "next_cursor": None})

    def test_uuid_with_whitespace_is_stripped_and_bypasses_discovery(self):
        with (
            patch("cli.commands.agent.api_get") as m_get,
            patch("cli.commands.agent.api_post", return_value=_resp(200, {"answer": "ok"})) as m_post,
        ):
            runner.invoke(app, ["agent", "ask", f"  {_SHARED_ID}\n", "q"])
        m_get.assert_not_called()
        assert m_post.call_args.args[0] == f"/api/v1/agents/{_SHARED_ID}/responses"

    def test_slug_with_whitespace_matches_the_agent(self):
        shared = {"id": _SHARED_ID, "slug": "reporter", "name": "Reporter", "mine": False, "owner_name": "Eve"}
        with (
            patch("cli.commands.agent.api_get", return_value=self._rows(shared)),
            patch("cli.commands.agent.api_post", return_value=_resp(200, {"answer": "ok"})) as m_post,
        ):
            runner.invoke(app, ["agent", "ask", " reporter ", "q"])
        assert m_post.call_args.args[0] == f"/api/v1/agents/{_SHARED_ID}/responses"

    def test_slug_equal_to_another_agents_id_prefers_the_owned_agent(self):
        mine = {"id": "ag_mine", "slug": "ag_theirs", "name": "Mine", "mine": True}
        theirs = {"id": "ag_theirs", "slug": "other", "name": "Theirs", "mine": False, "owner_name": "Eve"}
        with (
            patch("cli.commands.agent.api_get", return_value=self._rows(mine, theirs)),
            patch("cli.commands.agent.api_post", return_value=_resp(200, {"answer": "ok"})) as m_post,
        ):
            result = runner.invoke(app, ["agent", "ask", "ag_theirs", "q"])
        assert result.exit_code == 0
        assert m_post.call_args.args[0] == "/api/v1/agents/ag_theirs/responses"


class TestPathSegmentSafety:
    @pytest.mark.parametrize("ref", ["../x", "..", ".", "a/b", "x/../../admin"])
    def test_hostile_agent_reference_makes_no_request(self, ref):
        with (
            patch("cli.commands.agent._list_accessible_agents", return_value=None),
            patch("cli.commands.agent.api_post") as m_post,
            patch("cli.commands.agent.api_get") as m_get,
        ):
            result = runner.invoke(app, ["agent", "ask", ref, "q"])
            runner.invoke(app, ["agent", "runs", ref])
            runner.invoke(app, ["agent", "run", "show", "research", ref])
            runner.invoke(app, ["agent", "job", ref])
        assert result.exit_code == 2
        m_post.assert_not_called()
        m_get.assert_not_called()

    def test_reserved_characters_are_encoded(self):
        with (
            patch("cli.commands.agent._list_accessible_agents", return_value=None),
            patch("cli.commands.agent.api_get", return_value=_resp(200, {"id": "r", "status": "running"})) as m_get,
        ):
            runner.invoke(app, ["agent", "run", "show", "research", "r?x=1#f"])
        assert m_get.call_args.args[0] == "/api/v1/agents/research/runs/r%3Fx%3D1%23f"


class TestJobPollingBounds:
    def test_each_poll_get_is_bounded_by_the_remaining_budget(self):
        from cli.commands import agent as agent_mod

        running = {"id": "job_1", "status": "running"}
        with (
            patch.object(agent_mod, "api_get", return_value=_resp(200, running)) as m_get,
            patch.object(agent_mod, "time") as m_time,
        ):
            m_time.monotonic.side_effect = [0.0, 0.0, 100.0, 100.0]
            with pytest.raises(typer.Exit):
                agent_mod._poll_job("job_1", 5.0)
        assert m_get.call_args.kwargs["timeout"] == 5.0

    def test_poll_get_timeout_never_exceeds_the_client_default(self):
        from cli.commands import agent as agent_mod

        done = {"id": "job_1", "status": "completed", "result": {}}
        with patch.object(agent_mod, "api_get", return_value=_resp(200, done)) as m_get:
            agent_mod._poll_job("job_1", 600.0)
        assert m_get.call_args.kwargs["timeout"] == 30.0

    def test_failed_job_json_goes_to_stdout_with_nonzero_exit(self):
        job = {"id": "job_1", "status": "failed", "error": {"code": "boom", "message": "bad"}}
        with patch("cli.commands.agent.api_get", return_value=_resp(200, job)):
            result = runner.invoke(app, ["agent", "job", "job_1", "--json"])
        assert result.exit_code == 1
        out = result.stdout if hasattr(result, "stdout") else result.output
        assert json.loads(out[out.index("{") :])["error"]["code"] == "boom"

    def test_retry_hint_names_every_body_affecting_option(self):
        with (
            patch("cli.commands.agent._list_accessible_agents", return_value=None),
            patch("cli.commands.agent.api_post", return_value=_resp(200, {"answer": "ok"})),
        ):
            result = runner.invoke(
                app,
                [
                    "agent",
                    "ask",
                    "research",
                    "hello world",
                    "--timeout",
                    "90",
                    "--background",
                    "--idempotency-key",
                    "k-7",
                ],
            )
        assert (
            "agnes agent ask research <the same message> --idempotency-key k-7 --timeout 90 --background"
            in result.output
        )

    def test_retry_hint_never_echoes_the_message(self):
        with (
            patch("cli.commands.agent._list_accessible_agents", return_value=None),
            patch("cli.commands.agent.api_post", return_value=_resp(200, {"answer": "ok"})),
        ):
            result = runner.invoke(
                app, ["agent", "ask", "research", "registry password is hunter2-secret", "--idempotency-key", "k-8"]
            )
        assert "hunter2-secret" not in result.output
        assert "--idempotency-key k-8" in result.output


def test_poll_job_keeps_its_deadline_during_maintenance():
    import cli.commands.agent as agent_mod
    from cli.client import AgnesMaintenanceError

    maintenance = AgnesMaintenanceError.__new__(AgnesMaintenanceError)
    done = _resp(200, {"status": "completed", "result": {"answer": "ok"}})
    with (
        patch("cli.commands.agent.api_get", side_effect=[maintenance, done]) as get,
        patch("cli.commands.agent.time.sleep"),
    ):
        job = agent_mod._poll_job("job_1", 30.0)
    assert job["status"] == "completed"
    assert all(c.kwargs.get("on_client") is agent_mod._skip_maintenance_wait for c in get.call_args_list)


def test_poll_job_survives_a_connection_failure_during_a_restart():
    import cli.commands.agent as agent_mod
    from cli.client import AgnesTransportError

    done = _resp(200, {"status": "completed", "result": {"answer": "ok"}})
    with (
        patch("cli.commands.agent.api_get", side_effect=[AgnesTransportError("connection refused"), done]),
        patch("cli.commands.agent.time.sleep"),
    ):
        assert agent_mod._poll_job("job_1", 30.0)["status"] == "completed"


def test_poll_job_timeout_names_a_persistent_gateway_failure(capsys):
    import typer as _typer

    import cli.commands.agent as agent_mod
    from cli.client import AgnesTransportError

    with (
        patch("cli.commands.agent.api_get", side_effect=AgnesTransportError("502 Bad Gateway from the proxy")),
        patch("cli.commands.agent.time.sleep"),
        pytest.raises(_typer.Exit),
    ):
        agent_mod._poll_job("job_1", 6.0)
    err = capsys.readouterr().err
    assert "502 Bad Gateway from the proxy" in err and "not cancelled" in err


def test_show_bound_prompt_names_the_repo_file_not_the_stored_fallback():
    row = {
        **_AGENT_ROW,
        "system_prompt": "Stored fallback",
        "prompt_binding": {"source_mode": "git", "git_path": "agents/research.md"},
    }
    with patch("cli.commands.agent.api_get", return_value=_resp(200, {"data": [row]})):
        result = runner.invoke(app, ["agent", "show", "research"])
    assert result.exit_code == 0
    assert "Stored fallback" not in result.output
    assert "bound to the template repo file agents/research.md" in result.output
    assert "agnes agent update --prompt-file cannot change it" in result.output


class TestMemorySuggest:
    _PENDING_ROW = {
        "id": "mem_1",
        "agent_id": "ag_1",
        "content": "The user prefers concise answers.",
        "status": "pending",
        "source_session_id": "sess_1",
        "created_at": "2026-07-20",
        "activated_at": None,
        "archived_at": None,
    }

    def _agents_resp(self):
        return _resp(200, {"data": [_AGENT_ROW], "has_more": False, "next_cursor": None})

    def test_memory_suggest_sends_patch_with_action(self):
        suggested = dict(self._PENDING_ROW)
        suggested["status"] = "suggested"
        with (
            patch("cli.commands.agent.api_get", return_value=self._agents_resp()),
            patch("cli.commands.agent.api_patch", return_value=_resp(200, suggested)) as m,
        ):
            result = runner.invoke(app, ["agent", "memory", "suggest", "research", "mem_1"])
        assert result.exit_code == 0
        assert m.call_args.args[0] == "/api/v1/agents/ag_1/memories/mem_1"
        assert m.call_args.kwargs["json"] == {"action": "suggest"}
        assert "suggested for everyone" in result.output

    def test_memory_suggest_content_is_sent(self):
        with (
            patch("cli.commands.agent.api_get", return_value=self._agents_resp()),
            patch("cli.commands.agent.api_patch", return_value=_resp(200, {"id": "mem_1", "status": "suggested"})) as m,
        ):
            result = runner.invoke(
                app, ["agent", "memory", "suggest", "research", "mem_1", "--content", "Our fiscal year starts in July."]
            )
        assert result.exit_code == 0
        assert m.call_args.kwargs["json"] == {"action": "suggest", "content": "Our fiscal year starts in July."}

    def test_memory_suggest_error_renders_detail_code(self):
        with (
            patch("cli.commands.agent.api_get", return_value=self._agents_resp()),
            patch(
                "cli.commands.agent.api_patch",
                return_value=_resp(501, {"detail": {"code": "organization_scope_unavailable"}}),
            ),
        ):
            result = runner.invoke(app, ["agent", "memory", "suggest", "research", "mem_1"])
        assert result.exit_code == 1
        assert "organization_scope_unavailable" in result.output


class TestAskWithoutSlug:
    @pytest.fixture(autouse=True)
    def _no_discovery(self):
        with patch("cli.commands.agent._list_accessible_agents", return_value=None):
            yield

    def test_a_prompt_alone_asks_the_chief_of_staff(self):
        mine = _resp(200, {"id": "ag_cos", "slug": "chief-of-staff", "name": "Chief of Staff"})
        with (
            patch("cli.lib.chief_of_staff.api_get", return_value=mine) as got,
            patch("cli.commands.agent.api_post", return_value=_resp(200, {"answer": "ok"})) as posted,
        ):
            result = runner.invoke(app, ["ask", "what is on today?"])
        assert result.exit_code == 0, result.output
        assert got.call_args.args[0] == "/api/v1/me/chief-of-staff"
        assert posted.call_args.args[0] == "/api/v1/agents/chief-of-staff/responses"
        assert posted.call_args.kwargs["json"]["input"] == "what is on today?"

    def test_switch_off_asks_the_default_agent(self):
        off = _resp(404, {"detail": {"code": "chief_of_staff_disabled"}})
        listed = _resp(
            200, {"data": [{"id": "ag_x", "slug": "research"}, {"id": "ag_d", "slug": "default", "is_default": True}]}
        )
        with (
            patch("cli.lib.chief_of_staff.api_get", side_effect=[off, listed]),
            patch("cli.commands.agent.api_post", return_value=_resp(200, {"answer": "ok"})) as posted,
        ):
            result = runner.invoke(app, ["agent", "ask", "what is on today?"])
        assert result.exit_code == 0, result.output
        assert posted.call_args.args[0] == "/api/v1/agents/default/responses"

    def test_no_default_either_names_an_agent_instead(self):
        off = _resp(404, {"detail": {"code": "chief_of_staff_disabled"}})
        with (
            patch("cli.lib.chief_of_staff.api_get", side_effect=[off, _resp(200, {"data": []})]),
            patch("cli.commands.agent.api_post") as posted,
        ):
            result = runner.invoke(app, ["agent", "ask", "what is on today?"])
        assert result.exit_code == 1
        assert "agnes agent ask <slug>" in result.output
        posted.assert_not_called()

    def test_a_lone_slug_is_not_sent_as_a_prompt(self):
        with patch("cli.lib.chief_of_staff.api_get") as got, patch("cli.commands.agent.api_post") as posted:
            result = runner.invoke(app, ["agent", "ask", "research"])
        assert result.exit_code == 2
        assert 'agnes agent ask research "<prompt>"' in result.output
        got.assert_not_called()
        posted.assert_not_called()


class TestResolveAgentById:
    def test_an_id_is_read_directly_so_an_admin_reaches_another_owners_agent(self):
        from cli.commands.agent import _resolve_agent

        agent_id = "6f1c2f6e-2b0b-4f0e-9d63-0d3b7a1f0a11"
        with patch("cli.commands.agent.api_get", return_value=_resp(200, {"id": agent_id})) as mock_get:
            assert _resolve_agent(agent_id)["id"] == agent_id
        assert [c.args[0] for c in mock_get.call_args_list] == [f"/api/v1/agents/{agent_id}"]


_AGENT_COMPUTER = {
    "computer": {"id": "c1", "name": "Research", "status": "running"},
    "source": "own",
    "view_path": "/computers/c1/view/vnc.html",
}


class TestAgentComputer:
    def test_bare_agent_shows_its_computer_and_labels_the_origin(self):
        with patch("cli.commands.agent.api_get", return_value=_resp(200, _AGENT_COMPUTER)) as m:
            result = runner.invoke(app, ["agent", "computer", "research"])
        assert result.exit_code == 0, result.output
        assert m.call_args.args[0] == "/api/v1/agents/research/computer"
        assert "Research  running  (its own computer)" in result.output
        assert result.output.rstrip().endswith("source: server")

    def test_start_posts_to_the_agents_computer(self):
        with patch("cli.commands.agent.api_post", return_value=_resp(200, _AGENT_COMPUTER)) as m:
            result = runner.invoke(app, ["agent", "computer", "start", "research", "--json"])
        assert result.exit_code == 0, result.output
        assert m.call_args.args[0] == "/api/v1/agents/research/computer/start"
        assert json.loads(result.output) == {"source": "server", "data": _AGENT_COMPUTER}

    def test_assign_updates_the_agent(self):
        with (
            patch(
                "cli.commands.agent.api_get",
                return_value=_resp(200, {"data": [_AGENT_ROW], "has_more": False, "next_cursor": None}),
            ),
            patch("cli.commands.agent.api_put", return_value=_resp(200, {**_AGENT_ROW, "computer": "c1"})) as m,
        ):
            result = runner.invoke(app, ["agent", "computer", "assign", "research", "--own"])
            refused = runner.invoke(app, ["agent", "computer", "assign", "research", "--own", "--none"])
        assert result.exit_code == 0, result.output
        assert m.call_args.args[0] == "/api/v1/agents/ag_1"
        assert m.call_args.kwargs["json"] == {"computer": "own"}
        assert "Research works on computer c1." in result.output
        assert refused.exit_code == 2


class TestUpdatePlace:
    def test_place_options_send_only_what_was_given(self):
        listed = _resp(200, {"data": [_AGENT_ROW], "has_more": False, "next_cursor": None})
        with (
            patch("cli.commands.agent.api_get", return_value=listed),
            patch("cli.commands.agent.api_put", return_value=_resp(200, _AGENT_ROW)) as m,
        ):
            placed = runner.invoke(
                app,
                [
                    "agent",
                    "update",
                    "research",
                    "--unit",
                    " Finance / Treasury ",
                    "--backup",
                    "u_2",
                    "--leads-unit",
                    "Desk",
                ],
            )
            assert placed.exit_code == 0, placed.output
            assert m.call_args.args[0] == "/api/v1/agents/ag_1"
            assert m.call_args.kwargs["json"] == {
                "unit_path": ["Finance", "Treasury"],
                "backup_user_id": "u_2",
                "leads_unit": "Desk",
            }
            moved = runner.invoke(app, ["agent", "update", "research", "--parent-agent", "Lead", "--clear-backup"])
            assert moved.exit_code == 0, moved.output
            assert m.call_args.kwargs["json"] == {"parent_agent_id": "Lead", "backup_user_id": None}
            cleared = runner.invoke(app, ["agent", "update", "research", "--clear-parent-agent", "--clear-unit"])
            assert m.call_args.kwargs["json"] == {"parent_agent_id": None, "unit_path": None}
            assert cleared.exit_code == 0, cleared.output
            calls = m.call_count
            both = runner.invoke(app, ["agent", "update", "research", "--unit", "Finance", "--clear-unit"])
            empty = runner.invoke(app, ["agent", "update", "research", "--unit", " / "])
        assert (both.exit_code, empty.exit_code, m.call_count) == (2, 2, calls)
