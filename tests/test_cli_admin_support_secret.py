"""`agnes admin support-secret status|set|clear`.

The value is never an argv option: it comes from a hidden prompt, the rule
the other secret-writing CLI commands follow (`agnes admin sso set-secret`,
`agnes admin connection secret`).
"""

from unittest.mock import MagicMock, patch

import pytest
from typer.testing import CliRunner

from cli.main import app

runner = CliRunner()
_API = "/api/admin/support-secrets"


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


def test_set_reads_the_value_from_a_hidden_prompt():
    body = {"name": "AGNES_SUPPORT_PUSH_SECRET", "active": True, "source": "vault", "detail": "the next request uses it"}
    with patch("cli.commands.admin_support.api_put", return_value=_resp(200, body)) as put:
        result = runner.invoke(
            app, ["admin", "support-secret", "set", "AGNES_SUPPORT_PUSH_SECRET"], input="v" * 40 + "\n"
        )
    assert result.exit_code == 0, result.output
    put.assert_called_once_with(f"{_API}/AGNES_SUPPORT_PUSH_SECRET", json={"value": "v" * 40})
    assert "v" * 40 not in result.output


def test_set_under_an_env_override_says_the_value_is_not_active():
    body = {"name": "AGNES_SUPPORT_PUSH_SECRET", "active": False, "source": "env", "detail": "env_override: ..."}
    with patch("cli.commands.admin_support.api_put", return_value=_resp(200, body)):
        result = runner.invoke(
            app, ["admin", "support-secret", "set", "AGNES_SUPPORT_PUSH_SECRET"], input="v" * 40 + "\n"
        )
    assert result.exit_code == 0, result.output
    assert "NOT active" in result.output


def test_set_has_no_value_option():
    result = runner.invoke(app, ["admin", "support-secret", "set", "AGNES_SUPPORT_PUSH_SECRET", "--value", "x"])
    assert result.exit_code != 0


def test_a_server_refusal_is_shown_and_exits_nonzero():
    detail = "secret_too_short: AGNES_SUPPORT_PUSH_SECRET must be at least 32 characters"
    with patch("cli.commands.admin_support.api_put", return_value=_resp(400, {"detail": detail})):
        result = runner.invoke(app, ["admin", "support-secret", "set", "AGNES_SUPPORT_PUSH_SECRET"], input="short\n")
    assert result.exit_code == 1
    assert "secret_too_short" in result.output


def test_clear_requires_confirmation_or_yes():
    with patch("cli.commands.admin_support.api_delete", return_value=_resp(204)) as delete:
        aborted = runner.invoke(app, ["admin", "support-secret", "clear", "AGNES_SUPPORT_INTAKE_SECRET"], input="n\n")
        assert aborted.exit_code != 0
        delete.assert_not_called()
        result = runner.invoke(app, ["admin", "support-secret", "clear", "AGNES_SUPPORT_INTAKE_SECRET", "--yes"])
    assert result.exit_code == 0, result.output
    delete.assert_called_once_with(f"{_API}/AGNES_SUPPORT_INTAKE_SECRET")


def test_status_prints_the_source_and_flags_an_unusable_env_value():
    body = {
        "secrets": [
            {"name": "AGNES_SUPPORT_INTAKE_SECRET", "source": "vault", "has_value": True, "usable": True},
            {"name": "AGNES_SUPPORT_PUSH_SECRET", "source": "env", "has_value": True, "usable": False},
        ],
        "min_length": 32,
    }
    with patch("cli.commands.admin_support.api_get", return_value=_resp(200, body)):
        result = runner.invoke(app, ["admin", "support-secret", "status"])
    assert result.exit_code == 0, result.output
    assert "AGNES_SUPPORT_INTAKE_SECRET: vault" in result.output
    assert "AGNES_SUPPORT_PUSH_SECRET: env" in result.output
    assert "too short" in result.output


def test_status_names_the_vault_key_for_an_unusable_vault_row():
    body = {"secrets": [{"name": "AGNES_SUPPORT_PUSH_SECRET", "source": "vault", "has_value": True, "usable": False}]}
    with patch("cli.commands.admin_support.api_get", return_value=_resp(200, body)):
        result = runner.invoke(app, ["admin", "support-secret", "status"])
    assert result.exit_code == 0, result.output
    assert "AGNES_VAULT_KEY" in result.output


def test_status_json_passes_the_body_through():
    body = {"secrets": [], "min_length": 32}
    with patch("cli.commands.admin_support.api_get", return_value=_resp(200, body)):
        result = runner.invoke(app, ["admin", "support-secret", "status", "--json"])
    assert result.exit_code == 0
    assert '"min_length": 32' in result.output
