from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from src.workflows import mail_send
from src.workflows import reply_mailbox as rm
from src.workflows.actions import email
from src.workflows.actions.errors import ActionBlocked, ActionRefused
from src.workflows.engine.executors import AttemptRef, EffectPlan

MESSAGE_ID = "<wf-" + "a" * 32 + "@agnes.invalid>"
REPLY = "agnes-replies+abcdefghijklmnopqrst@agnes.invalid"
MAILBOX = "bot@imap.agnes.invalid"


def _plan(**content) -> EffectPlan:
    base = {
        "to": ["a@example.invalid"],
        "cc": [],
        "subject": "Hello",
        "body": "Hi",
        "sender": "ann@example.invalid",
        "reply_to": ["ann@example.invalid", REPLY],
        "reply_address": REPLY,
        "mailbox": MAILBOX,
        "footer": "Sent by a workflow in Agnes on behalf of Ann. Replies go to Ann and to Agnes.",
        "from_display": "Ann via Agnes",
        "from_address": "noreply@agnes.invalid",
        "message_id": MESSAGE_ID,
    }
    base.update(content)
    return EffectPlan(
        contract_name="email.send",
        effect="write",
        retry="once",
        payload={"contract": "email.send", "input": base},
        destination={"to": base["to"], "cc": base["cc"]},
    )


def _ctx(mode="live"):
    return SimpleNamespace(
        root_run_id="root",
        run_id="run1",
        artifact_id="art_1",
        invocation_key="do[0].note#0",
        step_run_id="sr1",
        branch="",
        iteration=0,
        mode=mode,
    )


ATTEMPT = AttemptRef(invocation_id="inv_1", attempt_id="att_1", attempt_no=1, keyed=False)


@pytest.fixture
def send_ready(monkeypatch):
    sender = email.EmailSend()
    monkeypatch.setattr(email.EmailSend, "plan", lambda self, ctx: _plan())
    monkeypatch.setattr(
        email.EmailSend,
        "authorize",
        lambda self, plan, ctx: SimpleNamespace(allowed=True, credential_subject_user_id="u"),
    )
    monkeypatch.setattr(email, "reauthorize", lambda plan, ctx, decision: "u")
    monkeypatch.setattr(rm, "load_secret", lambda: None)
    saved: list[dict] = []
    monkeypatch.setattr(email, "persist_send_record", lambda ctx, record: saved.append(record))
    sender.saved = saved
    return sender


def test_unknown_outcome_keeps_the_message_id_for_recovery(send_ready, monkeypatch):
    monkeypatch.setattr(
        mail_send, "deliver", lambda *a, **k: mail_send.MailOutcome("unknown", "dropped after the body")
    )
    result = send_ready.send(_ctx(), _plan(), ATTEMPT)
    assert result.outcome == "unknown"
    assert result.output["message_id"] == MESSAGE_ID
    assert result.provider_ref == MESSAGE_ID


