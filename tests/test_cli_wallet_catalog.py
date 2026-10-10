from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

from cli.main import app
from tests._cli import CliRunner

runner = CliRunner()

_SERVER = "https://agnes.example.com"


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
