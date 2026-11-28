from __future__ import annotations

import hashlib
import logging
from datetime import UTC, datetime
from typing import Any

from src.notification_wording import one_line, person_name, row_body, thing_name
from src.repositories.certified_queries_pg import RECERTIFIED_JOB_KIND

logger = logging.getLogger(__name__)

JOB_KIND = RECERTIFIED_JOB_KIND
NOTIFICATION_KIND = "certified_query_recertified"
WEBHOOK_EVENT = "certification"
OWNER_BATCH = 200
MAX_PERSON_CHARS = 80
MAX_TITLE_CHARS = 40
MAX_TITLES = 8
_PART_NAMES = {"sql": "SQL", "parameters": "parameters", "inputs": "MCP inputs", "metric": "linked metric"}


def what_changed(certification: dict[str, Any]) -> str:
    same_owner = certification["reference_owner_user_id"] == certification["previous_owner_user_id"]
    parts: list[str] = []
    if certification["definition_hash"] != certification["previous_definition_hash"]:
        now, before = certification["part_hashes"], certification["previous_part_hashes"]
        if now and before:
            parts = [name for key, name in _PART_NAMES.items() if now.get(key) != before.get(key)]
        if not parts:
            return "Definition changed" if same_owner else "Definition and query owner changed"
    if not same_owner:
        parts.append("query owner")
    return f"Changed: {', '.join(parts)}" if parts else "Same definition, checked again"


def _clip(value: Any, limit: int) -> str:
    text = one_line(value)
    return text if len(text) <= limit else text[: limit - 1] + "\u2026"


def _used_in(artifacts: list[dict[str, Any]], count: int) -> str:
    names = [
        f'"{_clip(thing_name(a["title"], "Untitled"), MAX_TITLE_CHARS)}"' + (" (locked)" if a.get("locked") else "")
        for a in artifacts[:count]
    ]
    rest = len(artifacts) - count
    if rest:
        names.append(f"{rest} more")
    return f"Used in {names[0]}" if len(names) == 1 else f"Used in {', '.join(names[:-1])} and {names[-1]}"


def notice_body(certifier: dict[str, Any] | None, changed: str, artifacts: list[dict[str, Any]]) -> str:
    from app.notifications import INBOX_BODY_MAX

    event = f"By {_clip(person_name(certifier), MAX_PERSON_CHARS)}"
    count = min(len(artifacts), MAX_TITLES)
    body = row_body(event, changed, _used_in(artifacts, count))
    while len(body) > INBOX_BODY_MAX and count > 1:
        count -= 1
        body = row_body(event, changed, _used_in(artifacts, count))
    return body


def _event_id(certification_id: str, webhook_id: str) -> str:
    return "evt_" + hashlib.sha256(f"{certification_id}:{webhook_id}".encode()).hexdigest()[:32]


def _send_owner(
    repo: Any, certification: dict[str, Any], owner: str, certifier: dict[str, Any] | None
) -> dict[str, Any] | None:
    from app.instance_config import artifacts_config
    from src.artifacts.service import reader_urls_for
    from src.repositories import artifact_webhooks_repo, notifications_inbox_repo
    from src.repositories.jobs_pg import insert_job_row

    config = artifacts_config()
    with repo.engine.begin() as conn:
        artifacts = repo.take_owner_notices(conn, certification["id"], owner)
        if not artifacts:
            return None
        payload = {
            "kind": NOTIFICATION_KIND,
            "title": f"Certified query {certification['slug']} was certified again",
            "body": notice_body(certifier, what_changed(certification), artifacts),
            "url": f"/artifacts/{artifacts[0]['id']}#pd-data" if len(artifacts) == 1 else "/artifacts",
            "event_key": f"{NOTIFICATION_KIND}:{certification['id']}",
            "target_type": "certified_query",
            "target_id": certification["certified_query_id"],
        }
        inserted = notifications_inbox_repo().add_on(conn, user_id=owner, **payload)
        by_id = {a["id"]: a for a in artifacts}
        now = datetime.now(UTC)
        for hook in artifact_webhooks_repo().subscribed_on(
            conn, list(by_id), WEBHOOK_EVENT, certification["certified_at"]
        ):
            insert_job_row(
                conn,
                kind="artifact-webhook-deliver",
                payload={
                    "webhook_id": hook["id"],
                    "body": {
                        "event": "artifact.changed",
                        "artifact_id": hook["artifact_id"],
                        "url": reader_urls_for(by_id[hook["artifact_id"]], config).get("url"),
                        "kinds": [WEBHOOK_EVENT],
                        "ts": certification["certified_at"].astimezone(UTC).isoformat(),
                        "event_id": _event_id(certification["id"], hook["id"]),
                    },
                },
                priority=0,
                run_after=None,
                max_attempts=3,
                idempotency_key=None,
                created_at=now,
            )
        repo.mark_notified(conn, certification["id"], list(by_id))
    return payload if inserted else {}


def _toast(owner: str, payload: dict[str, Any]) -> None:
    from app.notifications import publish_notification
    from src.repositories import users_repo

    try:
        if (users_repo().get_info_by_ids([owner]).get(owner) or {}).get("active"):
            publish_notification(owner, payload, inbox=False)
    except Exception:
        logger.warning("certified query notice: live notification failed", exc_info=True)


def run(certification_id: str) -> dict[str, Any]:
    from src.repositories import certified_queries_repo, users_repo
    from src.repositories.jobs_pg import notify_job_waiters

    repo = certified_queries_repo()
    trigger = repo.get_certification(certification_id)
    if trigger is None:
        return {"status": "skipped", "reason": "not_found"}
    sent = failed = 0
    unsent = False
    for certification in repo.unsent_recertifications(trigger["certified_query_id"]):
        certifier = users_repo().get_info_by_ids([certification["certified_by"]]).get(certification["certified_by"])
        after = ""
        while owners := repo.unsent_notice_owners(certification["id"], after, OWNER_BATCH):
            for owner in owners:
                try:
                    payload = _send_owner(repo, certification, owner, certifier)
                except Exception:
                    failed += 1
                    logger.warning("certified query notice: one owner failed", exc_info=True)
                    continue
                if payload is None:
                    continue
                sent += 1
                if payload:
                    _toast(owner, payload)
            after = owners[-1]
        repo.settle_unreachable_notices(certification["id"])
        unsent = bool(repo.unsent_notice_owners(certification["id"], "", 1)) or unsent
    if sent:
        notify_job_waiters(repo.engine)
    if failed:
        raise RuntimeError(f"certified query notice: {failed} owners failed, {sent} sent")
    if unsent:
        raise RuntimeError(f"certified query notice: some artifacts are still unsent, {sent} owners sent")
    return {"status": "sent", "owners": sent}
