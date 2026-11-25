from __future__ import annotations

import json
import logging
import uuid
from datetime import datetime
from typing import Any

from src.artifacts.secrets import mint_engagement_token, read_engagement_token
from src.artifacts.utm import UTM_PARAMS

log = logging.getLogger(__name__)

REPORT_MAX_BYTES = 4096
SCROLL_MODES = ("document", "element", "none")
INGRESS_RATE_LIMIT = "6000/minute"
IP_RATE_LIMIT = "600/minute"
TOKEN_RATE_LIMIT = "60/hour"
NAMED_REPORT_RATE_LIMIT = "30/minute"
MAX_SEQ = 2**31 - 1
MAX_ACTIVE_SECONDS = 7 * 24 * 3600
CLOSE_BATCHES_PER_RUN = 20
CLOSE_BATCH = 500

_DEFAULTS = {
    "idle_seconds": 60,
    "report_seconds": 15,
    "close_minutes": 15,
    "min_active_seconds": 10,
    "max_new_visits_per_hour": 500,
}


def settings() -> dict[str, int]:
    from app.instance_config import get_value

    configured = {
        "idle_seconds": get_value("artifacts", "engagement", "idle_seconds", default=None),
        "report_seconds": get_value("artifacts", "engagement", "report_seconds", default=None),
        "close_minutes": get_value("artifacts", "engagement", "close_minutes", default=None),
        "min_active_seconds": get_value("artifacts", "engagement", "min_active_seconds", default=None),
        "max_new_visits_per_hour": get_value("artifacts", "engagement", "max_new_visits_per_hour", default=None),
    }
    return {
        key: raw if isinstance(raw, int) and not isinstance(raw, bool) and raw > 0 else _DEFAULTS[key]
        for key, raw in configured.items()
    }


def _on_postgres() -> bool:
    from src.repositories import use_pg

    return use_pg()


def measuring_open(artifact: dict) -> bool:
    from app.artifacts.access import artifacts_enabled

    return (
        _on_postgres()
        and artifacts_enabled()
        and artifact.get("status") != "trashed"
        and bool(artifact.get("readership_enabled"))
    )


def link_open(artifact: dict) -> bool:
    from app.artifacts.access import public_link_active
    from app.instance_config import artifacts_config

    return (
        measuring_open(artifact)
        and public_link_active(artifact)
        and artifacts_config().get("external_access") != "deny"
    )


def mint_visit(
    artifact: dict, *, version_number: int | None, page_id: str | None, utm: dict[str, str]
) -> tuple[str, dict[str, int]]:
    token = mint_engagement_token(
        artifact, visit_id=str(uuid.uuid4()), version_number=version_number, page_id=page_id, utm=utm
    )
    return token, settings()


def mint_named_visit(
    artifact: dict,
    *,
    user_id: str,
    binding: dict[str, Any],
    version_number: int | None,
    page_id: str | None,
    utm: dict[str, str],
) -> tuple[str, dict[str, int]]:
    from src.repositories import artifact_visits_repo

    visit_id = str(uuid.uuid4())
    admitted = artifact_visits_repo().admit_named(
        visit_id=visit_id,
        artifact_id=str(artifact["id"]),
        user_id=user_id,
        reader_binding=binding,
        page_id=page_id,
        version_number=version_number,
        utm=utm,
    )
    if not admitted:
        raise RuntimeError("visit not admitted")
    token = mint_engagement_token(
        artifact, visit_id=visit_id, version_number=version_number, page_id=page_id, utm=utm, named=True
    )
    return token, settings()


def _int_in(value: Any, low: int, high: int) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and low <= value <= high


def parse_report(raw: bytes) -> dict[str, Any] | None:
    try:
        report = json.loads(raw)
    except (ValueError, RecursionError):
        return None
    if not isinstance(report, dict):
        return None
    token = report.get("token")
    seq = report.get("seq")
    active = report.get("active_seconds")
    scroll = report.get("scroll_pct")
    mode = report.get("scroll_mode")
    interacted = report.get("interacted")
    if not isinstance(token, str) or not token:
        return None
    if not _int_in(seq, 1, MAX_SEQ) or not _int_in(active, 0, MAX_ACTIVE_SECONDS):
        return None
    if mode not in SCROLL_MODES or not isinstance(interacted, bool):
        return None
    if scroll is not None and not _int_in(scroll, 0, 100):
        return None
    if mode == "none" or scroll is None:
        scroll, mode = None, "none"
    return {
        "token": token,
        "seq": seq,
        "active_seconds": active,
        "scroll_pct": scroll,
        "scroll_mode": mode,
        "interacted": interacted,
    }


