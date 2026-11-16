from __future__ import annotations

import json
import secrets
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Engine

ALERT_EVENTS = ("deploy_succeeded", "deploy_failed", "app_error")
DELIVERY_CHANNELS = ("bell", "telegram", "slack", "webhook")
DELIVERY_STATUSES = ("sent", "failed", "skipped", "suppressed", "pending")
MAX_WEBHOOKS_PER_APP = 5
DELIVERIES_KEPT_PER_APP = 50


class WebhookCapReached(Exception):
    pass


def _new_id(prefix: str) -> str:
    return f"{prefix}_{secrets.token_urlsafe(12)}"


def _events(value: Any) -> list[str]:
    if isinstance(value, str):
        value = json.loads(value)
    return [e for e in ALERT_EVENTS if e in (value or [])]


def _webhook(mapping: Any, *, with_key: bool = False) -> dict[str, Any] | None:
    if mapping is None:
        return None
    row = dict(mapping)
    row["events"] = _events(row.get("events"))
    if not with_key:
        row.pop("signing_key_enc", None)
    return row


class DataAppAlertsPgRepository:
    def __init__(self, engine: Engine):
        self._engine = engine

    @property
    def engine(self) -> Engine:
        return self._engine

    def get_settings(self, app_id: str) -> dict[str, Any]:
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text(
                        "SELECT events, bell, telegram, updated_by, updated_at "
                        "FROM data_app_alert_settings WHERE app_id = :app"
                    ),
                    {"app": app_id},
                )
                .mappings()
                .first()
            )
        if row is None:
            return {
                "events": list(ALERT_EVENTS),
                "bell": True,
                "telegram": False,
                "updated_by": None,
                "updated_at": None,
            }
        out = dict(row)
        out["events"] = _events(out["events"])
        return out

    def update_settings(
        self,
        app_id: str,
        *,
        user_id: str,
        events: list[str] | None = None,
        bell: bool | None = None,
        telegram: bool | None = None,
    ) -> dict[str, Any]:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "INSERT INTO data_app_alert_settings (app_id, events, bell, telegram, updated_by, updated_at) "
                    "VALUES (:app, COALESCE(CAST(:events AS jsonb), CAST(:default_events AS jsonb)), "
                    "COALESCE(CAST(:bell AS boolean), true), COALESCE(CAST(:telegram AS boolean), false), "
                    ":by, CURRENT_TIMESTAMP) "
                    "ON CONFLICT (app_id) DO UPDATE SET "
                    "events = COALESCE(CAST(:events AS jsonb), data_app_alert_settings.events), "
                    "bell = COALESCE(CAST(:bell AS boolean), data_app_alert_settings.bell), "
                    "telegram = COALESCE(CAST(:telegram AS boolean), data_app_alert_settings.telegram), "
                    "updated_by = EXCLUDED.updated_by, updated_at = CURRENT_TIMESTAMP"
                ),
                {
                    "app": app_id,
                    "events": None if events is None else json.dumps(_events(events)),
                    "default_events": json.dumps(list(ALERT_EVENTS)),
                    "bell": None if bell is None else bool(bell),
                    "telegram": None if telegram is None else bool(telegram),
                    "by": user_id,
                },
            )
        return self.get_settings(app_id)

    def list_slack_channels(self, app_id: str) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "SELECT id, app_id, channel_id, created_by, created_at "
                        "FROM data_app_alert_slack_channels WHERE app_id = :app ORDER BY created_at, id"
                    ),
                    {"app": app_id},
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]

    def add_slack_channel(self, app_id: str, channel_id: str, *, user_id: str) -> tuple[dict[str, Any], bool]:
        new_id = _new_id("sch")
        with self._engine.begin() as conn:
            inserted = conn.execute(
                sa.text(
                    "INSERT INTO data_app_alert_slack_channels (id, app_id, channel_id, created_by) "
                    "VALUES (:id, :app, :channel, :by) "
                    "ON CONFLICT (app_id, channel_id) DO NOTHING RETURNING id"
                ),
                {"id": new_id, "app": app_id, "channel": channel_id, "by": user_id},
            ).first()
        row = next(r for r in self.list_slack_channels(app_id) if r["channel_id"] == channel_id)
        return row, inserted is not None

    def remove_slack_channel(self, app_id: str, channel_id: str) -> bool:
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.text("DELETE FROM data_app_alert_slack_channels WHERE app_id = :app AND channel_id = :channel"),
                {"app": app_id, "channel": channel_id},
            )
        return result.rowcount > 0

    def list_webhooks(self, app_id: str, *, with_key: bool = False) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "SELECT id, app_id, url, signing_key_enc, events, active, failures, disabled_reason, "
                        "created_by, created_at FROM data_app_alert_webhooks WHERE app_id = :app "
                        "ORDER BY created_at, id"
                    ),
                    {"app": app_id},
                )
                .mappings()
                .all()
            )
        return [_webhook(r, with_key=with_key) for r in rows]

    def get_webhook(self, webhook_id: str, *, with_key: bool = False) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text(
                        "SELECT id, app_id, url, signing_key_enc, events, active, failures, disabled_reason, "
                        "created_by, created_at FROM data_app_alert_webhooks WHERE id = :id"
                    ),
                    {"id": webhook_id},
                )
                .mappings()
                .first()
            )
        return _webhook(row, with_key=with_key)

    def add_webhook(
        self,
        app_id: str,
        *,
        webhook_id: str,
        url: str,
        signing_key_enc: bytes,
        events: list[str],
        user_id: str,
    ) -> dict[str, Any]:
        with self._engine.begin() as conn:
            conn.execute(sa.text("SELECT id FROM data_apps WHERE id = :app FOR UPDATE"), {"app": app_id})
            count = conn.execute(
                sa.text("SELECT COUNT(*) FROM data_app_alert_webhooks WHERE app_id = :app"), {"app": app_id}
            ).scalar_one()
            if count >= MAX_WEBHOOKS_PER_APP:
                raise WebhookCapReached()
            conn.execute(
                sa.text(
                    "INSERT INTO data_app_alert_webhooks (id, app_id, url, signing_key_enc, events, created_by) "
                    "VALUES (:id, :app, :url, :key, CAST(:events AS jsonb), :by)"
                ),
                {
                    "id": webhook_id,
                    "app": app_id,
                    "url": url,
                    "key": signing_key_enc,
                    "events": json.dumps(_events(events)),
                    "by": user_id,
                },
            )
        return self.get_webhook(webhook_id)

    def new_webhook_id(self) -> str:
        return _new_id("whk")

    def remove_webhook(self, app_id: str, webhook_id: str) -> bool:
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.text("DELETE FROM data_app_alert_webhooks WHERE app_id = :app AND id = :id"),
                {"app": app_id, "id": webhook_id},
            )
        return result.rowcount > 0

    def record_webhook_success(self, webhook_id: str) -> None:
        with self._engine.begin() as conn:
            conn.execute(sa.text("UPDATE data_app_alert_webhooks SET failures = 0 WHERE id = :id"), {"id": webhook_id})

    def record_webhook_failure(self, webhook_id: str, *, max_failures: int, reason: str) -> bool:
        with self._engine.begin() as conn:
            row = conn.execute(
                sa.text(
                    "UPDATE data_app_alert_webhooks SET failures = failures + 1, "
                    "active = CASE WHEN active AND failures + 1 >= :max THEN false ELSE active END, "
                    "disabled_reason = CASE WHEN active AND failures + 1 >= :max THEN :reason "
                    "ELSE disabled_reason END "
                    "WHERE id = :id RETURNING active, failures"
                ),
                {"id": webhook_id, "max": max_failures, "reason": reason},
            ).first()
        return row is not None and not row[0]

    def disable_webhooks(self, app_id: str, reason: str) -> int:
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.text(
                    "UPDATE data_app_alert_webhooks SET active = false, disabled_reason = :reason "
                    "WHERE app_id = :app AND active"
                ),
                {"app": app_id, "reason": reason},
            )
        return result.rowcount

    def reset_chat_destinations(self, app_id: str, *, user_id: str) -> None:
        with self._engine.begin() as conn:
            conn.execute(sa.text("DELETE FROM data_app_alert_slack_channels WHERE app_id = :app"), {"app": app_id})
            conn.execute(
                sa.text(
                    "UPDATE data_app_alert_settings SET telegram = false, updated_by = :by, "
                    "updated_at = CURRENT_TIMESTAMP WHERE app_id = :app"
                ),
                {"app": app_id, "by": user_id},
            )

    def record_event(
        self,
        app_id: str,
        *,
        event: str,
        dedupe_key: str,
        reason_key: str | None = None,
        deploy_trigger: str | None = None,
        deployment_id: str | None = None,
        cooldown_minutes: int | None = None,
        force_suppressed: bool = False,
    ) -> dict[str, Any] | None:
        event_id = _new_id("evt")
        with self._engine.begin() as conn:
            suppressed = force_suppressed
            if cooldown_minutes is not None and not suppressed:
                conn.execute(
                    sa.text("SELECT pg_advisory_xact_lock(hashtext(:key))"),
                    {"key": f"data_app_alert_cooldown:{app_id}:{event}:{reason_key or ''}"},
                )
                suppressed = bool(
                    conn.execute(
                        sa.text(
                            "SELECT EXISTS (SELECT 1 FROM data_app_alert_events WHERE app_id = :app "
                            "AND event = :event AND reason_key IS NOT DISTINCT FROM :reason AND NOT suppressed "
                            "AND created_at > CURRENT_TIMESTAMP - make_interval(mins => :mins))"
                        ),
                        {"app": app_id, "event": event, "reason": reason_key, "mins": cooldown_minutes},
                    ).scalar_one()
                )
            inserted = conn.execute(
                sa.text(
                    "INSERT INTO data_app_alert_events "
                    "(id, app_id, event, dedupe_key, reason_key, deploy_trigger, deployment_id, suppressed) "
                    "VALUES (:id, :app, :event, :dedupe, :reason, :trigger, :deployment, :suppressed) "
                    "ON CONFLICT (dedupe_key) DO NOTHING RETURNING id"
                ),
                {
                    "id": event_id,
                    "app": app_id,
                    "event": event,
                    "dedupe": dedupe_key,
                    "reason": reason_key,
                    "trigger": deploy_trigger,
                    "deployment": deployment_id,
                    "suppressed": suppressed,
                },
            ).first()
        if inserted is None:
            return None
        return {"id": event_id, "suppressed": suppressed}

    def prune_events(self, app_id: str) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "DELETE FROM data_app_alert_events WHERE app_id = :app "
                    "AND created_at < CURRENT_TIMESTAMP - interval '8 days'"
                ),
                {"app": app_id},
            )

    def recent_deploy_failure(self, app_id: str, *, minutes: int) -> bool:
        with self._engine.connect() as conn:
            return bool(
                conn.execute(
                    sa.text(
                        "SELECT EXISTS (SELECT 1 FROM data_app_alert_events WHERE app_id = :app "
                        "AND event = 'deploy_failed' AND created_at > CURRENT_TIMESTAMP - make_interval(mins => :mins))"
                    ),
                    {"app": app_id, "mins": minutes},
                ).scalar_one()
            )

    def reserve_test_event(self, app_id: str, *, dedupe_key: str, limit: int) -> dict[str, Any] | None:
        event_id = _new_id("evt")
        with self._engine.begin() as conn:
            conn.execute(
                sa.text("SELECT pg_advisory_xact_lock(hashtext(:key))"),
                {"key": f"data_app_alert_test:{app_id}"},
            )
            used = conn.execute(
                sa.text(
                    "SELECT COUNT(*) FROM data_app_alert_events WHERE app_id = :app AND event = 'test' "
                    "AND created_at > CURRENT_TIMESTAMP - interval '1 hour'"
                ),
                {"app": app_id},
            ).scalar_one()
            if int(used) >= limit:
                return None
            conn.execute(
                sa.text(
                    "INSERT INTO data_app_alert_events (id, app_id, event, dedupe_key, suppressed) "
                    "VALUES (:id, :app, 'test', :dedupe, false)"
                ),
                {"id": event_id, "app": app_id, "dedupe": dedupe_key},
            )
        return {"id": event_id, "suppressed": False}

    def add_delivery(
        self,
        *,
        event_id: str,
        app_id: str,
        event: str,
        channel: str,
        status: str,
        target_id: str | None = None,
        error: str | None = None,
        attempts: int = 0,
    ) -> str:
        delivery_id = _new_id("dlv")
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "INSERT INTO data_app_alert_deliveries "
                    "(id, event_id, app_id, event, channel, target_id, status, error, attempts) "
                    "VALUES (:id, :event_id, :app, :event, :channel, :target, :status, :error, :attempts)"
                ),
                {
                    "id": delivery_id,
                    "event_id": event_id,
                    "app": app_id,
                    "event": event,
                    "channel": channel,
                    "target": target_id,
                    "status": status,
                    "error": (error or None) and error[:300],
                    "attempts": attempts,
                },
            )
            conn.execute(
                sa.text(
                    "DELETE FROM data_app_alert_deliveries WHERE app_id = :app AND id NOT IN ("
                    "SELECT id FROM data_app_alert_deliveries WHERE app_id = :app "
                    "ORDER BY created_at DESC, id DESC LIMIT :keep)"
                ),
                {"app": app_id, "keep": DELIVERIES_KEPT_PER_APP},
            )
        return delivery_id

    def update_delivery(self, delivery_id: str, *, status: str, error: str | None, attempts: int) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "UPDATE data_app_alert_deliveries SET status = :status, error = :error, attempts = :attempts "
                    "WHERE id = :id"
                ),
                {"id": delivery_id, "status": status, "error": (error or None) and error[:300], "attempts": attempts},
            )

    def bump_delivery_attempts(self, delivery_id: str) -> int:
        with self._engine.begin() as conn:
            row = conn.execute(
                sa.text(
                    "UPDATE data_app_alert_deliveries SET attempts = attempts + 1 WHERE id = :id RETURNING attempts"
                ),
                {"id": delivery_id},
            ).first()
        return int(row[0]) if row else 1

    def fail_delivery(self, delivery_id: str) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text("UPDATE data_app_alert_deliveries SET status = 'failed' WHERE id = :id AND status = 'pending'"),
                {"id": delivery_id},
            )

    def list_deliveries(self, app_id: str, *, limit: int = DELIVERIES_KEPT_PER_APP) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "SELECT id, event_id, app_id, event, channel, target_id, status, error, attempts, created_at "
                        "FROM data_app_alert_deliveries WHERE app_id = :app "
                        "ORDER BY created_at DESC, id DESC LIMIT :limit"
                    ),
                    {"app": app_id, "limit": limit},
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]

    def last_delivery_per_target(self, app_id: str) -> dict[tuple[str, str | None], dict[str, Any]]:
        out: dict[tuple[str, str | None], dict[str, Any]] = {}
        for row in self.list_deliveries(app_id):
            out.setdefault((row["channel"], row["target_id"]), row)
        return out
