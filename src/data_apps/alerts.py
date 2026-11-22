from __future__ import annotations

import asyncio
import contextlib
import contextvars
import hashlib
import json
import logging
import re
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any
from urllib.parse import urlsplit

import httpx

logger = logging.getLogger(__name__)

EVENT_DEPLOY_SUCCEEDED = "deploy_succeeded"
EVENT_DEPLOY_FAILED = "deploy_failed"
EVENT_APP_ERROR = "app_error"
EVENT_TEST = "test"
EVENTS = (EVENT_DEPLOY_SUCCEEDED, EVENT_DEPLOY_FAILED, EVENT_APP_ERROR)
EVENT_LABELS = {
    EVENT_DEPLOY_SUCCEEDED: "Deploy succeeded",
    EVENT_DEPLOY_FAILED: "Deploy failed",
    EVENT_APP_ERROR: "App error",
    EVENT_TEST: "Test alert",
}
ALERT_TRIGGERS_FOR_SUCCESS = ("manual", "rollback", "publish")
WAKE_TRIGGER = "wake-redeploy"
DEPLOY_FAILURE_SHADOW_MINUTES = 10
SHADOWED_BY_DEPLOY_FAILURE = frozenset(
    {"container_not_running", "start_timeout", "container_exited_during_deploy", "container_exited_during_redeploy"}
)
JOB_KIND = "data-app-alert-deliver"
WEBHOOK_ATTEMPTS = 3
SEAL_PURPOSE = "data_app_alert_webhook"
SLACK_INVITE_HINT = "Invite the Agnes bot to the channel, then send a test again."
_SLACK_INVITE_ERRORS = ("not_in_channel", "channel_not_found", "is_archived")

SLACK_CHANNEL_ID = re.compile(r"[CG][A-Z0-9]{8,}")
_SLACK_MENTION = re.compile(r"<#([CG][A-Z0-9]{8,})(?:\|[^>]*)?>")
_SLACK_PATH = re.compile(r"/(?:archives|client/[A-Z0-9]+)/([CG][A-Z0-9]{8,})(?:/|$)")
_DIGITS_AND_IDS = re.compile(r"\b[0-9a-f]{7,}\b|\d+", re.IGNORECASE)

TEST_CONCURRENCY = 8
_POOL = ThreadPoolExecutor(max_workers=4, thread_name_prefix="data-app-alerts")


class InvalidSlackChannel(ValueError):
    pass


def parse_slack_channel(text: str) -> str:
    value = (text or "").strip()
    if SLACK_CHANNEL_ID.fullmatch(value):
        return value
    mention = _SLACK_MENTION.fullmatch(value)
    if mention:
        return mention.group(1)
    try:
        parts = urlsplit(value)
    except ValueError:
        parts = None
    host = (parts.hostname or "") if parts else ""
    if parts and parts.scheme in ("http", "https") and (host == "slack.com" or host.endswith(".slack.com")):
        match = _SLACK_PATH.search(parts.path + "/")
        if match:
            return match.group(1)
    raise InvalidSlackChannel(
        "give the Slack channel as its ID (it starts with C or G) or as a link to the channel; "
        "a channel name cannot be used"
    )


def slack_failure_text(error: str | None) -> str:
    code = error or "unknown_error"
    if code in _SLACK_INVITE_ERRORS:
        return f"Slack said {code}. {SLACK_INVITE_HINT}"
    return f"Slack said {code}"


def reason_key_of(detail: str) -> str:
    text = _DIGITS_AND_IDS.sub("", (detail or "").lower())
    text = re.sub(r"\s+", " ", text).strip()
    if not text:
        return "unknown"
    if len(text) <= 120:
        return text
    return f"{text[:100]}~{hashlib.sha1(text.encode()).hexdigest()[:12]}"


def enabled() -> bool:
    from app.instance_config import get_data_app_owner_alerts_enabled

    return get_data_app_owner_alerts_enabled()


def _repo() -> Any:
    from src.repositories import data_app_alerts_repo

    return data_app_alerts_repo()