def test_a_crash_inside_the_transport_is_unknown_and_keeps_the_message_id(send_ready, monkeypatch):
    def explode(*args, **kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(mail_send, "deliver", explode)
    result = send_ready.send(_ctx(), _plan(), ATTEMPT)
    assert result.outcome == "unknown"
    assert result.output["message_id"] == MESSAGE_ID


def test_message_id_comes_from_the_plan_not_the_attempt(send_ready, monkeypatch):
    seen = {}

    def fake(message, **kwargs):
        seen["id"] = message["Message-ID"]
        return mail_send.MailOutcome("accepted", "ok", "queued")

    monkeypatch.setattr(mail_send, "deliver", fake)
    result = send_ready.send(_ctx(), _plan(), ATTEMPT)
    assert seen["id"] == MESSAGE_ID
    assert result.outcome == "accepted"
    assert result.output["message_id"] == MESSAGE_ID


def test_authority_lost_before_sending_propagates_without_a_rejection(send_ready, monkeypatch):
    def blocked(self, ctx):
        raise ActionBlocked("switched off", code="feature_disabled")

    monkeypatch.setattr(email.EmailSend, "plan", blocked)
    with pytest.raises(ActionBlocked):
        send_ready.send(_ctx(), _plan(), ATTEMPT)


def test_authority_lost_before_data_is_blocked_not_rejected(send_ready, monkeypatch):
    calls = {"n": 0}

    def plan_then_lose(self, ctx):
        calls["n"] += 1
        if calls["n"] > 1:
            raise ActionBlocked("consent revoked", code="sender_consent_not_live")
        return _plan()

    monkeypatch.setattr(email.EmailSend, "plan", plan_then_lose)

    def deliver(message, *, before_data=None, **kwargs):
        reason = before_data()
        return mail_send.MailOutcome("blocked" if reason else "accepted", reason or "ok")

    monkeypatch.setattr(mail_send, "deliver", deliver)
    with pytest.raises(ActionBlocked):
        send_ready.send(_ctx(), _plan(), ATTEMPT)


RECORD = {
    "message_id": MESSAGE_ID,
    "reply_address": REPLY,
    "mailbox": "bot@imap.agnes.invalid",
    "recipients": ["a@example.invalid"],
    "send_started_at": "2026-10-27T12:00:00+00:00",
}
OUTPUT = {
    "ref": MESSAGE_ID,
    "message_id": MESSAGE_ID,
    "reply_address": REPLY,
    "recipients": ["a@example.invalid"],
}


def _row(name="note", run="run1", state="succeeded", output=None, branch="", iteration=0, decision=None):
    return {
        "run_id": run,
        "step_path": f"do[0].{name}",
        "state": state,
        "branch": branch,
        "iteration": iteration,
        "output": OUTPUT if output is None else output,
        "decision": {"send_record": RECORD} if decision is None else decision,
    }


def _resolve(rows, rendered=None, mode="live"):
    return email.resolve_send(
        rows,
        run_id="run1",
        branch="",
        iteration=0,
        step_name="note",
        rendered=OUTPUT if rendered is None else rendered,
        mode=mode,
    )


def test_find_replies_resolves_the_real_send_of_this_run():
    record = _resolve([_row()])
    assert record.message_id == MESSAGE_ID and record.reply_address == REPLY
    assert record.mailbox == "bot@imap.agnes.invalid"
    assert record.recipients == ("a@example.invalid",)
    assert record.simulated is False


def test_a_send_reconciled_after_a_crash_still_resolves_from_its_durable_record():
    reconciled = _row(decision={"recovered": True, "invocation_id": "inv_1", "send_record": RECORD})
    assert _resolve([reconciled]).mailbox == "bot@imap.agnes.invalid"


@pytest.mark.parametrize(
    "rows",
    [
        [],
        [_row(run="run2")],
        [_row(name="other")],
        [_row(state="blocked")],
        [_row(state="failed")],
        [_row(branch="b1")],
        [_row(decision={"seeded": True, "from_run": "run0"})],
        [_row(decision={})],
    ],
)
def test_find_replies_refuses_a_send_that_is_not_an_accepted_send_of_this_run(rows):
    with pytest.raises(ActionRefused):
        _resolve(rows)


def test_a_seeded_copy_of_a_live_send_is_refused_in_a_test_run_too():
    seeded = _row(decision={"seeded": True, "from_run": "run0"})
    with pytest.raises(ActionRefused):
        _resolve([seeded], mode="test")


def test_find_replies_refuses_a_copied_or_edited_object():
    edited = {**OUTPUT, "recipients": ["mallory@example.invalid"]}
    with pytest.raises(ActionRefused):
        _resolve([_row()], rendered=edited)
    other_conversation = {**OUTPUT, "message_id": "<wf-" + "c" * 32 + "@agnes.invalid>"}
    with pytest.raises(ActionRefused):
        _resolve([_row()], rendered=other_conversation)


def test_a_simulated_send_resolves_only_in_a_test_run():
    simulated = {**OUTPUT, "simulated": True}
    row = _row(output=simulated, decision={"simulated": True})
    assert _resolve([row], rendered=simulated, mode="test").simulated is True
    with pytest.raises(ActionRefused):
        _resolve([row], rendered=simulated, mode="live")


def _finder(monkeypatch, record, mode="live"):
    plan = EffectPlan(
        contract_name="email.find_replies",
        effect="read",
        retry="safe",
        payload={"contract": "email.find_replies", "input": {"send": dict(OUTPUT)}},
        destination={},
    )
    monkeypatch.setattr(email.EmailFindReplies, "plan", lambda self, ctx: plan)
    monkeypatch.setattr(email.EmailFindReplies, "record_for", lambda self, ctx, p: record)
    monkeypatch.setattr(
        email.EmailFindReplies,
        "authorize",
        lambda self, p, ctx: SimpleNamespace(allowed=True, credential_subject_user_id="u"),
    )
    monkeypatch.setattr(email, "reauthorize", lambda p, ctx, decision: "u")
    return email.EmailFindReplies(), plan, _ctx(mode)


def _record(**over):
    base = {
        "message_id": MESSAGE_ID,
        "reply_address": REPLY,
        "mailbox": "bot@imap.agnes.invalid",
        "recipients": ("a@example.invalid",),
        "send_started_at": datetime(2026, 10, 27, 12, 0, tzinfo=UTC),
    }
    base.update(over)
    return rm.SendRecord(**base)


def test_a_simulated_send_never_opens_the_mailbox(monkeypatch):
    def explode(*args, **kwargs):
        raise AssertionError("a simulated send must not touch IMAP")

    monkeypatch.setattr(rm, "open_mailbox", explode)
    monkeypatch.setattr(rm, "load_secret", explode)
    simulated = rm.SendRecord(MESSAGE_ID, "", "", (), rm.EPOCH, True)
    finder, plan, ctx = _finder(monkeypatch, simulated, "test")
    result = finder.send(ctx, plan, ATTEMPT)
    assert result.outcome == "accepted"
    assert result.output["replies"] == [] and result.output["complete"] is True


class _EmptyMailbox:
    closed = False

    def candidates(self, reply_address, since):
        return []

    def close(self):
        self.closed = True


def test_a_live_send_reads_the_configured_mailbox_and_closes_it(monkeypatch):
    box = _EmptyMailbox()
    secret = rm.MailboxSecret("imap.agnes.invalid", 993, "bot", "pw", "INBOX")
    monkeypatch.setattr(rm, "load_secret", lambda: secret)
    monkeypatch.setattr(rm, "open_mailbox", lambda s: box)
    monkeypatch.setattr(rm, "trusted_authserv_id", lambda: "mx.agnes.invalid")
    finder, plan, ctx = _finder(monkeypatch, _record())
    result = finder.send(ctx, plan, ATTEMPT)
    assert result.outcome == "accepted" and result.output["replies"] == []
    assert box.closed


def test_a_mailbox_changed_since_the_send_is_not_read(monkeypatch):
    changed = rm.MailboxSecret("imap.agnes.invalid", 993, "someone-else", "pw", "INBOX")
    monkeypatch.setattr(rm, "load_secret", lambda: changed)

    def explode(secret):
        raise AssertionError("the changed mailbox must not be opened")

    monkeypatch.setattr(rm, "open_mailbox", explode)
    finder, plan, ctx = _finder(monkeypatch, _record())
    result = finder.send(ctx, plan, ATTEMPT)
    assert result.outcome == "rejected" and "mailbox" in result.error


def test_a_recovered_send_gets_its_message_id_from_the_plan():
    plan = _plan()
    recoverable = EffectPlan(**{**plan.__dict__, "recovery_output": {"ref": MESSAGE_ID, "message_id": MESSAGE_ID}})
    assert recoverable.recovered({}) == {"ref": MESSAGE_ID, "message_id": MESSAGE_ID}
    assert recoverable.recovered({"ref": "x"})["ref"] == "x"
    assert recoverable.recovered({"ref": "x"})["message_id"] == MESSAGE_ID
    assert plan.recovered({"a": 1}) == {"a": 1}


def test_the_full_send_record_is_durable_before_the_relay_is_contacted(send_ready, monkeypatch):
    seen = {}

    def deliver(message, **kwargs):
        seen["saved_before_smtp"] = list(send_ready.saved)
        return mail_send.MailOutcome("accepted", "ok", "queued")

    monkeypatch.setattr(mail_send, "deliver", deliver)
    send_ready.send(_ctx(), _plan(), ATTEMPT)
    (record,) = seen["saved_before_smtp"]
    assert record["message_id"] == MESSAGE_ID and record["reply_address"] == REPLY
    assert record["mailbox"] == MAILBOX and record["recipients"] == ["a@example.invalid"]
    assert datetime.fromisoformat(record["send_started_at"]).tzinfo is not None


def test_nothing_is_sent_when_the_record_cannot_be_made_durable(send_ready, monkeypatch):
    def refuse(ctx, record):
        raise ActionBlocked("the send record could not be saved", code="record_failed")

    monkeypatch.setattr(email, "persist_send_record", refuse)

    def never(*args, **kwargs):
        raise AssertionError("the relay must not be contacted")

    monkeypatch.setattr(mail_send, "deliver", never)
    with pytest.raises(ActionBlocked):
        send_ready.send(_ctx(), _plan(), ATTEMPT)


def _planning_ctx(root_run_id="root", key="do[0].note#0"):
    body = {
        "call": "email.send",
        "input": {"to": ["a@example.invalid"], "subject": "Hello", "body": "Hi"},
        "approval": "person($bindings.sender_person)",
    }
    return SimpleNamespace(
        root_run_id=root_run_id,
        run_id="run1",
        artifact_id="art_1",
        activation_id="act_1",
        authority_epoch=1,
        invocation_key=key,
        step_name="note",
        step_run_id="sr1",
        branch="",
        iteration=0,
        mode="live",
        body=body,
        resolved={"input": dict(body["input"])},
        bindings={"sender_person": {"kind": "person", "value": "ann@example.invalid"}},
        owner_user_id="owner",
    )


@pytest.fixture
def planning(monkeypatch):
    monkeypatch.setattr("app.switches.switch_value", lambda name: name == "agent_workflows")
    monkeypatch.setattr("app.auth._common.smtp_configured", lambda: True)
    monkeypatch.setattr("app.auth._common.smtp_from_address", lambda: "noreply@agnes.invalid")
    monkeypatch.setattr("src.artifacts.secrets.get_signing_secret", lambda: "signing-secret-one")
    monkeypatch.setattr(email, "sender_of", lambda ctx: {"id": "u1", "email": "ann@example.invalid", "name": "Ann"})
    monkeypatch.setattr(email.disclosure, "enforce", lambda ctx, contract, destinations: None)
    monkeypatch.setattr(email, "instance_label", lambda: "Agnes")
    monkeypatch.setattr(rm, "load_secret", lambda: rm.MailboxSecret("imap.agnes.invalid", 993, "bot", "pw", "INBOX"))
    monkeypatch.setattr(rm, "reply_address_template", lambda: "agnes-replies+{token}@agnes.invalid")


def test_planning_twice_gives_the_same_reply_address_and_a_new_invocation_a_new_one(planning):
    first = email.EmailSend().plan(_planning_ctx())
    again = email.EmailSend().plan(_planning_ctx())
    other = email.EmailSend().plan(_planning_ctx(key="do[0].note#1"))
    assert first.payload == again.payload
    content = first.payload["input"]
    assert content["reply_address"].startswith("agnes-replies+") and content["reply_to"][1] == content["reply_address"]
    assert content["mailbox"] == "bot@imap.agnes.invalid"
    assert other.payload["input"]["reply_address"] != content["reply_address"]
    assert other.payload["input"]["message_id"] != content["message_id"]


def test_the_token_is_the_same_across_workers_with_the_same_signing_secret(planning):
    first = email.EmailSend().plan(_planning_ctx()).payload["input"]["reply_address"]
    second = email.EmailSend().plan(_planning_ctx()).payload["input"]["reply_address"]
    assert first == second


@pytest.mark.parametrize(
    ("template", "reads"),
    [("", True), ("agnes-replies@agnes.invalid", False), ("agnes-replies!{token}@agnes.invalid", False)],
)
def test_a_send_without_usable_reply_routing_is_refused(planning, monkeypatch, template, reads):
    monkeypatch.setattr(rm, "reply_address_template", lambda: template)
    monkeypatch.setattr(email, "reads_replies", lambda ctx: reads)
    with pytest.raises(ActionBlocked):
        email.EmailSend().plan(_planning_ctx())


def test_a_workflow_that_only_sends_mails_without_a_reply_address_when_none_is_set(planning, monkeypatch):
    monkeypatch.setattr(rm, "reply_address_template", lambda: "")
    monkeypatch.setattr(email, "reads_replies", lambda ctx: False)
    content = email.EmailSend().plan(_planning_ctx()).payload["input"]
    assert content["reply_to"] == ["ann@example.invalid"]
    assert content["reply_address"] == "" and content["mailbox"] == ""
    assert "Replies" not in content["footer"]


def test_a_lost_lease_while_saving_the_record_stops_the_send(send_ready, monkeypatch):
    from src.workflows.fence import LeaseLost

    def lose(ctx, record):
        raise LeaseLost("lease gone")

    monkeypatch.setattr(email, "persist_send_record", lose)

    def never(*args, **kwargs):
        raise AssertionError("the relay must not be contacted")

    monkeypatch.setattr(mail_send, "deliver", never)
    with pytest.raises(LeaseLost):
        send_ready.send(_ctx(), _plan(), ATTEMPT)
