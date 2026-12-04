from __future__ import annotations

import base64
import unicodedata
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import HTTPException, Request

from app.artifacts.access import human_id
from src.monitoring.notifications import reconcile_safely
from src.repositories import monitoring_repo


def require_enabled() -> None:
    from app.switches import switch_value

    if not switch_value("monitored_indicators"):
        raise HTTPException(
            404, detail={"error": "monitored_indicators_disabled", "message": "Indicator monitoring is off."}
        )


def _error(status: int, code: str, message: str) -> HTTPException:
    return HTTPException(status, detail={"error": code, "message": message})


def _set(set_id: str, user: Any, *, manage: bool = False) -> dict:
    from app.auth.session_principal import AgentPrincipal
    from src.monitoring.authority import may_manage_set, may_read_set

    require_enabled()
    row = monitoring_repo().get_set(set_id)
    if (
        row
        and row.get("scope") == "personal"
        and isinstance(user, AgentPrincipal)
        and row["owner_user_id"] == human_id(user)
    ):
        raise _error(
            403,
            "monitoring_personal_credential_required",
            "Personal monitoring needs your own sign-in or personal access token.",
        )
    allowed = may_manage_set if manage else may_read_set
    if row is None or not allowed(row, user):
        raise _error(404, "monitoring_set_not_found", "No accessible indicator set. List indicator sets first.")
    return row


def _page(rows: list[dict], limit: int, cursor: str | None) -> dict:
    offset = 0
    if cursor:
        try:
            offset = int(base64.urlsafe_b64decode(cursor.encode()).decode())
        except (ValueError, UnicodeError):
            raise _error(422, "invalid_cursor", "Use the next cursor returned by the previous page.") from None
        if offset < 0:
            raise _error(422, "invalid_cursor", "Use the next cursor returned by the previous page.")
    end = offset + limit
    return {
        "data": rows[offset:end],
        "total": len(rows),
        "has_more": len(rows) > end,
        "next_cursor": base64.urlsafe_b64encode(str(end).encode()).decode() if len(rows) > end else None,
    }


def _set_view(row: dict, user: Any, *, detail: bool = False) -> dict:
    from src.monitoring.authority import may_manage_set

    fields = (
        "id",
        "name",
        "scope",
        "owner_user_id",
        "group_ids",
        "agent_id",
        "cadence",
        "enabled",
        "config_revision",
        "current_evaluation_id",
        "next_due_at",
        "created_at",
        "updated_at",
    )
    result = {key: row.get(key) for key in fields}
    result["url"] = f"/dashboard?monitoring_set={row['id']}"
    result["capabilities"] = {"manage": may_manage_set(row, user), "evaluate": may_manage_set(row, user)}
    if detail:
        result["context"] = row.get("context", {})
        result["indicators"] = monitoring_repo().list_indicators(row["id"])
    return result


def list_sets(user: Any, query: str = "", limit: int = 25, cursor: str | None = None) -> dict:
    from src.monitoring.authority import may_read_set

    require_enabled()
    terms = _fold_search(query).split()
    rows = [
        _set_view(row, user)
        for row in monitoring_repo().list_sets()
        if may_read_set(row, user) and _matches_search(terms, row["name"])
    ]
    return _page(rows, limit, cursor)


def get_set(set_id: str, user: Any) -> dict:
    row = _set(set_id, user)
    view = _set_view(row, user, detail=True)
    current_id = row.get("current_evaluation_id")
    current = get_evaluation(current_id, user) if current_id else None
    latest = monitoring_repo().latest_evaluation(set_id)
    view["evaluation"] = current
    view["latest_evaluation"] = (
        current
        if latest and current and latest["id"] == current["id"]
        else get_evaluation(latest["id"], user)
        if latest
        else None
    )
    return view


def _fold_search(value: str) -> str:
    return "".join(char for char in unicodedata.normalize("NFD", value) if not "\u0300" <= char <= "\u036f").lower()


def _matches_search(terms: list[str], *parts: str) -> bool:
    haystack = _fold_search(" ".join(parts))
    return all(term in haystack for term in terms)


