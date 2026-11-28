from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import replace
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from src.workflows import contracts as contract_registry
from src.workflows import mail_send
from src.workflows import reply_mailbox as rm
from src.workflows.actions import disclosure
from src.workflows.actions.common import (
    BINDING_REF,
    Destination,
    binding_value,
    data_recipient,
    build_plan,
    contract_for,
    digest_of,
    reauthorize,
    rendered_input,
    require_switch,
)
from src.workflows.actions.errors import ActionBlocked, ActionRefused
from src.workflows.engine.executors import AttemptRef, EffectPlan, SendResult, StepContext

MAX_SUBJECT_CHARS = 200
MAX_BODY_CHARS = 50000
SIMULATED_DOMAIN = "simulated.invalid"
SIMULATED_MARK = "sim-"
MAX_TO = 5
MAX_CC = 5

_SUBJECT_FORBIDDEN = re.compile(r"[\x00-\x1f\x7f]")
_BODY_FORBIDDEN = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_SEND_REF = re.compile(r"^\$([a-z][a-z0-9_]*)\.output$")
FOOTER = "Sent by a workflow in {instance} on behalf of {name}."
REPLIES_FOOTER = "Sent by a workflow in {instance} on behalf of {name}. Replies go to {name} and to {instance}."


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
        elif (step := data_recipient(ctx, item, "email", value)) is not None:
            out.append(Destination(key, value, None, "email", source_step=step))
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


def reads_replies(ctx: StepContext) -> bool:
    from src.workflows import sender_identity

    definition, _ = disclosure.pinned_definition(ctx)
    return sender_identity.uses_replies(definition)


def reply_address_for(ctx: StepContext) -> str:
    if not rm.reply_address_template() and not reads_replies(ctx):
        return ""
    problem = rm.routing_problem()
    reply_address = rm.reply_address(rm.reply_token(ctx.root_run_id, ctx.invocation_key))
    if problem is not None or reply_address is None:
        raise ActionBlocked(problem or "no reply address could be made", code="reply_not_configured")
    return reply_address


def persist_send_record(ctx: StepContext, record: dict[str, Any]) -> None:
    from src.repositories import workflow_engine_repo
    from src.workflows.fence import LeaseLost

    try:
        saved = workflow_engine_repo().merge_step_decision(
            ctx.root_run_id, ctx.step_run_id, {"send_record": record}, fence=ctx.fence
        )
    except LeaseLost:
        raise
    except Exception as exc:
        raise ActionBlocked(
            f"the send record could not be saved ({type(exc).__name__}), so nothing was sent", code="record_failed"
        ) from exc
    if not saved:
        raise ActionBlocked("the send record could not be saved, so nothing was sent", code="record_failed")


def send_output(message_id: str, reply_address: str | None, recipients: list[str]) -> dict[str, Any]:
    return {"ref": message_id, "message_id": message_id, "reply_address": reply_address, "recipients": recipients}


def recorded_output(record: Any) -> dict[str, Any]:
    if not isinstance(record, Mapping) or not record.get("message_id"):
        return {}
    return send_output(str(record["message_id"]), record.get("reply_address"), list(record.get("recipients") or []))


