from __future__ import annotations

import hashlib
import json
import logging
import re
from collections.abc import Callable, Sequence
from typing import TYPE_CHECKING, Any, NamedTuple

from connectors.sharepoint.facts_quotes import fact_identity, merged_fact
from connectors.sharepoint.facts_retry import failed_identities
from connectors.sharepoint.facts_table_reask import (
    DEFAULT_MAX_PER_DOCUMENT,
    DEFAULT_MAX_PER_RUN,
    ReaskBudget,
    TableReask,
    table_shape,
)

if TYPE_CHECKING:
    from connectors.sharepoint.facts_extraction import _DocResult, _Report, _Work

logger = logging.getLogger(__name__)

DEFAULT_TABLE_PART_ROWS = 50
DEFAULT_TABLE_PART_CHARS = 10_000
LEAD_CHARS = 1_500
_SEPARATOR_RE = re.compile(r"^\s*\|?\s*:?-+:?\s*(\|\s*:?-+:?\s*)*\|?\s*$")
EMPTY_PART_NOTE = (
    "\n\nYour earlier reply for this table part stated no fact from any of its table rows. Every row of the "
    "table above is data: read each row and emit the NODES and EDGES it states, each quoting the row or its "
    "cell verbatim. Emit the NODES and EDGES streams now."
)

Failures = list[tuple[dict, str]]
PendingRetry = tuple["_Work", list[dict], list[dict], list[tuple["_Work", Failures]], int]


class TablePart(NamedTuple):
    position: int
    total: int
    custom_id: str
    cache_suffix: str
    limits: tuple[int, int]
    rows: tuple[str, ...] = ()
    other_text: str = ""
    empty: bool = False
    empty_pending: bool = False
    text: str = ""
    reask: TableReask | None = None
    reasked: bool = False
    reask_capped: bool = False


def _positive_setting(key: str, default: int) -> int:
    from app.instance_config import get_value

    raw = get_value("extraction", "facts", key, default=default)
    try:
        value = int(raw)
    except (TypeError, ValueError):
        logger.warning("facts extraction: extraction.facts.%s=%r is not an integer — using %d", key, raw, default)
        return default
    return max(1, value)


def resolve_limits() -> tuple[int, int] | None:
    from app.switches import switch_value

    if not switch_value("extraction_facts_table_parts"):
        return None
    return (
        _positive_setting("table_part_rows", DEFAULT_TABLE_PART_ROWS),
        _positive_setting("table_part_chars", DEFAULT_TABLE_PART_CHARS),
    )


def resolve_reask(models: Sequence[dict]) -> TableReask | None:
    from app.switches import switch_value

    if not switch_value("extraction_facts_table_reask"):
        return None
    return TableReask(
        shape=table_shape(models),
        budget=ReaskBudget(
            max_per_document=_positive_setting("table_reask_max_per_document", DEFAULT_MAX_PER_DOCUMENT),
            max_per_run=_positive_setting("table_reask_max_per_run", DEFAULT_MAX_PER_RUN),
        ),
    )


def _is_header(lines: Sequence[str], index: int) -> bool:
    return (
        index + 1 < len(lines) and lines[index].lstrip().startswith("|") and bool(_SEPARATOR_RE.match(lines[index + 1]))
    )


def split_table_parts(text: str, *, max_rows: int, max_chars: int) -> list[str]:
    lines = text.split("\n")
    parts: list[list[str]] = []
    current: list[str] = []
    index = 0
    while index < len(lines):
        if not _is_header(lines, index):
            current.append(lines[index])
            index += 1
            continue
        head = lines[index : index + 2]
        end = index + 2
        while end < len(lines) and (not lines[end].strip() or "|" in lines[end]) and not _is_header(lines, end):
            end += 1
        while end > index + 2 and not lines[end - 1].strip():
            end -= 1
        current.extend(head)
        rows = 0
        chars = 0
        for line in lines[index + 2 : end]:
            if line.strip() and rows and (rows >= max_rows or chars + len(line) > max_chars):
                parts.append(current)
                current = list(head)
                rows = 0
                chars = 0
            current.append(line)
            if line.strip():
                rows += 1
                chars += len(line) + 1
        index = end
    parts.append(current)
    if len(parts) == 1:
        return [text]
    texts = ["\n".join(part) for part in parts]
    lead = _leading_text(lines)
    if lead:
        texts[1:] = [f"{lead}\n\n{part_text}" for part_text in texts[1:]]
    return texts