def _validate_config(payload: dict) -> None:
    from src.scheduler import is_valid_schedule, is_valid_timezone

    groups = payload.get("group_ids", [])
    if (payload.get("scope") == "shared") != bool(groups):
        raise _error(422, "invalid_audience", "A shared set needs groups; a personal set has no group audience.")
    cadence = payload.get("cadence", {})
    if not is_valid_schedule(cadence.get("schedule", "daily 07:00")) or not is_valid_timezone(
        cadence.get("timezone", "UTC")
    ):
        raise _error(422, "invalid_schedule", "Use a valid schedule and time zone.")


def save_set(payload: dict, user: Any, *, set_id: str | None = None, revision: int | None = None) -> dict:
    from app.auth.session_principal import AgentPrincipal
    from src.monitoring.authority import may_manage_set

    require_enabled()
    if isinstance(user, AgentPrincipal) and payload.get("scope", "personal") == "personal":
        raise _error(
            403,
            "monitoring_personal_credential_required",
            "Personal monitoring needs your own sign-in or personal access token.",
        )
    owner = human_id(user)
    if set_id:
        row = _set(set_id, user, manage=True)
        owner = row["owner_user_id"]
        payload = {**row, **payload}
        from src.monitoring.home_pins import is_home_pin_set

        if is_home_pin_set(row) and (payload.get("scope") != "personal" or payload.get("group_ids")):
            raise _error(
                409,
                "monitoring_home_pins_personal",
                "Home pin monitoring stays personal. Create a separate shared indicator set.",
            )
    _validate_config(payload)
    candidate = {**payload, "id": set_id or "new", "owner_user_id": owner}
    if not may_manage_set(candidate, user):
        raise _error(403, "monitoring_management_denied", "You cannot manage an indicator set for this audience.")
    from src.monitoring.authority import provision_default_evaluator, resolve_authority
    from src.monitoring.runtime import next_monitoring_due

    if not candidate.get("agent_id"):
        provision_default_evaluator(owner)
    resolve_authority({**candidate, "id": set_id or "new", "config_revision": (revision or 0) + 1})
    payload["next_due_at"] = next_monitoring_due(payload.get("cadence") or {}) if payload.get("enabled", True) else None
    row = monitoring_repo().save_set(owner, payload, set_id=set_id, expected_revision=revision)
    reconcile_safely(set_id=row["id"])
    return _set_view(row, user, detail=True)


def delete_set(set_id: str, user: Any) -> dict:
    from src.monitoring.home_pins import is_home_pin_set, remove_home_pins

    target = _set(set_id, user, manage=True)
    if is_home_pin_set(target):
        remove_home_pins(human_id(user), user=user)
    monitoring_repo().delete_set(set_id)
    reconcile_safely(set_id=set_id)
    return {"id": set_id, "deleted": True}


def save_indicator(
    set_id: str,
    payload: dict,
    user: Any,
    *,
    indicator_id: str | None = None,
    revision: int | None = None,
    request: Request | None = None,
) -> dict:
    target = _set(set_id, user, manage=True)
    from src.monitoring.sources import validate_indicator_source

    from src.monitoring.home_pins import is_home_pin_set, source_home_pin_id, sync_existing_home_pins

    unchanged = False
    if indicator_id:
        old = monitoring_repo().get_indicator(indicator_id)
        if old is None or old["set_id"] != set_id:
            raise _error(404, "indicator_not_found", "No accessible indicator. Open its indicator set first.")
        source = payload.get("source") or old["source"]
        if source_home_pin_id(old["source"]):
            canonical = {key: value for key, value in old["source"].items() if not key.startswith("_")}
            if source != old["source"] and source != canonical:
                raise _error(
                    409,
                    "monitoring_home_pin_source_immutable",
                    "This indicator follows a Home pin. Unpin that number and pin a different source to replace it.",
                )
            source = old["source"]
        payload = {**payload, "source": source}
        unchanged = source == old["source"]
    if not unchanged:
        validate_indicator_source(target, payload["source"], user)
    if not indicator_id and is_home_pin_set(target):
        from app.api.home_pins import add_home_pin

        pin, _created = add_home_pin(payload["source"], user, request=request, allow_monitoring_credential=True)
        sync_existing_home_pins(human_id(user))
        derived = next(
            (
                row
                for row in monitoring_repo().list_indicators(set_id)
                if source_home_pin_id(row["source"]) == pin["id"]
            ),
            None,
        )
        if derived is None:
            raise _error(
                503,
                "monitoring_home_pin_setup_pending",
                "Your number is pinned. Monitoring setup is pending; retry this request shortly.",
            )
        indicator_id = derived["id"]
        payload = {**payload, "source": derived["source"]}
    row = monitoring_repo().save_indicator(set_id, payload, indicator_id=indicator_id, expected_revision=revision)
    reconcile_safely(set_id=set_id)
    return row


