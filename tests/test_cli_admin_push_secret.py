from __future__ import annotations

from unittest.mock import patch

import pytest

from cli.main import app
from tests._cli import CliRunner

runner = CliRunner()


@pytest.fixture(autouse=True)
def tmp_config(tmp_path, monkeypatch):
    monkeypatch.setenv("AGNES_CONFIG_DIR", str(tmp_path / "config"))
    (tmp_path / "config").mkdir()


def test_set_without_value_stdin_exits_nonzero_and_sends_nothing():
    with patch("cli.commands.admin_push.api_put") as put:
        result = runner.invoke(
            app, ["admin", "push-secret", "set", "production"], input="-----BEGIN PRIVATE KEY-----\n"
        )
    assert result.exit_code != 0
    put.assert_not_called()
    assert "--value-stdin < /path/to/apns-key.p8" in result.output
