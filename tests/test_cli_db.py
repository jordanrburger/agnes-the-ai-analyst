"""CLI smoke tests for `agnes admin db ...`.

Covers `state`, `migrate`, `job`, and `cancel` subcommands.
"""
from __future__ import annotations


import pytest
from unittest.mock import MagicMock, patch
from tests._cli import CliRunner

from cli.main import app

runner = CliRunner()


def _resp(status_code: int = 200, json_data: dict | None = None, text: str = ""):
    r = MagicMock()
    r.status_code = status_code
    r.json.return_value = json_data if json_data is not None else {}
    r.text = text
    return r


@pytest.fixture(autouse=True)
def tmp_config(tmp_path, monkeypatch):
    monkeypatch.setenv("AGNES_CONFIG_DIR", str(tmp_path / "config"))
    (tmp_path / "config").mkdir()
    yield tmp_path


class TestDbState:

    def test_db_state_text(self):
        payload = {
            "backend": "side_car",
            "url_redacted": "postgresql://agnes:****@postgres:5432/agnes",
            "allowed_transitions": ["cloud"],
            "current_job_id": None,
        }
        with patch("cli.commands.db.api_get", return_value=_resp(200, payload)):
            result = runner.invoke(app, ["admin", "db", "state"])
        assert result.exit_code == 0, result.output
        assert "side_car" in result.output
        assert "postgresql://agnes:****@postgres:5432/agnes" in result.output
        assert "cloud" in result.output


class TestDbMigrate:

    def test_db_migrate_cloud_with_url(self):
        """migrate cloud with --cloud-url --detach --yes succeeds without prompting."""
        payload = {"job_id": "cloud-1", "status": "running"}
        with patch(
            "cli.commands.db.api_post",
            return_value=_resp(202, payload),
        ) as mock_post:
            result = runner.invoke(
                app,
                [
                    "admin", "db", "migrate", "cloud",
                    "--cloud-url", "postgresql://test",
                    "--detach", "--yes",
                ],
            )
        assert result.exit_code == 0, result.output
        assert "cloud-1" in result.output
        # Verify cloud_url was forwarded in the JSON body.
        _, kwargs = mock_post.call_args
        body = kwargs.get("json") or {}
        assert body.get("target") == "cloud"
        assert body.get("cloud_url") == "postgresql://test"


class TestDbMigrateConfirmGate:
    """Phase 6.1 — --yes / -y confirmation gate on `db migrate`."""

    _post_payload = {"job_id": "test-job-abc", "status": "pending"}
    _get_payload = {
        "job_id": "test-job-abc",
        "status": "success",
        "current_step": "flip_backend",
        "progress_pct": 100,
    }

    def _patches(self):
        """Return a dict of patch context managers for api_post and api_get."""
        return {
            "post": patch(
                "cli.commands.db.api_post",
                return_value=_resp(202, self._post_payload),
            ),
            "get": patch(
                "cli.commands.db.api_get",
                return_value=_resp(200, self._get_payload),
            ),
        }

    def test_refuses_without_yes_in_noninteractive_shell(self):
        """CLI MUST refuse a destructive migrate when stdin is not a TTY
        and --yes/-y wasn't passed.  Prevents fat-finger or accidental CI runs."""
        with (
            self._patches()["post"],
            self._patches()["get"],
            patch("cli.commands.db.sys") as mock_sys,
        ):
            mock_sys.stdin.isatty.return_value = False
            result = runner.invoke(app, ["admin", "db", "migrate", "side_car"])
        assert result.exit_code == 2, result.output
        assert "--yes" in result.output

    def test_json_without_yes_refuses(self):
        """MED-1: --json alone does NOT bypass the confirmation gate.
        CI/cron callers must pass --yes explicitly; --json is output format,
        not operator intent."""
        with (
            self._patches()["post"],
            self._patches()["get"],
            patch("cli.commands.db.sys") as mock_sys,
        ):
            mock_sys.stdin.isatty.return_value = False
            result = runner.invoke(
                app, ["admin", "db", "migrate", "side_car", "--json"]
            )
        assert result.exit_code != 0, result.output
        assert "--yes" in result.output
