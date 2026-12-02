from __future__ import annotations

import logging
from datetime import UTC, datetime
from typing import Any

logger = logging.getLogger(__name__)

BATCH = 200
DEFAULT_REMINDER_HOURS = 72
INBOX_KIND = "artifact_access_end"


def _reminder_hours() -> int:
    from app.instance_config import artifacts_config

    value = artifacts_config().get("access_end_reminder_hours")
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return DEFAULT_REMINDER_HOURS
    return value


def _utc_text(value: datetime) -> str:
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(UTC).strftime("%Y-%m-%d %H:%M UTC")


def _who(kind: str, target_id: str) -> str:
    if kind == "everyone":
        return "everyone"
    if kind == "group":
        from app.auth.group_sources import group_labels
        from src.repositories import user_groups_repo

        group = user_groups_repo().get(target_id)
        name = " ".join(group_labels.group_label(group or {}).split())
        return f"the group {name}" if name else "a group"
    from src.notification_wording import person_name
    from src.repositories import users_repo

    user = users_repo().get_by_id(target_id)
    return person_name(user, "a person") if user else "a person"


def _target_phrase(kind: str, target_id: str) -> str:
    return "the public link" if kind == "public_link" else f"access for {_who(kind, target_id)}"


def _access_ends_email(kind: str, target_id: str, title: str, ends_at: datetime, link: str) -> tuple[str, str, str]:
    from app.auth.email_templates import Calendar, Text, compose_email, days_phrase, human_moment

    ends = ends_at if ends_at.tzinfo else ends_at.replace(tzinfo=UTC)
    when = days_phrase((ends.astimezone(UTC).date() - datetime.now(UTC).date()).days)
    if kind == "public_link":
        subject = f"The public link to “{title}” stops working {when}"
        note = "Anyone with the link loses access then. Extend it if people still use it."
    else:
        who = _who(kind, target_id)
        subject = f"{who[:1].upper()}{who[1:]} loses access to “{title}” {when}"
        note = "Extend their access if they still need it. Otherwise you don't need to do anything."
    text, html_body = compose_email(
        kind="Reminder",
        preheader=note,
        heading=subject,
        blocks=[Calendar(ends, title, f"Ends {human_moment(ends)}"), Text(note, note)],
        cta=("Review access", link),
        why=f"You're getting this because you own “{title}” and set an end date on this share.",
    )
    return subject, text, html_body


def _review_link(artifact_id: str) -> str:
    from app.artifacts.headers import main_origin

    return f"{main_origin()}/artifacts/{artifact_id}#pd-access"


def _record_ended(repo: Any) -> int:
    from src.artifacts import usage_telemetry
    from src.repositories import artifacts_repo

    recorded = 0
    for row in repo.pending_ended(BATCH):
        try:
            if not repo.record_ended(row["artifact_id"], row["target_kind"], row["target_id"]):
                continue
            recorded += 1
        except Exception:
            logger.warning(
                "artifacts-access-ends: recording the end of %s on %s failed",
                row["target_kind"],
                row["artifact_id"],
                exc_info=True,
            )
            try:
                repo.mark_audit_failed(
                    row["artifact_id"], row["target_kind"], row["target_id"], str(row["schedule_id"])
                )
            except Exception:
                logger.warning("artifacts-access-ends: could not mark %s", row["artifact_id"], exc_info=True)
            continue
        try:
            artifact = artifacts_repo().get(row["artifact_id"])
            if artifact is not None:
                usage_telemetry.emit(
                    usage_telemetry.EVENT_LIFECYCLE, artifact, attributes={"agnes.lifecycle.action": "access.ended"}
                )
        except Exception:
            logger.warning("artifacts-access-ends: telemetry for %s failed", row["artifact_id"], exc_info=True)
    return recorded