def _cooldown_minutes() -> int:
    from app.instance_config import get_data_app_alert_cooldown_minutes

    return get_data_app_alert_cooldown_minutes()


def _single_line(text: str | None, limit: int = 200) -> str:
    return re.sub(r"\s+", " ", text or "").strip()[:limit]


_IN_RECORDED_DEPLOY: contextvars.ContextVar[bool] = contextvars.ContextVar("data_app_alert_in_deploy", default=False)


@contextlib.contextmanager
def deploy_scope(active: bool = True):
    token = _IN_RECORDED_DEPLOY.set(bool(active))
    try:
        yield
    finally:
        _IN_RECORDED_DEPLOY.reset(token)


def mark_error(
    repo: Any, app_id: str, detail: str, *, reason_code: str = "app_error", reported_by_deploy: bool | None = None
) -> None:
    repo.set_state(app_id, "error", detail)
    if _IN_RECORDED_DEPLOY.get() if reported_by_deploy is None else reported_by_deploy:
        return
    emit_app_error(app_id, detail, reason_code=reason_code)


def emit_app_error(app_id: str, detail: str, *, reason_code: str = "app_error") -> None:
    try:
        if not enabled():
            return
        reason_key = reason_key_of(detail)
        bucket = int(time.time() // 60)
        _emit(
            app_id,
            EVENT_APP_ERROR,
            dedupe_key=f"error:{app_id}:{reason_key}:{bucket}",
            reason_key=reason_key,
            reason_code=reason_code,
            error=detail,
            cooldown=True,
        )
    except Exception:
        logger.warning("data-app-alerts: app error alert failed for %s", app_id, exc_info=True)


def emit_deploy_result(app_row: dict, deployment: dict | None) -> None:
    try:
        if deployment is None or not enabled():
            return
        state = deployment.get("state")
        trigger = deployment.get("trigger") or ""
        if deployment.get("mode") == "dev" or app_row.get("is_draft") or app_row.get("repo_mode") == "linked":
            return
        if state == "succeeded":
            if trigger not in ALERT_TRIGGERS_FOR_SUCCESS:
                return
            event, cooldown, reason_key, bell_always = EVENT_DEPLOY_SUCCEEDED, False, None, False
        elif state == "failed":
            event = EVENT_DEPLOY_FAILED
            cooldown = True
            woke = trigger == WAKE_TRIGGER
            bell_always = not woke
            reason_key = WAKE_TRIGGER if woke else reason_key_of(deployment.get("error") or "")
        else:
            return
        from src.repositories import data_app_deployments_repo

        latest = data_app_deployments_repo().latest(app_row["id"])
        if latest is not None and latest.get("id") != deployment.get("id"):
            return
        _emit(
            app_row["id"],
            event,
            dedupe_key=f"deploy:{deployment['id']}:{state}",
            reason_key=reason_key,
            reason_code="deploy_error" if state == "failed" else None,
            error=deployment.get("error") if state == "failed" else None,
            cooldown=cooldown,
            bell_always=bell_always,
            deployment=deployment,
        )
    except Exception:
        logger.warning("data-app-alerts: deploy alert failed for %s", app_row.get("id"), exc_info=True)


def send_test(app_row: dict, *, started_by: str) -> dict[str, Any]:
    from app.instance_config import get_data_app_alert_tests_per_hour

    repo = _repo()
    dedupe_key = f"test:{app_row['id']}:{time.time_ns()}"
    reserved = repo.reserve_test_event(app_row["id"], dedupe_key=dedupe_key, limit=get_data_app_alert_tests_per_hour())
    if reserved is None:
        return {"limited": True, "deliveries": []}
    result = _emit(
        app_row["id"],
        EVENT_TEST,
        dedupe_key=dedupe_key,
        reserved=reserved,
        reason_key=None,
        reason_code="test",
        error=None,
        cooldown=False,
        wait=True,
        test_user=started_by,
    )
    return {"limited": False, "deliveries": result or []}


def _who_started(deployment: dict | None, test_user: str | None) -> str | None:
    from src.repositories import RequiresPostgresBackend

    user_id = test_user or (deployment or {}).get("triggered_by")
    if not user_id:
        return None
    try:
        from src.repositories import users_repo

        repo = users_repo()
        user = repo.get_by_id(user_id) or repo.get_by_email_ci(user_id)
    except RequiresPostgresBackend:
        return None
    if user is None:
        return "automatic"
    return user.get("name") or "a teammate"


def _app_link(slug: str) -> str:
    return f"/apps/detail/{slug}#deployments"


def _absolute(path: str) -> str:
    from app.auth.public_url import public_base_url

    return f"{public_base_url()}{path}"


def _headline(app_name: str, event: str, started_by: str | None) -> str:
    base = f"{EVENT_LABELS[event]}: {app_name}"
    if event in (EVENT_DEPLOY_SUCCEEDED, EVENT_DEPLOY_FAILED) and started_by:
        return f"{base} (deployed by {started_by})"
    return base


def _emit(
    app_id: str,
    event: str,
    *,
    dedupe_key: str,
    reason_key: str | None,
    reason_code: str | None,
    error: str | None,
    cooldown: bool,
    bell_always: bool = False,
    deployment: dict | None = None,
    wait: bool = False,
    test_user: str | None = None,
    reserved: dict[str, Any] | None = None,
) -> list[dict[str, Any]] | None:
    from src.repositories import RequiresPostgresBackend, data_apps_repo, users_repo

    try:
        repo = _repo()
    except RequiresPostgresBackend:
        return None
    app = data_apps_repo().get(app_id)
    if app is None or app.get("is_draft") or app.get("repo_mode") == "linked":
        return None
    settings = repo.get_settings(app_id)
    if event != EVENT_TEST and event not in settings["events"]:
        return None
    shadowed = (
        event == EVENT_APP_ERROR
        and reason_code in SHADOWED_BY_DEPLOY_FAILURE
        and repo.recent_deploy_failure(app_id, minutes=DEPLOY_FAILURE_SHADOW_MINUTES)
    )
    owner = users_repo().get_by_id(app["owner_user_id"])
    destinations = _destinations(repo, app, event, settings)
    if not destinations and reserved is None and event != EVENT_TEST:
        return []
    repo.prune_events(app_id)
    recorded = reserved or repo.record_event(
        app_id,
        event=event,
        dedupe_key=dedupe_key,
        reason_key=reason_key,
        deploy_trigger=(deployment or {}).get("trigger"),
        deployment_id=(deployment or {}).get("id"),
        cooldown_minutes=_cooldown_minutes() if cooldown else None,
        force_suppressed=shadowed,
    )
    if recorded is None:
        return None
    event_id = recorded["id"]

    base = {"event_id": event_id, "app_id": app_id, "event": event}
    if owner is None or owner.get("active") is False:
        repo.add_delivery(**base, channel="bell", status="skipped", error="the app's owner is deactivated")
        return []

    if recorded["suppressed"]:
        held = [d for d in destinations if not (bell_always and d[0] == "bell")]
        for channel, target_id, _ in held:
            repo.add_delivery(
                **base, channel=channel, target_id=target_id, status="suppressed", error="same reason within cooldown"
            )
        destinations = [d for d in destinations if d not in held]
        if not destinations:
            return []

    started_by = _who_started(deployment, test_user)
    headline = _headline(app["name"], event, started_by)
    context = {
        "app": app,
        "owner": owner,
        "event": event,
        "event_id": event_id,
        "headline": headline,
        "error": _single_line(error),
        "reason_code": reason_code,
        "deployment": deployment,
        "started_by": started_by,
    }
    jobs = [
        (repo.add_delivery(**base, channel=channel, target_id=target_id, status="pending"), channel, target_id, extra)
        for channel, target_id, extra in destinations
    ]
    if wait:
        with ThreadPoolExecutor(
            max_workers=min(max(len(jobs), 1), TEST_CONCURRENCY), thread_name_prefix="data-app-alerts-test"
        ) as pool:
            futures = [pool.submit(_run_delivery, repo, context, base, *job) for job in jobs]
            return [future.result() for future in futures]
    results: list[dict[str, Any]] = []
    for job in jobs:
        if job[1] == "bell":
            results.append(_run_delivery(repo, context, base, *job))
        else:
            _POOL.submit(_run_delivery, repo, context, base, *job)
    return results


def _destinations(repo: Any, app: dict, event: str, settings: dict) -> list[tuple[str, str | None, Any]]:
    owner_id = app["owner_user_id"]
    out: list[tuple[str, str | None, Any]] = []
    if settings["bell"]:
        out.append(("bell", None, None))
    if settings["telegram"]:
        out.append(("telegram", None, None))
    for channel in repo.list_slack_channels(app["id"]):
        if channel.get("created_by") == owner_id:
            out.append(("slack", channel["channel_id"], None))
    for hook in repo.list_webhooks(app["id"]):
        if hook["active"] and hook.get("created_by") == owner_id and (event == EVENT_TEST or event in hook["events"]):
            out.append(("webhook", hook["id"], None))
    return out


def _owner_unchanged(context: dict) -> bool:
    from src.repositories import data_apps_repo

    current = data_apps_repo().get(context["app"]["id"])
    return current is not None and current.get("owner_user_id") == context["app"]["owner_user_id"]


def _owner_deactivated(owner_user_id: str) -> bool:
    from src.repositories import users_repo

    owner = users_repo().get_by_id(owner_user_id)
    return owner is None or owner.get("active") is False


def _run_delivery(
    repo: Any, context: dict, base: dict, delivery_id: str, channel: str, target_id: str | None, extra: Any
) -> dict[str, Any]:
    status, error, attempts = "failed", "delivery failed", 1
    try:
        if not enabled():
            status, error, attempts = "skipped", "alerts are switched off", 0
        elif not _owner_unchanged(context):
            status, error, attempts = "skipped", "the app changed owner before this was sent", 0
        elif _owner_deactivated(context["app"]["owner_user_id"]):
            status, error, attempts = "skipped", "the app's owner is deactivated", 0
        elif channel == "bell":
            status, error = _deliver_bell(context)
        elif channel == "telegram":
            status, error = _deliver_telegram(context)
        elif channel == "slack":
            status, error = _deliver_slack(context, target_id or "")
        elif channel == "webhook":
            status, error, attempts = _enqueue_webhook(context, target_id or "", delivery_id)
    except Exception:
        logger.warning("data-app-alerts: %s delivery failed for %s", channel, base["app_id"], exc_info=True)
    if not (channel == "webhook" and status == "pending" and context["event"] != EVENT_TEST):
        try:
            repo.update_delivery(delivery_id, status=status, error=error, attempts=attempts)
        except Exception:
            logger.warning("data-app-alerts: could not record %s delivery", channel, exc_info=True)
    return {"channel": channel, "target_id": target_id, "status": status, "error": error}


def _deliver_bell(context: dict) -> tuple[str, str | None]:
    from app.notifications import publish_notification

    app = context["app"]
    if context["event"] == EVENT_TEST:
        body = "Sent to check that alerts reach you. Nothing was deployed."
    else:
        body = context["error"] or (f"Deployed by {context['started_by']}." if context["started_by"] else "")
    publish_notification(
        app["owner_user_id"],
        {
            "kind": "data_app_alert",
            "title": context["headline"],
            "body": body,
            "url": _app_link(app["slug"]),
            "event_key": f"data_app_alert:{context['event_id']}",
            "target_type": "data_app",
            "target_id": app["id"],
        },
    )
    return "sent", None


def _slack_escape(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _chat_text(context: dict, *, with_error: bool, slack: bool = False) -> str:
    app = context["app"]
    clean = _slack_escape if slack else str
    lines = [clean(context["headline"])]
    if with_error and context["error"]:
        lines.append(clean(context["error"]))
    lines.append(_absolute(_app_link(app["slug"])))
    return "\n".join(lines)


def _deliver_telegram(context: dict) -> tuple[str, str | None]:
    from app.artifacts.watch_delivery import send_telegram
    from src.artifacts.watches import telegram_chat_id

    owner_id = context["app"]["owner_user_id"]
    if telegram_chat_id(owner_id) is None:
        return "skipped", "Telegram is not linked for the app's owner"
    if send_telegram(owner_id, _chat_text(context, with_error=True)):
        return "sent", None
    return "failed", "Telegram did not accept the message"


def _deliver_slack(context: dict, channel_id: str) -> tuple[str, str | None]:
    from services.slack_bot.sender import SENT, post_channel_message_checked

    result = asyncio.run(post_channel_message_checked(channel_id, _chat_text(context, with_error=False, slack=True)))
    if result.outcome == SENT:
        return "sent", None
    return "failed", slack_failure_text(result.error)


def webhook_body(context: dict) -> dict[str, Any]:
    app = context["app"]
    deployment = context["deployment"] or {}
    return {
        "event": context["event"] if context["event"] != EVENT_TEST else "test",
        "event_id": context["event_id"],
        "app": {"slug": app["slug"], "name": app["name"], "url": _absolute(_app_link(app["slug"]))},
        "deployment": {
            "id": deployment.get("id"),
            "state": deployment.get("state"),
            "trigger": deployment.get("trigger"),
            "sha": deployment.get("sha"),
        }
        if deployment
        else None,
        "reason_code": context["reason_code"],
    }


def _enqueue_webhook(context: dict, webhook_id: str, delivery_id: str) -> tuple[str, str | None, int]:
    body = webhook_body(context)
    if context["event"] == EVENT_TEST:
        return _post_test_webhook(webhook_id, body)
    from src.repositories import jobs_repo

    jobs_repo().enqueue(
        JOB_KIND,
        {"webhook_id": webhook_id, "delivery_id": delivery_id, "app_id": context["app"]["id"], "body": body},
        max_attempts=WEBHOOK_ATTEMPTS,
        idempotency_key=f"{JOB_KIND}:{delivery_id}",
    )
    return "pending", None, 0


def _send_webhook(webhook: dict, body: dict) -> tuple[bool, str | None]:
    from app.chat.webhook_delivery import _post_to_pinned_ip, validate_and_resolve

    opened = open_webhook_secret(webhook)
    if opened is None:
        return False, "the signing key could not be read"
    key, url = opened
    try:
        pinned_ip = validate_and_resolve(url)
    except ValueError:
        return False, "the address is not allowed"
    try:
        ok = _post_to_pinned_ip(url, key, pinned_ip, body)
    except (httpx.HTTPError, OSError, ValueError) as exc:
        return False, f"request failed ({type(exc).__name__})"
    return (True, None) if ok else (False, "the receiver did not answer with a success status")


def _post_test_webhook(webhook_id: str, body: dict) -> tuple[str, str | None, int]:
    webhook = _repo().get_webhook(webhook_id, with_key=True)
    if webhook is None:
        return "failed", "the webhook no longer exists", 1
    ok, error = _send_webhook(webhook, body)
    return ("sent", None, 1) if ok else ("failed", error, 1)


def seal_signing_key(*, webhook_id: str, app_id: str, url: str, secret: str) -> bytes:
    from app.secrets_vault import encrypt_secret

    envelope = {"v": 1, "purpose": SEAL_PURPOSE, "id": webhook_id, "app": app_id, "url": url, "secret": secret}
    return encrypt_secret(json.dumps(envelope, separators=(",", ":")))


def mask_webhook_url(url: str) -> str:
    try:
        parts = urlsplit(url)
        host = parts.hostname or ""
        if ":" in host:
            host = f"[{host}]"
        port = f":{parts.port}" if parts.port else ""
    except ValueError:
        return "https://…"
    return f"{parts.scheme}://{host}{port}/…"


def open_webhook_secret(webhook: dict) -> tuple[str, str] | None:
    from app.secrets_vault import decrypt_optional

    plaintext = decrypt_optional(webhook.get("signing_key_enc"), context=SEAL_PURPOSE)
    if plaintext is None:
        return None
    try:
        envelope = json.loads(plaintext)
    except ValueError:
        return None
    if (
        not isinstance(envelope, dict)
        or envelope.get("purpose") != SEAL_PURPOSE
        or envelope.get("id") != webhook.get("id")
        or envelope.get("app") != webhook.get("app_id")
        or not isinstance(envelope.get("url"), str)
        or not isinstance(envelope.get("secret"), str)
    ):
        return None
    return envelope["secret"], envelope["url"]


def run_deliver(payload: dict) -> None:
    repo = _repo()
    delivery_id = payload.get("delivery_id")
    if not enabled():
        if delivery_id:
            repo.update_delivery(delivery_id, status="skipped", error="alerts are switched off", attempts=0)
        return
    webhook = repo.get_webhook(payload["webhook_id"], with_key=True)
    if webhook is None or not webhook["active"]:
        if delivery_id:
            repo.update_delivery(delivery_id, status="skipped", error="the webhook is off or removed", attempts=0)
        return
    from src.repositories import data_apps_repo

    app = data_apps_repo().get(webhook["app_id"])
    if app is None or webhook.get("created_by") != app.get("owner_user_id"):
        if delivery_id:
            repo.update_delivery(delivery_id, status="skipped", error="the app changed owner", attempts=0)
        return
    if _owner_deactivated(app["owner_user_id"]):
        if delivery_id:
            repo.update_delivery(delivery_id, status="skipped", error="the app's owner is deactivated", attempts=0)
        return
    attempts = repo.bump_delivery_attempts(delivery_id) if delivery_id else 1
    ok, error = _send_webhook(webhook, payload["body"])
    if ok:
        repo.record_webhook_success(webhook["id"])
        if delivery_id:
            repo.update_delivery(delivery_id, status="sent", error=None, attempts=attempts)
        return
    if delivery_id:
        repo.update_delivery(delivery_id, status="pending", error=error, attempts=attempts)
    raise RuntimeError(f"{JOB_KIND}: delivery to webhook {webhook['id']} failed")


def record_deliver_failed(job: dict) -> None:
    if job.get("kind") != JOB_KIND:
        return
    try:
        from app.chat.webhook_delivery import webhook_max_failures

        payload = job.get("payload_json") or {}
        repo = _repo()
        delivery_id = payload.get("delivery_id")
        if delivery_id:
            repo.fail_delivery(delivery_id)
        webhook = repo.get_webhook(payload.get("webhook_id") or "")
        if webhook is None:
            return
        limit = webhook_max_failures()
        reason = f"switched off after {limit} failed deliveries in a row"
        if repo.record_webhook_failure(webhook["id"], max_failures=limit, reason=reason):
            _tell_owner_webhook_off(webhook, reason)
    except Exception:
        logger.warning("data-app-alerts: could not record a failed webhook delivery", exc_info=True)


def _tell_owner_webhook_off(webhook: dict, reason: str) -> None:
    from app.notifications import publish_notification
    from src.repositories import data_apps_repo

    app = data_apps_repo().get(webhook["app_id"])
    if app is None:
        return
    publish_notification(
        app["owner_user_id"],
        {
            "kind": "data_app_alert",
            "title": f"Alert webhook switched off: {app['name']}",
            "body": reason,
            "url": _app_link(app["slug"]),
            "event_key": f"data_app_alert_webhook_off:{webhook['id']}",
            "target_type": "data_app",
            "target_id": app["id"],
        },
    )


def on_owner_changed(app_id: str, *, by_user_id: str) -> None:
    from src.repositories import RequiresPostgresBackend

    try:
        repo = _repo()
    except RequiresPostgresBackend:
        return
    try:
        repo.disable_webhooks(app_id, "owner changed")
        repo.reset_chat_destinations(app_id, user_id=by_user_id)
    except Exception:
        logger.warning("data-app-alerts: could not reset alerts for app %s after a transfer", app_id, exc_info=True)