def part_rows(text: str) -> tuple[tuple[str, ...], str]:
    lines = text.split("\n")
    headers = {index for index in range(len(lines)) if _is_header(lines, index)}
    rows: list[str] = []
    other: list[str] = []
    for index, line in enumerate(lines):
        is_row = line.lstrip().startswith("|") and index not in headers and index - 1 not in headers
        (rows if is_row else other).append(line.strip() if is_row else line)
    return tuple(rows), "\n".join(other)


def rows_yield_facts(part: TablePart, facts: Sequence[dict]) -> bool:
    for fact in facts:
        for entry in fact.get("evidence") or []:
            if not isinstance(entry, dict):
                continue
            core = str(entry.get("quote") or "").strip().strip("|").strip()
            if len(core) >= 2 and core not in part.other_text and any(core in row for row in part.rows):
                return True
    return False


def is_empty_part(work: _Work, nodes: Sequence[dict], edges: Sequence[dict]) -> bool:
    part = work.part
    return part is not None and part.total > 1 and bool(part.rows) and not rows_yield_facts(part, [*nodes, *edges])


def reask_of(work: _Work, nodes: Sequence[dict], edges: Sequence[dict]) -> tuple[bool, str] | None:
    part = work.part
    if part is None:
        return None
    if is_empty_part(work, nodes, edges):
        return True, EMPTY_PART_NOTE
    if part.reask is None or not part.rows:
        return None
    gap = part.reask.shortfall(part.text, nodes, edges)
    if gap is None:
        return None
    if not part.reask.budget.take(work.file_id):
        work.part = part._replace(reask_capped=True)
        return None
    work.part = part._replace(reasked=True)
    return False, gap.note()


def empty_pending_positions(work: _Work) -> list[int]:
    return [request.part.position for request in work.parts or () if request.part and request.part.empty_pending]


def empty_part_retry(work: _Work, note: str = EMPTY_PART_NOTE, *, empty: bool = True) -> _Work:
    from connectors.sharepoint.facts_extraction import _Work

    assert work.part is not None
    tag = "empty" if empty else "short"
    return _Work(
        file_id=work.file_id,
        doc_id=work.doc_id,
        collection_id=work.collection_id,
        filename=work.filename,
        path=work.path,
        sha256=work.sha256,
        mapping=work.mapping,
        chunk_texts=work.chunk_texts,
        user_message=work.user_message + note,
        tabular=work.tabular,
        sent_chars=work.sent_chars,
        part=work.part._replace(
            custom_id=work.part.custom_id + "_" + tag, cache_suffix=work.part.cache_suffix + f":{tag}-retry"
        ),
    )


def _mark_empty(work: _Work) -> None:
    part = work.part
    if part is None:
        return
    work.part = part._replace(empty=True)
    logger.warning(
        "facts extraction: document %s — table part %d of %d stated no fact from its %d rows, even after a retry",
        work.file_id,
        part.position + 1,
        part.total,
        len(part.rows),
    )


def empty_positions(work: _Work) -> list[int]:
    return [request.part.position for request in work.parts or () if request.part and request.part.empty]


def _leading_text(lines: Sequence[str]) -> str:
    kept: list[str] = []
    used = 0
    for index, line in enumerate(lines):
        if _is_header(lines, index):
            break
        if used + len(line) > LEAD_CHARS:
            if not kept:
                kept.append(line[:LEAD_CHARS])
            break
        kept.append(line)
        used += len(line) + 1
    return "\n".join(kept).strip()


def custom_id_of(work: _Work) -> str:
    return work.part.custom_id if work.part else work.file_id


def cache_suffix_of(work: _Work, *, retry: bool = False) -> str:
    if work.part is None or not work.part.cache_suffix:
        return "retry" if retry else ""
    return work.part.cache_suffix + (":retry" if retry else "")


def requests_of(work: _Work) -> list[_Work]:
    return work.parts or [work]


def messages_of(works: Sequence[_Work]) -> dict[str, str]:
    return {custom_id_of(request): request.user_message for work in works for request in requests_of(work)}


def _empty_reply_guarded(work: _Work) -> bool:
    from connectors.sharepoint import facts_empty_reply

    threshold = facts_empty_reply.min_chars()
    return threshold is not None and work.sent_chars >= threshold


