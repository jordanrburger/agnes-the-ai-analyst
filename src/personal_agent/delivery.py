from __future__ import annotations

import logging
import re
from datetime import UTC, datetime
from typing import Any
from urllib.parse import quote, urlencode, urlsplit

from src.personal_agent import conversation
from src.personal_agent.batches import live_reason
from src.personal_agent.owner_reads import deps_still_valid

log = logging.getLogger(__name__)

DELIVER_JOB_KIND = "personal-agent-deliver"
DELIVER_BATCH_LIMIT = 100
INBOX_TITLE = "Your artifact agent"
SUGGESTION_LABEL = "Suggested by your artifact agent: "
SUGGESTION_MAX_CHARS = 500
SUGGESTION_NOTE = "Open to review a draft request from your agent."
DIGEST_TITLE = "Your artifact agent: daily digest"
LINK_REMOVED = "[link removed]"
EXTERNAL_DESTINATIONS: tuple[str, ...] = ("slack", "telegram", "google_chat")
ALL_DESTINATIONS: tuple[str, ...] = ("inbox", *EXTERNAL_DESTINATIONS)
_LINK = re.compile(r"(?:https?://|www\.)[^\s<>()\[\]{}\"']+", re.IGNORECASE)


def own_hosts() -> frozenset[str]:
    from app.auth.public_url import pinned_public_base_url, shareable_origin
    from app.instance_config import artifacts_config, artifacts_origin

    hosts = {_authority(artifacts_origin(str(artifacts_config().get("host") or "")))}
    for origin in (shareable_origin(), pinned_public_base_url()):
        if origin:
            hosts.add(_authority(origin))
    hosts.discard("")
    return frozenset(hosts)


def _authority(url: str) -> str:
    parsed = urlsplit(url)
    host = (parsed.hostname or "").lower()
    if not host:
        return ""
    try:
        port = parsed.port
    except ValueError:
        return f"{host}:invalid"
    default = 443 if parsed.scheme == "https" else 80
    return host if port in (None, default) else f"{host}:{port}"


def neutralize_foreign_links(text: str, hosts: frozenset[str]) -> str:
    def replace(match: re.Match[str]) -> str:
        found = match.group(0)
        link = found.rstrip(".,;:!?)]}'\"")
        tail = found[len(link) :]
        return found if _authority(link if "://" in link else f"https://{link}") in hosts else LINK_REMOVED + tail

    return _LINK.sub(replace, text)


def enqueue_outbox(outbox_id: str) -> bool:
    from src.repositories import jobs_repo

    job = jobs_repo().enqueue(
        DELIVER_JOB_KIND, {"outbox_id": outbox_id}, idempotency_key=f"{DELIVER_JOB_KIND}:{outbox_id}"
    )
    return job is not None


def enqueue_pending(limit: int = DELIVER_BATCH_LIMIT) -> int:
    from src.repositories import personal_agent_batches_repo

    ids = personal_agent_batches_repo().pending_outbox_ids(limit)
    for outbox_id in ids:
        enqueue_outbox(outbox_id)
    return len(ids)


def _blocked(repo: Any, outbox_id: str, user_id: str) -> tuple[str, str] | None:
    reason = live_reason(user_id)
    if reason in ("paused", "account_inactive", "audience"):
        return "dropped", reason
    if reason is not None:
        return "deferred", reason
    intent = repo.outbox_intent(outbox_id)
    if intent is None or not deps_still_valid(user_id, intent["deps"]):
        return "dropped", "access_changed"
    return None


def _skip_unsent(repo: Any, row: dict[str, Any]) -> None:
    for destination in ALL_DESTINATIONS:
        if row[f"{destination}_state"] != "sent":
            repo.set_destination(str(row["id"]), destination, "skipped")


def chat_link(agent_slug: str, suggestion: str) -> str:
    query = urlencode({"agent": agent_slug, "q": SUGGESTION_LABEL + suggestion}, quote_via=quote)
    return f"/chat?{query}"


def _suggestion(row: dict[str, Any]) -> tuple[str, str] | None:
    from src.repositories import agents_repo, personal_agent_batches_repo, personal_agents_repo

    if row.get("digest_id"):
        return None
    intent = personal_agent_batches_repo().outbox_intent(str(row["id"]))
    raw = (intent or {}).get("payload", {}).get("suggest_chat")
    text = " ".join(str(raw or "").split())[:SUGGESTION_MAX_CHARS]
    binding = personal_agents_repo().get(str(row["user_id"]))
    agent = agents_repo().get_by_id(str(binding["agent_id"])) if binding else None
    slug = str((agent or {}).get("slug") or "")
    if not text or not slug:
        return None
    return text, chat_link(slug, text)


