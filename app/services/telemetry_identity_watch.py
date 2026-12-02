from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from typing import Any

logger = logging.getLogger(__name__)

NOTICE_KIND = "telemetry_identities_unowned"
EVENT_KEY = "telemetry_identities_unowned"
PAGE_URL = "/admin/telemetry/health"
OWNERLESS_SESSIONS = 5
OWNERLESS_WINDOW = timedelta(hours=24)


def notice(count: int) -> dict[str, Any]:
    noun = "identity needs" if count == 1 else "identities need"
    return {
        "kind": NOTICE_KIND,
        "title": f"{count} new telemetry {noun} an account",
        "body": "Their sessions count toward nobody until you assign them on Telemetry health.",
        "url": PAGE_URL,
        "event_key": EVENT_KEY,
    }


def run_telemetry_identity_watch(payload: dict | None = None) -> dict[str, Any]:
    from app.notifications import admin_recipients, inbox_envelope, publish_notification
    from src.repositories import client_sessions_repo, notifications_inbox_repo, use_pg
    from src.session_telemetry import health
    from src.session_telemetry.ownership import hints_enabled
    from src.session_telemetry.suggestions import assign_enabled

    if not use_pg():
        return {"status": "skipped", "reason": "requires_postgres_backend"}
    inbox = notifications_inbox_repo()
    if not (assign_enabled() and health.enabled()):
        inbox.resolve(EVENT_KEY, "Telemetry health or assigning from it is turned off")
        return {"status": "skipped", "reason": "switch_off"}
    recipient_ids = [r["id"] for r in admin_recipients()]
    if not recipient_ids:
        logger.warning("telemetry-identity-watch: no admin recipients found, nothing announced")
        return {"status": "skipped", "reason": "no_admin_recipients"}
    repo = client_sessions_repo()
    since = datetime.now(UTC) - OWNERLESS_WINDOW
    identity_ids = repo.identities_to_announce(since, OWNERLESS_SESSIONS, hints=hints_enabled())
    if not identity_ids:
        if not repo.announced_identities_waiting(since):
            inbox.resolve(EVENT_KEY, "Every identity announced has an account or went quiet")
        return {"status": "ok", "announced": 0}
    payload_out = notice(len(identity_ids))
    envelope = inbox_envelope(payload_out)
    if envelope is not None:
        for user_id in inbox.upsert_rolling_many(user_ids=recipient_ids, **envelope):
            publish_notification(user_id, {**payload_out, **envelope}, inbox=False)
    repo.mark_identities_announced(identity_ids)
    return {"status": "ok", "announced": len(identity_ids)}