def _one_part(work: _Work, text: str, limits: tuple[int, int], reask: TableReask) -> _Work:
    from connectors.sharepoint.facts_extraction import _Work

    rows, other = part_rows(text)
    work.parts = [
        _Work(
            file_id=work.file_id,
            doc_id=work.doc_id,
            collection_id=work.collection_id,
            filename=work.filename,
            path=work.path,
            sha256=work.sha256,
            mapping=work.mapping,
            chunk_texts=work.chunk_texts,
            user_message=work.user_message,
            tabular=work.tabular,
            sent_chars=work.sent_chars,
            overlap_chars=work.overlap_chars,
            part=TablePart(
                position=0,
                total=1,
                custom_id=f"{work.file_id}__p0",
                cache_suffix="",
                limits=limits,
                rows=rows,
                other_text=other,
                text=text,
                reask=reask,
            ),
        )
    ]
    return work


def document_work(
    *,
    file_id: str,
    doc_id: str,
    collection_id: str,
    filename: str | None,
    path: str | None,
    sha256: str,
    mapping: dict[str, Any],
    chunk_texts: list[str],
    text: str,
    tabular: bool,
    overlap_chars: int,
    limits: tuple[int, int] | None,
    reask: TableReask | None,
) -> _Work:
    from connectors.sharepoint.facts_extraction import _Work, build_user_message

    metadata = {"doc_id": doc_id, "name": filename, "path": path, "collection_id": collection_id}
    work = _Work(
        file_id=file_id,
        doc_id=doc_id,
        collection_id=collection_id,
        filename=filename,
        path=path,
        sha256=sha256,
        mapping=mapping,
        chunk_texts=chunk_texts,
        user_message=build_user_message(metadata, text),
        tabular=tabular,
        sent_chars=len(text),
        overlap_chars=overlap_chars,
    )
    return with_table_parts(work, text=text, metadata=metadata, limits=limits, reask=reask)


def with_table_parts(
    work: _Work,
    *,
    text: str,
    metadata: dict[str, Any],
    limits: tuple[int, int] | None,
    reask: TableReask | None = None,
) -> _Work:
    from connectors.sharepoint.facts_extraction import _Work, build_user_message

    if limits is None:
        return work
    texts = split_table_parts(text, max_rows=limits[0], max_chars=limits[1])
    if len(texts) < 2:
        if reask is not None and not _empty_reply_guarded(work) and reask.eligible(text):
            return _one_part(work, text, limits, reask)
        return work
    count = len(texts)
    split = [part_rows(part_text) for part_text in texts]
    work.parts = [
        _Work(
            file_id=work.file_id,
            doc_id=work.doc_id,
            collection_id=work.collection_id,
            filename=work.filename,
            path=work.path,
            sha256=work.sha256,
            mapping=work.mapping,
            chunk_texts=work.chunk_texts,
            user_message=build_user_message({**metadata, "part": f"{index + 1} of {count}"}, part_text),
            tabular=work.tabular,
            sent_chars=len(part_text),
            part=TablePart(
                position=index,
                total=count,
                custom_id=f"{work.file_id}__p{index}",
                cache_suffix=f"part:{index}/{count}:" + hashlib.sha256(part_text.encode("utf-8")).hexdigest(),
                limits=limits,
                rows=split[index][0],
                other_text=split[index][1],
                text=part_text if reask is not None else "",
                reask=reask,
            ),
        )
        for index, part_text in enumerate(texts)
    ]
    return work


def dedupe_facts(facts: Sequence[dict]) -> list[dict]:
    kept: dict[str, dict] = {}
    for fact in facts:
        key = fact_identity(fact)
        kept[key] = merged_fact(kept[key], fact) if key in kept else fact
    return list(kept.values())


def _exact_unique(facts: Sequence[dict]) -> list[dict]:
    position: dict[str, int] = {}
    kept: list[dict] = []
    for fact in facts:
        key = json.dumps([fact.get(k) for k in ("id", "src", "type", "dst", "attrs")], sort_keys=True, default=str)
        if key in position:
            kept[position[key]] = merged_fact(kept[position[key]], fact)
        else:
            position[key] = len(kept)
            kept.append(fact)
    return kept


