from __future__ import annotations

from types import SimpleNamespace

import pytest

from src.workflows import mail_send
from src.workflows.actions import email
from src.workflows.actions.errors import ActionBlocked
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
    return SimpleNamespace(
        root_run_id="root", artifact_id="art_1", invocation_key="do[0].note#0", mode=mode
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


def test_a_simulated_send_feeds_find_replies_in_a_test_run(monkeypatch):
    simulated = email.EmailSend().simulate(_ctx(), _plan())
    assert email._MESSAGE_ID.match(simulated["message_id"])
    assert simulated["ref"] == simulated["message_id"]

    finder = email.EmailFindReplies()
    plan = EffectPlan(
        contract_name="email.find_replies",
        effect="read",
        retry="safe",
        payload={"input": {"from": ["a@example.invalid"], "message_id": simulated["message_id"], "since": "0"}},
        destination={"from": ["a@example.invalid"], "connection": "c", "tool": "t"},
    )
    monkeypatch.setattr(email.EmailFindReplies, "plan", lambda self, ctx: plan)
    monkeypatch.setattr(
        email.EmailFindReplies,
        "authorize",
        lambda self, p, ctx: SimpleNamespace(allowed=True, credential_subject_user_id="u"),
    )
    monkeypatch.setattr(email, "reauthorize", lambda p, ctx, decision: "u")
    monkeypatch.setattr(email, "find_connection", lambda ctx, provider: {"id": "c"})

    def never(*args, **kwargs):
        raise AssertionError("a simulated id must not search a mailbox")

    monkeypatch.setattr(email, "call_connected_tool", never)
    result = finder.send(_ctx("test"), plan, ATTEMPT)
    assert result.outcome == "accepted"
    assert result.output == {"replies": []}


def _finder(monkeypatch, message_id):
    plan = EffectPlan(
        contract_name="email.find_replies",
        effect="read",
        retry="safe",
        payload={"input": {"from": ["a@example.invalid"], "message_id": message_id, "since": "0"}},
        destination={"from": ["a@example.invalid"], "connection": "c", "tool": "t"},
    )
    monkeypatch.setattr(email.EmailFindReplies, "plan", lambda self, ctx: plan)
    monkeypatch.setattr(
        email.EmailFindReplies,
        "authorize",
        lambda self, p, ctx: SimpleNamespace(allowed=True, credential_subject_user_id="u"),
    )
    monkeypatch.setattr(email, "reauthorize", lambda p, ctx, decision: "u")
    monkeypatch.setattr(email, "find_connection", lambda ctx, provider: {"id": "c"})
    calls = []

    def search(*args, **kwargs):
        calls.append(args[1])
        return SimpleNamespace(is_error=False, error_text=None, data={}, digest="d")

    monkeypatch.setattr(email, "call_connected_tool", search)
    return email.EmailFindReplies(), plan, calls


def test_a_live_id_on_the_simulated_domain_still_reads_the_mailbox(monkeypatch):
    finder, plan, calls = _finder(monkeypatch, "<wf-" + "b" * 32 + "@simulated.invalid>")
    result = finder.send(_ctx("live"), plan, ATTEMPT)
    assert result.outcome == "accepted"
    assert calls


def test_a_simulated_id_in_a_live_run_still_reads_the_mailbox(monkeypatch):
    simulated = email.EmailSend().simulate(_ctx("test"), _plan())["message_id"]
    finder, plan, calls = _finder(monkeypatch, simulated)
    finder.send(_ctx("live"), plan, ATTEMPT)
    assert calls


def test_a_recovered_send_gets_its_message_id_from_the_plan():
    plan = _plan()
    recoverable = EffectPlan(
        **{**plan.__dict__, "recovery_output": {"ref": MESSAGE_ID, "message_id": MESSAGE_ID}}
    )
    assert recoverable.recovered({}) == {"ref": MESSAGE_ID, "message_id": MESSAGE_ID}
    assert recoverable.recovered({"ref": "x"})["ref"] == "x"
    assert recoverable.recovered({"ref": "x"})["message_id"] == MESSAGE_ID
    assert plan.recovered({"a": 1}) == {"a": 1}
