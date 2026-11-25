"""CLI tests for `agnes doctor` — the support-bundle command.

The command's contract: ALWAYS produce the artifact (one redacted Markdown
file), degrade loudly instead of partially — a missing server section is
replaced by an explicit reason, never silently omitted — and never let a
token value reach the output.
"""

import json
import re
from unittest.mock import MagicMock, patch

import pytest

from cli.main import app
from tests._cli import CliRunner

runner = CliRunner()

SENTINEL_TOKEN = "pat_SENTINEL_NEVER_IN_BUNDLE_123456"

SUPPORT_PAYLOAD = {
    "generated_at": "2026-08-23T10:00:00+00:00",
    "build": {
        "status": "ok",
        "version": "1.2.3",
        "package_version": "1.2.3",
        "channel": "stable",
        "image_tag": "stable",
        "commit_sha": "abc1234",
        "deployed_at": "2026-08-20T00:00:00+00:00",
    },
    "schema": {"status": "ok", "backend": "duckdb", "db_schema": "ok", "current": 1, "expected": 1},
    "retrieval": {
        "status": "warning",
        "mode": "lexical_only",
        "detail": "semantic scoring is INACTIVE",
    },
    "sync": {
        "status": "warning",
        "sources": {
            "keboola": {
                "tables": 2,
                "ok": 1,
                "errors": 1,
                "stale": 0,
                "never_synced": 0,
                "last_sync_max": "2026-08-23T01:00:00+00:00",
                "last_errors": [
                    {
                        "table_id": "events",
                        "error": "extract exploded",
                        "last_sync": "2026-08-22T01:00:00+00:00",
                    }
                ],
            }
        },
    },
    "disk": {
        "status": "ok",
        "data_dir": "/data",
        "total_bytes": 100_000_000_000,
        "used_bytes": 40_000_000_000,
        "free_bytes": 60_000_000_000,
        "system_db_bytes": 1_000_000,
        "analytics_db_bytes": 2_000_000,
    },
    "process": {"status": "ok", "state_backend": "duckdb", "roles": ["api"], "python": "3.12.0"},
    "support_mirror": {
        "status": "warning",
        "outbound_gap": [{"variable": "AGNES_SUPPORT_CUTOVER_AT", "why": "the ISO-8601 instant"}],
        "inbound_configured": True,
    },
    "secrets": {"ANTHROPIC_API_KEY": True, "SENDGRID_API_KEY": False},
}


def _mirror(**overrides):
    """A `support_mirror` section, one field at a time."""
    return {**SUPPORT_PAYLOAD["support_mirror"], **overrides}


def _payload_with_mirror(mirror):
    return {**SUPPORT_PAYLOAD, "support_mirror": mirror}


@pytest.fixture(autouse=True)
def tmp_env(tmp_path, monkeypatch):
    config_dir = tmp_path / "config"
    config_dir.mkdir()
    monkeypatch.setenv("AGNES_CONFIG_DIR", str(config_dir))
    monkeypatch.delenv("AGNES_TOKEN", raising=False)
    monkeypatch.delenv("AGNES_SESSION_ID", raising=False)
    monkeypatch.delenv("AGNES_LOCAL_DIR", raising=False)
    monkeypatch.chdir(tmp_path)
    (config_dir / "token.json").write_text(json.dumps({"access_token": SENTINEL_TOKEN, "email": "user@example.com"}))
    yield tmp_path


def _resp(status_code=200, json_data=None):
    r = MagicMock()
    r.status_code = status_code
    r.json.return_value = json_data if json_data is not None else {}
    r.text = json.dumps(json_data or {})
    return r


def _route(support_status=200):
    def side_effect(path, **kwargs):
        if path == "/api/health/detailed":
            return _resp(200, {"status": "healthy", "caller_role": "admin"})
        if path == "/api/admin/doctor/support":
            if support_status == 200:
                return _resp(200, SUPPORT_PAYLOAD)
            return _resp(support_status, {"detail": "Admin access required"})
        return _resp(404, {})

    return side_effect


def _route_with(payload):
    """`_route`, but serving a caller-supplied support payload."""

    def side_effect(path, **kwargs):
        if path == "/api/health/detailed":
            return _resp(200, {"status": "healthy", "caller_role": "admin"})
        if path == "/api/admin/doctor/support":
            return _resp(200, payload)
        return _resp(404, {})

    return side_effect


def _bundle_file(tmp_path):
    files = sorted(tmp_path.glob("agnes-doctor-*.md"))
    assert files, f"no bundle written in {tmp_path}: {list(tmp_path.iterdir())}"
    return files[-1]


