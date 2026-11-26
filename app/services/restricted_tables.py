from __future__ import annotations

import logging
from collections.abc import Iterable, Mapping
from typing import Any

logger = logging.getLogger(__name__)

NO_ACCESS = "no_access"
PARTIAL = "partial"
PASSTHROUGH = "passthrough"

DECIDED_BY_MAX_CHARS = 200
DECIDED_BY_DEFAULT = "Access is decided by the people who manage this package."
READ_DOCS_ONLY = "You can read its documentation, but you can't query it."


def access_requests_enabled() -> bool:
    from app.switches import switch_value

    return bool(switch_value("package_access_requests"))


def decided_by_line() -> str:
    from app.instance_config import get_value

    configured = get_value("access_requests", "decided_by_text", default=None)
    if isinstance(configured, str) and configured.strip():
        return " ".join(configured.split())[:DECIDED_BY_MAX_CHARS]
    return DECIDED_BY_DEFAULT


def table_restriction(table_id: str, user: Any) -> dict | None:
    from src.access_policy import (
        PolicyError,
        PolicyIdentityUnresolvable,
        identity_only_row_verdict,
        policied_relation,
    )
    from src.access_policy_schema import reader_masked_columns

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
        return {"state": NO_ACCESS, "reason": f"{READ_DOCS_ONLY} {decided_by_line()}", "hidden_columns": []}
    if verdict is True:
        masked = sorted(reader_masked_columns(policy_sql, relation.params))
        if masked:
            return {
                "state": PARTIAL,
                "reason": f"Some column values are hidden from you: {', '.join(masked)}.",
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


def table_access(table_id: str, user: Any, passthrough_ids: set[str]) -> dict | None:
    restriction = table_restriction(table_id, user)
    if restriction is None and table_id in passthrough_ids:
        return {
            "state": PASSTHROUGH,
            "reason": "Your own access in the source decides whether you can query it.",
            "hidden_columns": [],
        }
    return restriction


def _visible_package_ids(user: Any, conn: Any) -> set[str]:
    from app.auth.session_principal import PRINCIPAL_TYPES
    from app.resource_types import ResourceType
    from app.services.stack_resolver import HIDDEN_STATUSES, UNDELIVERABLE_STATUSES, StackResolver
    from src.rbac import get_accessible_ids
    from src.repositories import data_packages_repo

    if isinstance(user, PRINCIPAL_TYPES):
        repo = data_packages_repo()
        granted = get_accessible_ids(user, ResourceType.DATA_PACKAGE.value, conn) or frozenset()
        hidden = HIDDEN_STATUSES | UNDELIVERABLE_STATUSES
        return {pid for pid in granted if ((repo.get(pid) or {}).get("status") or "prod") not in hidden}
    if not isinstance(user, dict) or not user.get("id"):
        return set()
    return {
        e.id
        for e in StackResolver(conn).browse(str(user["id"]), ResourceType.DATA_PACKAGE)
        if e.status not in UNDELIVERABLE_STATUSES
    }


def reader_packages_of_tables(user: Any, table_ids: Iterable[str], conn: Any = None) -> dict[str, list[dict]]:
    from src.repositories import data_packages_repo

    ids = [str(t) for t in table_ids]
    if not ids:
        return {}
    try:
        visible = _visible_package_ids(user, conn)
        repo = data_packages_repo()
        return {
            tid: [
                {"slug": p["slug"], "name": p["name"]} for p in repo.list_packages_of_table(tid) if p["id"] in visible
            ]
            for tid in ids
        }
    except Exception:
        logger.warning("packages carrying tables could not be resolved", exc_info=True)
        return {}


def visible_packages_of_table(user: Any, table_id: str, conn: Any = None) -> list[dict]:
    from src.repositories import data_packages_repo

    try:
        visible = _visible_package_ids(user, conn)
        return [p for p in data_packages_repo().list_packages_of_table(table_id) if p["id"] in visible]
    except Exception:
        logger.warning("packages carrying %s could not be resolved", table_id, exc_info=True)
        return []


def _package_url(slug: str) -> str:
    from app.instance_config import get_public_url

    return f"{(get_public_url() or '').rstrip('/')}/catalog/p/{slug}"


def _with_urls(packages: list[dict]) -> list[dict]:
    return [{**p, "url": _package_url(p["slug"])} for p in packages]


def policy_restricted_tables(table_ids: Iterable[str], user: Any, conn: Any = None) -> list[dict]:
    if not access_requests_enabled():
        return []
    ids = list(dict.fromkeys(str(t) for t in table_ids))
    found: list[tuple[str, dict]] = []
    for tid in ids:
        restriction = table_restriction(tid, user)
        if restriction is not None:
            found.append((tid, restriction))
    if not found:
        return []
    from app.services.package_access_requests import OFF, destination

    packages = reader_packages_of_tables(user, [tid for tid, _ in found], conn)
    link_only = destination() == OFF
    out = []
    for tid, restriction in found:
        entry = {"table": tid, "restricted_by": "policy", "state": restriction["state"]}
        if restriction["hidden_columns"]:
            entry["hidden_columns"] = restriction["hidden_columns"]
        entry["request_access_packages"] = _with_urls(packages.get(tid, []))
        entry["card"] = "none" if not entry["request_access_packages"] else "link" if link_only else "request"
        out.append(entry)
    return out


def annotate_source_refusal(refusal: Any, user: Any, table_ids: Iterable[str], conn: Any = None) -> None:
    if not access_requests_enabled():
        return
    ids = list(dict.fromkeys(str(t) for t in table_ids))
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