def _token_binds(claims: dict, artifact: dict, share_id: str) -> bool:
    return (
        str(claims.get("art") or "") == str(artifact["id"])
        and str(claims.get("shr") or "") == share_id
        and artifact.get("share_id") == share_id
        and claims.get("gen") == int(artifact.get("share_generation") or 0)
        and claims.get("pep") == int(artifact.get("password_epoch") or 0)
    )


def _verified_claims(raw: bytes) -> tuple[dict[str, Any], dict[str, Any]] | None:
    report = parse_report(raw)
    if report is None:
        return None
    claims = read_engagement_token(report["token"])
    if claims is None or not claims.get("vis"):
        return None
    return report, claims


def named_visit_id(raw: bytes) -> str | None:
    verified = _verified_claims(raw)
    if verified is None or verified[1].get("nam") is not True:
        return None
    return str(verified[1]["vis"])


def _named_reader_holds(visit_id: str, artifact: dict) -> bool:
    from app.artifacts.access import at_least
    from app.artifacts.reader_auth import binding_holds, bound_reader, reader_level
    from src.artifacts.audience import live_audience_covers, reader_open
    from src.repositories import artifact_visits_repo, users_repo

    row = artifact_visits_repo().open_named(visit_id)
    if row is None or str(row["artifact_id"]) != str(artifact["id"]):
        return False
    user_id = str(row["user_id"])
    user = users_repo().get_by_id(user_id)
    if user is None or not bool(user.get("active", True)) or user.get("deactivated_at"):
        return False
    binding = row["reader_binding"]
    if not isinstance(binding, dict) or not binding_holds(binding, user_id):
        return False
    if not at_least(reader_level(user, artifact), "read"):
        return False
    held = reader_open(artifact, reader=bound_reader(user, binding))
    return live_audience_covers(artifact) if held is None else held


def accept_report(share_id: str, raw: bytes) -> bool:
    from src.repositories import artifact_visits_repo, artifacts_repo

    verified = _verified_claims(raw)
    if verified is None:
        return False
    report, claims = verified
    named = claims.get("nam") is True
    artifact = artifacts_repo().get_by_share_id(share_id)
    if artifact is None or not _token_binds(claims, artifact, share_id):
        return False
    if named:
        if not measuring_open(artifact) or not _named_reader_holds(str(claims["vis"]), artifact):
            return False
    elif not link_open(artifact):
        return False
    started = claims.get("iat")
    if not isinstance(started, int):
        return False
    config = settings()
    utm = claims.get("utm") if isinstance(claims.get("utm"), dict) else {}
    return artifact_visits_repo().report(
        visit_id=str(claims["vis"]),
        artifact_id=str(artifact["id"]),
        page_id=claims.get("pag"),
        version_number=claims.get("ver"),
        utm=utm,
        started_epoch=started,
        seq=report["seq"],
        active_seconds=report["active_seconds"],
        scroll_pct=report["scroll_pct"],
        scroll_mode=report["scroll_mode"],
        interacted=report["interacted"],
        max_new_per_hour=config["max_new_visits_per_hour"],
        insert=not named,
    )


def utm_labels(row: dict) -> dict[str, str]:
    return {name.removeprefix("utm_"): row[name] for name in UTM_PARAMS if row.get(name)}


def reader_of(row: dict, users: dict[str, dict | None]) -> dict[str, Any]:
    user_id = str(row.get("user_id") or "")
    if not user_id:
        return {"kind": "anonymous", "name": "Anonymous"}
    user = users.get(user_id) or {}
    return {
        "kind": "user",
        "user_id": user_id,
        "name": user.get("name") or user.get("email") or user_id,
        "email": user.get("email"),
    }


