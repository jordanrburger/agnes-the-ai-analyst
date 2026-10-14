from __future__ import annotations

import logging
from typing import Optional

logger = logging.getLogger(__name__)

SLACK_SECRET_NAMES = (
    "SLACK_BOT_TOKEN",
    "SLACK_APP_TOKEN",
    "SLACK_SIGNING_SECRET",
)


def slack_secret(name: str) -> Optional[str]:
    if name not in SLACK_SECRET_NAMES:
        raise ValueError(f"{name!r} is not a Slack secret name")
    try:
        from src.repositories import system_secrets_repo

        return system_secrets_repo().get(name)
    except Exception:
        logger.warning("vault lookup for %s failed; treating as unset", name)
        return None
