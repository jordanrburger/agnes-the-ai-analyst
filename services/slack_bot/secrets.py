from __future__ import annotations

import logging
from typing import Optional

logger = logging.getLogger(__name__)

SLACK_SECRET_NAMES = (
    "SLACK_BOT_TOKEN",
    "SLACK_APP_TOKEN",
    "SLACK_SIGNING_SECRET",
)

SLACK_SECRETS_CHANGED_CHANNEL = "slack-secrets-changed"


def announce_slack_secrets_changed(name: str = "") -> None:
    try:
        from app.coordination.factory import coordination

        coordination().publish(SLACK_SECRETS_CHANGED_CHANNEL, name)
    except Exception:
        logger.warning("could not announce a Slack secret change; Socket Mode keeps its current tokens")


def read_slack_secret(name: str) -> Optional[str]:
    if name not in SLACK_SECRET_NAMES:
        raise ValueError(f"{name!r} is not a Slack secret name")
    from src.repositories import system_secrets_repo

    repo = system_secrets_repo()
    value = repo.get(name)
    if value is None and repo.has(name):
        raise RuntimeError(f"vault row {name} exists but cannot be decrypted")
    return value


def slack_secret(name: str) -> Optional[str]:
    if name not in SLACK_SECRET_NAMES:
        raise ValueError(f"{name!r} is not a Slack secret name")
    try:
        return read_slack_secret(name)
    except Exception:
        logger.warning("vault lookup for %s failed; treating as unset", name)
        return None
