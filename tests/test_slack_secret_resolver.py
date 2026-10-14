from __future__ import annotations

import pytest

from services.slack_bot.secrets import SLACK_SECRET_NAMES, slack_secret
from tests._slack_vault import slack_vault_fixture  # noqa: F401


def test_environment_is_never_read(monkeypatch, slack_vault):
    monkeypatch.setenv("SLACK_BOT_TOKEN", "xoxb-from-env")
    slack_vault()
    assert slack_secret("SLACK_BOT_TOKEN") is None


def test_vault_value_is_used(monkeypatch, slack_vault):
    monkeypatch.setenv("SLACK_APP_TOKEN", "xapp-from-env")
    slack_vault(SLACK_APP_TOKEN="xapp-from-vault")
    assert slack_secret("SLACK_APP_TOKEN") == "xapp-from-vault"


def test_non_allow_listed_name_raises(monkeypatch):
    with pytest.raises(ValueError):
        slack_secret("DATABASE_URL")


def test_vault_failure_is_swallowed(monkeypatch):
    def _boom():
        raise RuntimeError("db down")

    monkeypatch.setattr("src.repositories.system_secrets_repo", _boom)
    assert slack_secret("SLACK_BOT_TOKEN") is None


def test_allow_list_contents():
    assert SLACK_SECRET_NAMES == (
        "SLACK_BOT_TOKEN",
        "SLACK_APP_TOKEN",
        "SLACK_SIGNING_SECRET",
    )