def combine(work: _Work, facts: Sequence[dict]) -> list[dict]:
    if work.part is not None and work.part.total == 1:
        return _exact_unique(facts)
    parts = work.parts or ()
    single = parts[0].part if len(parts) == 1 else None
    if single is not None and single.total == 1:
        return _exact_unique(facts) if single.reasked else list(facts)
    return dedupe_facts(facts)


def _merged_result(work: _Work, results: Sequence[_DocResult], *, retried: bool = False) -> _DocResult:
    from connectors.sharepoint.facts_extraction import _DocResult

    return _DocResult(
        work=work,
        nodes=combine(work, [node for result in results for node in result.nodes]),
        edges=combine(work, [edge for result in results for edge in result.edges]),
        dropped=sum(result.dropped for result in results),
        retried=retried or any(result.retried for result in results),
        repaired=sum(result.repaired for result in results),
        parse_errors=sum(result.parse_errors for result in results),
        seconds=round(sum(result.seconds for result in results), 1),
        cache_hits=sum(result.cache_hits for result in results),
        evidence_doc_id_rewritten=sum(result.evidence_doc_id_rewritten for result in results),
    )


def _part_result(extract_one: Callable[..., _DocResult], extractor: Any, part: _Work, **kwargs: Any) -> _DocResult:
    result = extract_one(extractor, part, **kwargs)
    reask = None if kwargs.get("retry_mode") == "off" else reask_of(part, result.nodes, result.edges)
    if reask is None:
        return result
    empty, note = reask
    retry = extract_one(extractor, empty_part_retry(part, note, empty=empty), **kwargs)
    if empty and is_empty_part(part, retry.nodes, retry.edges):
        _mark_empty(part)
    return _merged_result(part, [result, retry], retried=True)


def extract_in_parts(extract_one: Callable[..., _DocResult], extractor: Any, work: _Work, **kwargs: Any) -> _DocResult:
    return _merged_result(work, [_part_result(extract_one, extractor, part, **kwargs) for part in requests_of(work)])


def render(report: _Report) -> dict[str, int]:
    return {
        "docs_in_parts": report.docs_in_parts,
        "document_parts": report.document_parts,
        "table_parts_empty": report.table_parts_empty,
        "table_parts_reasked": getattr(report, "table_parts_reasked", 0),
        "table_reasks_capped": getattr(report, "table_reasks_capped", 0),
    }


def note_done(report: _Report, work: _Work, entry: dict[str, Any]) -> None:
    if work.parts:
        if len(work.parts) > 1:
            report.docs_in_parts += 1
            report.document_parts += len(work.parts)
        entry["parts"] = len(work.parts)
        reasked = [request.part.position for request in work.parts if request.part and request.part.reasked]
        capped = sum(1 for request in work.parts if request.part and request.part.reask_capped)
        if reasked:
            report.table_parts_reasked = getattr(report, "table_parts_reasked", 0) + len(reasked)
            entry["reasked_parts"] = reasked
        if capped:
            report.table_reasks_capped = getattr(report, "table_reasks_capped", 0) + capped
        empty = empty_positions(work)
        if empty:
            report.table_parts_empty += len(empty)
            entry["empty_parts"] = empty


def note_submitted(work: _Work, entry: dict[str, Any], retry_parts: list[tuple[_Work, Failures]] | None = None) -> None:
    if not work.parts:
        return
    entry["parts"] = len(work.parts)
    first = work.parts[0].part
    if first is not None:
        entry["part_limits"] = list(first.limits)
    reasked = [request.part.position for request in work.parts if request.part and request.part.reasked]
    capped = [request.part.position for request in work.parts if request.part and request.part.reask_capped]
    if reasked:
        entry["reasked_parts"] = reasked
    if capped:
        entry["reask_capped_parts"] = capped
    if retry_parts is not None:
        entry["retry_parts"] = {str(part.part.position): len(failures) for part, failures in retry_parts if part.part}
        entry["retry_part_identities"] = {
            str(part.part.position): failed_identities(failures) for part, failures in retry_parts if part.part
        }


def restore_reask_flags(parts: Sequence[_Work], entry: dict[str, Any]) -> None:
    reasked = {int(position) for position in entry.get("reasked_parts") or ()}
    capped = {int(position) for position in entry.get("reask_capped_parts") or ()}
    for request in parts:
        part = request.part
        if part is not None and (part.position in reasked or part.position in capped):
            request.part = part._replace(
                reasked=part.reasked or part.position in reasked,
                reask_capped=part.reask_capped or part.position in capped,
            )


