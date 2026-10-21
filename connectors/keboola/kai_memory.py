from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Optional

from connectors.keboola.metastore_client import MetastoreApiError, MetastoreClient

logger = logging.getLogger(__name__)

KAI_MEMORY_TYPE = "kai-memory"
MAX_NOTE_CHARS = 4000

_APPROVED = "approved"
_NO_ID = "<no id>"
_KNOWN_STATUSES = frozenset({"pending", "approved", "rejected"})


@dataclass(frozen=True)
class KaiNote:
    uuid: str
    content: str
    created_by: str | None
    project_id: int | None
    last_updated: datetime | None


@dataclass(frozen=True)
class KaiRead:
    notes: tuple[KaiNote, ...]
    unreadable_ids: tuple[str, ...]
    schema_missing: bool
    listed: int


def read_approved_notes(client: MetastoreClient) -> KaiRead:
    try:
        items = client.list_items(KAI_MEMORY_TYPE)
    except MetastoreApiError as exc:
        if exc.status == 404:
            return KaiRead((), (), True, 0)
        raise
    if not isinstance(items, list):
        raise MetastoreApiError("kai-memory list returned a non-list data field", status=200)
    notes: list[KaiNote] = []
    unreadable: list[str] = []
    listed = 0
    for item in items:
        uuid = item.get("id") if isinstance(item, dict) else None
        if not isinstance(uuid, str) or not uuid:
            logger.warning("kai-memory list entry has no usable id")
            unreadable.append(_NO_ID)
            continue
        listed += 1
        attributes = item.get("attributes")
        failing = _failing_field(attributes)
        if failing is not None:
            logger.warning("kai-memory object %r is unreadable: invalid %s", uuid, failing)
            unreadable.append(uuid)
            continue
        if attributes["status"] != _APPROVED:
            continue
        if not attributes["content"].strip():
            logger.warning("kai-memory object %r is unreadable: blank content", uuid)
            unreadable.append(uuid)
            continue
        if len(attributes["content"]) > MAX_NOTE_CHARS:
            logger.warning("kai-memory object %r is unreadable: content over %d characters", uuid, MAX_NOTE_CHARS)
            unreadable.append(uuid)
            continue
        meta = item.get("meta")
        meta = meta if isinstance(meta, dict) else {}
        notes.append(
            KaiNote(
                uuid=uuid,
                content=attributes["content"],
                created_by=attributes.get("createdBy"),
                project_id=_project_id(meta.get("projectId")),
                last_updated=_parse_timestamp(meta.get("lastUpdated"), uuid),
            )
        )
    return KaiRead(tuple(notes), tuple(unreadable), False, listed)


def _failing_field(attributes: Any) -> Optional[str]:
    if not isinstance(attributes, dict):
        return "attributes"
    content = attributes.get("content")
    if not isinstance(content, str):
        return "content"
    if attributes.get("status") not in _KNOWN_STATUSES:
        return "status"
    if not isinstance(attributes.get("chatId"), str):
        return "chatId"
    created_by = attributes.get("createdBy")
    if created_by is not None and not isinstance(created_by, str):
        return "createdBy"
    return None


def _project_id(value: Any) -> int | None:
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    return None


def _parse_timestamp(value: Any, uuid: str) -> datetime | None:
    if value is None:
        return None
    if not isinstance(value, str):
        logger.info("kai-memory object %r has a non-string lastUpdated", uuid)
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        logger.info("kai-memory object %r has an unparseable lastUpdated", uuid)
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed
