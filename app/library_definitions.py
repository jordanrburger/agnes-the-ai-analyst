from __future__ import annotations

import re
from typing import Any

from src.rbac import get_accessible_tables
from src.repositories import glossary_repo, metric_repo
from src.semantic.metric_approval import STATE_APPROVED, evaluate_approval, policy_fields
from src.semantic.metric_names import metric_reader_name

_GLOSSARY_LIMIT = 500
_MIN_ACRONYM = 3


def _key(text: str | None) -> str:
    return re.sub(r"[^a-z0-9]+", "", (text or "").lower())


def _metric_tables(metric: dict[str, Any]) -> set[str]:
    names = {metric.get("table_name") or ""}
    names.update(metric.get("tables") or [])
    return {n for n in names if n}


def _acronym(text: str | None) -> str:
    words = [w for w in re.split(r"[^A-Za-z0-9]+", (text or "").split("(")[0]) if w]
    return "".join(w[0] for w in words).lower() if len(words) > 1 else ""


def _metric_keys(metric: dict[str, Any]) -> set[str]:
    name = metric.get("display_name") or metric.get("name")
    keys = {_key(name)}
    keys.update(_key(s) for s in metric.get("synonyms") or [])
    acronym = _acronym(name)
    if len(acronym) >= _MIN_ACRONYM:
        keys.add(acronym)
    return {k for k in keys if k}


def _term_keys(term: dict[str, Any]) -> set[str]:
    text = term.get("term") or ""
    keys = {_key(text), _key(text.split("(")[0])}
    keys.update(_key(inner) for inner in re.findall(r"\(([^)]*)\)", text))
    return {k for k in keys if k}


def approved_metric_ids(metric_ids: list[str]) -> set[str]:
    from app.api.metric_catalog import _load_governance
    from app.instance_config import get_metric_governance_enabled

    if not metric_ids or not get_metric_governance_enabled():
        return set()
    governance = _load_governance()
    if governance is None:
        return set()
    owners, active, emails, policies = governance
    approved = set()
    for metric in metric_repo().list():
        if metric["id"] not in metric_ids:
            continue
        block = evaluate_approval(
            metric,
            active.get(metric["id"], []),
            owners.get(metric["id"]),
            emails,
            **policy_fields(policies.get(metric["id"])),
        )
        if block.get("state") == STATE_APPROVED:
            approved.add(metric["id"])
    return approved


def _readable_terms(user: Any) -> list[dict[str, Any]]:
    from app.api.glossary import glossary_term_filter

    visible = glossary_term_filter(user)
    terms = glossary_repo().list(limit=_GLOSSARY_LIMIT)
    return terms if visible is None else [t for t in terms if visible(t)]


def _readable_metrics(user: Any, conn: Any) -> list[dict[str, Any]]:
    from app.api.metrics import _first_inaccessible_table

    accessible = get_accessible_tables(user, conn)
    allowed = None if accessible is None else set(accessible)
    return [m for m in metric_repo().list() if _first_inaccessible_table(m, allowed) is None]


def _definitions_for(
    names: set[str], metrics: list[dict[str, Any]], terms: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    matched = [m for m in metrics if _metric_tables(m) & names]
    approved = approved_metric_ids([m["id"] for m in matched])
    out: list[dict[str, Any]] = [
        {
            "kind": "metric",
            "id": m["id"],
            "name": metric_reader_name(m),
            "summary": (m.get("description") or "").strip(),
            "certified": m["id"] in approved,
        }
        for m in sorted(matched, key=lambda m: metric_reader_name(m).lower())
    ]
    keys = set().union(*(_metric_keys(m) for m in matched)) if matched else set()
    for term in terms:
        if _term_keys(term) & keys:
            out.append(
                {
                    "kind": "term",
                    "id": term["id"],
                    "name": term.get("term") or term["id"],
                    "summary": (term.get("definition") or "").strip(),
                    "certified": False,
                }
            )
    return out


def package_definitions(table_names: list[str], user: Any, conn: Any) -> list[dict[str, Any]]:
    names = {n for n in table_names if n}
    if not names:
        return []
    return _definitions_for(names, _readable_metrics(user, conn), _readable_terms(user))


def definition_usage(packages: list[dict[str, Any]], user: Any, conn: Any) -> dict[str, list[dict[str, str]]]:
    metrics = _readable_metrics(user, conn)
    terms = _readable_terms(user)
    metrics_by_table: dict[str, dict[str, dict[str, Any]]] = {}
    for metric in metrics:
        for table in _metric_tables(metric):
            metrics_by_table.setdefault(table, {})[metric["id"]] = metric
    metric_keys = {metric["id"]: _metric_keys(metric) for metric in metrics}
    term_keys = [(term, _term_keys(term)) for term in terms]
    usage: dict[str, list[dict[str, str]]] = {}
    for pkg in packages:
        names = {n for n in pkg["table_names"] if n}
        if not names:
            continue
        matched = {metric_id: metric for name in names for metric_id, metric in metrics_by_table.get(name, {}).items()}
        keys = set().union(*(metric_keys[metric_id] for metric_id in matched)) if matched else set()
        definitions = [
            ("metric", metric["id"])
            for metric in sorted(matched.values(), key=lambda metric: metric_reader_name(metric).lower())
        ]
        definitions.extend(("term", term["id"]) for term, aliases in term_keys if aliases & keys)
        for kind, definition_id in definitions:
            usage.setdefault(f"def:{kind}:{definition_id}", []).append({"slug": pkg["slug"], "name": pkg["name"]})
    return usage
