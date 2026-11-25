from __future__ import annotations

import hashlib
import json
import logging
import re
import time
from collections.abc import Callable, Sequence
from typing import TYPE_CHECKING, Any

from connectors.sharepoint import facts_table_parts as table_parts

if TYPE_CHECKING:
    from connectors.sharepoint.facts_extraction import _DocResult, _Report, _Work

logger = logging.getLogger(__name__)

SWITCH = "extraction_facts_empty_reply_guard"
DEFAULT_MIN_CHARS = table_parts.DEFAULT_TABLE_PART_CHARS
STATUS = "empty_reply"
RESCUED = "rescued"
STILL_EMPTY = "still_empty"
_METADATA_RE = re.compile(r"```json\n(.*?)\n```", re.DOTALL)


def min_chars() -> int | None:
    from app.switches import switch_value

    if not switch_value(SWITCH):
        return None
    return table_parts._positive_setting("empty_reply_min_chars", DEFAULT_MIN_CHARS)


def _is_document_node(node: dict, doc_id: str) -> bool:
    return str(node.get("type") or "").casefold() == "document" or str(node.get("id") or "") == f"document:{doc_id}"


def is_empty(work: _Work, nodes: Sequence[dict], edges: Sequence[dict]) -> bool:
    if work.part is not None or work.parts:
        return False
    threshold = min_chars()
    if threshold is None or work.sent_chars < threshold:
        return False
    return not _has_facts(work, nodes, edges)


def _has_facts(work: _Work, nodes: Sequence[dict], edges: Sequence[dict]) -> bool:
    return bool(edges) or not all(_is_document_node(node, work.doc_id) for node in nodes)


def reply_is_empty(work: _Work, reply: str) -> bool:
    from connectors.sharepoint.facts_extraction import parse_streams

    nodes, edges, _ = parse_streams(reply)
    return is_empty(work, nodes, edges)


def render(report: _Report) -> dict[str, int]:
    return {
        "empty_replies": report.empty_replies,
        "empty_replies_rescued": report.empty_replies_rescued,
        "empty_replies_still_empty": report.empty_replies_still_empty,
    }


def _row(lines: Sequence[str], index: int) -> bool:
    return (
        lines[index].lstrip().startswith("|")
        and not table_parts._is_header(lines, index)
        and not (index > 0 and table_parts._is_header(lines, index - 1))
    )


def _opening_text(lines: Sequence[str], limit: int) -> str:
    kept: list[str] = []
    used = 0
    for index, line in enumerate(lines):
        if table_parts._is_header(lines, index):
            break
        if used + len(line) > limit:
            if not kept:
                kept.append(line[:limit])
            break
        kept.append(line)
        used += len(line) + 1
    return "\n".join(kept).strip()