def inbox_title(*, digest: bool = False, suffix: str = "") -> str:
    from src.chief_of_staff.provisioning import enabled

    if not enabled():
        return DIGEST_TITLE if digest else f"{INBOX_TITLE}{suffix}"
    from app.instance_config import get_instance_brand

    brand = get_instance_brand()
    return f"{brand}: daily digest" if digest else f"{brand}{suffix}"


def _inbox_payload(row: dict[str, Any]) -> dict[str, Any]:
    body = row["text"]
    url = row.get("url")
    suggestion = _suggestion(row)
    if suggestion is not None:
        from app.notifications import INBOX_BODY_MAX

        body = f"{body[: INBOX_BODY_MAX - len(SUGGESTION_NOTE) - 1]}\n{SUGGESTION_NOTE}"
        url = suggestion[1]
    return {
        "kind": "personal_agent_message",
        "title": inbox_title(digest=bool(row.get("digest_id"))),
        "body": body,
        "event_key": f"personal_agent:{row['id']}",
        "url": url,
    }


def _store_inbox(row: dict[str, Any]) -> bool:
    from app.notifications import inbox_envelope
    from src.repositories import notifications_inbox_repo

    envelope = inbox_envelope(_inbox_payload(row))
    if envelope is None:
        raise ValueError("inbox envelope rejected")
    return bool(notifications_inbox_repo().add(user_id=str(row["user_id"]), **envelope))


def _intent_artifact(row: dict[str, Any]) -> tuple[str | None, str | None]:
    from src.artifacts.feed import artifact_url
    from src.repositories import artifacts_repo, personal_agent_batches_repo

    intent = personal_agent_batches_repo().outbox_intent(str(row["id"]))
    artifact_id = ((intent or {}).get("payload") or {}).get("artifact_id")
    artifact = artifacts_repo().get(str(artifact_id)) if artifact_id else None
    if artifact is None:
        return None, None
    return artifact.get("title") or "Untitled", artifact_url(artifact)


def _conversation_content(row: dict[str, Any]) -> str:
    from src.personal_agent import messages

    if row.get("digest_id"):
        from src.personal_agent.digest import conversation_message

        composed = conversation_message(str(row["digest_id"]), str(row["user_id"]))
        return neutralize_foreign_links(composed or messages.escape_text(row["text"]), own_hosts())
    title, url = _intent_artifact(row)
    parts = [messages.wake_message(row["text"], title, url)]
    suggestion = _suggestion(row)
    if suggestion is not None:
        parts.append(messages.escape_text(SUGGESTION_LABEL + suggestion[0]))
    return neutralize_foreign_links("\n\n".join(parts), own_hosts())


def _announce_conversation(row: dict[str, Any], session_id: str) -> None:
    from app.notifications import INBOX_BODY_MAX, publish_notification

    payload = {
        "kind": "personal_agent_message",
        "title": inbox_title(digest=bool(row.get("digest_id"))),
        "body": str(row["text"])[:INBOX_BODY_MAX],
        "event_key": f"personal_agent:{row['id']}",
        "url": conversation.link(session_id),
    }
    try:
        publish_notification(str(row["user_id"]), payload, inbox=False)
    except Exception:
        log.warning("personal agent: live notification failed", exc_info=True)


def _announce(row: dict[str, Any]) -> None:
    from app.notifications import publish_notification

    try:
        publish_notification(str(row["user_id"]), _inbox_payload(row), inbox=False)
    except Exception:
        log.warning("personal agent: live notification failed", exc_info=True)


def _linked(destination: str, user_id: str) -> bool:
    from src.artifacts import watches

    if destination == "slack":
        return bool(watches.slack_user_id(user_id))
    if destination == "telegram":
        return watches.telegram_chat_id(user_id) is not None
    from src.google_chat.sender import NOT_LINKED_REASONS, eligibility

    return eligibility(user_id)[0] not in NOT_LINKED_REASONS


def _send(destination: str, user_id: str, text: str, outbox_id: str) -> str | None:
    from app.artifacts import watch_delivery

    if destination == "google_chat":
        from src.google_chat.sender import NOT_LINKED, SENT, send_dm

        result = send_dm(user_id, text, request_id=f"agnes-pa-{outbox_id}")
        if result.status == SENT:
            return "sent"
        if result.status == NOT_LINKED:
            return "skipped"
        log.warning("personal agent: google_chat send unconfirmed (%s)", result.reason)
        return None
    sender = watch_delivery.send_slack if destination == "slack" else watch_delivery.send_telegram
    return "sent" if sender(user_id, text) else None


