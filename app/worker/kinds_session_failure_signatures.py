from __future__ import annotations

from dataclasses import replace
from datetime import datetime
from typing import Any
from urllib.parse import urlsplit

from app.instance_config import get_public_url, get_session_analysis_config
from src.repositories import RequiresPostgresBackend, export_watermarks_repo, session_facets_repo
from src.session_analysis.deterministic import failure_signatures

JOB_KIND = "session-failure-signatures-backfill"
WATERMARK_NAME = "session_failure_signatures_backfill:chat"
RECOMPUTE_WATERMARK_NAME = "session_failure_signatures_recompute:chat"
DEFAULT_LIMIT = 1000
MAX_LIMIT = 20000
_BATCH = 100


def _limit(payload: dict) -> int:
    raw = payload.get("limit", DEFAULT_LIMIT)
    if isinstance(raw, bool) or not isinstance(raw, int):
        return DEFAULT_LIMIT
    return max(1, min(raw, MAX_LIMIT))


def _kept_no_output(conv: dict) -> bool:
    calls = [call for call in conv.get("tool_calls_json") or [] if isinstance(call, dict)]
    return bool(calls) and all(call.get("output") is None for call in calls)


def run(payload: dict) -> dict[str, Any]:
    cfg = get_session_analysis_config()
    if cfg is None:
        return {"status": "skipped", "reason": "disabled"}
    if "chat" not in cfg["corpora"]:
        return {"status": "skipped", "reason": "chat_corpus_excluded"}
    try:
        facets = session_facets_repo()
        watermarks = export_watermarks_repo()
    except RequiresPostgresBackend:
        return {"status": "skipped", "reason": "requires_postgres_backend"}

    from app.worker.kinds_session_facets import _chat_records, record_from_conversation

    host = urlsplit(get_public_url()).hostname
    limit = _limit(payload)
    recompute = payload.get("recompute") is True
    ledger = RECOMPUTE_WATERMARK_NAME if recompute else WATERMARK_NAME
    counts = {
        "checked": 0,
        "with_codes": 0,
        "without_tool_output": 0,
        "changed_since_extraction": 0,
        "conversation_gone": 0,
    }
    after: tuple[datetime, str] | None = watermarks.get(ledger)
    seen = 0
    while seen < limit:
        rows = facets.rows_without_failure_signatures("chat", after, min(_BATCH, limit - seen), filled=recompute)
        if not rows:
            break
        convs = {str(conv.get("thread_id") or ""): conv for conv in _chat_records([row["thread_id"] for row in rows])}
        for row in rows:
            conv = convs.get(row["thread_id"])
            if conv is None:
                counts["conversation_gone"] += 1
                continue
            record = record_from_conversation(conv)
            if record.conversation_end != row["conversation_end"]:
                counts["changed_since_extraction"] += 1
                continue
            if host:
                record = replace(record, public_host=host)
            found = failure_signatures(record)
            written = facets.set_failure_signatures(
                "chat",
                row["thread_id"],
                {code: list(tools) for code, tools in found.items()},
                conversation_end=row["conversation_end"],
                replace=recompute,
            )
            if not written:
                counts["changed_since_extraction"] += 1
                continue
            counts["checked"] += 1
            counts["with_codes"] += bool(found)
            counts["without_tool_output"] += _kept_no_output(conv)
        seen += len(rows)
        after = (rows[-1]["extracted_at"], rows[-1]["thread_id"])
        current = watermarks.get(ledger)
        if current is None or after > current:
            watermarks.set(ledger, after[0], after[1])
    return {
        "status": "ok",
        "mode": "recompute" if recompute else "fill",
        "chat": counts,
        "analyst": "not_backfilled",
        "coverage": facets.failure_signature_coverage(),
    }
