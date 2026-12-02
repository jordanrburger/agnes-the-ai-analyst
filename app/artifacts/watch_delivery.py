"""Delivering readers' artifact watches — the worker side.

Two job kinds (registered in ``app/worker/kinds.py``):

- ``artifact-watch-deliver`` — one digest for one channel. Takes the
  channel's open window (``pending_changes``), keeps only the artifacts the
  user can STILL read (sharing may have been revoked, the artifact trashed —
  each held-back artifact is recorded on its watch), and delivers the rest
  in ONE go: a signed ``artifacts.changed`` POST for a URL channel, or ONE
  run of the user's agent for an agent channel.
- ``artifact-watch-relay`` — when that agent run finishes, hands its answer
  to where the channel says.

An agent run is dispatched exactly like a scheduled one
(``app/api/agent_schedules.py``): an ``agent_response`` job whose
``owner_user_id``/``owner_email`` are the WATCHING USER — never the
artifact's owner — so the run holds that user's identity and the agent's
own scope (the restricted ``AgentPrincipal``) and budget
(``token_budget_monthly``) apply as for any run. An ``agent_runs`` row
records it (``trigger_kind='webhook'``, ``trigger_ref`` = the channel).

A channel is disabled after ``webhook_max_failures()`` (default 5)
consecutive failures, like an owner webhook. A skip — nothing the user can
still read changed, agent profiles turned off — is not a failure.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import quote

from src.artifacts import auth_header
from src.artifacts import watches as w

logger = logging.getLogger(__name__)

#: The ``metadata.trigger`` an agent run carries so the worker's completion
#: seam knows to relay its answer.
TRIGGER = "artifact_watch"
#: What one relayed message may carry. Telegram's hard limit is 4096; Slack
#: renders far more but a digest answer longer than this belongs in the app.
MAX_RELAY_CHARS = 3500
GOOGLE_CHAT_RELAY_RETRIES = 3
RELAY_DELIVERED = "delivered"
RELAY_RETRY = "retry"
RELAY_PERMANENT = "permanent"


def _repo() -> Any:
    from src.repositories import artifact_watches_repo

    return artifact_watches_repo()


def _max_failures() -> int:
    from app.chat.webhook_delivery import webhook_max_failures

    return webhook_max_failures()


def _fail(channel_id: str, error: str) -> None:
    repo = _repo()
    if repo.record_failure(channel_id, error) >= _max_failures():
        repo.disable_channel(channel_id)
        logger.warning("artifact-watch channel %s disabled after repeated delivery failures", channel_id)


# ---------------------------------------------------------------------------
# agent runs
# ---------------------------------------------------------------------------


def dispatch_agent_run(
    channel: dict, user: dict, prompt: str, *, metadata: dict, idempotency_key: str | None = None
) -> dict:
    """Queue ONE run of the channel's agent as ``user``; ``{job_id, run_id}``.

    ``idempotency_key`` (a digest passes its batch id) makes a re-sent batch
    reuse the run already dispatched for it — queued, running or finished —
    instead of starting a second one.

    Raises :class:`src.artifacts.watches.WatchDeliveryError` — ``skip`` when
    agent profiles are off on the instance, a plain failure when the agent is
    gone or no longer runnable by this user, or the user lost chat access.
    """
    from app.auth.access import can_access
    from src.repositories import jobs_repo

    if not w.agent_profiles_enabled():
        raise w.WatchDeliveryError("agent profiles are turned off on this instance", skip=True)
    # With chat off no process ever claims an `agent_response` job, so the
    # run would sit queued forever while the channel read "dispatched". A
    # skip (not a failure: the channel is fine, the instance is not set up
    # for agents) — recorded on the channel so the user sees why.
    if not w.agent_runs_available():
        raise w.WatchDeliveryError(w.AGENT_RUNS_UNAVAILABLE, skip=True)
    agent = w.runnable_agent(user["id"], channel["agent_id"])
    if agent is None:
        raise w.WatchDeliveryError(f"the agent '{channel.get('agent_slug')}' is no longer available to you")
    if not can_access(user["id"], "chat", "chat"):
        raise w.WatchDeliveryError("you no longer have access to chat, so your agent cannot run")
    if not user.get("email"):
        raise w.WatchDeliveryError("your account has no email to run the agent as")
    jobs = jobs_repo()
    # The job table's own dedupe covers only a job still queued or running
    # (a partial unique index). A batch whose run was enqueued but whose
    # acknowledgement failed is retried later — by which time that run may
    # have FINISHED, and a second, paid run would start. Any job, in any
    # state, already recorded under this batch's key is the batch's run.
    # The caller holds the channel's delivery lock, so no other attempt can
    # enqueue between this look and the enqueue below.
    if idempotency_key:
        prior = [
            j for j in jobs.list_by_idempotency_prefix(idempotency_key) if j.get("idempotency_key") == idempotency_key
        ]
        if prior:
            first = min(prior, key=lambda j: str(j.get("created_at") or ""))
            return {"job_id": first["id"], "run_id": None}
    payload = {
        "mode": "fresh",
        "owner_user_id": user["id"],
        "owner_email": user["email"],
        "agent_id": agent["id"],
        "prompt": prompt,
        "metadata": {"trigger": TRIGGER, "channel_id": channel["id"], **metadata},
        "response_format": None,
        "origin": "artifact_watch",
    }
    from app.chat import agent_jobs

    run = {
        "id": f"run_{uuid.uuid4().hex[:16]}",
        "agent_id": agent["id"],
        "owner_user_id": agent["owner_user_id"],
        "trigger_kind": "webhook",
        "prompt": prompt,
        "trigger_ref": channel["id"],
        "triggered_by_user_id": user["id"],
        "started_at": datetime.now(UTC),
    }
    if agent_jobs.durable_runs_enabled():
        job = agent_jobs.create_job(payload, run=run, idempotency_key=idempotency_key)
    else:
        job = agent_jobs.create_legacy_job(payload, run=run, idempotency_key=idempotency_key)
    return {"job_id": job["id"], "run_id": None if job.get("deduped") else job.get("run_id")}


# ---------------------------------------------------------------------------
# the digest
# ---------------------------------------------------------------------------


MANAGER_ONLY = "reads and expiry go only to the artifact's owner and Editors"
MANAGER_EVENTS_OFF = "reads and expiry on watches are turned off on this instance"


def _manager_events_skip() -> str:
    return MANAGER_ONLY if w.manager_events_enabled() else MANAGER_EVENTS_OFF


def _subscriber_level(user: dict, artifact: dict) -> str | None:
    """The same read gate the detail page uses, evaluated for the user now."""
    from app.artifacts.access import effective_level
    from app.auth.access import is_user_admin

    return effective_level({**user, "is_admin": is_user_admin(user["id"])}, artifact)


def _diff(svc: Any, artifact_id: str, head: int | None) -> tuple[str | None, int | None]:
    """The unified diff from the previous live version to ``head`` — best
    effort; ``(None, None)`` when there is nothing to compare."""
    if svc is None or not head:
        return None, None
    try:
        older = [v["number"] for v in svc.repo.list_versions(artifact_id, states=("live",)) if v["number"] < head]
        if not older:
            return None, None
        previous = max(older)
        _ctype, body = svc.diff(artifact_id, previous, head, "unified")
        return body, previous
    except Exception:
        logger.warning("artifact-watch: diff failed for %s v%s", artifact_id, head, exc_info=True)
        return None, None


def _service() -> Any:
    try:
        from src.artifacts.service import service

        return service()
    except Exception:
        logger.warning("artifact-watch: artifacts service unavailable; delivering without links/diffs", exc_info=True)
        return None


def collect(changes: list[dict], user: dict) -> list[dict]:
    """Merge a window's changes per artifact and keep the ones ``user`` can
    still read; each held-back artifact is recorded on its watch."""
    from src.repositories import artifacts_repo

    repo = _repo()
    svc = _service()
    entries: list[dict] = []
    for change in w.merge_changes(changes):
        pid = change["artifact_id"]
        pub = artifacts_repo().get(pid)
        reason = None
        if pub is None:
            reason = "the artifact no longer exists"
        elif pub.get("status") == "trashed":
            reason = "the artifact is in the trash"
        else:
            level = _subscriber_level(user, pub)
            if level is None:
                reason = "you can no longer read this artifact"
        if reason is not None:
            if change.get("watch_id"):
                repo.record_watch_status(change["watch_id"], "skipped", reason)
            continue
        allowed = w.allowed_events(w.may_manage(level))
        kept = [k for k in change["kinds"] if k in allowed]
        if not kept:
            if change.get("watch_id") and any(k in w.MANAGER_WATCH_EVENTS for k in change["kinds"]):
                repo.record_watch_status(change["watch_id"], "skipped", _manager_events_skip())
            continue
        change["kinds"] = kept
        head = change.get("head_version") or pub.get("head_version")
        diff, previous = _diff(svc, pid, head) if "version" in change["kinds"] else (None, None)
        entries.append(
            {
                "watch_id": change.get("watch_id"),
                "artifact_id": pid,
                "title": pub.get("title"),
                "url": _preferred_url(svc, pub),
                "kinds": change["kinds"],
                "head_version": head,
                "previous_version": previous,
                "diff": diff,
            }
        )
    return entries


def deliver_digest(payload: dict) -> None:
    """``artifact-watch-deliver`` — see the module docstring.

    Delivery is an acknowledged batch (``claim_batch`` / ``ack_batch``): the
    changes stay on the channel row until this attempt is done with them, so
    ANY failure before that — a transient database error, the worker dying
    — leaves them for the job's retry, which re-sends the same batch under
    the same ``event_id`` (the receiver's deduplication key). A batch left
    in flight by an earlier, exhausted job is delivered first, then the
    window that queued behind it.
    """
    channel_id = payload.get("channel_id")
    if not channel_id:
        raise RuntimeError("artifact-watch-deliver: payload missing channel_id")
    repo = _repo()
    channel = repo.get_channel(channel_id)
    if channel is None:
        return
    # One delivery per channel at a time: under the lock, a batch still in
    # flight was left by an attempt that is gone, never one still running.
    with repo.delivery_lock(channel_id):
        channel = repo.get_channel(channel_id)
        if channel is None:
            return
        batch = repo.claim_batch(channel_id)
        if batch is not None and batch["resumed"]:
            _deliver_batch(repo, channel, batch)
            batch = repo.claim_batch(channel_id)
        if batch is not None:
            _deliver_batch(repo, channel, batch)


def _deliver_batch(repo: Any, channel: dict, batch: dict) -> None:
    """Deliver one claimed batch and acknowledge it — or leave it in flight
    (by raising) when the failure is one a retry can fix."""
    from src.repositories import users_repo

    channel_id = channel["id"]
    batch_id = batch["batch_id"]
    if not channel.get("active"):
        repo.ack_batch(channel_id, batch_id)
        return  # a disabled channel delivers nothing; its window is dropped
    # A change queued before its watch was removed is not delivered after:
    # unsubscribing must stop the notification (or the agent run) it would
    # have caused. A change without a watch id predates the field; kept.
    live_watches = repo.watch_ids_on_channel(channel_id)
    changes = [c for c in batch["changes"] if not c.get("watch_id") or c["watch_id"] in live_watches]
    if not changes:
        repo.ack_batch(channel_id, batch_id)
        return
    user = users_repo().get_by_id(channel["user_id"])
    if user is None or user.get("active") is False:
        repo.record_skip(channel_id, "the account is deactivated")
        repo.ack_batch(channel_id, batch_id)
        return
    entries = collect(changes, user)
    if not entries:
        repo.record_skip(channel_id, "nothing you can still read changed")
        repo.ack_batch(channel_id, batch_id)
        return
    try:
        if channel["target_kind"] == "url":
            _post_digest(channel, entries, batch_id)
            status = "delivered"
        else:
            prompt = w.compose_agent_prompt(channel["instruction"], entries, event_id=batch_id)
            w.dispatch_agent_run(
                channel,
                user,
                prompt,
                metadata={"artifact_ids": [e["artifact_id"] for e in entries]},
                idempotency_key=f"artifact-watch-run:{channel_id}:{batch_id}",
            )
            status = "dispatched"
    except w.WatchDeliveryError as exc:
        if exc.skip:
            repo.record_skip(channel_id, str(exc))
            repo.ack_batch(channel_id, batch_id)
            return
        _fail(channel_id, str(exc))
        if exc.retry:
            raise RuntimeError(f"artifact-watch-deliver: channel {channel_id} failed: {exc}") from exc
        repo.ack_batch(channel_id, batch_id)
        return
    # Acknowledged the moment it is out, before the bookkeeping: a failure
    # below must not re-send a digest that already arrived.
    repo.ack_batch(channel_id, batch_id)
    for entry in entries:
        if entry.get("watch_id"):
            repo.record_watch_status(entry["watch_id"], "delivered")
    repo.record_success(channel_id, status)


def _post_digest(channel: dict, entries: list[dict], event_id: str) -> None:
    """One signed POST for the whole window. Metadata only — which artifacts
    changed and how — never their content; the receiver fetches what it needs."""
    _post(
        channel,
        {
            "event": "artifacts.changed",
            "event_id": event_id,
            "ts": datetime.now(UTC).isoformat(),
            "channel_id": channel["id"],
            "changes": [
                {k: e.get(k) for k in ("artifact_id", "title", "url", "kinds", "head_version")} for e in entries
            ],
        },
    )


def _post(channel: dict, body: dict) -> None:
    from app.chat.webhook_delivery import _post_status_to_pinned_ip, validate_and_resolve

    try:
        headers = auth_header.headers_for_send(auth_header.PURPOSE_CHANNEL, channel)
    except auth_header.AuthHeaderUnreadable:
        raise w.WatchDeliveryError(auth_header.UNREADABLE_MESSAGE, retry=True) from None
    try:
        pinned_ip = validate_and_resolve(channel["url"])
    except ValueError as exc:
        raise w.WatchDeliveryError(f"url refused at send time: {exc}") from None
    try:
        status = _post_status_to_pinned_ip(channel["url"], channel["signing_key"], pinned_ip, body, headers)
    except Exception as exc:  # noqa: BLE001 — a transport error is a failed delivery
        raise w.WatchDeliveryError(f"delivery failed: {type(exc).__name__}", retry=True) from None
    if not 200 <= status < 300:
        raise w.WatchDeliveryError(w.receiver_status_error(status), retry=True)


def deliver_expiry(payload: dict) -> None:
    from app.worker.kinds_artifact_expiry import expiry_webhook_is_stale
    from src.artifacts.lifecycle import status_enabled
    from src.repositories import artifacts_repo, users_repo

    if not status_enabled():
        return
    repo = _repo()
    watch = repo.get_watch(str(payload.get("watch_id") or ""))
    channel = repo.get_channel(watch["channel_id"]) if watch else None
    if watch is None or channel is None or not channel.get("active") or channel.get("target_kind") != "url":
        return
    if "expiry" not in (watch.get("events") or []) or expiry_webhook_is_stale(payload.get("expiry") or {}):
        return
    artifact = artifacts_repo().get(watch["artifact_id"])
    user = users_repo().get_by_id(watch["user_id"])
    if artifact is None or user is None or user.get("active") is False:
        return
    if "expiry" not in w.allowed_events(w.may_manage(_subscriber_level(user, artifact))):
        repo.record_watch_status(watch["id"], "skipped", _manager_events_skip())
        return
    try:
        _post(channel, payload.get("body") or {})
    except w.WatchDeliveryError as exc:
        _fail(channel["id"], str(exc))
        if exc.retry:
            raise RuntimeError(f"artifact-webhook-deliver: channel {channel['id']} failed: {exc}") from exc
        return
    repo.record_watch_status(watch["id"], "delivered")
    repo.record_success(channel["id"], "delivered")


# ---------------------------------------------------------------------------
# relaying an agent run's answer
# ---------------------------------------------------------------------------


def enqueue_relay(job: dict, status: str) -> None:
    """Called from the worker's ``agent_response`` completion seam
    (``app/worker/runtime.py``): if this run came from an artifact watch,
    queue the relay of its answer. Best-effort — never raises."""
    try:
        metadata = (job.get("payload_json") or {}).get("metadata") or {}
        if metadata.get("trigger") != TRIGGER or not metadata.get("channel_id"):
            return
        from src.repositories import jobs_repo

        jobs_repo().enqueue(
            w.RELAY_JOB_KIND,
            {"channel_id": metadata["channel_id"], "job_id": job["id"], "status": status},
            idempotency_key=f"{w.RELAY_JOB_KIND}:{job['id']}",
        )
    except Exception:
        logger.warning("artifact-watch: could not queue the relay for job %s", job.get("id"), exc_info=True)


def relay_destination(job: dict, status: str) -> dict | None:
    metadata = (job.get("payload_json") or {}).get("metadata") or {}
    if metadata.get("trigger") != TRIGGER or not metadata.get("channel_id"):
        return None
    return {
        "destination_type": "watch_relay",
        "destination_id": metadata["channel_id"],
        "payload": {"job_id": job["id"], "status": status},
    }


def _clip(text: str) -> str:
    return text if len(text) <= MAX_RELAY_CHARS else text[: MAX_RELAY_CHARS - 1] + "…"


def send_telegram(user_id: str, text: str) -> bool:
    from services.telegram_bot.sender import send_message

    chat_id = w.telegram_chat_id(user_id)
    if chat_id is None or not w.telegram_token():
        return False
    return bool(asyncio.run(send_message(chat_id, text, parse_mode="")))


def send_slack(user_id: str, text: str, *, unfurl: bool = True) -> bool:
    from services.slack_bot.sender import open_im, post_channel_message

    slack_uid = w.slack_user_id(user_id)
    if not slack_uid or not w.slack_token():
        return False
    channel = asyncio.run(open_im(slack_uid))
    if not channel:
        return False
    if unfurl:
        asyncio.run(post_channel_message(channel, text))
    else:
        asyncio.run(post_channel_message(channel, text, unfurl_links=False, unfurl_media=False))
    return True


_GOOGLE_CHAT_GONE = frozenset({"opted_out", "inactive", "not_in_directory", "inactive_in_workspace"})
_GOOGLE_CHAT_WHY = {
    "opted_out": "Google Chat messages are turned off in your notification settings",
    "disabled": "Google Chat is turned off on this instance",
    "not_configured": "Google Chat is not set up on this instance",
    "key_invalid": "Google Chat is not set up on this instance",
}


def send_google_chat(user_id: str, text: str, request_id: str) -> tuple[str, str]:
    from src.google_chat.sender import SENT, send_dm

    result = send_dm(user_id, text, request_id=request_id)
    if result.status == SENT:
        return RELAY_DELIVERED, ""
    logger.warning("artifact-watch: google_chat send to %s not delivered (%s)", user_id, result.reason)
    why = _GOOGLE_CHAT_WHY.get(result.reason, "Agnes cannot reach you there")
    return (RELAY_PERMANENT if result.reason in _GOOGLE_CHAT_GONE else RELAY_RETRY), why


def notify_in_app(user_id: str, payload: dict) -> bool:
    from app.notifications import inbox_envelope, publish_notification
    from src.repositories import RequiresPostgresBackend, notifications_inbox_repo

    stored = True
    envelope = inbox_envelope(payload)
    if envelope is not None:
        try:
            notifications_inbox_repo().add(user_id=user_id, **envelope)
        except RequiresPostgresBackend:
            pass
        except Exception:
            logger.warning("artifact-watch: inbox write failed for %s", user_id, exc_info=True)
            stored = False
    publish_notification(user_id, payload, inbox=False)
    return stored


def relay_agent_result(payload: dict) -> None:
    """``artifact-watch-relay`` — see the module docstring."""
    if payload.get("attempt") and not _active(payload):
        return
    if relay_agent_result_outcome(payload) != RELAY_RETRY:
        return
    channel = _repo().get_channel(payload.get("channel_id") or "")
    attempt = int(payload.get("attempt") or 0) + 1
    if (
        channel is None
        or not channel.get("active")
        or channel.get("deliver_to") != "google_chat"
        or attempt > GOOGLE_CHAT_RELAY_RETRIES
    ):
        return
    from src.repositories import jobs_repo

    jobs_repo().enqueue(
        w.RELAY_JOB_KIND,
        {**payload, "attempt": attempt},
        run_after=datetime.now(UTC) + timedelta(seconds=60 * 2**attempt),
        idempotency_key=f"{w.RELAY_JOB_KIND}:{payload.get('job_id')}:{attempt}",
    )


def _active(payload: dict) -> bool:
    channel = _repo().get_channel(payload.get("channel_id") or "")
    return bool(channel and channel.get("active"))


RELAY_SOURCES_READABLE = "readable"
RELAY_SOURCES_UNKNOWN = "unknown"
RELAY_SOURCES_DENIED = "denied"


def _relay_sources(user_id: str, metadata: dict) -> str:
    if metadata.get("test"):
        return RELAY_SOURCES_READABLE
    ids = metadata.get("artifact_ids")
    if not isinstance(ids, list) or not ids:
        return RELAY_SOURCES_UNKNOWN
    from src.repositories import artifacts_repo, users_repo

    user = users_repo().get_by_id(user_id)
    if user is None or user.get("active") is False:
        return RELAY_SOURCES_DENIED
    keys = [str(i) for i in ids]
    artifacts = artifacts_repo().get_many(keys)
    if all(key in artifacts and _subscriber_level(user, artifacts[key]) is not None for key in keys):
        return RELAY_SOURCES_READABLE
    return RELAY_SOURCES_DENIED


def relay_agent_result_outcome(payload: dict) -> str:
    from src.repositories import jobs_repo

    channel = _repo().get_channel(payload.get("channel_id") or "")
    if channel is None:
        return RELAY_PERMANENT
    job = jobs_repo().get(payload.get("job_id") or "") or {}
    completed = payload.get("status") == "completed"
    sources = (
        _relay_sources(channel["user_id"], (job.get("payload_json") or {}).get("metadata") or {})
        if completed
        else RELAY_SOURCES_READABLE
    )
    if sources == RELAY_SOURCES_DENIED:
        return RELAY_PERMANENT
    result = (job.get("payload_json") or {}).get("result") or {}
    answer = str(result.get("answer") or "").strip() if completed else ""
    if completed and sources == RELAY_SOURCES_UNKNOWN:
        answer = "(your watch agent finished — open the session in Agnes to see the answer)"
    if completed and not answer:
        answer = "(your agent finished without an answer — open the session in Agnes)"
    if not completed:
        answer = "Your watch agent could not finish this run — open Agnes to see why."
    text = _clip(f"Artifact watch — {channel['name']}\n\n{answer}")
    deliver_to = channel.get("deliver_to") or "agnes"
    user_id = channel["user_id"]
    if deliver_to == "agnes":
        session_id = result.get("session_id")
        name = " ".join(str(channel["name"] or "").split()) or "Your watch"
        stored = notify_in_app(
            user_id,
            {
                "kind": "artifact_watch",
                "channel_id": channel["id"],
                "channel_name": channel["name"],
                "status": payload.get("status"),
                "session_id": session_id,
                "summary": _clip(answer)[:500],
                "title": name,
                "body": "Watch agent answered" if completed else "Watch agent couldn't finish",
                "url": f"/chat?session={quote(str(session_id), safe='')}" if session_id else None,
                "event_key": f"watch:{channel['id']}:{payload.get('job_id') or ''}",
                "target_type": "artifact_watch_channel",
                "target_id": channel["id"],
            },
        )
        return RELAY_DELIVERED if stored else RELAY_RETRY
    why = ""
    try:
        if deliver_to == "google_chat":
            outcome, why = send_google_chat(user_id, text, f"agnes-watch-{payload.get('job_id') or channel['id']}")
        else:
            sent = send_telegram(user_id, text) if deliver_to == "telegram" else send_slack(user_id, text)
            outcome = RELAY_DELIVERED if sent else RELAY_RETRY
    except Exception:
        logger.warning("artifact-watch: relay to %s failed for channel %s", deliver_to, channel["id"], exc_info=True)
        outcome = RELAY_RETRY
    if ((job.get("payload_json") or {}).get("metadata") or {}).get("test"):
        return outcome
    if outcome != RELAY_DELIVERED:
        name = w.SURFACE_NAMES.get(deliver_to, deliver_to)
        _fail(channel["id"], f"could not deliver your agent's answer to {name}" + (f": {why}" if why else ""))
        if outcome == RELAY_PERMANENT:
            _repo().disable_channel(channel["id"])
    elif deliver_to == "google_chat" and channel.get("failure_count"):
        _repo().record_success(channel["id"], "delivered")
    return outcome


def _preferred_url(svc: Any, pub: dict) -> str | None:
    if svc is None:
        return None
    urls = svc.reader_urls(pub)
    return urls.get("share_url") or urls.get("url")
