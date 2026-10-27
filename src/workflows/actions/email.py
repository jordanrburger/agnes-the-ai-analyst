from __future__ import annotations

import re
from collections.abc import Mapping
from datetime import UTC, datetime
from dataclasses import replace
from decimal import Decimal
from typing import Any

from src.workflows import contracts as contract_registry
from src.workflows import mail_send
from src.workflows.actions import disclosure
from src.workflows.actions.common import (
    BINDING_REF,
    Destination,
    binding_value,
    build_plan,
    contract_for,
    digest_of,
    find_connection,
    reauthorize,
    rendered_input,
    require_switch,
)
from src.workflows.actions.errors import ActionBlocked, ActionRefused
from src.workflows.actions.mcp import NotSent, as_list, call_connected_tool, first_value
from src.workflows.engine.executors import AttemptRef, EffectPlan, SendResult, StepContext

MAX_SUBJECT_CHARS = 200
MAX_BODY_CHARS = 50000
SIMULATED_DOMAIN = "simulated.invalid"
SIMULATED_MARK = "sim-"
MAX_TO = 5
MAX_CC = 5
MAX_REPLIES = 10
MAX_REPLY_BYTES = 64 * 1024
MAX_THREADS = 10
GMAIL_SEARCH_TOOL = "search_threads"
GMAIL_GET_THREAD_TOOL = "get_thread"
GMAIL_PROFILE_TOOL = "get_profile"

_SUBJECT_FORBIDDEN = re.compile(r"[\x00-\x1f\x7f]")
_BODY_FORBIDDEN = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_ADDRESS_SAFE = re.compile(r"^[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+$")
_MESSAGE_ID = re.compile(r"^<wf-(?:sim-)?[0-9a-f]{32}@[A-Za-z0-9.\-]+>$")


def require_email_switch() -> None:
    from app.switches import switch_value

    if not switch_value(contract_registry.EMAIL_SWITCH):
        raise ActionBlocked("sending email from workflows is switched off", code="feature_disabled")


def canonical(addresses: list[str]) -> list[str]:
    return sorted({a.strip().lower() for a in addresses})


def verified_list(ctx: StepContext, key: str, rendered: Any, *, minimum: int, maximum: int) -> list[Destination]:
    declared = ctx.body.get("input")
    raw_input: Mapping[str, Any] = declared if isinstance(declared, Mapping) else {}
    raw = raw_input.get(key)
    if raw is None and minimum == 0:
        raw, rendered = [], []
    if not isinstance(raw, list) or not isinstance(rendered, list) or len(raw) != len(rendered):
        raise ActionRefused(f"{key!r} must be a list of addresses", code="invalid_input")
    if not (minimum <= len(raw) <= maximum):
        raise ActionRefused(f"{key!r} takes {minimum} to {maximum} addresses", code="recipient_count")
    out: list[Destination] = []
    for item, value in zip(raw, rendered, strict=True):
        if not isinstance(item, str) or not isinstance(value, str) or not value:
            raise ActionRefused(f"{key!r} holds something that is not an address", code="invalid_input")
        match = BINDING_REF.match(item)
        if match is not None:
            bound = binding_value(ctx.bindings, match.group(1), ("email",))
            if bound is None or bound != value:
                raise ActionRefused(
                    f"an address in {key!r} no longer matches the binding {match.group(1)!r} fixed at activation",
                    code="destination_changed",
                )
            out.append(Destination(key, value, match.group(1), "email"))
        elif not item.startswith("$") and item == value:
            out.append(Destination(key, value, None, "email"))
        else:
            raise ActionRefused(
                f"the addresses in {key!r} must be fixed in the workflow or taken from a binding",
                code="destination_not_fixed",
            )
        if not mail_send.valid_address(value.strip()):
            raise ActionRefused(f"{value!r} is not a plain email address", code="recipient_invalid")
    return out


def sender_of(ctx: StepContext) -> dict[str, str]:
    from src.workflows import rights

    email = binding_value(ctx.bindings, contract_registry.EMAIL_SENDER_BINDING, ("person",))
    if email is None:
        raise ActionBlocked("the workflow names no sender person", code="sender_missing")
    user = rights.user_by_email(email)
    if user is None or user.get("active") is False:
        raise ActionBlocked("the person this email is sent for is not an active account", code="sender_inactive")
    account = str(user.get("email") or "").strip().lower()
    if not mail_send.valid_address(account):
        raise ActionBlocked("the sender's account has no usable email address", code="sender_invalid")
    return {"id": str(user["id"]), "email": account, "name": str(user.get("name") or "")}


