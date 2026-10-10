from __future__ import annotations

import json
import logging
from collections.abc import Callable
from typing import Any

from app.instance_config import get_memory_config
from src.corporate_memory.explicit_capture import prepare_statement
from src.corporate_memory.withdrawal import withdraw_evidence
from src.repositories import use_pg

logger = logging.getLogger(__name__)

KEBOOLA_ADAPTER = "keboola_metastore"


def kai_connection_id(source: dict) -> str | None:
    if (source.get("adapter") or "").strip() != KEBOOLA_ADAPTER:
        return None
    config = source.get("config")
    if isinstance(config, str):
        try:
            config = json.loads(config)
        except ValueError:
            return None
    if not isinstance(config, dict) or config.get("legacy_credentials"):
        return None
    connection_id = config.get("connection_id")
    return connection_id if isinstance(connection_id, str) and connection_id else None


def _result(status: str) -> dict[str, Any]:
    return {
        "status": status,
        "approved": 0,
        "created": 0,
        "changed": 0,
        "unchanged": 0,
        "withdrawn": 0,
        "restored": 0,
        "retire_proposals": 0,
        "update_proposals": 0,
        "recheck_items": 0,
        "unreadable_ids": [],
        "schema_missing": False,
    }


def _metastore_client(stack_url: str, token: str) -> Any:
    from connectors.keboola.metastore_client import MetastoreClient

    return MetastoreClient(url=stack_url, token=token)


def _credentials(connection_id: str) -> tuple[str, str] | None:
    from connectors.keboola.semantic_layer import resolve_semantic_source_credentials

    try:
        return resolve_semantic_source_credentials({"connection_id": connection_id})
    except Exception as exc:  # noqa: BLE001
        logger.info("kai memory: connection %s has no usable Keboola credentials: %s", connection_id, exc)
        return None


def _enqueue() -> bool:
    from app.worker.kinds_corporate_memory import enqueue_direct_improvement

    return enqueue_direct_improvement()


def sync_kai_memory(connection_id: str, *, client_factory: Callable[[str, str], Any] | None = None) -> dict[str, Any]:
    if get_memory_config() is None or not use_pg():
        return _result("absent")
    credentials = _credentials(connection_id)
    if credentials is None:
        return _result("absent")

    from connectors.keboola.kai_memory import read_approved_notes
    from src.repositories import improvement_proposals_repo, memory_signals_repo
    from src.repositories.memory_signals_pg import KAI_MEMORY_SOURCE

    result = _result("ok")
    try:
        read = read_approved_notes((client_factory or _metastore_client)(*credentials))
    except Exception as exc:  # noqa: BLE001
        logger.warning("kai memory: reading connection %s failed: %s", connection_id, exc)
        return {**_result("error"), "error": str(exc)}

    signals = memory_signals_repo()
    result["approved"] = len(read.notes)
    result["unreadable_ids"] = list(read.unreadable_ids)
    result["schema_missing"] = read.schema_missing
    previously_withdrawn = signals.withdrawn_external_ids(source=KAI_MEMORY_SOURCE, source_ref=connection_id)
    for note in read.notes:
        prepared = prepare_statement(note.content)
        outcome = signals.upsert_external(
            source=KAI_MEMORY_SOURCE,
            source_ref=connection_id,
            external_id=note.uuid,
            statement=prepared.statement,
            subject=prepared.subject,
            pii_findings=prepared.pii_findings,
            conversation_end=note.last_updated,
            approved_upstream=True,
        )
        result[outcome] += 1
        if outcome == "changed" and note.uuid in previously_withdrawn:
            improvement_proposals_repo().restore_evidence(
                source=KAI_MEMORY_SOURCE, thread_id=f"{connection_id}/{note.uuid}"
            )
            result["restored"] += 1

    if read.notes:
        gone = signals.external_ids(source=KAI_MEMORY_SOURCE, source_ref=connection_id) - {
            note.uuid for note in read.notes
        }
        withdrawn = signals.withdraw_external(source=KAI_MEMORY_SOURCE, source_ref=connection_id, external_ids=gone)
        result["withdrawn"] = len(withdrawn)
        if withdrawn:
            outcome = withdraw_evidence(withdrawn)
            result["retire_proposals"] = len(outcome["retire_proposals"])
            result["update_proposals"] = len(outcome["update_proposals"])
            result["recheck_items"] = len(outcome["recheck_items"])

    if result["created"] + result["changed"] > 0:
        _enqueue()
    return result
