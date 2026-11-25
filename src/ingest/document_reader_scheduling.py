from __future__ import annotations

import json
import logging
from datetime import UTC, datetime

from src.ingest.document_source_config import DOCUMENT_SOURCE_CONFIGS, available_document_source_types
from src.ingest.managed_document_sync import connection_binding, reader_secret_name
from src.repositories import (
    document_reader_access_repo,
    jobs_repo,
    source_connections_repo,
    system_secrets_repo,
    use_pg,
)
from src.scheduler import is_table_due

logger = logging.getLogger(__name__)


def run_due_document_readers(now: datetime | None = None) -> dict[str, int]:
    counts = {"enqueued": 0, "already_queued": 0, "failed": 0}
    allowed = set(available_document_source_types()) if use_pg() else set()
    if not allowed:
        return counts
    clock = now or datetime.now(UTC)
    access = document_reader_access_repo()
    for reader in access.scheduled_readers():
        connection_id, user_id = reader["connection_id"], reader["user_id"]
        try:
            connection = source_connections_repo().get(connection_id)
            if not connection or connection["source_type"] not in allowed:
                continue
            kind = connection["source_type"]
            raw = connection["config"]
            config = DOCUMENT_SOURCE_CONFIGS[kind].model_validate(raw)
            schedule = config.schedule.strip()
            last = reader["last_attempt_at"]
            if not schedule or not is_table_due(
                schedule, last.isoformat() if isinstance(last, datetime) else last, now=clock
            ):
                continue
            if (
                config.collection_id != reader["collection_id"]
                or access.reservation_for(config.collection_id) != connection_id
            ):
                continue
            secret = system_secrets_repo().get(reader_secret_name(connection_id, user_id))
            if not secret:
                continue
            envelope = json.loads(secret)
            if not isinstance(envelope, dict) or envelope.get("binding") != connection_binding(kind, raw):
                continue
            job = jobs_repo().enqueue(
                "document-reader-refresh",
                {"connection_id": connection_id, "user_id": user_id},
                idempotency_key=f"document-reader-refresh:{connection_id}/{user_id}",
            )
            if not job:
                counts["failed"] += 1
            elif job.get("deduped"):
                counts["already_queued"] += 1
            else:
                counts["enqueued"] += 1
        except Exception:
            logger.warning("Document reader schedule failed for connection %s and user %s", connection_id, user_id)
            counts["failed"] += 1
    return counts