def instance_label() -> str:
    try:
        from app.instance_config import get_instance_name

        return get_instance_name()
    except Exception:  # noqa: BLE001
        return ""


def gmail_account_address(source: dict[str, Any], user_id: str) -> str | None:
    try:
        reply = call_connected_tool(source, GMAIL_PROFILE_TOOL, {}, subject_user_id=user_id)
    except (NotSent, TimeoutError, RuntimeError):
        return None
    if reply.is_error or not isinstance(reply.data, Mapping):
        return None
    found = first_value(reply.data, "emailAddress", "email", "email_address")
    return found.strip().lower() if isinstance(found, str) else None


class EmailSend:
    def plan(self, ctx: StepContext) -> EffectPlan:
        from app.auth._common import smtp_configured, smtp_from_address

        require_switch()
        require_email_switch()
        contract = contract_for(ctx)
        if not smtp_configured():
            raise ActionBlocked("the instance has no mail relay configured", code="mail_not_configured")
        rendered = rendered_input(ctx)
        unknown = sorted(set(rendered) - {"to", "cc", "subject", "body"})
        if unknown:
            raise ActionRefused(f"email.send takes no input {unknown[0]!r}", code="invalid_input")
        to = verified_list(ctx, "to", rendered.get("to"), minimum=1, maximum=MAX_TO)
        cc = verified_list(ctx, "cc", rendered.get("cc"), minimum=0, maximum=MAX_CC)
        to_set = canonical([d.value for d in to])
        cc_set = canonical([d.value for d in cc])
        if set(to_set) & set(cc_set):
            raise ActionRefused("an address is in both to and cc", code="recipient_duplicate")
        subject = rendered.get("subject")
        body = rendered.get("body")
        if not isinstance(subject, str) or subject.strip() == "":
            raise ActionRefused("the subject must be text", code="invalid_input")
        if len(subject) > MAX_SUBJECT_CHARS or _SUBJECT_FORBIDDEN.search(subject):
            raise ActionRefused("the subject is too long or holds control characters", code="invalid_input")
        if not isinstance(body, str) or body.strip() == "":
            raise ActionRefused("the body must be text", code="invalid_input")
        if len(body) > MAX_BODY_CHARS or _BODY_FORBIDDEN.search(body):
            raise ActionRefused("the body is too long or holds control characters", code="invalid_input")
        sender = sender_of(ctx)
        from_address = smtp_from_address()
        if not mail_send.valid_address(from_address):
            raise ActionBlocked("the instance's sender address is not valid", code="mail_not_configured")
        destinations = [*to, *cc]
        disclosure.enforce(ctx, contract, destinations)
        content = {
            "to": to_set,
            "cc": cc_set,
            "subject": subject.strip(),
            "body": body,
            "sender": sender["email"],
            "reply_to": sender["email"],
            "from_display": mail_send.display_name(sender["name"] or sender["email"], instance_label()),
            "from_address": from_address,
            "message_id": mail_send.message_id_for(ctx.root_run_id, ctx.invocation_key, from_address),
        }
        planned = build_plan(ctx, contract, content=content, destination={"to": to_set, "cc": cc_set})
        known = content["message_id"]
        return replace(planned, recovery_output={"ref": known, "message_id": known})

    def authorize(self, plan: EffectPlan, ctx: StepContext) -> Any:
        from src.workflows.actions.common import authorize_resources

        recipients = tuple(sorted({*plan.destination["to"], *plan.destination["cc"]}))
        return authorize_resources(plan, ctx, connection=None, resources=recipients)

    def simulate(self, ctx: StepContext, plan: EffectPlan) -> Mapping[str, Any]:
        reference = f"<wf-{SIMULATED_MARK}{digest_of(plan.payload)[7:39]}@{SIMULATED_DOMAIN}>"
        return {"ref": reference, "message_id": reference}

    def recheck(self, ctx: StepContext, plan: EffectPlan) -> None:
        fresh = self.plan(ctx)
        if digest_of(fresh.payload) != digest_of(plan.payload) or digest_of(fresh.destination) != digest_of(
            plan.destination
        ):
            raise ActionBlocked("the action changed between planning and sending", code="plan_changed")
        reauthorize(plan, ctx, self.authorize(plan, ctx))

    def send(self, ctx: StepContext, plan: EffectPlan, attempt: AttemptRef) -> SendResult:
        try:
            self.recheck(ctx, plan)
        except ActionBlocked:
            raise
        except ActionRefused as exc:
            return SendResult("rejected", error=exc.message)
        content = plan.payload["input"]
        message_id = content["message_id"]
        try:
            message = mail_send.build_message(
                from_name=content["from_display"],
                from_address=content["from_address"],
                reply_to=content["reply_to"],
                to=content["to"],
                cc=content["cc"],
                subject=content["subject"],
                body=content["body"],
                message_id=message_id,
                workflow_id=ctx.artifact_id,
            )
        except (ValueError, TypeError) as exc:
            return SendResult("rejected", error=f"the message could not be built: {type(exc).__name__}")

        def still_allowed() -> str | None:
            try:
                self.recheck(ctx, plan)
            except ActionRefused as exc:
                return exc.message or "authority changed"
            return None

        known = {"ref": message_id, "message_id": message_id}
        try:
            outcome = mail_send.deliver(
                message,
                envelope_from=content["from_address"],
                recipients=[*content["to"], *content["cc"]],
                before_data=still_allowed,
            )
        except Exception as exc:  # noqa: BLE001
            return SendResult(
                "unknown",
                output=known,
                provider_ref=message_id,
                error=f"the send ended unexpectedly: {type(exc).__name__}",
            )
        if outcome.status == "blocked":
            raise ActionBlocked(outcome.detail, code="authority_changed")
        digest = digest_of({"status": outcome.status, "queue": outcome.queue_response})
        provider_ref = f"{message_id} {outcome.queue_response or ''}".strip()[:500]
        if outcome.status == "accepted":
            return SendResult(
                "accepted", output=known, provider_ref=provider_ref, response_digest=digest, cost_usd=Decimal(0)
            )
        if outcome.status == "unknown":
            return SendResult(
                "unknown", output=known, provider_ref=provider_ref, error=outcome.detail, response_digest=digest
            )
        return SendResult("rejected", error=outcome.detail, response_digest=digest)


def _headers(message: Mapping[str, Any]) -> dict[str, str]:
    raw = message.get("headers")
    found: dict[str, str] = {}
    if isinstance(raw, list):
        for item in raw:
            if isinstance(item, Mapping) and isinstance(item.get("name"), str):
                found[item["name"].lower()] = str(item.get("value") or "")
    elif isinstance(raw, Mapping):
        found = {str(k).lower(): str(v) for k, v in raw.items()}
    for key in ("from", "in_reply_to", "references", "date"):
        if isinstance(message.get(key), str):
            found.setdefault(key.replace("_", "-"), message[key])
    return found


def _address_of(value: str) -> str:
    match = re.search(r"<([^<>]+)>", value)
    return (match.group(1) if match else value).strip().lower()


def pick_replies(
    threads: list[Any], message_id: str, allowed: set[str], *, max_messages: int, max_bytes: int
) -> list[dict[str, str]]:
    replies: list[dict[str, str]] = []
    used = 0
    for thread in threads:
        for message in as_list(thread, "messages"):
            if not isinstance(message, Mapping):
                continue
            headers = _headers(message)
            linked = f"{headers.get('in-reply-to', '')} {headers.get('references', '')}"
            if message_id not in linked.split():
                continue
            sender = _address_of(headers.get("from", ""))
            if sender not in allowed:
                continue
            text = first_value(message, "text", "body", "plain_text", "snippet")
            body = str(text) if text is not None else ""
            size = len(body.encode("utf-8"))
            if used + size > max_bytes:
                body = body.encode("utf-8")[: max(0, max_bytes - used)].decode("utf-8", "ignore")
                size = len(body.encode("utf-8"))
            used += size
            replies.append(
                {
                    "from": sender,
                    "at": headers.get("date", ""),
                    "text": body,
                    "source": f"email_reply:{sender}",
                }
            )
            if len(replies) >= max_messages or used >= max_bytes:
                return replies
    return replies