class TestBundleFile:
    def test_writes_bundle_with_both_sections(self, tmp_env):
        with patch("cli.commands.doctor.api_get", side_effect=_route()):
            result = runner.invoke(app, ["doctor"])
        assert result.exit_code == 0, result.output
        content = _bundle_file(tmp_env).read_text()
        assert "## Client" in content
        assert "## Server" in content
        # Degradations must be loud in the rendered bundle too.
        assert "lexical_only" in content
        assert "extract exploded" in content
        # The command tells the user where the artifact landed.
        assert "agnes-doctor-" in result.output

    def test_output_flag_controls_destination(self, tmp_env):
        target = tmp_env / "bundle.md"
        with patch("cli.commands.doctor.api_get", side_effect=_route()):
            result = runner.invoke(app, ["doctor", "--output", str(target)])
        assert result.exit_code == 0, result.output
        assert target.exists()

    def test_json_mode_prints_structured_bundle(self, tmp_env):
        with patch("cli.commands.doctor.api_get", side_effect=_route()):
            result = runner.invoke(app, ["doctor", "--json"])
        assert result.exit_code == 0, result.output
        data = json.loads(result.output)
        assert "client" in data and "server" in data
        assert data["server"]["retrieval"]["mode"] == "lexical_only"
        # JSON mode prints; it must not also litter the cwd with a file.
        assert not list(tmp_env.glob("agnes-doctor-*.md"))


class TestDegradedServerSection:
    def test_non_admin_gets_explicit_reason_not_silence(self, tmp_env):
        with patch("cli.commands.doctor.api_get", side_effect=_route(support_status=403)):
            result = runner.invoke(app, ["doctor"])
        assert result.exit_code == 0, result.output
        content = _bundle_file(tmp_env).read_text()
        assert "## Server" in content
        assert "admin" in content.lower()

    def test_unreachable_server_still_writes_client_section(self, tmp_env):
        with patch(
            "cli.commands.doctor.api_get",
            side_effect=ConnectionError("connection refused"),
        ):
            result = runner.invoke(app, ["doctor"])
        assert result.exit_code == 0, result.output
        content = _bundle_file(tmp_env).read_text()
        assert "## Client" in content
        assert "unavailable" in content.lower()
        assert "connection refused" in content

    def test_missing_token_is_reported_not_fatal(self, tmp_env):
        (tmp_env / "config" / "token.json").unlink()
        with patch("cli.commands.doctor.api_get", side_effect=_route()):
            result = runner.invoke(app, ["doctor"])
        assert result.exit_code == 0, result.output
        content = _bundle_file(tmp_env).read_text()
        assert "not logged in" in content.lower()


def _chained_exception(depth):
    exc = None
    for i in range(depth):
        try:
            raise RuntimeError(f"layer {i}") from exc
        except RuntimeError as e:
            exc = e
    return exc


class TestRecentErrors:
    def test_a_long_last_entry_keeps_its_header_and_its_exception(self, tmp_env):
        from cli.client import _log_traceback

        _log_traceback(_chained_exception(2), context="GET /api/catalog")
        _log_traceback(_chained_exception(20), context="POST /api/query")
        assert len((tmp_env / "config" / "last-error.log").read_text().splitlines()) > 80
        with patch("cli.commands.doctor.api_get", side_effect=_route()):
            result = runner.invoke(app, ["doctor"])
        assert result.exit_code == 0, result.output
        content = _bundle_file(tmp_env).read_text()
        first = re.search(r"^=== \S+ GET /api/catalog ===$", content, re.M)
        last = re.search(r"^=== \S+ POST /api/query ===$", content, re.M)
        assert first and last and first.start() < last.start()
        assert "RuntimeError: layer 19" in content
        assert "POST /api/query" in result.output

    def test_a_headerless_prefix_is_kept_without_a_made_up_header(self, tmp_env):
        (tmp_env / "config" / "last-error.log").write_text(
            '  File "x.py", line 1, in f\nValueError: cut off\n\n=== 2026-11-24T17:00:00Z GET /api/pull ===\n'
            "Traceback (most recent call last):\nhttpx.ReadTimeout: The read operation timed out\n"
        )
        with patch("cli.commands.doctor.api_get", side_effect=_route()):
            result = runner.invoke(app, ["doctor", "--json"])
        assert result.exit_code == 0, result.output
        errors = json.loads(result.output)["client"]["recent_errors"]
        assert [(e["time"], e["context"]) for e in errors["entries"]] == [
            (None, None),
            ("2026-11-24T17:00:00Z", "GET /api/pull"),
        ]
        assert errors["entries"][0]["lines"][-1] == "ValueError: cut off"
        assert errors["entries"][1]["lines"][-1] == "httpx.ReadTimeout: The read operation timed out"


