from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from src.artifacts import query_timing, row_cap
from src.artifacts.data_reads import read_once_per_request
from src.artifacts.missing_columns import qualified

READER_SELF = "self"
READER_VIEW_AS = "view_as"
READER_NON_INTERACTIVE = "non_interactive"

ERROR_MESSAGES: dict[str, str] = {
    "access_policy": "An access policy on this data could not be applied, so no numbers are shown.",
    "refresh_failed": "The last refresh of this query did not finish.",
    row_cap.CODE: "This query returns more rows than live data allows, so no numbers are shown.",
}
_POLICY_PREFIX = "an access policy on this query's data could not be applied"
_SOURCE_ID = re.compile(r"[A-Za-z0-9_.:-]{1,128}")
_ACTIVE_JOB_STATUSES = ("queued", "running")

SCOPE_SHARED = "shared"
SCOPE_PERSONAL = "personal"
SCOPE_NONE = "none"
REASON_NO_LIVE_DATA = "no_live_data"
REASON_HELD = "held"
REASON_NOT_OBSERVABLE = "not_observable_to_this_credential"
REASON_NEVER_RUN = "never_run"
REASON_NO_KEPT_RESULT = "no_kept_result"
REASON_VERSION_NOT_CURRENT = "version_not_current"
REASON_COMPUTED_ON_READ = "computed_on_read"
QUERY_COMPUTED_ON_READ = "computed_on_read"

FRAME_CONNECTED = "connected"
FRAME_DISCONNECTED = "disconnected"
FRAME_UNKNOWN = "unknown"


@dataclass(frozen=True)
class Caller:
    kind: str
    person: dict | None
    level: str


def safe_error(text: Any, code: Any = None) -> dict[str, str] | None:
    if not text:
        return None
    if code != row_cap.CODE:
        code = "access_policy" if str(text).startswith(_POLICY_PREFIX) else "refresh_failed"
    return {"code": code, "message": ERROR_MESSAGES[code]}


def _source_id(value: Any) -> str | None:
    return value if isinstance(value, str) and _SOURCE_ID.fullmatch(value) else None


def _text(value: Any, limit: int = 200) -> str | None:
    return value[:limit] if isinstance(value, str) and value else None


def _moment(value: Any) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(value) if isinstance(value, str) and value else None
    except ValueError:
        return None
    if parsed is None:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _numbers(manifest: dict) -> dict[str, Any]:
    now = datetime.now(UTC)
    oldest: datetime | None = None
    oldest_text: str | None = None
    earlier_day = False
    failed: list[str] = []
    withheld: list[str] = []
    not_computed: list[str] = []
    for query in manifest.get("queries") or []:
        name = _text(query.get("name")) or ""
        refreshed = query.get("refreshed_at")
        refused = isinstance(query.get("refusal"), dict)
        if query.get("withheld"):
            withheld.append(name)
            continue
        if not refreshed:
            (withheld if query.get("last_error") or refused else not_computed).append(name)
            continue
        if query.get("last_error"):
            failed.append(name)
        run_date = query.get("run_date")
        if isinstance(run_date, str) and run_date < now.date().isoformat():
            earlier_day = True
        shown = query.get("as_of") or refreshed
        moment = _moment(shown)
        if moment is not None and (oldest is None or moment < oldest):
            oldest, oldest_text = moment, str(shown)
    interval = manifest.get("refresh_min_interval_s")
    aged = oldest is not None and isinstance(interval, int) and (now - oldest).total_seconds() > interval
    return {
        "oldest_as_of": oldest_text,
        "as_of_due": oldest is not None and (earlier_day or aged),
        "failed_updates": failed,
        "withheld": withheld,
        "not_computed": not_computed,
    }


