from __future__ import annotations

from dataclasses import replace
from datetime import datetime
from typing import Any
from urllib.parse import urlsplit

from app.instance_config import (
    get_public_url,
    get_session_analysis_config,
    get_session_analysis_failure_issues_config,
)
from src.repositories import RequiresPostgresBackend, export_watermarks_repo, session_facets_repo
from src.session_analysis.deterministic import failure_signatures

JOB_KIND = "session-failure-signatures-backfill"
WATERMARK_NAME = "session_failure_signatures_backfill:chat"
DEFAULT_LIMIT = 1000
MAX_LIMIT = 20000
_BATCH = 100


def _limit(payload: dict) -> int:
    raw = payload.get("limit", DEFAULT_LIMIT)
    if isinstance(raw, bool) or not isinstance(raw, int):
        return DEFAULT_LIMIT
    return max(1, min(raw, MAX_LIMIT))


def run(payload: dict) -> dict[str, Any]:
    cfg = get_session_analysis_config()
    if cfg is None or get_session_analysis_failure_issues_config() is None:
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
    counts = {
        "checked": 0,
        "with_codes": 0,
        "without_tool_output": 0,
        "changed_since_extraction": 0,
        "conversation_gone": 0,
    }
    after: tuple[datetime, str] | None = watermarks.get(WATERMARK_NAME)
    seen = 0
    while seen < limit:
        rows = facets.rows_without_failure_signatures("chat", after, min(_BATCH, limit - seen))
        if not rows:
            break
        records = {
            str(conv.get("thread_id") or ""): record_from_conversation(conv)
            for conv in _chat_records([row["thread_id"] for row in rows])
        }
        for row in rows:
            record = records.get(row["thread_id"])
            if record is None:
                counts["conversation_gone"] += 1
                continue
            if record.conversation_end != row["conversation_end"]:
                counts["changed_since_extraction"] += 1
                continue
            if host:
                record = replace(record, public_host=host)
            found = failure_signatures(record)
            facets.set_failure_signatures(
                "chat", row["thread_id"], {code: list(tools) for code, tools in found.items()}
            )
            counts["checked"] += 1
            counts["with_codes"] += bool(found)
            counts["without_tool_output"] += bool(record.tool_results) and not any(
                r.output for r in record.tool_results
            )
        seen += len(rows)
        after = (rows[-1]["extracted_at"], rows[-1]["thread_id"])
        watermarks.set(WATERMARK_NAME, after[0], after[1])
    return {
        "status": "ok",
        "chat": counts,
        "analyst": "not_backfilled",
        "coverage": facets.failure_signature_coverage(),
    }
