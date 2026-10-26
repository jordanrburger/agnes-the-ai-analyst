"""A session-only endpoint refusing a PAT must say what to do instead.

`/api/v1/agents` management routes require interactive owner auth by design
(`app/api/agents_admin.py` module docstring — a PAT must never be able to
mint another PAT or re-scope an agent). But `agnes agent list/show/...`
authenticate with the PAT `agnes auth login` stores, so those subcommands
can never succeed, and the CLI printed the server's sentence verbatim:

    HTTP 403: This endpoint requires an interactive session, not a PAT

which reads like a bug in the CLI rather than a deliberate boundary, and
names no way forward. The renderer appends one.
"""

from unittest.mock import patch


def _render(body, status=403):
    from cli.error_render import render_error

    with patch("cli.config.get_server_url", return_value="https://agnes.example"):
        return render_error(status, body)


class TestSessionOnlyHint:
    def test_pat_refusal_gains_an_actionable_hint(self):
        out = _render({"detail": "This endpoint requires an interactive session, not a PAT"})
        # The server's own sentence survives — it is the accurate diagnosis.
        assert "requires an interactive session" in out
        # ...and now carries somewhere to go.
        assert "https://agnes.example/agents" in out

    def test_service_token_refusal_gains_the_same_hint(self):
        out = _render({"detail": "This endpoint requires an interactive session, not a service token"})
        assert "https://agnes.example/agents" in out

    def test_unrelated_403_is_unchanged(self):
        out = _render({"detail": "Not authorized"})
        assert out == "HTTP 403: Not authorized"

    def test_unrelated_string_body_is_unchanged(self):
        assert _render("plain text", status=500) == "HTTP 500: plain text"

    def test_typed_dict_errors_still_render_as_before(self):
        out = _render({"detail": {"code": "budget_exhausted", "hint": "raise the cap"}}, status=429)
        assert out.startswith("Error: budget_exhausted (HTTP 429)")

    def test_hint_survives_an_unreachable_server_url(self):
        """The renderer runs on the error path — it must not raise there."""
        from cli.error_render import render_error

        with patch("cli.config.get_server_url", side_effect=OSError("no config")):
            out = render_error(403, {"detail": "This endpoint requires an interactive session, not a PAT"})
        assert "requires an interactive session" in out


class TestCredentialRefusalCodes:
    def _render(self, code, message="m", web_path=None):
        from cli.error_render import render_error

        body = {"detail": {"code": code, "message": message}}
        with patch("cli.config.get_server_url", return_value="https://agnes.example"):
            return render_error(403, body, web_path=web_path)

    def test_stack_surface_prints_remedy_with_instance_link(self):
        out = self._render("stack_surface_credential", "needs full-surface")
        assert "needs full-surface" in out
        assert "https://agnes.example/settings/api" in out
        assert "agnes auth import-token" in out

    def test_agent_pat_never_suggests_a_stronger_token(self):
        out = self._render("agent_pat_not_allowed", "Agent tokens cannot do this.", web_path="/agents")
        assert "import-token" not in out
        assert "https://agnes.example/agents" in out

    def test_interactive_session_required_points_to_web_ui(self):
        out = self._render("interactive_session_required", "no PAT")
        assert "web UI" in out and "import-token" not in out

    def test_interactive_session_required_links_instance_root_by_default(self):
        out = self._render("interactive_session_required", "no PAT")
        assert "https://agnes.example" in out and "/agents" not in out

    def test_agent_commands_pass_the_agents_web_path(self):
        out = self._render("interactive_session_required", "no PAT", web_path="/agents")
        assert "https://agnes.example/agents" in out

    def test_error_detail_uses_the_same_text(self):
        from unittest.mock import MagicMock

        from cli.client import error_detail

        resp = MagicMock(status_code=403, text="")
        resp.json.return_value = {"detail": {"code": "stack_surface_credential", "message": "msg"}}
        with patch("cli.config.get_server_url", return_value="https://agnes.example"):
            assert "agnes auth import-token" in error_detail(resp)


class TestStructuredSessionRefusal:
    def test_structured_refusal_renders_message_code_and_web_hint(self):
        out = _render(
            {
                "detail": {
                    "code": "interactive_session_required",
                    "message": "This endpoint requires an interactive session, not a PAT. Use the web UI.",
                }
            }
        )
        assert "requires an interactive session" in out
        assert "interactive_session_required" in out
        assert "https://agnes.example" in out

    def test_agent_and_sandbox_refusals_never_point_at_a_stronger_token(self):
        for code in ("agent_pat_not_allowed", "sandbox_credential_not_allowed", "restricted_principal_not_allowed"):
            out = _render({"detail": {"code": code, "message": "Ask the person to do it in the web UI."}})
            assert "import-token" not in out
            assert "full-surface" not in out