def summarise(manifest: dict) -> dict[str, Any]:
    newest: str | None = None
    stalest_s: int | None = None
    stalest_at: str | None = None
    attempt: str | None = None
    truncated = incomplete = stale = False
    last_error: dict[str, Any] | None = None
    refusals: list[dict[str, Any]] = []
    missing: list[dict[str, Any]] = []
    for query in manifest.get("queries") or []:
        if query.get("withheld"):
            continue
        refusal = query.get("refusal") if isinstance(query.get("refusal"), dict) else None
        if query.get("complete") is False and refusal is None:
            incomplete = True
        if query.get("stale"):
            stale = True
        missing.extend(
            {"query": _text(query.get("name")), "column": _text(column)}
            for column in qualified(query.get("missing_columns"))
        )
        if refusal is not None and refusal.get("kind"):
            refusals.append(
                {
                    "query": _text(query.get("name")),
                    "kind": str(refusal["kind"]),
                    "source": _text(refusal.get("source")),
                    "source_id": _source_id(refusal.get("source_id")),
                    "refreshed_at": query.get("refreshed_at"),
                }
            )
        refreshed = query.get("refreshed_at")
        if refreshed and (newest is None or refreshed > newest):
            newest = refreshed
        seconds = query.get("stale_seconds")
        if isinstance(seconds, int) and (stalest_s is None or seconds > stalest_s):
            stalest_s = seconds
            stalest_at = refreshed or None
        tried = query.get("last_attempt_at")
        if tried and (attempt is None or str(tried) > attempt):
            attempt = str(tried)
        if query.get("last_error") and last_error is None:
            error = safe_error(query["last_error"], query.get("error_code"))
            if error is not None:
                last_error = {"query": _text(query.get("name")), **error}
        if query.get("truncated"):
            truncated = True
    return {
        "refreshed_at": newest,
        "oldest_refreshed_at": stalest_at,
        "stale_seconds": stalest_s,
        "last_attempt_at": attempt,
        "truncated": truncated,
        "incomplete": incomplete,
        "stale": stale,
        "last_error": last_error,
        "refusals": refusals,
        "missing_columns": missing,
        **_numbers(manifest),
    }


def last_attempt(manifest: dict, at: str | None) -> dict[str, Any] | None:
    if at is None:
        return None
    tried = [
        q for q in manifest.get("queries") or [] if not q.get("withheld") and str(q.get("last_attempt_at") or "") == at
    ]
    failed = any(q.get("last_error") for q in tried)
    return {"at": at, "outcome": "failed" if failed else "succeeded"}


def shared_refresh_state(artifact_id: str) -> str:
    from src.artifacts.live_data import REFRESH_JOB_KIND
    from src.repositories import jobs_repo

    own = f"{REFRESH_JOB_KIND}:{artifact_id}"
    auto = f"{REFRESH_JOB_KIND}:auto:{artifact_id}"
    repo = jobs_repo()
    rows = list(repo.list_by_idempotency_prefix(own, statuses=_ACTIVE_JOB_STATUSES))
    rows += list(repo.list_by_idempotency_prefix(auto, statuses=_ACTIVE_JOB_STATUSES))
    statuses = {
        str(row.get("status"))
        for row in rows
        if row.get("idempotency_key") in (own, auto) or str(row.get("idempotency_key") or "").startswith(own + ":head")
    }
    if "running" in statuses:
        return "running"
    if "queued" in statuses:
        return "queued"
    return "idle"


def _hold(reader_pub: dict, version: int) -> dict | None:
    if (reader_pub.get("data_mode") or "none") != "viewer":
        return None
    from src.artifacts.code_review import viewer_hold

    return viewer_hold(reader_pub, version, schedule=False)


def _contact(artifact: dict) -> dict[str, Any]:
    from app.artifacts.access import person_label
    from app.instance_config import get_instance_support
    from src.repositories import users_repo

    owner = users_repo().get_by_id(str(artifact.get("owner_user_id") or "")) or {}
    return {
        "owner_name": person_label(owner, signed_in=True, fallback=None),
        "owner_email": owner.get("email") or None,
        "support": bool(get_instance_support()),
    }


def _query_state(query: dict) -> str:
    refusal = query.get("refusal")
    if isinstance(refusal, dict) and refusal.get("kind"):
        return "refused"
    if query.get("withheld"):
        return "withheld"
    if query.get("refreshed_at"):
        return "ready"
    if query.get("last_error") or query.get("last_attempt_at"):
        return "failed"
    return "not_run"


def query_states(manifest: dict) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for query in manifest.get("queries") or []:
        refusal = query.get("refusal") if isinstance(query.get("refusal"), dict) else {}
        out.append(
            {
                "name": _text(query.get("name")) or "",
                "state": _query_state(query),
                "row_count": (
                    query.get("row_count")
                    if isinstance(query.get("row_count"), int) and not query.get("withheld")
                    else None
                ),
                "refreshed_at": query.get("refreshed_at") or None,
                "stale_seconds": query.get("stale_seconds") if isinstance(query.get("stale_seconds"), int) else None,
                "last_attempt_at": query.get("last_attempt_at") or None,
                **query_timing.of(query),
                "error": safe_error(query.get("last_error"), query.get("error_code")),
                "refusal_kind": _text(refusal.get("kind"), 64),
            }
        )
    return out