class EmailFindReplies:
    def plan(self, ctx: StepContext) -> EffectPlan:
        require_switch()
        require_email_switch()
        contract = contract_for(ctx)
        rendered = rendered_input(ctx)
        unknown = sorted(set(rendered) - {"from", "message_id", "since"})
        if unknown:
            raise ActionRefused(f"email.find_replies takes no input {unknown[0]!r}", code="invalid_input")
        senders = verified_list(ctx, "from", rendered.get("from"), minimum=1, maximum=MAX_TO)
        message_id = rendered.get("message_id")
        since = rendered.get("since")
        if not isinstance(message_id, str) or not _MESSAGE_ID.match(message_id):
            raise ActionRefused("message_id is not the id of a message this workflow sent", code="invalid_input")
        if not isinstance(since, str):
            raise ActionRefused("since must be a timestamp", code="invalid_input")
        try:
            moment = datetime.fromisoformat(since)
        except ValueError as exc:
            raise ActionRefused("since must be an ISO timestamp", code="invalid_input") from exc
        moment = moment if moment.tzinfo else moment.replace(tzinfo=UTC)
        addresses = canonical([d.value for d in senders])
        if not all(_ADDRESS_SAFE.match(a) for a in addresses):
            raise ActionRefused("an address holds characters a mailbox search cannot take", code="recipient_invalid")
        source = find_connection(ctx, "gmail")
        content = {"from": addresses, "message_id": message_id, "since": str(int(moment.timestamp()))}
        destination = {"from": addresses, "connection": str(source["id"]), "tool": GMAIL_SEARCH_TOOL}
        return build_plan(ctx, contract, content=content, destination=destination)

    def authorize(self, plan: EffectPlan, ctx: StepContext) -> Any:
        from src.workflows.actions.common import authorize_resources

        return authorize_resources(
            plan,
            ctx,
            connection=str(plan.destination.get("connection")),
            resources=tuple(plan.destination["from"]),
        )

    def simulate(self, ctx: StepContext, plan: EffectPlan) -> Mapping[str, Any]:
        return {"replies": []}

    def send(self, ctx: StepContext, plan: EffectPlan, attempt: AttemptRef) -> SendResult:
        try:
            fresh = self.plan(ctx)
            if digest_of(fresh.payload) != digest_of(plan.payload) or digest_of(fresh.destination) != digest_of(
                plan.destination
            ):
                raise ActionBlocked("the action changed between planning and sending", code="plan_changed")
            subject = reauthorize(plan, ctx, self.authorize(plan, ctx))
            source = find_connection(ctx, "gmail")
        except ActionBlocked:
            raise
        except ActionRefused as exc:
            return SendResult("rejected", error=exc.message)
        content = plan.payload["input"]
        if ctx.mode == "test" and content["message_id"].startswith(f"<wf-{SIMULATED_MARK}"):
            return SendResult("accepted", output={"replies": []}, response_digest=digest_of([]))
        allowed = set(content["from"])
        query = f"from:({' OR '.join(content['from'])}) after:{content['since']}"
        try:
            listing = call_connected_tool(
                source, GMAIL_SEARCH_TOOL, {"query": query, "page_size": MAX_THREADS}, subject_user_id=subject
            )
            if listing.is_error:
                return SendResult("rejected", error=(listing.error_text or "the mailbox search failed")[:300])
            threads: list[Any] = []
            for item in as_list(listing.data, "threads")[:MAX_THREADS]:
                thread_id = first_value(item, "id", "thread_id", "threadId")
                if thread_id is None:
                    continue
                reply = call_connected_tool(
                    source, GMAIL_GET_THREAD_TOOL, {"thread_id": str(thread_id)}, subject_user_id=subject
                )
                if reply.is_error:
                    return SendResult("rejected", error=(reply.error_text or "the thread could not be read")[:300])
                threads.append(reply.data)
        except NotSent as exc:
            return SendResult("rejected", error=str(exc))
        replies = pick_replies(
            threads, content["message_id"], allowed, max_messages=MAX_REPLIES, max_bytes=MAX_REPLY_BYTES
        )
        return SendResult(
            "accepted",
            output={"replies": replies},
            response_digest=digest_of(replies),
        )


def executors() -> dict[str, Any]:
    return {"email.send": EmailSend(), "email.find_replies": EmailFindReplies()}
