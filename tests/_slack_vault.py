from __future__ import annotations

import pytest

import src.repositories as repositories
from services.slack_bot.secrets import SLACK_SECRET_NAMES


def stub_slack_vault(monkeypatch: pytest.MonkeyPatch, **values: str) -> None:
    real_factory = repositories.system_secrets_repo

    class _SlackVault:
        def get(self, name: str) -> str | None:
            if name in SLACK_SECRET_NAMES:
                return values.get(name)
            return real_factory().get(name)

        def __getattr__(self, attr: str):
            return getattr(real_factory(), attr)

    monkeypatch.setattr(repositories, "system_secrets_repo", lambda: _SlackVault())