def public_visit(row: dict, users: dict[str, dict | None] | None = None) -> dict[str, Any]:
    return {
        "id": row["id"],
        "page_id": row.get("page_id"),
        "page_title": row.get("page_title"),
        "version_number": row.get("version_number"),
        "utm": utm_labels(row),
        "active_seconds": row["active_seconds"],
        "scroll_max_pct": row.get("scroll_max_pct"),
        "scroll_mode": row["scroll_mode"],
        "interacted": row["interacted"],
        "started_at": row["started_at"],
        "last_report_at": row["last_report_at"],
        "closed_at": row.get("closed_at"),
        "reader": reader_of(row, users or {}),
    }


def _iso(value: Any) -> str | None:
    return value.isoformat() if isinstance(value, datetime) else None


def webhook_body(visit: dict, *, artifact_id: str, url: str | None) -> dict[str, Any]:
    closed_at = _iso(visit.get("closed_at"))
    return {
        "event": "artifact.changed",
        "artifact_id": artifact_id,
        "url": url,
        "kinds": ["engagement"],
        "ts": closed_at,
        "event_id": f"evt_{visit['id']}",
        "engagement": {
            "visit_id": visit["id"],
            "utm": utm_labels(visit),
            "page_id": visit.get("page_id"),
            "version_number": visit.get("version_number"),
            "started_at": _iso(visit.get("started_at")),
            "closed_at": closed_at,
            "active_seconds": visit["active_seconds"],
            "scroll_max_pct": visit.get("scroll_max_pct"),
            "scroll_mode": visit["scroll_mode"],
            "reader": {"signed_in": visit.get("user_id") is not None},
        },
    }


def _deliverable(artifact: dict | None) -> bool:
    return artifact is not None and artifact.get("status") != "trashed" and bool(artifact.get("readership_enabled"))


def delivery_body(visit_id: str, artifact_id: str) -> dict[str, Any] | None:
    from app.instance_config import artifacts_config
    from src.artifacts.service import reader_urls_for
    from src.repositories import artifact_visits_repo, artifacts_repo

    visit = artifact_visits_repo().get(visit_id)
    if visit is None or visit.get("closed_at") is None or str(visit["artifact_id"]) != artifact_id:
        return None
    artifact = artifacts_repo().get(artifact_id)
    if artifact is None or not _deliverable(artifact):
        return None
    return webhook_body(visit, artifact_id=artifact_id, url=reader_urls_for(artifact, artifacts_config()).get("url"))


def _dispatch_one(svc: Any, visit: dict) -> None:
    from src.repositories import artifact_visits_repo, jobs_repo

    artifact_id = str(visit["artifact_id"])
    visit_id = str(visit["id"])
    if _deliverable(svc.repo.get(artifact_id)):
        for hook in svc.webhooks.list(artifact_id):
            if hook.get("active") and "engagement" in (hook.get("events") or []):
                jobs_repo().enqueue(
                    "artifact-webhook-deliver",
                    {"webhook_id": hook["id"], "engagement_visit_id": visit_id, "artifact_id": artifact_id},
                    idempotency_key=f"artifact-engagement:{visit_id}:{hook['id']}",
                )
    artifact_visits_repo().clear_webhook_pending(visit_id)


def dispatch_pending(svc: Any) -> int:
    from src.repositories import artifact_visits_repo

    done = 0
    for visit in artifact_visits_repo().pending_webhooks():
        try:
            _dispatch_one(svc, visit)
            done += 1
        except Exception:
            log.warning("artifact visits: could not queue the webhook of visit %s", visit.get("id"), exc_info=True)
    return done


def run_close_tick(svc: Any) -> dict[str, int]:
    from src.repositories import artifact_visits_repo

    config = settings()
    repo = artifact_visits_repo()
    closed = 0
    for _ in range(CLOSE_BATCHES_PER_RUN):
        count = repo.close_idle(
            close_minutes=config["close_minutes"], min_active_seconds=config["min_active_seconds"], batch=CLOSE_BATCH
        )
        closed += count
        if count < CLOSE_BATCH:
            break
    return {"closed": closed, "dispatched": dispatch_pending(svc)}