def split_sections(text: str, *, max_rows: int, max_chars: int) -> list[str]:
    lines = text.split("\n")
    sections: list[list[str]] = []
    current: list[str] = []
    header: list[str] = []
    size = rows = 0
    for index, line in enumerate(lines):
        is_row = _row(lines, index)
        separator = index > 0 and table_parts._is_header(lines, index - 1)
        counted = bool(line.strip()) and not separator and not table_parts._is_header(lines, index)
        if current and not separator:
            full = size + len(line) > max_chars or (counted and rows >= max_rows)
            paragraph = not line.strip() and size >= max_chars // 2
            if full or paragraph:
                sections.append(current)
                current = list(header) if header and is_row else []
                size = sum(len(kept) + 1 for kept in current)
                rows = 0
        if table_parts._is_header(lines, index):
            header = lines[index : index + 2]
        elif header and line.strip() and not line.lstrip().startswith("|"):
            header = []
        current.append(line)
        size += len(line) + 1
        rows += counted
    sections.append(current)
    texts = ["\n".join(section).strip("\n") for section in sections]
    texts = [section for section in texts if section.strip()]
    if len(texts) < 2:
        return texts
    lead = _opening_text(lines, min(table_parts.LEAD_CHARS, max_chars // 4))
    return [texts[0], *(f"{lead}\n\n{section}" if lead else section for section in texts[1:])]


def sent_text(work: _Work) -> tuple[str, dict[str, Any]]:
    from connectors.sharepoint.facts_extraction import _FENCE_BEGIN, _FENCE_END
    from src.repositories.graph_pg import CHUNK_JOIN_SEPARATOR

    fenced = re.compile(
        re.escape(_FENCE_BEGIN) + r" ([0-9a-f]+)>>>\n(.*)\n" + re.escape(_FENCE_END) + r" \1>>>", re.DOTALL
    )
    found = fenced.search(work.user_message)
    text = found.group(2) if found else CHUNK_JOIN_SEPARATOR.join(work.chunk_texts)[: work.sent_chars]
    metadata = _METADATA_RE.search(work.user_message)
    try:
        parsed = json.loads(metadata.group(1)) if metadata else None
    except json.JSONDecodeError:
        parsed = None
    if not isinstance(parsed, dict):
        parsed = {"doc_id": work.doc_id, "name": work.filename, "path": work.path, "collection_id": work.collection_id}
    return text, parsed


def in_sections(work: _Work) -> _Work | None:
    from connectors.sharepoint.facts_extraction import _Work, build_user_message

    text, metadata = sent_text(work)
    limits = (
        table_parts._positive_setting("table_part_rows", table_parts.DEFAULT_TABLE_PART_ROWS),
        table_parts._positive_setting("table_part_chars", table_parts.DEFAULT_TABLE_PART_CHARS),
    )
    texts = split_sections(text, max_rows=limits[0], max_chars=limits[1])
    if len(texts) < 2:
        return None
    count = len(texts)
    sections = _Work(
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
    )
    split = [table_parts.part_rows(section) for section in texts]
    sections.parts = [
        _Work(
            file_id=work.file_id,
            doc_id=work.doc_id,
            collection_id=work.collection_id,
            filename=work.filename,
            path=work.path,
            sha256=work.sha256,
            mapping=work.mapping,
            chunk_texts=work.chunk_texts,
            user_message=build_user_message({**metadata, "part": f"{index + 1} of {count}"}, section),
            tabular=work.tabular,
            sent_chars=len(section),
            part=table_parts.TablePart(
                position=index,
                total=count,
                custom_id=f"{work.file_id}__s{index}",
                cache_suffix=f"section:{index}/{count}:" + hashlib.sha256(section.encode("utf-8")).hexdigest(),
                limits=limits,
                rows=split[index][0],
                other_text=split[index][1],
            ),
        )
        for index, section in enumerate(texts)
    ]
    return sections


def _first(work: _Work, *, parse_errors: int, seconds: float, cache_hits: int) -> _DocResult:
    from connectors.sharepoint.facts_extraction import _DocResult

    return _DocResult(
        work=work,
        nodes=[],
        edges=[],
        dropped=0,
        retried=False,
        repaired=0,
        parse_errors=parse_errors,
        seconds=seconds,
        cache_hits=cache_hits,
    )


def rescue(
    extract_one: Callable[..., _DocResult],
    extractor: Any,
    work: _Work,
    *,
    parse_errors: int,
    started: float | None = None,
    cache_hits: int = 0,
    **kwargs: Any,
) -> _DocResult:
    seconds = round(time.time() - started, 1) if started is not None else 0.0
    sections = in_sections(work)
    if sections is None:
        result = _first(work, parse_errors=parse_errors, seconds=seconds, cache_hits=cache_hits)
    else:
        result = table_parts.extract_in_parts(extract_one, extractor, sections, **kwargs)
        result.cache_hits += cache_hits
        result.parse_errors += parse_errors
        result.seconds = round(result.seconds + seconds, 1)
    result.work = work
    result.retried = True
    result.empty_reply = RESCUED if _has_facts(work, result.nodes, result.edges) else STILL_EMPTY
    logger.warning(
        "facts extraction: document %s — empty reply on %d characters; read again in %d sections: %s",
        work.doc_id,
        work.sent_chars,
        len(sections.parts or ()) if sections is not None else 1,
        result.empty_reply,
    )
    return result


class BatchRescue:
    def __init__(
        self,
        system_prompt: str,
        model: str,
        client: Any,
        usage: dict[str, int],
        deadline: Any,
        retry_mode: str,
        fingerprint: str,
    ) -> None:
        self.system_prompt = system_prompt
        self.model = model
        self.client = client
        self.usage = usage
        self.deadline = deadline
        self.retry_mode = retry_mode
        self.fingerprint = fingerprint
        self.extractor: Any = None

    def run(self, extract_one: Callable[..., _DocResult], work: _Work, parse_errors: int) -> tuple[Any, ...]:
        from connectors.sharepoint.facts_extraction import (
            FactsExtractionUnavailable,
            ProviderLimitHit,
            _deadline_expired,
            _Extractor,
            _resolve_llm_cache,
        )

        if _deadline_expired(self.deadline):
            logger.warning(
                "facts extraction: document %s — empty reply on %d characters; no time left to read it in sections",
                work.doc_id,
                work.sent_chars,
            )
            return (work, [], [], 0, False, 0, parse_errors, STILL_EMPTY)
        if self.extractor is None:
            self.extractor = _Extractor(system_prompt=self.system_prompt, model=self.model, client=self.client)
        before = self.extractor.usage_snapshot()
        try:
            result = rescue(
                extract_one,
                self.extractor,
                work,
                parse_errors=parse_errors,
                retry_mode=self.retry_mode,
                fingerprint=self.fingerprint,
                cache=_resolve_llm_cache(),
            )
        except (ProviderLimitHit, FactsExtractionUnavailable):
            raise
        except Exception as exc:
            logger.warning(
                "facts extraction: document %s — empty reply; reading it in sections failed (%s: %s)",
                work.doc_id,
                type(exc).__name__,
                exc,
            )
            return (work, [], [], 0, True, 0, parse_errors, STILL_EMPTY)
        finally:
            after = self.extractor.usage_snapshot()
            for field, value in after.items():
                self.usage[field] = self.usage.get(field, 0) + value - before.get(field, 0)
        return (
            work,
            result.nodes,
            result.edges,
            result.dropped,
            True,
            result.repaired,
            result.parse_errors,
            result.empty_reply,
        )


def fold(report: _Report, docs_state: dict[str, Any], result: _DocResult, *, model: str, fingerprint: str) -> bool:
    from connectors.sharepoint.facts_extraction import _now_iso
    from connectors.sharepoint.facts_prompt import PROMPT_VERSION

    outcome = result.empty_reply
    if not outcome:
        return False
    report.empty_replies += 1
    if outcome == RESCUED:
        report.empty_replies_rescued += 1
        return False
    report.empty_replies_still_empty += 1
    work = result.work
    previous = docs_state.get(work.file_id)
    previous = previous if isinstance(previous, dict) else {}
    entry: dict[str, Any] = {
        "status": STATUS,
        "doc_id": work.doc_id,
        "extracted_sha": work.sha256,
        "model": model,
        "prompt_fingerprint": fingerprint,
        "prompt_version": PROMPT_VERSION,
        "sent_chars": work.sent_chars,
        "attempts": int(previous.get("attempts") or 0) + 1 if previous.get("status") == STATUS else 1,
        "at": _now_iso(),
    }
    if "coverage" in previous:
        entry["coverage"] = previous["coverage"]
    docs_state[work.file_id] = entry
    return True