def scope_of(out: dict[str, Any], caller: Caller) -> tuple[str, str | None]:
    mode = out.get("mode") or "none"
    if mode == "none":
        return SCOPE_NONE, REASON_NO_LIVE_DATA
    if out.get("held"):
        return SCOPE_NONE, REASON_HELD
    if mode == "viewer" and not (caller.kind == READER_SELF and caller.person is not None):
        return SCOPE_NONE, REASON_NOT_OBSERVABLE
    scope = SCOPE_SHARED if mode == "shared" else SCOPE_PERSONAL
    if any(q["state"] != "not_run" for q in out.get("queries") or []):
        return scope, None
    return scope, REASON_NEVER_RUN if scope == SCOPE_SHARED else REASON_NO_KEPT_RESULT


def agent_status_for(live: Any, artifact: dict, version: int, caller: Caller, *, reader: Any) -> dict[str, Any]:
    from src.artifacts.code_review import reader_view

    reader_pub = reader_view(artifact)
    mode = reader_pub.get("data_mode") or "none"
    served = reader_pub.get("head_version")
    if mode != "none" and served is not None and int(served) != int(version):
        from src.artifacts.audience import require_audience

        require_audience(reader_pub, reader=reader)
        hold = _hold(reader_pub, version)
        return {
            "mode": mode,
            "version": version,
            "reader": caller.kind,
            "held": {"state": hold["state"], "message": hold["message"]} if hold else None,
            "queries": [],
            "scope": SCOPE_NONE,
            "reason": REASON_HELD if hold else REASON_VERSION_NOT_CURRENT,
            "served_version": int(served),
        }
    from src.artifacts.agent_access import computes_on_read

    on_read = computes_on_read(live, reader_pub)
    out = status_for(live, artifact, version, caller, reader=reader, with_queries=True, on_read=on_read)
    out.setdefault("queries", [])
    out["scope"], out["reason"] = scope_of(out, caller)
    if on_read and out["scope"] == SCOPE_PERSONAL:
        out["reason"] = REASON_COMPUTED_ON_READ
    out["served_version"] = int(served) if served is not None else None
    return out


@read_once_per_request
def status_for(
    live: Any,
    artifact: dict,
    version: int,
    caller: Caller,
    *,
    reader: Any,
    with_queries: bool = False,
    on_read: bool = False,
) -> dict[str, Any]:
    from app.artifacts.access import at_least
    from app.observability.metrics import artifact_live_phase
    from src.artifacts.code_review import reader_view, readers_message

    reader_pub = reader_view(artifact)
    mode = reader_pub.get("data_mode") or "none"
    out: dict[str, Any] = {"mode": mode, "version": version, "reader": caller.kind}
    if mode == "none":
        return out
    from src.artifacts.audience import require_audience

    with artifact_live_phase("audience"):
        require_audience(reader_pub, reader=reader)
    with artifact_live_phase("hold"):
        hold = _hold(reader_pub, version)
    own = caller.kind == READER_SELF and caller.person is not None
    if on_read and mode == "viewer":
        return _computed_on_read(live, artifact, reader_pub, version, caller, hold, own=own, listed=with_queries)
    if mode == "viewer":
        viewer = caller.person if own and hold is None else None
    else:
        viewer = caller.person if own else None
    from src.artifacts.data_approvals import open_manifest

    with artifact_live_phase("manifest"):
        computed = live.manifest_for(reader_pub, viewer=viewer)
    with artifact_live_phase("approvals"):
        manifest = open_manifest(reader_pub, reader, computed)
    per_reader = mode == "shared" or (own and hold is None)
    may_refresh = own and hold is None
    out["held"] = {"state": hold["state"], "message": hold["message"]} if hold else None
    out["readers_note"] = (
        readers_message(artifact, version, hold["state"] if hold else None)
        if at_least(caller.level, "manage")
        else None
    )
    out["contact"] = _contact(artifact) if hold else None
    out["can_refresh"] = bool(may_refresh and manifest.get("can_refresh"))
    out["next_allowed_at"] = manifest.get("next_allowed_at") if may_refresh else None
    out["refresh_min_interval_s"] = manifest.get("refresh_min_interval_s")
    out["has_fetches"] = any(q.get("over") == "fetches" for q in manifest.get("queries") or [])
    summary = summarise(manifest) if per_reader else summarise({"queries": []})
    out.update(summary)
    out["last_attempt"] = last_attempt(manifest, summary["last_attempt_at"]) if per_reader else None
    if with_queries:
        out["queries"] = query_states(manifest) if per_reader else []
    if mode == "shared":
        with artifact_live_phase("refresh_state"):
            out["refresh"] = {"state": shared_refresh_state(str(artifact["id"]))}
    elif may_refresh and out["has_fetches"]:
        with artifact_live_phase("refresh_state"):
            out["refresh"] = {"state": progress_for(live, artifact, version, caller).get("state", "idle")}
    elif may_refresh:
        out["refresh"] = {"state": "unobservable"}
    else:
        out["refresh"] = {"state": "idle"}
    return out


