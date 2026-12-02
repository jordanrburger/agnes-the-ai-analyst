from __future__ import annotations

from typing import Any

from app.chat.sources import strip_block, strip_next_actions_block, strip_run_report_block

ASK_BACK_TOOL = "AskUserQuestion"
CERTIFIED_QUERY_PREFIX = "certified_query:"
METRIC_PREFIX = "metric:"


def _parts(message: dict) -> list[dict]:
    parts = message.get("parts")
    return [p for p in parts if isinstance(p, dict)] if isinstance(parts, list) else []


def asked_back(messages: list[dict]) -> bool:
    return any(
        part.get("type") == "tool" and (part.get("tool") or part.get("name")) == ASK_BACK_TOOL
        for message in messages
        for part in _parts(message)
    )


def _attachment_text(part: dict) -> str | None:
    if part.get("type") in ("text", "tool"):
        return None
    for key in ("text", "content"):
        value = part.get(key)
        if isinstance(value, str) and value.strip():
            return value
    return None


def answer_prose(text: str) -> str:
    return strip_run_report_block(strip_next_actions_block(strip_block(text or ""))).strip()


def final_answer(answer: str, messages: list[dict]) -> str:
    last = next((m for m in reversed(messages) if m.get("role") == "assistant"), None)
    if last is None:
        return answer_prose(answer)
    text = answer_prose(answer or str(last.get("content") or ""))
    attached = [t for t in (_attachment_text(p) for p in _parts(last)) if t]
    return "\n\n".join([text, *attached]) if attached else text


def _ids(keys: list[str], prefix: str) -> list[str]:
    return list(dict.fromkeys(k[len(prefix) :] for k in keys if k.startswith(prefix) and len(k) > len(prefix)))


def _certified_hashes(query_ids: list[str]) -> dict[str, str]:
    from src.repositories import certified_queries_repo

    if not query_ids:
        return {}
    repo = certified_queries_repo()
    certifications = repo.newest_active_certifications(query_ids)
    found: dict[str, str] = {}
    for query_id in query_ids:
        query = repo.get(query_id)
        certification = certifications.get(query_id)
        if query is None or certification is None:
            continue
        if certification["definition_hash"] == query["definition_hash"]:
            found[f"{CERTIFIED_QUERY_PREFIX}{query_id}"] = str(certification["definition_hash"])
    return found


def _metric_hashes(metric_ids: list[str]) -> dict[str, str]:
    from src.repositories import metric_approvals_repo, metric_repo
    from src.semantic.metric_approval import STATE_APPROVED, evaluate_approval

    found: dict[str, str] = {}
    for metric_id in metric_ids:
        metric: dict[str, Any] | None = metric_repo().get(metric_id)
        if metric is None:
            continue
        block = evaluate_approval(metric, metric_approvals_repo().list_active(metric_id), None)
        if block["state"] == STATE_APPROVED and block["definition_hash"]:
            found[f"{METRIC_PREFIX}{metric_id}"] = str(block["definition_hash"])
    return found


def current_definition_hashes(keys: list[str]) -> dict[str, str]:
    return {
        **_certified_hashes(_ids(keys, CERTIFIED_QUERY_PREFIX)),
        **_metric_hashes(_ids(keys, METRIC_PREFIX)),
    }


def definition_name(kind: str, ident: str) -> str:
    from src.repositories import certified_queries_repo, metric_repo

    if kind == "certified_query":
        query = certified_queries_repo().get(ident)
        name = query.get("title") if query else None
    else:
        metric = metric_repo().get(ident)
        name = (metric.get("display_name") or metric.get("name")) if metric else None
    return str(name) if name else ident