def _external(repo: Any, row: dict[str, Any], destination: str) -> None:
    outbox_id = str(row["id"])
    user_id = str(row["user_id"])
    if row["importance"] != "high":
        repo.set_destination(outbox_id, destination, "skipped")
        return
    if not _linked(destination, user_id):
        repo.set_destination(outbox_id, destination, "skipped")
        return
    blocked = _blocked(repo, outbox_id, user_id)
    if blocked is not None:
        if blocked[0] == "dropped":
            repo.set_destination(outbox_id, destination, "skipped")
        return
    if not repo.claim_destination(outbox_id, destination, "pending", "uncertain"):
        return
    body = str(row["text"]) + (f"\n{row['url']}" if row.get("url") else "")
    text = neutralize_foreign_links(body, own_hosts())
    try:
        settled = _send(destination, user_id, text, outbox_id)
    except Exception:
        log.warning("personal agent: %s send unconfirmed", destination, exc_info=True)
        return
    if settled is not None:
        repo.set_destination(outbox_id, destination, settled)


def _gate(repo: Any, row: dict[str, Any]) -> dict[str, Any] | None:
    from src.personal_agent.digest import digest_enabled

    outbox_id = str(row["id"])
    user_id = str(row["user_id"])
    reason = live_reason(user_id)
    if row.get("digest_id"):
        if reason in ("paused", "account_inactive", "audience") or (reason is None and not digest_enabled()):
            _release_digest(row)
            return {"released": reason or "digest_off"}
        if reason is not None:
            return {"deferred": reason}
        return None
    blocked = _blocked(repo, outbox_id, user_id)
    if blocked is not None:
        verdict, why = blocked
        if verdict == "dropped":
            _skip_unsent(repo, row)
        return {verdict: why}
    return None


def _claim_inbox(repo: Any, row: dict[str, Any]) -> dict[str, Any] | None:
    if not repo.claim_destination(str(row["id"]), "inbox", "pending", "uncertain"):
        return {"skipped": "claimed"}
    return None


def _release_digest(row: dict[str, Any]) -> None:
    from src.repositories import personal_agent_digests_repo

    personal_agent_digests_repo().release(str(row["digest_id"]))


def _has_external_pending(row: dict[str, Any]) -> bool:
    return any(row[f"{destination}_state"] == "pending" for destination in EXTERNAL_DESTINATIONS)


def _covered_event_ids(repo: Any, outbox_id: str) -> list[str]:
    intent = repo.outbox_intent(outbox_id)
    return [str(e) for e in ((intent or {}).get("payload") or {}).get("event_ids") or []]


def _deliver_message_inbox(repo: Any, row: dict[str, Any]) -> dict[str, Any] | None:
    from app.notifications import inbox_envelope
    from src.personal_agent.notices import claim_for_message
    from src.repositories import notifications_inbox_repo

    outbox_id = str(row["id"])
    user_id = str(row["user_id"])
    inbox_state = str(row["inbox_state"])
    event_key = f"personal_agent:{outbox_id}"
    stored = inbox_state == "uncertain" and repo.inbox_stored(user_id, event_key)
    if not stored:
        verdict = _gate(repo, row)
        if verdict is not None:
            return verdict
    envelope = inbox_envelope(_inbox_payload(row))
    if envelope is None:
        raise ValueError("inbox envelope rejected")
    covered = _covered_event_ids(repo, outbox_id)
    try:
        with repo.engine.begin() as conn:
            if not repo.claim_destination_on(conn, outbox_id, "inbox", inbox_state, "sent"):
                return {"skipped": "claimed"}
            if not claim_for_message(conn, user_id, covered):
                for destination in EXTERNAL_DESTINATIONS if stored else ALL_DESTINATIONS:
                    repo.set_destination_on(conn, outbox_id, destination, "skipped")
                return {"dropped": "notified_elsewhere"}
            fresh = False if stored else notifications_inbox_repo().add_on(conn, user_id=user_id, **envelope)
    except Exception:
        log.warning("personal agent: inbox write failed, will retry", exc_info=True)
        return {"deferred": "inbox_unavailable"}
    if fresh:
        _announce(row)
    return None


def _persisted_target(row: dict[str, Any]) -> tuple[str, str] | None:
    session_id = row.get("target_session_id")
    if not session_id:
        return None
    return str(session_id), str(row.get("target_client_msg_id") or conversation.POST_KEY.format(row["id"]))


def _choose_target(repo: Any, row: dict[str, Any]) -> tuple[str, str] | None:
    session_id = conversation.resolve_main(str(row["user_id"]))
    if session_id is None:
        return None
    key = conversation.POST_KEY.format(row["id"])
    if repo.set_conversation_target(str(row["id"]), session_id, key):
        return session_id, key
    return _persisted_target(repo.get_outbox(str(row["id"])) or {})