def gate_initial_reply(work: _Work, reply_text: str) -> tuple[list[dict], list[dict], int, Failures, int]:
    from connectors.sharepoint.facts_extraction import parse_streams, repair_verbatim_failures, verbatim_failures
    from src.repositories.graph_pg import CHUNK_JOIN_SEPARATOR

    nodes, edges, parse_errors = parse_streams(reply_text)

    def gate() -> Failures:
        return verbatim_failures([*nodes, *edges], chunk_texts=work.chunk_texts, filename=work.filename, path=work.path)

    failures = gate()
    repaired = 0
    if failures:
        repaired = repair_verbatim_failures(failures, document_text=CHUNK_JOIN_SEPARATOR.join(work.chunk_texts))
        if repaired:
            failures = gate()
    return nodes, edges, parse_errors, failures, repaired


def bounded_retry_message(
    request: _Work, failures: Sequence[tuple[dict, str]], *, system_prompt_tokens: int, max_prompt_tokens: int
) -> str:
    from connectors.sharepoint.facts_extraction import _bound_failures_for_retry, _retry_message, _token_char_budget

    budget = max(
        0,
        _token_char_budget(system_prompt_tokens, max_prompt_tokens, tabular=request.tabular)
        - len(request.user_message),
    )
    return _retry_message(request.user_message, _bound_failures_for_retry(failures, char_budget=budget)[0])


def submit_retry_batch(
    pending: Sequence[PendingRetry],
    docs_state: dict[str, Any],
    *,
    submit: Callable[[list[_Work], dict[str, str]], str],
    submitted_at: str,
    system_prompt_tokens: int,
    max_prompt_tokens: int,
) -> str:
    requests = [request for _, _, _, retry_parts, _ in pending for request, _ in retry_parts]
    messages = {
        custom_id_of(request): bounded_retry_message(
            request, failures, system_prompt_tokens=system_prompt_tokens, max_prompt_tokens=max_prompt_tokens
        )
        for _, _, _, retry_parts, _ in pending
        for request, failures in retry_parts
    }
    batch_id = submit(requests, messages)
    for work, kept_nodes, kept_edges, retry_parts, parse_errors in pending:
        entry: dict[str, Any] = {
            "status": "batch-submitted",
            "batch_id": batch_id,
            "custom_id": work.file_id,
            "submitted_at": submitted_at,
            "phase": "retry",
            "sent_chars": work.sent_chars,
            "overlap_chars": work.overlap_chars,
            "kept_nodes": kept_nodes,
            "kept_edges": kept_edges,
            "failed_count": sum(len(failures) for _, failures in retry_parts),
            "failed_identities": [identity for _, failures in retry_parts for identity in failed_identities(failures)],
            "parse_errors": parse_errors,
        }
        if empty_pending_positions(work):
            entry["empty_pending_parts"] = empty_pending_positions(work)
        note_submitted(work, entry, retry_parts)
        docs_state[work.file_id] = entry
    return batch_id


def record_batch_message(
    file_id: str,
    message: Any,
    *,
    report: _Report,
    provider: str,
    model: str,
    record_usage: Callable[[str, Any], None],
) -> str:
    from src.anonymization_ner import _reply_text
    from src.observability import llm_context, record_generation
    from src.observability.llm_tracing import provider_label

    if getattr(message, "stop_reason", None) == "max_tokens":
        report.facts_replies_truncated += 1
        logger.warning(
            "facts extraction (batch transport): document %s — reply cut off at max_tokens; "
            "the facts after the cut are lost, not merely unparsed",
            file_id,
        )
    with llm_context(workload="extraction"):
        record_generation(
            provider=provider_label(provider),
            model=model,
            purpose="facts_batch",
            usage=getattr(message, "usage", None),
            subject_id=file_id,
            batch=True,
            model_response=getattr(message, "model", None),
            stop_reason=getattr(message, "stop_reason", None),
        )
    record_usage("batch", getattr(message, "usage", None))
    return _reply_text(message)


