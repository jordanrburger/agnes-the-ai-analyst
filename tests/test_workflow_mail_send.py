from __future__ import annotations

import smtplib
from typing import ClassVar

import pytest

from src.workflows import mail_send


class FakeSmtp:
    script: ClassVar[dict] = {}
    instances: ClassVar[list] = []

    def __init__(self, host, port, timeout=None):
        self.calls: list[str] = []
        self.sent: bytes | None = None
        FakeSmtp.instances.append(self)

    def ehlo(self):
        self.calls.append("ehlo")

    def starttls(self, context=None):
        self.calls.append("starttls")
        self.context = context

    def login(self, user, password):
        self.calls.append("login")

    def mail(self, sender):
        self.calls.append("mail")
        return 250, b"ok"

    def rcpt(self, recipient):
        self.calls.append(f"rcpt:{recipient}")
        hook = self.script.get("on_rcpt")
        if hook:
            hook()
        refused = self.script.get("refuse", ())
        return (550, b"no") if recipient in refused else (250, b"ok")

    def rset(self):
        self.calls.append("rset")
        return 250, b"ok"

    def docmd(self, cmd):
        self.calls.append(cmd)
        hook = self.script.get("on_data")
        if hook:
            hook()
        return 354, b"go"

    def send(self, data):
        self.calls.append("body")
        self.sent = data

    def getreply(self):
        final = self.script.get("final", (250, b"2.0.0 queued as ABC"))
        if isinstance(final, Exception):
            raise final
        return final

    def quit(self):
        self.calls.append("quit")
        if self.script.get("quit_fails"):
            raise smtplib.SMTPServerDisconnected("gone")

    def close(self):
        self.calls.append("close")


@pytest.fixture
def relay(monkeypatch):
    FakeSmtp.script = {}
    FakeSmtp.instances = []
    monkeypatch.setenv("SMTP_HOST", "relay.invalid")
    monkeypatch.setenv("SMTP_USER", "")
    monkeypatch.setattr(smtplib, "SMTP", FakeSmtp)
    return FakeSmtp


def _message(**overrides):
    args = {
        "from_name": "Ann Example via Agnes",
        "from_address": "noreply@agnes.invalid",
        "reply_to": "ann@example.invalid",
        "to": ["a@example.invalid", "b@example.invalid"],
        "cc": ["c@example.invalid"],
        "subject": "Hello",
        "body": "Line one\n.dot line\n",
        "message_id": "<wf-" + "a" * 32 + "@agnes.invalid>",
        "workflow_id": "art_1",
    }
    args.update(overrides)
    return mail_send.build_message(**args)


def _deliver(recipients=("a@example.invalid", "b@example.invalid", "c@example.invalid")):
    return mail_send.deliver(_message(), envelope_from="noreply@agnes.invalid", recipients=list(recipients))


def test_all_recipients_accepted_sends_one_message(relay):
    outcome = _deliver()
    smtp = relay.instances[0]
    assert outcome.status == "accepted"
    assert outcome.queue_response and "queued" in outcome.queue_response
    assert smtp.calls.count("body") == 1
    assert b"Reply-To: ann@example.invalid" in smtp.sent
    assert b"Message-ID: <wf-" in smtp.sent


def test_one_refused_recipient_sends_nothing(relay):
    relay.script = {"refuse": ("b@example.invalid",)}
    outcome = _deliver()
    smtp = relay.instances[0]
    assert outcome.status == "rejected"
    assert "body" not in smtp.calls and "DATA" not in smtp.calls
    assert "rset" in smtp.calls


def test_final_4xx_after_data_is_rejected(relay):
    relay.script = {"final": (451, b"try later")}
    assert _deliver().status == "rejected"


def test_dropped_connection_after_the_body_is_unknown(relay):
    relay.script = {"final": smtplib.SMTPServerDisconnected("lost")}
    assert _deliver().status == "unknown"


def test_quit_failing_after_250_stays_accepted(relay):
    relay.script = {"quit_fails": True}
    assert _deliver().status == "accepted"


