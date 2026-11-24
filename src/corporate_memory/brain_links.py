from __future__ import annotations

import logging
from collections.abc import Sequence

from src.session_analysis.brain_use import BrainDefinition, looked_up, memory_definitions, select
from src.session_analysis.record import ConversationRecord

logger = logging.getLogger(__name__)

SWITCH = "brain_use_metric"


def brain_use_on() -> bool:
    from app.switches import switch_value

    return bool(switch_value(SWITCH))


def _memory_rows(records: Sequence[ConversationRecord]) -> dict[tuple[str, str], list[dict]]:
    from src.corporate_memory.scope import MemoryReader
    from src.repositories import memory_item_usage_repo

    keys = [(r.source, r.thread_id) for r in records if r.thread_id]
    if not keys:
        return {}
    try:
        return memory_item_usage_repo().definitions_by_conversation(keys, reader=MemoryReader.organisation())
    except Exception:
        logger.warning("brain use: memory usage could not be read; judging lookups only", exc_info=True)
        return {}


def definitions_for(records: Sequence[ConversationRecord]) -> dict[str, tuple[BrainDefinition, ...]] | None:
    if not brain_use_on():
        return None
    memory = _memory_rows(records)
    linked: dict[str, tuple[BrainDefinition, ...]] = {}
    for record in records:
        rows = memory.get((record.source, record.thread_id), [])
        kinds = {str(row["id"]): set(row["kinds"]) for row in rows}
        linked[record.thread_id] = select([*looked_up(record), *memory_definitions(record, rows, kinds)])
    return linked


def definitions_for_record(record: ConversationRecord) -> tuple[BrainDefinition, ...] | None:
    linked = definitions_for([record])
    return None if linked is None else linked.get(record.thread_id, ())