class SplitBatchCollector:
    def __init__(
        self,
        *,
        report: _Report,
        accept: Callable[..., None],
        requeue: Callable[..., None],
        sync_retry: Callable[..., str],
        record_message: Callable[[str, Any], str],
        load_work: Callable[[str, tuple[int, int] | None], tuple[_Work, bool] | None],
        limits: tuple[int, int] | None,
        pending_retries: list[PendingRetry],
        docs_state: dict[str, Any],
        batch_attempts: dict[str, int],
        retry_mode: str,
        retry_transport: str,
        deadline: Any,
        system_prompt_tokens: int,
        max_prompt_tokens: int,
        provider: str,
        model: str,
    ) -> None:
        self.report = report
        self.accept = accept
        self.requeue = requeue
        self.sync_retry = sync_retry
        self.record_message = record_message
        self.load_work = load_work
        self.limits = limits
        self.pending_retries = pending_retries
        self.docs_state = docs_state
        self.batch_attempts = batch_attempts
        self.retry_mode = retry_mode
        self.retry_transport = retry_transport
        self.deadline = deadline
        self.system_prompt_tokens = system_prompt_tokens
        self.max_prompt_tokens = max_prompt_tokens
        self.provider = provider
        self.model = model

    def collect(self, file_id: str, entry: dict[str, Any], results: dict[str, Any]) -> str:
        from connectors.sharepoint.facts_extraction import record_batch_failure, restore_recorded_measurements

        count = int(entry.get("parts") or 0)
        retry = entry.get("phase", "initial") == "retry"
        indexes = sorted(int(i) for i in (entry.get("retry_parts") or {})) if retry else list(range(count))
        replies: dict[int, str] = {}
        failure: tuple[str, bool] | None = None
        for index in indexes:
            result = results.get(f"{file_id}__p{index}")
            result_type = getattr(result, "type", None) if result is not None else "missing_result"
            label = f"part {index + 1} of {count}"
            if result_type == "succeeded":
                replies[index] = self.record_message(file_id, getattr(result, "message", None))
                continue
            error = getattr(result, "error", None)
            error_type = str(getattr(error, "type", "") or "") if result_type == "errored" else str(result_type)
            record_batch_failure(self.provider, self.model, file_id, error_type or "errored")
            if error_type.startswith("invalid_request"):
                failure = (f"invalid_request: {label}: {getattr(error, 'message', error_type)}", True)
            elif failure is None:
                failure = (f"{label}: {error_type or 'errored'}", False)
        if failure is not None:
            self.requeue(file_id, reason=failure[0], permanent=failure[1])
            return "failed" if failure[1] else "requeued"
        recorded = entry.get("part_limits")
        limits = (int(recorded[0]), int(recorded[1])) if isinstance(recorded, list) and len(recorded) == 2 else None
        loaded = self.load_work(file_id, limits or self.limits)
        if loaded is None:
            self.docs_state.pop(file_id, None)
            self.batch_attempts.pop(file_id, None)
            self.report.facts_failed += 1
            logger.warning("facts extraction: document %s vanished before its batch result could be collected", file_id)
            return "failed"
        work, truncated = loaded
        if not work.parts or len(work.parts) != count:
            self.requeue(file_id, reason="parts_changed", permanent=False)
            return "requeued"
        restore_recorded_measurements(entry, work)
        if truncated:
            self.report.docs_truncated += 1
        if retry:
            self._finalize_retry(work, work.parts, entry, replies)
        else:
            self._finalize_initial(work, work.parts, replies)
        return "succeeded"

    def _finalize_initial(self, work: _Work, parts: list[_Work], replies: dict[int, str]) -> None:
        from connectors.sharepoint.facts_extraction import _deadline_expired, _filter_kept, _finalize_gate

        gated = [
            self._retry_if_empty(work, part, gate_initial_reply(part, replies[index]))
            for index, part in enumerate(parts)
        ]
        empty_retried = [bool(outcome[6]) for outcome in gated]
        gated = [outcome[:6] for outcome in gated]
        repaired = sum(outcome[5] for outcome in gated)
        if self.retry_transport == "batch" and self.retry_mode != "off" and any(outcome[4] for outcome in gated):
            kept_nodes: list[dict] = []
            kept_edges: list[dict] = []
            retry_parts: list[tuple[_Work, Failures]] = []
            for index, (part, nodes, edges, _errors, failures, _repaired) in enumerate(gated):
                part_nodes, part_edges = _filter_kept(nodes, edges, failures)
                kept_nodes.extend(part_nodes)
                kept_edges.extend(part_edges)
                if failures:
                    retry_parts.append((part, failures))
                if empty_retried[index] and part.part and is_empty_part(part, part_nodes, part_edges):
                    part.part = part.part._replace(empty_pending=True)
            parse_errors = sum(outcome[3] for outcome in gated)
            self.pending_retries.append(
                (work, combine(work, kept_nodes), combine(work, kept_edges), retry_parts, parse_errors)
            )
            return
        final_nodes: list[dict] = []
        final_edges: list[dict] = []
        dropped = 0
        retried = False
        parse_errors = 0
        for index, (part, nodes, edges, part_errors, failures, _repaired) in enumerate(gated):
            retry_reply = None
            if failures and self.retry_mode != "off" and not _deadline_expired(self.deadline):
                message = bounded_retry_message(
                    part,
                    failures,
                    system_prompt_tokens=self.system_prompt_tokens,
                    max_prompt_tokens=self.max_prompt_tokens,
                )
                retry_reply = self.sync_retry(message, subject_id=work.file_id)
            part_nodes, part_edges, part_dropped, part_retried, part_errors = _finalize_gate(
                work=part,
                nodes=nodes,
                edges=edges,
                failures=failures,
                retry_reply=retry_reply,
                parse_errors=part_errors,
            )
            if empty_retried[index] and is_empty_part(part, part_nodes, part_edges):
                _mark_empty(part)
            final_nodes.extend(part_nodes)
            final_edges.extend(part_edges)
            dropped += part_dropped
            retried = retried or part_retried
            parse_errors += part_errors
        retried = retried or any(empty_retried)
        self.accept(
            work, combine(work, final_nodes), combine(work, final_edges), dropped, retried, repaired, parse_errors
        )

    def _retry_if_empty(
        self, work: _Work, part: _Work, outcome: tuple[list[dict], list[dict], int, Failures, int]
    ) -> tuple[Any, ...]:
        from connectors.sharepoint.facts_extraction import _deadline_expired, _filter_kept

        nodes, edges, errors, failures, repaired = outcome
        if self.retry_mode == "off" or _deadline_expired(self.deadline):
            return (part, nodes, edges, errors, failures, repaired, False)
        reask = reask_of(part, *_filter_kept(nodes, edges, failures))
        if reask is None:
            return (part, nodes, edges, errors, failures, repaired, False)
        reply = self.sync_retry(part.user_message + reask[1], subject_id=work.file_id)
        more_nodes, more_edges, more_errors, more_failures, more_repaired = gate_initial_reply(part, reply)
        return (
            part,
            [*nodes, *more_nodes],
            [*edges, *more_edges],
            errors + more_errors,
            [*failures, *more_failures],
            repaired + more_repaired,
            True,
        )

    def _finalize_retry(self, work: _Work, parts: list[_Work], entry: dict[str, Any], replies: dict[int, str]) -> None:
        from connectors.sharepoint.facts_extraction import _merge_retry_reply

        restore_reask_flags(parts, entry)
        failed_counts = entry.get("retry_parts") or {}
        identities = entry.get("retry_part_identities") or {}
        nodes = list(entry.get("kept_nodes") or [])
        edges = list(entry.get("kept_edges") or [])
        parse_errors = int(entry.get("parse_errors") or 0)
        dropped = 0
        still_empty = {int(position) for position in entry.get("empty_pending_parts") or ()}
        for index, reply_text in sorted(replies.items()):
            part_nodes, part_edges, part_dropped, parse_errors = _merge_retry_reply(
                work=parts[index],
                kept_nodes=[],
                kept_edges=[],
                failed_identities=identities.get(str(index)),
                failed_count=int(failed_counts.get(str(index)) or 0),
                retry_reply_text=reply_text,
                parse_errors=parse_errors,
            )
            if index in still_empty and not is_empty_part(parts[index], part_nodes, part_edges):
                still_empty.discard(index)
            nodes.extend(part_nodes)
            edges.extend(part_edges)
            dropped += part_dropped
        for position in sorted(still_empty):
            if 0 <= position < len(parts):
                _mark_empty(parts[position])
        self.accept(work, combine(work, nodes), combine(work, edges), dropped, True, 0, parse_errors)