def _computed_on_read(
    live: Any, artifact: dict, reader_pub: dict, version: int, caller: Caller, hold: Any, *, own: bool, listed: bool
) -> dict[str, Any]:
    from app.artifacts.access import at_least
    from src.artifacts.code_review import readers_message

    out: dict[str, Any] = {"mode": "viewer", "version": version, "reader": caller.kind}
    out["held"] = {"state": hold["state"], "message": hold["message"]} if hold else None
    out["readers_note"] = (
        readers_message(artifact, version, hold["state"] if hold else None)
        if at_least(caller.level, "manage")
        else None
    )
    out["contact"] = _contact(artifact) if hold else None
    out["can_refresh"] = False
    out["has_fetches"] = False
    if listed:
        shown = own and hold is None
        names = [query.name for query in live.manifest(reader_pub).queries] if shown else []
        out["queries"] = [{"name": name, "state": QUERY_COMPUTED_ON_READ} for name in names]
    return out


def progress_for(live: Any, artifact: dict, version: int, caller: Caller) -> dict[str, Any]:
    from src.artifacts import fetch_live
    from src.artifacts.code_review import reader_view

    idle = {"state": "idle"}
    reader_pub = reader_view(artifact)
    if (reader_pub.get("data_mode") or "none") != "viewer" or caller.kind != READER_SELF or caller.person is None:
        return idle
    if _hold(reader_pub, version) is not None:
        return idle
    manifest = live.manifest(reader_pub)
    if not getattr(manifest, "fetches", None):
        return idle
    if fetch_live.gate_failure(manifest, caller.person, reader_pub) is not None:
        return idle
    return fetch_live.progress_for(live, reader_pub, manifest, caller.person)


def frame_ticket_claims(artifact: dict, *, user_id: str, number: int, page_id: str | None, binding: dict) -> dict:
    from app.artifacts.reader_auth import _head_queries_hash
    from src.artifacts.code_review import reader_view

    reader_pub = reader_view(artifact)
    return {
        "usr": str(user_id),
        "art": str(artifact["id"]),
        "ver": int(number),
        "pag": page_id or "",
        "gen": int(artifact.get("share_generation") or 0),
        "pep": int(artifact.get("password_epoch") or 0),
        "qh": _head_queries_hash(reader_pub),
        "bnd": dict(binding),
    }


def frame_state(ticket: str | None, artifact: dict, *, user_id: str | None, version: int, level: str) -> dict:
    from app.artifacts.access import at_least
    from app.artifacts.reader_auth import _head_queries_hash, code_binding_user
    from src.artifacts.code_review import reader_view
    from src.artifacts.secrets import password_active, read_frame_ticket

    claims = read_frame_ticket(ticket or "") if ticket else None
    if (
        claims is None
        or not user_id
        or str(claims.get("usr") or "") != user_id
        or str(claims.get("art") or "") != str(artifact["id"])
        or claims.get("pag")
        or claims.get("ver") != version
    ):
        return {"state": FRAME_UNKNOWN, "reason": None}
    if code_binding_user(claims.get("bnd"), user_id) is None:
        return {"state": FRAME_DISCONNECTED, "reason": "session_ended"}
    if int(claims.get("gen", -1)) != int(artifact.get("share_generation") or 0):
        return {"state": FRAME_DISCONNECTED, "reason": "sharing_changed"}
    if str(claims.get("qh") or "") != _head_queries_hash(reader_view(artifact)):
        return {"state": FRAME_DISCONNECTED, "reason": "queries_changed"}
    if (
        password_active(artifact)
        and not at_least(level, "manage")
        and int(claims.get("pep", -1)) != int(artifact.get("password_epoch") or 0)
    ):
        return {"state": FRAME_DISCONNECTED, "reason": "password_changed"}
    return {"state": FRAME_CONNECTED, "reason": None}