class EmailSend:
    def plan(self, ctx: StepContext) -> EffectPlan:
        from app.auth._common import smtp_configured, smtp_from_address

        require_switch()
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
        reply_address = reply_address_for(ctx)
        secret = rm.load_secret() if reply_address else None
        instance = instance_label()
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
            "reply_to": [sender["email"], reply_address] if reply_address else [sender["email"]],
            "reply_address": reply_address,
            "mailbox": secret.identity if secret else "",
            "footer": (REPLIES_FOOTER if reply_address else FOOTER).format(
                instance=instance or "Agnes", name=sender["name"] or sender["email"]
            ),
            "from_display": mail_send.display_name(sender["name"] or sender["email"], instance),
            "from_address": from_address,
            "message_id": mail_send.message_id_for(ctx.root_run_id, ctx.invocation_key, from_address),
        }
        from_data = sorted({d.value.strip().lower() for d in destinations if d.source_step})
        destination: dict[str, Any] = {"to": to_set, "cc": cc_set}
        if from_data:
            destination["from_data"] = {
                "steps": sorted({str(d.source_step) for d in destinations if d.source_step}),
                "addresses": from_data,
            }
        planned = build_plan(ctx, contract, content=content, destination=destination)
        return replace(
            planned, recovery_output=send_output(str(content["message_id"]), reply_address, [*to_set, *cc_set])
        )

    def authorize(self, plan: EffectPlan, ctx: StepContext) -> Any:
        from src.workflows.actions.common import authorize_resources

        data = plan.destination.get("from_data") or {}
        listed = set(data.get("addresses") or [])
        bound = {a for a in (*plan.destination["to"], *plan.destination["cc"]) if a not in listed}
        recipients = tuple(sorted(bound | {f"data:{step}" for step in data.get("steps") or []}))
        return authorize_resources(plan, ctx, connection=None, resources=recipients)

    def simulate(self, ctx: StepContext, plan: EffectPlan) -> Mapping[str, Any]:
        reference = f"<wf-sim-{digest_of(plan.payload)[7:39]}@simulated.invalid>"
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
                footer=content["footer"],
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

        recipients = [*content["to"], *content["cc"]]
        known = send_output(message_id, content["reply_address"], recipients)
        persist_send_record(
            ctx,
            {
                "message_id": message_id,
                "reply_address": content["reply_address"],
                "mailbox": content["mailbox"],
                "recipients": recipients,
                "send_started_at": datetime.now(UTC).isoformat(),
            },
        )
        try:
            outcome = mail_send.deliver(
                message,
                envelope_from=content["from_address"],
                recipients=recipients,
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
        if outcome.status == "not_sent":
            return SendResult("not_sent", error=outcome.detail, response_digest=digest)
        return SendResult("rejected", error=outcome.detail, response_digest=digest)


def resolve_send(
    rows: list[dict[str, Any]],
    *,
    run_id: str,
    branch: str,
    iteration: int,
    step_name: str,
    rendered: Any,
    mode: str,
) -> rm.SendRecord:
    matches = [
        r
        for r in rows
        if r["run_id"] == run_id
        and str(r["step_path"]).rsplit(".", 1)[-1] == step_name
        and (r.get("branch") or "") == branch
        and int(r.get("iteration") or 0) == iteration
    ]
    if len(matches) != 1:
        raise ActionRefused("the send step has not run in this workflow run", code="send_not_found")
    row = matches[0]
    output = row.get("output")
    if row["state"] != "succeeded" or not isinstance(output, Mapping):
        raise ActionRefused("only a send the relay accepted can have its replies read", code="send_not_accepted")
    if digest_of(rendered) != digest_of(dict(output)):
        raise ActionRefused("send is not the recorded output of that send step", code="send_mismatch")
    decision = row.get("decision") or {}
    if output.get("simulated") is True and decision.get("simulated") is True:
        if mode != "test":
            raise ActionRefused("a simulated send has no replies to read", code="send_simulated")
        return rm.SendRecord(str(output.get("message_id") or ""), "", "", (), rm.EPOCH, True)
    stored = decision.get("send_record")
    if not isinstance(stored, Mapping) or stored.get("message_id") != output.get("message_id"):
        raise ActionRefused("this send has no durable record of its own", code="send_unrecorded")
    try:
        return rm.SendRecord.from_record(dict(stored))
    except ValueError as exc:
        raise ActionRefused(str(exc), code="send_unreadable") from exc


def load_step_rows(ctx: StepContext) -> list[dict[str, Any]]:
    from src.repositories import workflow_engine_repo

    return workflow_engine_repo().steps_for_root(ctx.root_run_id)


class EmailFindReplies:
    def _resolve(self, ctx: StepContext) -> tuple[rm.SendRecord, Any]:
        rendered = rendered_input(ctx)
        unknown = sorted(set(rendered) - {"send"})
        if unknown:
            raise ActionRefused(f"email.find_replies takes no input {unknown[0]!r}", code="invalid_input")
        declared = ctx.body.get("input")
        raw = declared.get("send") if isinstance(declared, Mapping) else None
        match = _SEND_REF.match(raw) if isinstance(raw, str) else None
        if match is None:
            raise ActionRefused("send must be $<step>.output of an email.send step", code="send_reference_invalid")
        record = resolve_send(
            load_step_rows(ctx),
            run_id=ctx.run_id,
            branch=ctx.branch,
            iteration=ctx.iteration,
            step_name=match.group(1),
            rendered=rendered.get("send"),
            mode=ctx.mode,
        )
        return record, rendered["send"]

    def record_for(self, ctx: StepContext, plan: EffectPlan) -> rm.SendRecord:
        return self._resolve(ctx)[0]

    def plan(self, ctx: StepContext) -> EffectPlan:
        require_switch()
        contract = contract_for(ctx)
        record, send = self._resolve(ctx)
        destination = {"reply_address": record.reply_address, "mailbox": record.mailbox}
        return build_plan(ctx, contract, content={"send": dict(send)}, destination=destination)

    def authorize(self, plan: EffectPlan, ctx: StepContext) -> Any:
        from src.workflows.actions.common import authorize_resources

        return authorize_resources(plan, ctx, connection=None, resources=())

    def simulate(self, ctx: StepContext, plan: EffectPlan) -> Mapping[str, Any]:
        return {"replies": [], "excluded": {}, "complete": True, "has_more": False}

    def send(self, ctx: StepContext, plan: EffectPlan, attempt: AttemptRef) -> SendResult:
        import imaplib

        try:
            fresh = self.plan(ctx)
            if digest_of(fresh.payload) != digest_of(plan.payload) or digest_of(fresh.destination) != digest_of(
                plan.destination
            ):
                raise ActionBlocked("the action changed between planning and sending", code="plan_changed")
            reauthorize(plan, ctx, self.authorize(plan, ctx))
            record = self.record_for(ctx, plan)
        except ActionBlocked:
            raise
        except ActionRefused as exc:
            return SendResult("rejected", error=exc.message)
        if record.simulated:
            empty = {"replies": [], "excluded": {}, "complete": True, "has_more": False}
            return SendResult("accepted", output=empty, response_digest=digest_of(empty))
        secret = rm.load_secret()
        if secret is None:
            return SendResult("rejected", error="the reply mailbox credentials are not set")
        try:
            rm.require_same_mailbox(record, secret)
        except rm.MailboxChanged as exc:
            return SendResult("rejected", error=f"mailbox changed: {exc}")
        try:
            box = rm.open_mailbox(secret)
            try:
                found = rm.collect_replies(box, record, trusted_authserv_id=rm.trusted_authserv_id())
            finally:
                box.close()
        except (rm.MailboxError, imaplib.IMAP4.error, OSError) as exc:
            return SendResult("rejected", error=f"the reply mailbox could not be read: {type(exc).__name__}")
        return SendResult("accepted", output=found, response_digest=digest_of(found))


def executors() -> dict[str, Any]:
    return {"email.send": EmailSend(), "email.find_replies": EmailFindReplies()}