def delete_indicator(indicator_id: str, user: Any, revision: int | None = None) -> dict:
    row = monitoring_repo().get_indicator(indicator_id)
    if row is None:
        raise _error(404, "indicator_not_found", "No accessible indicator. List indicator sets first.")
    _set(row["set_id"], user, manage=True)
    from src.monitoring.home_pins import remove_home_pin, source_home_pin_id

    pin_id = source_home_pin_id(row["source"])
    if pin_id:
        remove_home_pin(human_id(user), pin_id, expected_revision=revision, user=user)
    else:
        monitoring_repo().delete_indicator(row["set_id"], indicator_id, expected_revision=revision)
    reconcile_safely(set_id=row["set_id"])
    return {"id": indicator_id, "deleted": True}


def get_selection(user: Any) -> dict:
    require_enabled()
    selection = monitoring_repo().selection(human_id(user))
    from src.monitoring.authority import may_read_set

    visible = {row["id"] for row in monitoring_repo().list_sets() if may_read_set(row, user)}
    return {
        "set_ids": [value for value in selection["set_ids"] if value in visible],
        "indicator_ids": [
            value
            for value in selection["indicator_ids"]
            if (row := monitoring_repo().get_indicator(value)) is not None and row["set_id"] in visible
        ],
    }


def update_selection(user: Any, payload: dict) -> dict:
    from src.monitoring.home_pins import is_home_pin_set, remove_home_pin, remove_home_pins, source_home_pin_id

    set_id = payload.get("set_id")
    indicator_id = payload.get("indicator_id")
    if bool(set_id) == bool(indicator_id):
        raise _error(422, "invalid_selection", "Choose one indicator set or one indicator.")
    if indicator_id:
        row = monitoring_repo().get_indicator(indicator_id)
        if row is None:
            raise _error(404, "indicator_not_found", "No accessible indicator. List indicator sets first.")
        _set(row["set_id"], user)
        pin_id = source_home_pin_id(row["source"])
        if not payload["selected"] and pin_id:
            _set(row["set_id"], user, manage=True)
            remove_home_pin(human_id(user), pin_id, user=user)
            reconcile_safely(user_id=human_id(user))
            return get_selection(user)
    else:
        target = _set(str(set_id), user)
        if not payload["selected"] and is_home_pin_set(target):
            _set(str(set_id), user, manage=True)
            remove_home_pins(human_id(user), user=user)
            reconcile_safely(user_id=human_id(user))
            return get_selection(user)
    monitoring_repo().select(human_id(user), set_id=set_id, indicator_id=indicator_id, selected=payload["selected"])
    reconcile_safely(user_id=human_id(user))
    return get_selection(user)


LAST_KNOWN_MAX_AGE = timedelta(days=30)


def _resolved(target: dict) -> tuple[Any, dict] | None:
    from src.monitoring.authority import resolve_authority

    try:
        principal, proof, _agent = resolve_authority(target)
    except Exception:
        return None
    return principal, proof


def _last_known(target: dict, row: dict, resolved: tuple[Any, dict] | None) -> dict | None:
    from src.monitoring.authority import unchanged_access_indicators

    stored = row.get("result") or {}
    if not stored.get("observations"):
        return None
    try:
        checked_at = datetime.fromisoformat(str(stored.get("evaluated_at")).replace("Z", "+00:00"))
        checked_at = checked_at.replace(tzinfo=UTC) if checked_at.tzinfo is None else checked_at
    except ValueError:
        return None
    if datetime.now(UTC) - checked_at > LAST_KNOWN_MAX_AGE:
        return None
    visible = unchanged_access_indicators(target, row.get("authority_proof") or {}, resolved)
    if not visible:
        return None
    names = {indicator["id"]: indicator["name"] for indicator in monitoring_repo().list_indicators(target["id"])}
    observations = [
        {**observation, "name": names[observation["indicator_id"]], "status": "stale"}
        for observation in deepcopy(stored["observations"])
        if observation.get("indicator_id") in visible
        and observation["indicator_id"] in names
        and observation.get("status") != "unavailable"
    ]
    if not observations:
        return None
    return {"evaluated_at": stored.get("evaluated_at"), "observations": observations}


