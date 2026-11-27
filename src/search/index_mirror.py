from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

logger = logging.getLogger(__name__)


def mirror_safely(conn: Any, what: str, action: Callable[[], None]) -> None:
    try:
        with conn.begin_nested():
            action()
    except Exception:
        logger.exception("the search index mirror of %s could not be updated", what)


def builtin_fingerprints() -> list[tuple[str, str, int]]:
    from src.artifacts.search_models import builtin_config_for
    from src.ingest.embeddings import BUILTIN_MODELS

    found = []
    for key, (_, dimensions) in BUILTIN_MODELS.items():
        config = builtin_config_for(key)
        if config is not None and not config.revision:
            found.append((key, config.fingerprint, dimensions))
    return found
