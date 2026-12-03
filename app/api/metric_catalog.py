from typing import Any

from fastapi import HTTPException, Request

from app.api.metrics import _first_inaccessible_table, with_description_text
from app.auth.access import is_admin_session
from app.auth.dependencies import require_person_credential
from app.auth.session_principal import PRINCIPAL_TYPES
from src.rbac import get_accessible_tables
from src.repositories import (
    RequiresPostgresBackend,
    metric_approvals_repo,
    metric_execution_policies_repo,
    metric_owners_repo,
    metric_repo,
)
from src.semantic.metric_approval import STATE_UNAVAILABLE, approver_emails, evaluate_approval, policy_fields

SUMMARY_FIELDS = (
    "id",
    "name",
    "display_name",
    "category",
    "source",
    "type",
    "unit",
    "grain",
    "table_name",
    "tables",
    "synonyms",
    "description_text",
    "updated_at",
)

UNAVAILABLE_BLOCK = {"state": STATE_UNAVAILABLE, "reason": "requires_postgres_backend"}
NO_CAPABILITIES = {"can_manage": False, "can_assign_owner": False}


def _allowed_tables(user: Any, conn: Any) -> set[str] | None:
    accessible = get_accessible_tables(user, conn)
    return None if accessible is None else set(accessible)


def readable_metrics(user: Any, conn: Any, category: str | None = None) -> list[dict[str, Any]]:
    allowed = _allowed_tables(user, conn)
    return [m for m in metric_repo().list(category=category) if _first_inaccessible_table(m, allowed) is None]


def readable_metric_ids(metrics: list[dict[str, Any]], user: Any, conn: Any) -> set[str]:
    if not metrics:
        return set()
    allowed = _allowed_tables(user, conn)
    return {str(m["id"]) for m in metrics if _first_inaccessible_table(m, allowed) is None}


def readable_metric(metric_id: str, user: Any, conn: Any) -> dict[str, Any] | None:
    metric = metric_repo().get(metric_id)
    if metric is None or _first_inaccessible_table(metric, _allowed_tables(user, conn)) is not None:
        return None
    return metric


def model_provenance(user: Any, conn: Any) -> dict[str, dict[str, str]]:
    from urllib.parse import quote

    try:
        from app.api.semantic_models import readable_semantic_model_rows
        from app.web.semantic_layer_view import DeclaringModels, newest_by_slug, object_id, projected_metric_ids

        newest = newest_by_slug(readable_semantic_model_rows(user, conn, surface="/metric-catalog"))
        declaring = DeclaringModels(newest.values())
        found: dict[str, dict[str, str]] = {}
        for slug, row in newest.items():
            for metric_id, name in projected_metric_ids(row).items():
                found[metric_id] = {
                    "slug": slug,
                    "title": declaring.title(slug),
                    "href": f"/semantic-layer/{quote(slug)}/{object_id('metric', quote(name))}",
                }
        return found
    except Exception:  # noqa: BLE001
        return {}


def person_credential(request: Request, user: Any) -> bool:
    try:
        require_person_credential(request, user)
    except HTTPException:
        return False
    return True


def is_admin(user: Any) -> bool:
    return not isinstance(user, PRINCIPAL_TYPES) and is_admin_session(user)


def capabilities_for(person: bool, caller_id: str | None, admin: bool, owner_user_id: str | None) -> dict[str, bool]:
    return {
        "can_manage": person and (admin or (owner_user_id is not None and caller_id == owner_user_id)),
        "can_assign_owner": person and admin,
    }


def detail_extras(metric: dict[str, Any], block: dict[str, Any], request: Request, user: Any, conn: Any):
    info = model_provenance(user, conn).get(metric["id"])
    owner = block.get("owner")
    available = block.get("state") != STATE_UNAVAILABLE
    return {
        "domain": "" if info else str(metric.get("category") or ""),
        "model": info,
        "capabilities": capabilities_for(
            person_credential(request, user),
            user.get("id") if isinstance(user, dict) else None,
            is_admin(user),
            owner["user_id"] if owner else None,
        )
        if available
        else NO_CAPABILITIES,
    }


def _matches_query(row: dict[str, Any], needle: str) -> bool:
    haystack = [
        row.get("name"),
        row.get("display_name"),
        row.get("description_text"),
        row.get("domain"),
        *(row.get("synonyms") or [] if isinstance(row.get("synonyms"), list) else []),
    ]
    return needle in str(row.get("id") or "").lower() or any(needle in str(v or "").lower() for v in haystack)


def attention_reasons(block: dict[str, Any], caller_id: str | None, admin: bool) -> list[str]:
    owner = block.get("owner")
    if owner is None:
        return ["no_owner"] if admin else []
    reasons = []
    if block["state"] == "lapsed" and admin:
        reasons.append("approval_lapsed")
    if owner["user_id"] == caller_id and block["state"] in ("none", "lapsed"):
        reasons.append("your_approval_needed")
    return reasons