def get_evaluation(evaluation_id: str, user: Any) -> dict:
    from src.monitoring.authority import proof_is_current

    require_enabled()
    row = monitoring_repo().get_evaluation(evaluation_id)
    if row is None:
        raise _error(404, "evaluation_not_found", "No accessible evaluation. Open its indicator set first.")
    target = _set(row["set_id"], user)
    fields = ("id", "set_id", "status", "config_revision", "created_at", "started_at", "finished_at", "error_code")
    result = {key: row.get(key) for key in fields}
    resolved = _resolved(target) if row.get("result") is not None else None
    current = (
        row.get("result") is not None
        and row.get("config_revision") == target["config_revision"]
        and resolved is not None
        and proof_is_current(target, row.get("authority_proof") or {}, resolved)
    )
    result["result"] = row.get("result") if current else None
    result["outdated"] = bool(row.get("result")) and not current
    result["last_known"] = _last_known(target, row, resolved) if result["outdated"] and resolved else None
    result["data_stale"] = False
    if result["result"]:
        projected = deepcopy(result["result"])
        for observation in projected.get("observations", []):
            stamp = observation.get("refreshed_at")
            try:
                instant = datetime.fromisoformat(str(stamp).replace("Z", "+00:00"))
                instant = instant.replace(tzinfo=UTC) if instant.tzinfo is None else instant
                stale = (datetime.now(UTC) - instant).total_seconds() > int(
                    observation.get("source", {}).get("stale_after_s") or 172800
                )
            except (TypeError, ValueError):
                stale = True
            if observation.get("status") == "ready" and stale:
                observation["status"] = "stale"
            result["data_stale"] = result["data_stale"] or observation.get("status") != "ready"
        result["result"] = projected
    return result


def _finding(finding_id: str, user: Any, evaluations: dict[str, dict] | None = None) -> dict:
    require_enabled()
    row = monitoring_repo().get_finding(finding_id)
    if row is None:
        raise _error(404, "finding_not_found", "No accessible finding. Read your indicator brief first.")
    cached = evaluations if evaluations is not None else {}
    if row["evaluation_id"] not in cached:
        cached[row["evaluation_id"]] = get_evaluation(row["evaluation_id"], user)
    evaluation = cached[row["evaluation_id"]]
    if evaluation["outdated"] or evaluation["result"] is None:
        raise _error(404, "finding_not_found", "This finding is no longer available. Evaluate the indicator set again.")
    return row


def list_findings(
    user: Any, set_id: str | None = None, limit: int = 25, cursor: str | None = None, finding_id: str | None = None
) -> dict:
    require_enabled()
    if set_id:
        _set(set_id, user)
    if finding_id:
        row = _finding(finding_id, user)
        return _page([row] if not set_id or row["set_id"] == set_id else [], limit, cursor)
    result = []
    evaluations: dict[str, dict] = {}
    for row in monitoring_repo().list_findings(set_id=set_id):
        try:
            result.append(_finding(row["id"], user, evaluations))
        except HTTPException as exc:
            personal_credential = (
                exc.status_code == 403
                and isinstance(exc.detail, dict)
                and exc.detail.get("error") == "monitoring_personal_credential_required"
            )
            if exc.status_code != 404 and not personal_credential:
                raise
    return _page(result, limit, cursor)


def acknowledge(user: Any, finding_id: str, revision: int) -> dict:
    _finding(finding_id, user)
    result = monitoring_repo().acknowledge(human_id(user), finding_id, revision)
    reconcile_safely(user_id=human_id(user))
    return result