class TestRedaction:
    def test_token_value_never_reaches_the_bundle(self, tmp_env):
        (tmp_env / "config" / "last-error.log").write_text(
            f"Traceback ...\nAuthorization: Bearer {SENTINEL_TOKEN}\nGET /api/pull?token={SENTINEL_TOKEN} failed\n"
        )
        with patch("cli.commands.doctor.api_get", side_effect=_route()):
            result = runner.invoke(app, ["doctor"])
        assert result.exit_code == 0, result.output
        content = _bundle_file(tmp_env).read_text()
        assert SENTINEL_TOKEN not in content
        assert "<redacted>" in content
        # The error-log tail itself is still there — only secrets go.
        assert "Traceback" in content

    def test_credentials_in_a_connection_url_are_scrubbed(self, tmp_env):
        """A connector's own error text is the sneakiest way a secret travels.

        Upstream failures routinely quote the connection URL, which carries
        the password in the userinfo position — a shape none of the
        header/query-param patterns match. The bundle exists to be pasted
        into a support channel, so this has to be caught.
        """
        from cli.commands.doctor import _scrub

        scrubbed = _scrub("connection failed: postgres://agnes:s3cr3tpw@10.0.0.1:5432/db", ())
        assert "s3cr3tpw" not in scrubbed
        # The rest of the URL must survive — it is the diagnostic content.
        assert "10.0.0.1:5432" in scrubbed
        assert "agnes" in scrubbed

    def test_server_side_sync_errors_are_scrubbed_before_rendering(self, tmp_env):
        payload = json.loads(json.dumps(SUPPORT_PAYLOAD))
        payload["sync"]["sources"]["keboola"]["last_errors"][0]["error"] = (
            "snowflake://svc:Passw0rd123@acct.snowflakecomputing.com refused"
        )

        def route(path, **kwargs):
            if path == "/api/health/detailed":
                return _resp(200, {"status": "healthy", "caller_role": "admin"})
            if path == "/api/admin/doctor/support":
                return _resp(200, payload)
            return _resp(404, {})

        with patch("cli.commands.doctor.api_get", side_effect=route):
            result = runner.invoke(app, ["doctor"])
        assert result.exit_code == 0, result.output
        content = _bundle_file(tmp_env).read_text()
        assert "Passw0rd123" not in content
        assert "acct.snowflakecomputing.com" in content

    def test_json_mode_is_scrubbed_too(self, tmp_env):
        (tmp_env / "config" / "last-error.log").write_text(f"Bearer {SENTINEL_TOKEN}\n")
        with patch("cli.commands.doctor.api_get", side_effect=_route()):
            result = runner.invoke(app, ["doctor", "--json"])
        assert result.exit_code == 0, result.output
        assert SENTINEL_TOKEN not in result.output

    def test_the_section_an_issue_report_attaches_is_scrubbed_and_bounded(self, tmp_env):
        from cli.commands.issue import _doctor_client_section

        long_entry = "".join(f"  frame {i} {'x' * 280}\n" for i in range(40))
        (tmp_env / "config" / "last-error.log").write_text(
            "".join(f"=== 2026-11-24T17:00:0{n}Z GET /api/old{n} ===\n{long_entry}" for n in range(4))
            + f"=== 2026-11-24T17:00:09Z GET /api/pull ===\n{long_entry}Authorization: Bearer {SENTINEL_TOKEN}\n"
        )
        with patch("cli.commands.doctor.api_get", side_effect=_route()):
            section = _doctor_client_section()
        assert SENTINEL_TOKEN not in json.dumps(section)
        entries = section["recent_errors"]["entries"]
        assert entries[-1]["context"] == "GET /api/pull"
        assert len(json.dumps(section).encode()) < 32 * 1024


class TestBundleFilename:
    def test_default_name_is_timestamped(self, tmp_env):
        with patch("cli.commands.doctor.api_get", side_effect=_route()):
            runner.invoke(app, ["doctor"])
        name = _bundle_file(tmp_env).name
        assert re.fullmatch(r"agnes-doctor-\d{8}-\d{6}Z\.md", name), name


