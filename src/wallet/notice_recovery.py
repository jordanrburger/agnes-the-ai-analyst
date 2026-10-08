from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger(__name__)


def resolve_recovered(repo: Any, kind: str, match: dict[str, Any], reason: str) -> int:
    try:
        return int(repo.resolve_notices_automatically(kind, match, reason))
    except Exception:
        logger.warning("wallet notice %s could not be resolved automatically", kind, exc_info=True)
        return 0


def sweep_recovered(repo: Any, *, access_low_balance_atomic: int | None = None) -> int:
    try:
        return int(repo.sweep_recovered_notices(access_low_balance_atomic=access_low_balance_atomic))
    except Exception:
        logger.warning("wallet notice recovery sweep failed", exc_info=True)
        return 0