def snooze(user: Any, finding_id: str, revision: int, until: datetime) -> dict:
    _finding(finding_id, user)
    if until.tzinfo is None or until <= datetime.now(UTC):
        raise _error(422, "invalid_snooze", "Choose a future time including its time zone.")
    result = monitoring_repo().snooze(human_id(user), finding_id, revision, until)
    reconcile_safely(user_id=human_id(user))
    return result


def delivered(user: Any, client_id: str, revisions: list[dict]) -> dict:
    for item in revisions:
        _finding(item["finding_id"], user)
    return {"delivered": monitoring_repo().delivered(human_id(user), client_id, revisions)}


def brief(user: Any, limit: int = 25, cursor: str | None = None, client_id: str = "default", query: str = "") -> dict:
    from src.monitoring.authority import may_read_set

    require_enabled()
    repo = monitoring_repo()
    uid = human_id(user)
    selection = repo.selection(uid)
    chosen_sets = set(selection["set_ids"])
    chosen_indicators = set(selection["indicator_ids"])
    candidate_sets = repo.list_sets(selection=selection) if chosen_sets or chosen_indicators else []
    receipts = (
        {(row["finding_id"], row["attention_revision"]) for row in repo.delivery_receipts(uid, client_id)}
        if candidate_sets
        else set()
    )
    sets = []
    findings = []
    evaluations: dict[str, dict] = {}
    terms = _fold_search(query).split()
    now = datetime.now(UTC)
    for row in candidate_sets:
        if not may_read_set(row, user):
            continue
        indicators = repo.list_indicators(row["id"])
        selected = [item for item in indicators if row["id"] in chosen_sets or item["id"] in chosen_indicators]
        if not selected and row["id"] not in chosen_sets:
            continue
        if terms:
            selected = [
                item
                for item in selected
                if _matches_search(
                    terms,
                    row["name"],
                    item["name"],
                    str(item["source"].get("metric_id") or ""),
                    str(item["source"].get("query_name") or ""),
                    str(item["source"].get("key") or ""),
                )
            ]
            if not selected:
                continue
        view = _set_view(row, user)
        view["following_set"] = row["id"] in chosen_sets
        view["indicators"] = selected
        view["evaluation"] = (
            get_evaluation(row["current_evaluation_id"], user) if row.get("current_evaluation_id") else None
        )
        if view["evaluation"]:
            evaluations[view["evaluation"]["id"]] = view["evaluation"]
        latest = repo.latest_evaluation(row["id"])
        if latest and latest["id"] not in evaluations:
            evaluations[latest["id"]] = get_evaluation(latest["id"], user)
        view["latest_evaluation"] = evaluations[latest["id"]] if latest else None
        sets.append(view)
        selected_ids = {item["id"] for item in selected}
        for finding in repo.list_findings(set_id=row["id"]):
            if finding["indicator_id"] not in selected_ids:
                continue
            try:
                finding = _finding(finding["id"], user, evaluations)
            except HTTPException as exc:
                if exc.status_code == 404:
                    continue
                raise
            state = repo.finding_state(uid, finding["id"]) or {}
            revision = finding["attention_revision"]
            snoozed_until = state.get("snoozed_until")
            if isinstance(snoozed_until, str):
                snoozed_until = datetime.fromisoformat(snoozed_until)
            acknowledged = state.get("acknowledged_revision", 0) >= revision
            snoozed = state.get("snoozed_revision") == revision and snoozed_until is not None and snoozed_until > now
            is_delivered = (finding["id"], revision) in receipts
            findings.append(
                {
                    **finding,
                    "acknowledged": acknowledged,
                    "snoozed": snoozed,
                    "snoozed_until": snoozed_until,
                    "delivered": is_delivered,
                    "new": finding["status"] == "open" and not acknowledged and not snoozed and not is_delivered,
                }
            )
    page = _page(sets, limit, cursor)
    visible_ids = {row["id"] for row in page["data"]}
    return {
        **page,
        "findings": [row for row in findings if row["set_id"] in visible_ids],
        "selected_count": sum(len(row["indicators"]) for row in sets),
        "attention_count": sum(
            row["status"] == "open" and not row["acknowledged"] and not row["snoozed"] for row in findings
        ),
        "new_count": sum(row["new"] for row in findings),
        "origin": "server",
    }