class TestSupportMirrorSection:
    """`agnes doctor` renders the mirror's state, in the same three verdicts
    the new-instance doctor grades.

    The bundle is what an operator attaches to a ticket, and on the instance
    in #2655 it structurally could not show the broken thing. A half-set
    mirror is the state worth reading there: reports are accepted, none of
    them leaves, and nothing else in the file says so.
    """

    def _render(self, tmp_path, mirror):
        with patch("cli.commands.doctor.api_get", side_effect=_route_with(_payload_with_mirror(mirror))):
            result = runner.invoke(app, ["doctor"])
        assert result.exit_code == 0, result.output
        return _bundle_file(tmp_path).read_text()

    def test_a_half_configured_mirror_is_a_warning_that_names_the_variable(self, tmp_env):
        text = self._render(tmp_env, _mirror())
        assert "### Support mirror (issue reports out of this instance)" in text
        assert "[WARN] outbound: PART configured" in text
        assert "AGNES_SUPPORT_CUTOVER_AT: the ISO-8601 instant" in text

    def test_a_working_mirror_is_ok_and_lists_nothing(self, tmp_env):
        text = self._render(tmp_env, _mirror(status="ok", outbound_gap=[]))
        assert "[OK] outbound: configured" in text
        assert "AGNES_SUPPORT_CUTOVER_AT" not in text

    def test_an_instance_that_mirrors_nowhere_says_so_without_listing_three_variables(self, tmp_env):
        """The common case. Naming all three there is three lines of nothing
        in every bundle from every instance that never wanted the feature."""
        text = self._render(
            tmp_env,
            _mirror(
                status="info",
                outbound_gap=[{"variable": "AGNES_SUPPORT_INTAKE_URL", "why": "the https endpoint"}],
            ),
        )
        assert "[INFO] outbound: not configured" in text
        assert "AGNES_SUPPORT_INTAKE_URL" not in text

    def test_the_inbound_half_is_reported_separately(self, tmp_env):
        assert "[OK] inbound: changes are accepted" in self._render(tmp_env, _mirror())
        assert "[INFO] inbound: changes are not accepted" in self._render(tmp_env, _mirror(inbound_configured=False))

    def test_where_each_secret_resolves_from_is_rendered(self, tmp_env):
        sources = {"AGNES_SUPPORT_INTAKE_SECRET": "vault", "AGNES_SUPPORT_PUSH_SECRET": "env"}
        out = self._render(tmp_env, _mirror(secret_sources=sources))
        assert "secrets: AGNES_SUPPORT_INTAKE_SECRET from vault, AGNES_SUPPORT_PUSH_SECRET from env" in out

    def test_a_server_without_secret_sources_renders_no_sources_line(self, tmp_env):
        assert "secrets: AGNES_SUPPORT" not in self._render(tmp_env, _mirror())

    def test_an_unrecognized_verdict_renders_rather_than_crashing(self, tmp_env):
        """A newer server could grade a state this CLI has no wording for.
        The bundle must still be produced - that is the whole contract."""
        text = self._render(tmp_env, _mirror(status="degraded"))
        assert "outbound: unknown state" in text

    def test_a_crashed_section_says_so_instead_of_rendering_a_blank_verdict(self, tmp_env):
        text = self._render(tmp_env, {"status": "error", "detail": "section crashed: boom"})
        assert "unavailable: section crashed: boom" in text

    def test_a_server_too_old_to_have_the_section_is_not_reported_as_a_crash(self, tmp_env):
        """`agnes doctor` can point at any server, and a version skew is not
        an exception — an operator sent after a server-side traceback that
        never happened is the same misdirection this section exists to end."""
        payload = {k: v for k, v in SUPPORT_PAYLOAD.items() if k != "support_mirror"}
        with patch("cli.commands.doctor.api_get", side_effect=_route_with(payload)):
            result = runner.invoke(app, ["doctor"])
        assert result.exit_code == 0, result.output
        text = _bundle_file(tmp_env).read_text()
        assert "not reported by this server" in text
        assert "crashed" not in text


