from __future__ import annotations

import logging
from collections.abc import Iterable, Mapping
from typing import Any

logger = logging.getLogger(__name__)

NO_ACCESS = "no_access"
PARTIAL = "partial"


def _group_labels_of(policy_sql: str) -> list[str]:
    from app.api.admin import _policy_preview_referenced_group_literals
    from app.auth.group_sources import group_labels

    names = sorted(_policy_preview_referenced_group_literals(policy_sql))
    labels = group_labels.labels_for(names)
    return [labels.get(n, n) for n in names]


def table_restriction(table_id: str, user: Any) -> dict | None:
    from src.access_policy import (
        PolicyError,
        PolicyIdentityUnresolvable,
        identity_only_row_verdict,
        policied_relation,
    )
    from src.access_policy_schema import masked_output_columns

    try:
        relation = policied_relation(table_id, user)
    except (PolicyError, PolicyIdentityUnresolvable):
        return None
    except Exception:
        logger.warning("restriction of table %s could not be resolved", table_id, exc_info=True)
        return None
    if not relation.policied:
        return None

    from src.repositories import table_registry_repo

    row = table_registry_repo().get(relation.table_id) or {}
    policy_sql = row.get("access_policy_sql") or ""
    if not policy_sql:
        return None

    verdict = identity_only_row_verdict(policy_sql, relation.params)
    if verdict is False:
        groups = _group_labels_of(policy_sql)
        reason = (
            f"Rows of this table are limited by an access policy to members of: {', '.join(groups)}."
            if groups
            else "An access policy gives you no rows of this table."
        )
        return {"state": NO_ACCESS, "reason": reason, "hidden_columns": []}
    if verdict is True:
        masked = sorted(masked_output_columns(policy_sql))
        if masked:
            return {
                "state": PARTIAL,
                "reason": f"An access policy hides the values of: {', '.join(masked)}.",
                "hidden_columns": masked,
            }
    return None


def passthrough_table_ids(rows: Iterable[Mapping[str, Any]]) -> set[str]:
    from src.source_access.modes import effective_modes_for

    rows = list(rows)
    try:
        modes, _errors = effective_modes_for(rows)
    except Exception:
        logger.warning("enforcement modes of package tables could not be resolved", exc_info=True)
        return set()
    return {tid for tid, mode in modes.items() if mode == "passthrough"}


def reader_packages_of_tables(user: Any, table_ids: Iterable[str], conn: Any = None) -> dict[str, list[dict]]:
    from app.resource_types import ResourceType
    from app.services.stack_resolver import UNDELIVERABLE_STATUSES, StackResolver
    from src.repositories import data_packages_repo

    ids = [str(t) for t in table_ids]
    if not ids or not isinstance(user, dict) or not user.get("id"):
        return {}
    try:
        visible = {
            e.id
            for e in StackResolver(conn).browse(str(user["id"]), ResourceType.DATA_PACKAGE)
            if e.status not in UNDELIVERABLE_STATUSES
        }
        repo = data_packages_repo()
        return {
            tid: [{"slug": p["slug"], "name": p["name"]} for p in repo.list_packages_of_table(tid) if p["id"] in visible]
            for tid in ids
        }
    except Exception:
        logger.warning("packages carrying tables could not be resolved", exc_info=True)
        return {}


def _package_url(slug: str) -> str:
    from app.instance_config import get_public_url

    return f"{(get_public_url() or '').rstrip('/')}/catalog/p/{slug}"


def _with_urls(packages: list[dict]) -> list[dict]:
    return [{**p, "url": _package_url(p["slug"])} for p in packages]


def policy_restricted_tables(table_ids: Iterable[str], user: Any, conn: Any = None) -> list[dict]:
    found: list[tuple[str, dict]] = []
    for tid in dict.fromkeys(str(t) for t in table_ids):
        restriction = table_restriction(tid, user)
        if restriction is not None:
            found.append((tid, restriction))
    if not found:
        return []
    packages = reader_packages_of_tables(user, [tid for tid, _ in found], conn)
    out = []
    for tid, restriction in found:
        entry = {"table": tid, "restricted_by": "policy", "state": restriction["state"]}
        if restriction["hidden_columns"]:
            entry["hidden_columns"] = restriction["hidden_columns"]
        entry["request_access_packages"] = _with_urls(packages.get(tid, []))
        out.append(entry)
    return out


def annotate_source_refusal(refusal: Any, user: Any, dry_run_set: Iterable[tuple], conn: Any = None) -> None:
    from connectors.bigquery.access import bq_row_target
    from src.repositories import table_registry_repo

    wanted = {(str(t[1]).lower(), str(t[2]).lower()) for t in (dry_run_set or []) if len(t) >= 3}
    ids: list[str] = []
    try:
        for row in table_registry_repo().list_by_source("bigquery"):
            dataset, table, _project = bq_row_target(row)
            if dataset and table and (dataset.lower(), table.lower()) in wanted:
                ids.append(str(row["id"]))
    except Exception:
        logger.warning("tables of a refused source query could not be resolved", exc_info=True)
    packages = reader_packages_of_tables(user, ids, conn)
    seen: dict[str, dict] = {}
    for plist in packages.values():
        for p in plist:
            seen.setdefault(p["slug"], p)
    urls = _with_urls(list(seen.values()))
    refusal.extra.update({"restricted_by": "source", "tables": ids, "request_access_packages": urls})
    base = refusal.hint or refusal.to_detail().get("hint") or ""
    where = f" Ask for access on the package page: {urls[0]['url']}" if urls else ""
    refusal.hint = f"{base} This is a restriction by the data source for you, not missing data.{where}".strip()
