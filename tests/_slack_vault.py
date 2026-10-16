from __future__ import annotations

from collections.abc import Callable, Iterator

import pytest
from cryptography.fernet import Fernet

from app.secrets_vault import _reset_ephemeral_key_for_tests
from services.slack_bot.secrets import SLACK_SECRET_NAMES
from src.repositories import system_secrets_repo


def _clear_slack_rows() -> None:
    for name in SLACK_SECRET_NAMES:
        system_secrets_repo().delete(name)


@pytest.fixture(name="slack_vault")
def slack_vault_fixture(monkeypatch: pytest.MonkeyPatch) -> Iterator[Callable[..., None]]:
    monkeypatch.setenv("AGNES_VAULT_KEY", Fernet.generate_key().decode())
    _reset_ephemeral_key_for_tests()

    def store(**values: str) -> None:
        _clear_slack_rows()
        for name, value in values.items():
            if value:
                system_secrets_repo().upsert(name, value)

    _clear_slack_rows()
    yield store
    _clear_slack_rows()
    _reset_ephemeral_key_for_tests()