def _conversation_step(
    repo: Any, row: dict[str, Any], target: tuple[str, str]
) -> tuple[dict[str, Any] | None, dict[str, Any]]:
    from src.personal_agent.notices import claim_for_message
    from src.repositories import personal_agent_digests_repo

    session_id, key = target
    outbox_id = str(row["id"])
    user_id = str(row["user_id"])
    state = str(row["inbox_state"])
    digest_id = row.get("digest_id")
    if state in ("pending", "uncertain"):
        verdict = _gate(repo, row)
        if verdict is not None:
            return verdict, row
        try:
            bound = conversation.still_bound(user_id, session_id)
        except Exception:
            log.warning("personal agent: conversation binding check failed, will retry", exc_info=True)
            return {"deferred": "conversation_unavailable"}, row
        if not bound:
            _skip_unsent(repo, row)
            if digest_id:
                _release_digest(row)
            return {"dropped": "conversation_binding"}, row
        content = _conversation_content(row)
        covered = [] if digest_id else _covered_event_ids(repo, outbox_id)
        try:
            with repo.engine.begin() as conn:
                if not repo.claim_destination_on(conn, outbox_id, "inbox", state, "sent"):
                    return {"skipped": "claimed"}, row
                if not digest_id and not claim_for_message(conn, user_id, covered):
                    for destination in ALL_DESTINATIONS:
                        repo.set_destination_on(conn, outbox_id, destination, "skipped")
                    return {"dropped": "notified_elsewhere"}, row
                posted = conversation.post(conn, session_id, key, content)
                if digest_id:
                    personal_agent_digests_repo().mark_delivered_on(conn, str(digest_id), datetime.now(UTC))
        except Exception:
            log.warning("personal agent: conversation write failed, will retry", exc_info=True)
            return {"deferred": "conversation_unavailable"}, row
        if posted.created:
            _announce_conversation(row, session_id)
    elif not _has_external_pending(row):
        return {"skipped": "not_pending"}, row
    return None, {**row, "inbox_state": "sent", "url": conversation.absolute_link(session_id)}


def _target_for(repo: Any, row: dict[str, Any]) -> tuple[str, str] | dict[str, Any] | None:
    target = _persisted_target(row)
    if target is not None:
        return target
    if row["inbox_state"] != "pending" or not conversation.enabled():
        return None
    verdict = _gate(repo, row)
    if verdict is not None:
        return verdict
    return _choose_target(repo, row)


def deliver(outbox_id: str) -> dict[str, Any]:
    from src.repositories import personal_agent_batches_repo, personal_agent_digests_repo

    repo = personal_agent_batches_repo()
    row = repo.get_outbox(outbox_id)
    if row is None:
        return {"skipped": "not_pending"}
    inbox_state = row["inbox_state"]
    target = _target_for(repo, row)
    if isinstance(target, dict):
        return target
    if target is not None:
        verdict, row = _conversation_step(repo, row, target)
        if verdict is not None:
            return verdict
    elif inbox_state in ("pending", "uncertain") and not row.get("digest_id"):
        verdict = _deliver_message_inbox(repo, row)
        if verdict is not None:
            return verdict
        row = {**row, "inbox_state": "sent"}
    elif inbox_state in ("pending", "uncertain"):
        stored = inbox_state == "uncertain" and repo.inbox_stored(str(row["user_id"]), f"personal_agent:{outbox_id}")
        if stored:
            personal_agent_digests_repo().mark_delivered(str(row["digest_id"]), datetime.now(UTC))
            repo.set_destination(outbox_id, "inbox", "sent")
            row = {**row, "inbox_state": "sent"}
        else:
            verdict = _gate(repo, row)
            if verdict is not None:
                return verdict
            if inbox_state == "pending":
                verdict = _claim_inbox(repo, row)
                if verdict is not None:
                    return verdict
            try:
                fresh = _store_inbox(row)
            except Exception:
                log.warning("personal agent: inbox write failed, will retry", exc_info=True)
                if inbox_state == "pending":
                    repo.set_destination(outbox_id, "inbox", "pending")
                return {"deferred": "inbox_unavailable"}
            personal_agent_digests_repo().mark_delivered(str(row["digest_id"]), datetime.now(UTC))
            repo.set_destination(outbox_id, "inbox", "sent")
            row = {**row, "inbox_state": "sent"}
            if fresh:
                _announce(row)
    elif inbox_state != "sent" or not _has_external_pending(row):
        return {"skipped": "not_pending"}
    if _has_external_pending(row) and not row.get("digest_id"):
        verdict = _gate(repo, row)
        if verdict is not None:
            return verdict
    for destination in EXTERNAL_DESTINATIONS:
        if row[f"{destination}_state"] == "pending":
            _external(repo, row, destination)
    return {"delivered": outbox_id}


def run_deliver_job(payload: dict) -> dict:
    return deliver(str(payload.get("outbox_id") or ""))