def test_connection_failure_is_rejected_not_unknown(monkeypatch):
    def refuse(*args, **kwargs):
        raise ConnectionRefusedError("no")

    monkeypatch.setenv("SMTP_HOST", "relay.invalid")
    monkeypatch.setattr(smtplib, "SMTP", refuse)
    assert _deliver().status == "rejected"


def test_display_name_cannot_carry_header_injection():
    name = mail_send.display_name('Ann "x" <evil@x>\r\nBcc: z@z', "Agnes")
    assert "\r" not in name and "\n" not in name and "<" not in name and '"' not in name
    assert len(name) <= mail_send.MAX_DISPLAY_NAME


@pytest.mark.parametrize("bad", ["a@b.c\r\nBcc: x@y.z", "a b@c.d", "not-an-address", "ü@example.com"])
def test_addresses_with_control_characters_or_spaces_are_refused(bad):
    assert not mail_send.valid_address(bad)


def test_message_id_is_stable_per_invocation():
    first = mail_send.message_id_for("root", "inv", "noreply@agnes.invalid")
    assert first == mail_send.message_id_for("root", "inv", "noreply@agnes.invalid")
    assert first != mail_send.message_id_for("root", "inv2", "noreply@agnes.invalid")


def test_authority_revoked_during_rcpt_stops_before_the_body(relay):
    state = {"revoked": False}
    relay.script = {"on_rcpt": lambda: state.update(revoked=True)}
    outcome = mail_send.deliver(
        _message(),
        envelope_from="noreply@agnes.invalid",
        recipients=["a@example.invalid", "b@example.invalid"],
        before_data=lambda: "consent revoked" if state["revoked"] else None,
    )
    smtp = relay.instances[0]
    assert outcome.status == "blocked"
    assert "body" not in smtp.calls
    assert "quit" not in smtp.calls and "close" in smtp.calls


def test_authority_revoked_while_the_relay_delays_354_stops_before_the_body(relay):
    state = {"revoked": False}
    relay.script = {"on_data": lambda: state.update(revoked=True)}
    outcome = mail_send.deliver(
        _message(),
        envelope_from="noreply@agnes.invalid",
        recipients=["a@example.invalid"],
        before_data=lambda: "consent revoked" if state["revoked"] else None,
    )
    smtp = relay.instances[0]
    assert outcome.status == "blocked"
    assert "DATA" in smtp.calls and "body" not in smtp.calls
    assert "quit" not in smtp.calls and "close" in smtp.calls


def test_a_failing_authority_check_is_blocked_never_unknown(relay):
    def broken():
        raise RuntimeError("database unavailable")

    outcome = mail_send.deliver(
        _message(),
        envelope_from="noreply@agnes.invalid",
        recipients=["a@example.invalid"],
        before_data=broken,
    )
    assert outcome.status == "blocked"
    assert "body" not in relay.instances[0].calls


def test_before_data_hook_that_allows_still_sends(relay):
    outcome = mail_send.deliver(
        _message(),
        envelope_from="noreply@agnes.invalid",
        recipients=["a@example.invalid"],
        before_data=lambda: None,
    )
    assert outcome.status == "accepted"


def test_only_250_counts_as_accepted(relay):
    relay.script = {"final": (251, b"forwarded")}
    assert _deliver().status != "accepted"


def test_the_reply_to_header_lists_the_sender_and_the_reply_address(relay):
    message = _message(reply_to=["ann@example.invalid", "agnes-replies+abc@agnes.invalid"])
    assert [a.addr_spec for a in message["Reply-To"].addresses] == [
        "ann@example.invalid",
        "agnes-replies+abc@agnes.invalid",
    ]


def test_the_relay_certificate_and_hostname_are_verified(relay):
    import ssl

    _deliver()
    context = relay.instances[0].context
    assert context is not None
    assert context.verify_mode == ssl.CERT_REQUIRED and context.check_hostname is True