def _load_governance():
    try:
        owners = {row["metric_id"]: row for row in metric_owners_repo().list_all()}
        active: dict[str, list[dict[str, Any]]] = {}
        for approval in metric_approvals_repo().list_all_active():
            active.setdefault(approval["metric_id"], []).append(approval)
        policies = metric_execution_policies_repo().list_all()
    except RequiresPostgresBackend:
        return None
    emails = approver_emails([approval for rows in active.values() for approval in rows])
    return owners, active, emails, policies


def _tally(values) -> dict[str, int]:
    counts: dict[str, int] = {}
    for value in values:
        if value:
            counts[value] = counts.get(value, 0) + 1
    return dict(sorted(counts.items()))


def build_catalog(
    request: Request,
    user: Any,
    conn: Any,
    *,
    category: str | None,
    view: str,
    include: set[str],
    q: str | None,
    domain: list[str] | None,
    source: list[str] | None,
    model: list[str] | None = None,
    no_model: bool = False,
    owner: str | None,
    state: str | None,
    preset: str | None,
) -> dict[str, Any]:
    provenance = model_provenance(user, conn)
    rows = []
    for metric in readable_metrics(user, conn, category):
        row = with_description_text(metric)
        info = provenance.get(row["id"])
        row["model"] = info
        row["domain"] = "" if info else str(row.get("category") or "")
        row["model_key"] = info["slug"] if info else ""
        row["source"] = str(row.get("source") or "manual")
        rows.append(row)

    needle = (q or "").strip().lower()
    if needle:
        rows = [r for r in rows if _matches_query(r, needle)]

    wants_governance = "approval" in include or any((owner, state, preset))
    governance = _load_governance() if wants_governance else None
    caller_id = user.get("id") if isinstance(user, dict) else None
    admin = is_admin(user)
    person = person_credential(request, user)

    blocks: dict[str, dict[str, Any]] = {}
    attention: dict[str, list[str]] = {}
    caps: dict[str, dict[str, bool]] = {}
    if wants_governance:
        for row in rows:
            if governance is None:
                blocks[row["id"]] = dict(UNAVAILABLE_BLOCK)
                caps[row["id"]] = dict(NO_CAPABILITIES)
                continue
            owners, active, emails, policies = governance
            owner_row = owners.get(row["id"])
            blocks[row["id"]] = evaluate_approval(
                row, active.get(row["id"], []), owner_row, emails, **policy_fields(policies.get(row["id"]))
            )
            caps[row["id"]] = capabilities_for(
                person, caller_id, admin, owner_row["owner_user_id"] if owner_row else None
            )
            attention[row["id"]] = attention_reasons(blocks[row["id"]], caller_id, admin)

    facets = {
        "domain": _tally(r["domain"] for r in rows),
        "source": _tally(r["source"] for r in rows),
        "model": _tally(r["model_key"] for r in rows),
        "no_model": {"count": sum(1 for r in rows if not r["model_key"])},
    }
    if governance is not None:
        facets["owner"] = {
            "mine": sum(1 for b in blocks.values() if b["owner"] and b["owner"]["user_id"] == caller_id),
            "unassigned": sum(1 for b in blocks.values() if b["owner"] is None),
            "all": len(rows),
        }
        facets["state"] = _tally(b["state"] for b in blocks.values())
        facets["attention"] = {"count": sum(1 for reasons in attention.values() if reasons)}

    def keep(row: dict[str, Any]) -> bool:
        if domain and row["domain"] not in domain:
            return False
        if source and row["source"] not in source:
            return False
        if (model or no_model) and not (row["model_key"] in (model or []) if row["model_key"] else no_model):
            return False
        if governance is None:
            return True
        block = blocks[row["id"]]
        if owner == "mine" and not (block["owner"] and block["owner"]["user_id"] == caller_id):
            return False
        if owner == "unassigned" and block["owner"] is not None:
            return False
        if state and block["state"] != state:
            return False
        return not (preset == "attention" and not attention[row["id"]])

    rows = [r for r in rows if keep(r)]

    shaped = []
    for row in rows:
        if view == "summary":
            out = {key: row.get(key) for key in (*SUMMARY_FIELDS, "domain", "model")}
        else:
            out = {k: v for k, v in row.items() if k != "model_key"}
        if wants_governance:
            block = dict(blocks[row["id"]])
            if view == "summary":
                block.pop("contract", None)
            out["approval"] = block
            out["capabilities"] = caps[row["id"]]
            out["attention_reasons"] = attention.get(row["id"], [])
        shaped.append(out)

    result: dict[str, Any] = {"metrics": shaped, "count": len(shaped)}
    if wants_governance:
        result["governance"] = governance is not None
    if view == "summary":
        result["facets"] = facets
    return result