def _deliver(row: dict) -> list[str] | None:
    from app.notifications import inbox_envelope, publish_notification
    from app.worker.kinds_artifact_expiry import _send_people
    from src.artifacts import usage_telemetry
    from src.notification_wording import row_body, thing_name
    from src.repositories import artifacts_repo, notifications_inbox_repo, users_repo

    artifact = artifacts_repo().get(row["artifact_id"])
    if artifact is None or artifact.get("status") == "trashed":
        return None
    owner = users_repo().get_by_id(artifact.get("owner_user_id") or "")
    if owner is None or owner.get("active") is False:
        return ["owner"]
    title = " ".join(str(artifact.get("title") or "").split()) or "Untitled"
    phrase = _target_phrase(row["target_kind"], row["target_id"])
    ends_at = row["ends_at"]
    headline = f"“{title}”: {phrase} ends on {_utc_text(ends_at)}"
    link = _review_link(artifact["id"])
    recipients = [{"id": owner["id"], "email": owner.get("email"), "name": owner.get("name")}]
    failed: list[str] = []
    payload = {
        "kind": INBOX_KIND,
        "title": thing_name(title, "Untitled"),
        "body": row_body("Access ends", phrase, _utc_text(ends_at)),
        "url": f"/artifacts/{artifact['id']}#pd-access",
        "event_key": f"{INBOX_KIND}:{row['schedule_id']}",
        "target_type": "artifact",
        "target_id": artifact["id"],
    }
    try:
        envelope = inbox_envelope(payload)
        if envelope is not None:
            notifications_inbox_repo().add(user_id=owner["id"], **envelope)
    except Exception:
        logger.warning("artifacts-access-ends: inbox notice to %s failed", owner["id"], exc_info=True)
        failed.append("inbox")
    try:
        publish_notification(owner["id"], payload, inbox=False)
    except Exception:
        logger.warning("artifacts-access-ends: live notice to %s failed", owner["id"], exc_info=True)
    email = _access_ends_email(row["target_kind"], row["target_id"], title, ends_at, link)
    failed.extend(_send_people(recipients, headline, link, "Review access", email=email))
    usage_telemetry.emit(
        usage_telemetry.EVENT_LIFECYCLE, artifact, attributes={"agnes.lifecycle.action": "access.ending"}
    )
    return failed


def _remind(repo: Any, hours: int) -> dict:
    counts = {"reminded": 0, "failed": 0, "skipped": 0}
    if hours <= 0:
        return counts
    for row in repo.due_reminders(hours, BATCH):
        key = (row["artifact_id"], row["target_kind"], row["target_id"], str(row["schedule_id"]))
        try:
            if not repo.claim_reminder(*key, hours):
                continue
            if not repo.reminder_still_due(*key[:4]):
                continue
        except Exception:
            logger.warning(
                "artifacts-access-ends: claiming a reminder for %s failed", row["artifact_id"], exc_info=True
            )
            continue
        try:
            failed = _deliver(row)
        except Exception:
            logger.warning("artifacts-access-ends: reminder for %s raised", row["artifact_id"], exc_info=True)
            failed = ["delivery"]
        if failed is None:
            counts["skipped"] += 1
            try:
                repo.release_reminder(*key)
            except Exception:
                logger.warning("artifacts-access-ends: could not release a skipped reminder", exc_info=True)
        elif failed:
            counts["failed"] += 1
            try:
                repo.record_reminder_error(*key, "failed: " + ",".join(failed))
            except Exception:
                logger.warning("artifacts-access-ends: could not record the failure", exc_info=True)
        else:
            counts["reminded"] += 1
    return counts


def run_access_ends(payload: dict) -> dict:
    from app.instance_config import artifacts_config
    from src.repositories import artifact_access_ends_repo, use_pg

    if not use_pg():
        return {"status": "skipped", "reason": "requires_postgres_backend"}
    if not artifacts_config().get("enabled"):
        return {"status": "skipped", "reason": "artifacts_disabled"}
    repo = artifact_access_ends_repo()
    ended = _record_ended(repo)
    from src.repositories import artifact_data_approvals_repo

    lapsed = artifact_data_approvals_repo().lapse_stale(BATCH)
    return {"status": "ok", "ended": ended, "data_approvals_lapsed": lapsed, **_remind(repo, _reminder_hours())}
