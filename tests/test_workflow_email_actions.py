from __future__ import annotations

from types import SimpleNamespace

import pytest

from src.workflows import mail_send
from src.workflows import reply_mailbox as rm
from src.workflows.actions import email
from src.workflows.actions.errors import ActionBlocked, ActionRefused
from src.workflows.engine.executors import AttemptRef, EffectPlan

MESSAGE_ID = "<wf-" + "a" * 32 + "@agnes.invalid>"


def _plan(**content) -> EffectPlan:
    base = {
        "to": ["a@example.invalid"],
        "cc": [],
        "subject": "Hello",
        "body": "Hi",
        "sender": "ann@example.invalid",
        "reply_to": "ann@example.invalid",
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
    return SimpleNamespace(root_run_id="root", artifact_id="art_1", invocation_key="do[0].note#0", mode=mode)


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


REPLY = "agnes-replies+abcdefghijklmnopqrst@agnes.invalid"
OUTPUT = {
    "ref": MESSAGE_ID,
    "message_id": MESSAGE_ID,
    "reply_address": REPLY,
    "mailbox": "bot@imap.agnes.invalid",
    "recipients": ["a@example.invalid"],
    "send_started_at": "2026-10-27T12:00:00+00:00",
}


def _row(name="note", run="run1", state="succeeded", output=None, branch="", iteration=0):
    return {
        "run_id": run,
        "step_path": f"do[0].{name}",
        "state": state,
        "branch": branch,
        "iteration": iteration,
        "output": OUTPUT if output is None else output,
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
    assert record.recipients == ("a@example.invalid",)
    assert record.simulated is False


@pytest.mark.parametrize(
    "rows",
    [
        [],
        [_row(run="run2")],
        [_row(name="other")],
        [_row(state="blocked")],
        [_row(state="failed")],
        [_row(branch="b1")],
    ],
)
def test_find_replies_refuses_a_send_that_is_not_an_accepted_send_of_this_run(rows):
    with pytest.raises(ActionRefused):
        _resolve(rows)


def test_find_replies_refuses_a_copied_or_edited_object():
    edited = {**OUTPUT, "recipients": ["mallory@example.invalid"]}
    with pytest.raises(ActionRefused):
        _resolve([_row()], rendered=edited)
    other_conversation = {**OUTPUT, "message_id": "<wf-" + "c" * 32 + "@agnes.invalid>"}
    with pytest.raises(ActionRefused):
        _resolve([_row()], rendered=other_conversation)


def test_a_simulated_send_resolves_only_in_a_test_run():
    simulated = {**OUTPUT, "simulated": True}
    assert _resolve([_row(output=simulated)], rendered=simulated, mode="test").simulated is True
    with pytest.raises(ActionRefused):
        _resolve([_row(output=simulated)], rendered=simulated, mode="live")


def _finder(monkeypatch, send_output, mode="live"):
    plan = EffectPlan(
        contract_name="email.find_replies",
        effect="read",
        retry="safe",
        payload={"contract": "email.find_replies", "input": {"send": send_output}},
        destination={},
    )
    monkeypatch.setattr(email.EmailFindReplies, "plan", lambda self, ctx: plan)
    monkeypatch.setattr(
        email.EmailFindReplies,
        "authorize",
        lambda self, p, ctx: SimpleNamespace(allowed=True, credential_subject_user_id="u"),
    )
    monkeypatch.setattr(email, "reauthorize", lambda p, ctx, decision: "u")
    return email.EmailFindReplies(), plan, _ctx(mode)


def test_a_simulated_send_never_opens_the_mailbox(monkeypatch):
    def explode(*args, **kwargs):
        raise AssertionError("a simulated send must not touch IMAP")

    monkeypatch.setattr(rm, "open_mailbox", explode)
    monkeypatch.setattr(rm, "load_secret", explode)
    finder, plan, ctx = _finder(monkeypatch, {**OUTPUT, "simulated": True}, "test")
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
    finder, plan, ctx = _finder(monkeypatch, OUTPUT)
    result = finder.send(ctx, plan, ATTEMPT)
    assert result.outcome == "accepted" and result.output["replies"] == []
    assert box.closed


def test_a_mailbox_changed_since_the_send_is_not_read(monkeypatch):
    changed = rm.MailboxSecret("imap.agnes.invalid", 993, "someone-else", "pw", "INBOX")
    monkeypatch.setattr(rm, "load_secret", lambda: changed)

    def explode(secret):
        raise AssertionError("the changed mailbox must not be opened")

    monkeypatch.setattr(rm, "open_mailbox", explode)
    finder, plan, ctx = _finder(monkeypatch, OUTPUT)
    result = finder.send(ctx, plan, ATTEMPT)
    assert result.outcome == "rejected" and "mailbox" in result.error


def test_find_replies_is_refused_while_its_switch_is_off(monkeypatch):
    monkeypatch.setattr("app.switches.switch_value", lambda name: name == "agent_workflows")
    with pytest.raises(ActionBlocked):
        email.EmailFindReplies().plan(_ctx())


def test_a_recovered_send_gets_its_message_id_from_the_plan():
    plan = _plan()
    recoverable = EffectPlan(**{**plan.__dict__, "recovery_output": {"ref": MESSAGE_ID, "message_id": MESSAGE_ID}})
    assert recoverable.recovered({}) == {"ref": MESSAGE_ID, "message_id": MESSAGE_ID}
    assert recoverable.recovered({"ref": "x"})["ref"] == "x"
    assert recoverable.recovered({"ref": "x"})["message_id"] == MESSAGE_ID
    assert plan.recovered({"a": 1}) == {"a": 1}
