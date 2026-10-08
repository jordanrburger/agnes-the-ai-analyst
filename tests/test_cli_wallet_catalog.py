from __future__ import annotations

import json
import re
from datetime import UTC, datetime, timedelta
from unittest.mock import MagicMock, patch

import pytest

from cli.main import app
from tests._cli import CliRunner

runner = CliRunner()

_SERVER = "https://agnes.example.com"
_SERVICE = {
    "resource": "https://weather.example/now",
    "description": "Weather now",
    "method": "GET",
    "price_usd": "0.002",
    "pay_to": "0xabc",
    "network": "eip155:84532",
    "scheme": "exact",
}


@pytest.fixture(autouse=True)
def _config(tmp_path, monkeypatch):
    monkeypatch.setenv("AGNES_CONFIG_DIR", str(tmp_path / "config"))
    (tmp_path / "config").mkdir()
    monkeypatch.setenv("AGNES_SERVER", _SERVER)


def _resp(status_code=200, json_data=None):
    r = MagicMock()
    r.status_code = status_code
    r.json.return_value = json_data if json_data is not None else {}
    r.text = ""
    return r


def _discovered(services, *, synced_at, stale=None, interval=None):
    body = {"network": "eip155:84532", "services": services, "catalog_synced_at": synced_at}
    if stale is not None:
        body["catalog_stale"] = stale
    if interval is not None:
        body["catalog_refresh_interval_seconds"] = interval
    return body


def _hours_ago(hours: int) -> str:
    return (datetime.now(UTC) - timedelta(hours=hours)).isoformat()


def _discover(body, *args):
    with patch("cli.commands.wallet.api_get", return_value=_resp(200, body)):
        return runner.invoke(app, ["wallet", "discover", "weather", *args])


class TestDiscover:
    def test_first_line_names_the_instance(self):
        result = _discover(_discovered([_SERVICE], synced_at=_hours_ago(0), stale=False, interval=3600))
        assert result.exit_code == 0, result.output
        first = result.stdout.splitlines()[0]
        assert first.startswith(f"Searched {_SERVER}")
        assert "catalog snapshot on eip155:84532" in first
        assert result.stderr == ""

    def test_stale_non_empty_result_warns_on_stderr(self):
        result = _discover(_discovered([_SERVICE], synced_at=_hours_ago(5), stale=True, interval=7200))
        assert result.exit_code == 0, result.output
        assert "warning: the catalog snapshot is 5h old (refreshes every 2h)" in result.stderr
        assert "agnes admin wallet catalog status" in result.stderr
        assert "warning" not in result.stdout

    def test_stale_empty_result_warns_too(self):
        result = _discover(_discovered([], synced_at=_hours_ago(4), stale=True, interval=3600))
        assert result.exit_code == 0, result.output
        assert "No services found" in result.stdout
        assert "4h old (refreshes every 1h)" in result.stderr

    def test_an_old_server_body_gets_no_warning_and_no_error(self):
        result = _discover(_discovered([_SERVICE], synced_at=_hours_ago(50)))
        assert result.exit_code == 0, result.output
        assert result.stderr == ""
        assert result.stdout.rstrip().endswith("source: server")

    def test_json_stays_the_verbatim_body(self):
        body = _discovered([_SERVICE], synced_at=_hours_ago(5), stale=True, interval=3600)
        result = _discover(body, "--json")
        assert result.exit_code == 0, result.output
        assert json.loads(result.stdout) == body


_STATUS = {
    "wallet_enabled": True,
    "last_success_at": "2026-10-08T10:00:00+00:00",
    "last_failure_at": "2026-10-08T11:00:00+00:00",
    "last_error": "catalog answered 502",
    "item_count": 1234,
    "stale": False,
    "refresh_interval_seconds": 3600,
}


class TestAdminCatalog:
    def test_status_prints_every_field_and_its_origin(self):
        with patch("cli.commands.admin_wallet.api_get", return_value=_resp(200, _STATUS)) as get:
            result = runner.invoke(app, ["admin", "wallet", "catalog", "status"])
        assert result.exit_code == 0, result.output
        assert get.call_args.args[0] == "/api/admin/wallet/catalog"
        out = result.stdout
        for text in ("2026-10-08T10:00:00+00:00", "catalog answered 502", "1234", "every 1h"):
            assert text in out
        assert out.rstrip().endswith("source: server")

    def test_status_json_is_verbatim(self):
        with patch("cli.commands.admin_wallet.api_get", return_value=_resp(200, _STATUS)):
            result = runner.invoke(app, ["admin", "wallet", "catalog", "status", "--json"])
        assert json.loads(result.stdout) == _STATUS

    def test_status_before_the_first_sync(self):
        body = {**_STATUS, "last_success_at": None, "last_failure_at": None, "last_error": None, "item_count": 0}
        body["stale"] = True
        with patch("cli.commands.admin_wallet.api_get", return_value=_resp(200, body)):
            result = runner.invoke(app, ["admin", "wallet", "catalog", "status"])
        assert result.exit_code == 0, result.output
        assert "never" in result.stdout
        assert "stale" in result.stdout.lower()

    def test_refresh_prints_the_job(self):
        with patch(
            "cli.commands.admin_wallet.api_post", return_value=_resp(202, {"job_id": "j1", "deduped": False})
        ) as post:
            result = runner.invoke(app, ["admin", "wallet", "catalog", "refresh"])
        assert result.exit_code == 0, result.output
        assert post.call_args.args[0] == "/api/admin/wallet/catalog/refreshes"
        assert "j1" in result.stdout
        assert "agnes admin wallet catalog status" in result.stdout

    def test_refresh_says_already_queued_when_deduped(self):
        with patch("cli.commands.admin_wallet.api_post", return_value=_resp(202, {"job_id": "j1", "deduped": True})):
            result = runner.invoke(app, ["admin", "wallet", "catalog", "refresh"])
        assert "already queued" in result.stdout

    def test_refresh_json(self):
        with patch("cli.commands.admin_wallet.api_post", return_value=_resp(202, {"job_id": "j1", "deduped": True})):
            result = runner.invoke(app, ["admin", "wallet", "catalog", "refresh", "--json"])
        assert json.loads(result.stdout) == {"job_id": "j1", "deduped": True}

    def test_refresh_error_exits_1(self):
        with patch(
            "cli.commands.admin_wallet.api_post", return_value=_resp(409, {"detail": {"code": "wallet_disabled"}})
        ):
            result = runner.invoke(app, ["admin", "wallet", "catalog", "refresh"])
        assert result.exit_code == 1

    def test_help_says_server_only(self):
        for cmd in ("status", "refresh"):
            result = runner.invoke(app, ["admin", "wallet", "catalog", cmd, "--help"])
            assert "server" in re.sub(r"\s+", " ", result.output).lower()