class TestLocalChatSandboxesSection:
    def _render(self, tmp_path, section):
        payload = {**SUPPORT_PAYLOAD, "kai_sandboxes": section}
        with patch("cli.commands.doctor.api_get", side_effect=_route_with(payload)):
            result = runner.invoke(app, ["doctor"])
        assert result.exit_code == 0, result.output
        return _bundle_file(tmp_path).read_text()

    def test_counts_and_limit_are_listed_with_the_server_verdict(self, tmp_env):
        text = self._render(tmp_env, {"status": "warning", "running": 3, "paused": 17, "max_total": 20})
        assert "### Local chat sandboxes" in text
        assert "[WARN] 3 running, 17 paused, 0 stopped (limit 20)" in text

    def test_a_disabled_limit_is_named(self, tmp_env):
        text = self._render(tmp_env, {"status": "ok", "running": 1, "paused": 2, "max_total": 0})
        assert "[OK] 1 running, 2 paused, 0 stopped (limit none)" in text

    def test_stopped_sandboxes_are_listed(self, tmp_env):
        text = self._render(tmp_env, {"status": "ok", "running": 1, "paused": 2, "stopped": 9, "max_total": 20})
        assert "[OK] 1 running, 2 paused, 9 stopped (limit 20)" in text

    def test_a_gateway_that_is_not_there_says_why(self, tmp_env):
        text = self._render(tmp_env, {"status": "info", "detail": "the local sandbox gateway is not configured"})
        assert "the local sandbox gateway is not configured" in text

    def test_a_server_without_the_section_prints_no_heading(self, tmp_env):
        with patch("cli.commands.doctor.api_get", side_effect=_route_with(SUPPORT_PAYLOAD)):
            result = runner.invoke(app, ["doctor"])
        assert result.exit_code == 0, result.output
        assert "Local chat sandboxes" not in _bundle_file(tmp_env).read_text()


class TestTelemetrySection:
    def test_section_shows_state_endpoint_and_token_presence_without_token(self, tmp_env, monkeypatch):
        config_dir = tmp_env / "config"
        monkeypatch.setenv("HOME", str(tmp_env))
        monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_env / "claude"))
        monkeypatch.setenv("CODEX_HOME", str(tmp_env / "codex"))
        (config_dir / "config.yaml").write_text("server: https://a.example.com\ntelemetry_enabled: true\n")
        (config_dir / "telemetry.json").write_text(
            json.dumps(
                {
                    "token": "TELEMETRY_SECRET_VALUE",
                    "name": "telemetry laptop",
                    "server": "https://a.example.com",
                    "minted_at": "2026-10-04T00:00:00Z",
                }
            )
        )
        with patch("cli.client.api_get", side_effect=_route()):
            result = runner.invoke(app, ["doctor"])
        assert result.exit_code == 0, result.output
        text = _bundle_file(tmp_env).read_text()
        assert "telemetry: enabled, endpoint https://a.example.com/api/otlp, token stored" in text
        assert "telemetry laptop" in text
        assert "2026-10-04T00:00:00Z" in text
        assert "telemetry/claude-code:" in text
        assert "TELEMETRY_SECRET_VALUE" not in text
        assert SENTINEL_TOKEN not in text

    def test_no_server_configured_has_no_localhost_fallback(self, tmp_env, monkeypatch):
        config_dir = tmp_env / "config"
        monkeypatch.setenv("HOME", str(tmp_env))
        monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_env / "claude"))
        monkeypatch.setenv("CODEX_HOME", str(tmp_env / "codex"))
        monkeypatch.delenv("AGNES_SERVER", raising=False)
        (config_dir / "config.yaml").write_text("telemetry_enabled: true\n")
        with patch("cli.client.api_get", side_effect=_route()):
            result = runner.invoke(app, ["doctor", "--json"])
        assert result.exit_code == 0, result.output
        text = result.output
        assert "no server configured" in text
        assert "localhost:8000/api/otlp" not in text

    def test_the_telemetry_token_is_scrubbed_wherever_it_lands(self, tmp_env, monkeypatch):
        config_dir = tmp_env / "config"
        monkeypatch.setenv("HOME", str(tmp_env))
        monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_env / "claude"))
        monkeypatch.setenv("CODEX_HOME", str(tmp_env / "codex"))
        (config_dir / "config.yaml").write_text("server: https://a.example.com\ntelemetry_enabled: true\n")
        (config_dir / "telemetry.json").write_text(
            json.dumps(
                {
                    "token": "opaque-telemetry-value-9",
                    "name": "device opaque-telemetry-value-9",
                    "server": "https://a.example.com",
                    "minted_at": "2026-10-04T00:00:00Z",
                }
            )
        )
        with patch("cli.client.api_get", side_effect=_route()):
            result = runner.invoke(app, ["doctor"])
        assert result.exit_code == 0, result.output
        assert "opaque-telemetry-value-9" not in _bundle_file(tmp_env).read_text()
