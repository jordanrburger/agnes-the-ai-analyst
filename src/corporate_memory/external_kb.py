from __future__ import annotations

from src.corporate_memory.scope import MemoryReader

import json
import logging
from collections.abc import Callable
from typing import Any

from app.instance_config import get_memory_config
from src.corporate_memory.explicit_capture import prepare_statement
from src.corporate_memory.withdrawal import withdraw_evidence
from src.repositories import use_pg
from src.repositories.improvement_proposals_pg import normalise_statement

logger = logging.getLogger(__name__)

KEBOOLA_ADAPTER = "keboola_metastore"
SUPERSEDED_NOTE = "the Kai note was read again; its evidence is restored"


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
        "returned": 0,
        "restored": 0,
        "superseded": 0,
        "retire_proposals": 0,
        "update_proposals": 0,
        "recheck_items": 0,
        "rechecks_requested": 0,
        "unreadable_ids": [],
        "schema_missing": False,
    }


def _metastore_client(stack_url: str, token: str) -> Any:
    from connectors.keboola.metastore_client import MetastoreClient

    return MetastoreClient(url=stack_url, token=token)


class _Absent(Exception):
    pass


def _credentials(connection_id: str) -> tuple[str, str]:
    from connectors.keboola.semantic_layer import semantic_source_credentials

    try:
        return semantic_source_credentials({"connection_id": connection_id})
    except (RuntimeError, ValueError) as exc:
        logger.info("kai memory: connection %s is not a usable Keboola connection: %s", connection_id, exc)
        raise _Absent from exc


def _enqueue() -> bool:
    from app.worker.kinds_corporate_memory import enqueue_direct_improvement

    return enqueue_direct_improvement()


def _error(connection_id: str, exc: Exception) -> dict[str, Any]:
    from connectors.keboola.metastore_client import MetastoreApiError

    message = str(exc) if isinstance(exc, MetastoreApiError) else type(exc).__name__
    logger.warning("kai memory: reading connection %s failed: %s", connection_id, message)
    return {**_result("error"), "error": message}


def _supersede(source: str, thread_id: str, statement: str) -> int:
    from src.corporate_memory.improvement_agent import IMPROVEMENT_AGENT_ACTOR
    from src.corporate_memory.review import ReviewError, decide
    from src.repositories import improvement_proposals_repo

    closed = 0
    for proposal_id in improvement_proposals_repo().open_withdrawal_proposals(
        source=source, thread_id=thread_id, created_by=IMPROVEMENT_AGENT_ACTOR, statement=statement, reader=MemoryReader.organisation()):
        try:
            decide(proposal_id, decision="reject", actor_id=None, note=SUPERSEDED_NOTE)
        except ReviewError as exc:
            logger.info("kai memory: could not close superseded proposal %s: %s", proposal_id, exc.code)
            continue
        closed += 1
    return closed


def _withdraw(signals: Any, source: str, connection_id: str, gone: set[str], result: dict[str, Any]) -> None:
    newly = signals.withdraw_external(source=source, source_ref=connection_id, external_ids=gone)
    result["withdrawn"] = len(newly)
    still = signals.withdrawn_external(source=source, source_ref=connection_id, reader=MemoryReader.organisation())
    pending = list({row["id"]: row for row in (*newly, *still)}.values())
    if not pending:
        return
    _count(result, withdraw_evidence(pending))


def _count(result: dict[str, Any], outcome: dict[str, Any]) -> None:
    result["retire_proposals"] += len(outcome["retire_proposals"])
    result["update_proposals"] += len(outcome["update_proposals"])
    result["recheck_items"] += len(outcome["recheck_items"])
    result["rechecks_requested"] += int((outcome.get("rechecks") or {}).get("count") or 0)


def _withdraw_old_text(
    signals: Any, source: str, connection_id: str, external_id: str, statement: str, result: dict[str, Any]
) -> None:
    stored = signals.get_external(source=source, source_ref=connection_id, external_id=external_id, reader=MemoryReader.organisation())
    if stored is None or stored["withdrawn_at"] is not None:
        return
    if normalise_statement(stored["statement"]) == normalise_statement(statement):
        return
    _count(result, withdraw_evidence([stored], changed=True))


def sync_kai_memory(connection_id: str, *, client_factory: Callable[[str, str], Any] | None = None) -> dict[str, Any]:
    if get_memory_config() is None or not use_pg():
        return _result("absent")
    try:
        credentials = _credentials(connection_id)
    except _Absent:
        return _result("absent")
    except Exception as exc:  # noqa: BLE001
        return _error(connection_id, exc)

    from connectors.keboola.kai_memory import read_approved_notes
    from src.repositories import improvement_proposals_repo, memory_signals_repo
    from src.repositories.memory_signals_pg import KAI_MEMORY_SOURCE, external_thread_id

    try:
        read = read_approved_notes((client_factory or _metastore_client)(*credentials))
    except Exception as exc:  # noqa: BLE001
        return _error(connection_id, exc)

    result = _result("ok")
    signals = memory_signals_repo()
    proposals = improvement_proposals_repo()
    result["approved"] = len(read.notes)
    result["unreadable_ids"] = list(read.unreadable_ids)
    result["schema_missing"] = read.schema_missing
    previously_withdrawn = {
        row["external_id"] for row in signals.withdrawn_external(source=KAI_MEMORY_SOURCE, source_ref=connection_id, reader=MemoryReader.organisation())
    }
    for note in read.notes:
        prepared = prepare_statement(note.content)
        _withdraw_old_text(signals, KAI_MEMORY_SOURCE, connection_id, note.uuid, prepared.statement, result)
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
        if outcome == "restored" or (outcome == "changed" and note.uuid in previously_withdrawn):
            result["returned"] += 1
        if outcome != "restored":
            result[outcome] += 1
        if outcome not in ("restored", "changed"):
            continue
        thread_id = external_thread_id(connection_id, note.uuid)
        if proposals.restore_evidence(source=KAI_MEMORY_SOURCE, thread_id=thread_id, statement=prepared.statement):
            result["restored"] += 1
        result["superseded"] += _supersede(KAI_MEMORY_SOURCE, thread_id, prepared.statement)

    if read.listed > 0:
        gone = (
            signals.external_ids(source=KAI_MEMORY_SOURCE, source_ref=connection_id, reader=MemoryReader.organisation())
            - {note.uuid for note in read.notes}
            - set(read.unreadable_ids)
        )
        _withdraw(signals, KAI_MEMORY_SOURCE, connection_id, gone, result)

    if result["created"] + result["changed"] > 0:
        _enqueue()
    return result
