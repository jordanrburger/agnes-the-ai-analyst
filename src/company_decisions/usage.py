from __future__ import annotations

import logging
from collections.abc import Sequence

logger = logging.getLogger(__name__)


def _record(decision_ids: Sequence[str], *, kind: str, user_id: str | None, source: str, thread_id: str) -> int:
    ids = list(dict.fromkeys(str(decision_id) for decision_id in decision_ids))
    if user_id is None or not ids:
        return 0
    try:
        from src.repositories import company_decision_usage_repo

        return company_decision_usage_repo().record(
            source=source, thread_id=thread_id, decision_ids=ids, kind=kind, user_id=user_id
        )
    except Exception:
        logger.exception("company decision usage: could not record %s decisions for %s/%s", kind, source, thread_id)
        return 0


def record_delivered(decision_ids: Sequence[str], *, user_id: str | None, source: str, thread_id: str = "") -> int:
    from src.repositories.company_decision_usage_pg import DELIVERED

    return _record(decision_ids, kind=DELIVERED, user_id=user_id, source=source, thread_id=thread_id)


def record_retrieved(decision_ids: Sequence[str], *, user_id: str | None, source: str, thread_id: str = "") -> int:
    from src.repositories.company_decision_usage_pg import RETRIEVED

    return _record(decision_ids, kind=RETRIEVED, user_id=user_id, source=source, thread_id=thread_id)
