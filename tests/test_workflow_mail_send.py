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


def test_connection_failure_is_not_sent_not_unknown(monkeypatch):
    def refuse(*args, **kwargs):
        raise ConnectionRefusedError("no")

    monkeypatch.setenv("SMTP_HOST", "relay.invalid")
    monkeypatch.setattr(smtplib, "SMTP", refuse)
    assert _deliver().status == "not_sent"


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


def test_credentials_are_never_sent_without_tls(relay, monkeypatch):
    monkeypatch.setenv("SMTP_USER", "bot")
    monkeypatch.setenv("SMTP_USE_TLS", "false")
    outcome = _deliver()
    assert outcome.status == "rejected"
    assert relay.instances == []


def test_without_credentials_a_plain_relay_is_still_usable(relay, monkeypatch):
    monkeypatch.setenv("SMTP_USE_TLS", "false")
    assert _deliver().status == "accepted"
    assert "starttls" not in relay.instances[0].calls


def test_the_smtp_settings_have_one_reader_that_both_mail_paths_use(monkeypatch):
    from app.auth import _common

    monkeypatch.setenv("SMTP_HOST", "relay.invalid")
    monkeypatch.setenv("SMTP_PORT", "2525")
    monkeypatch.setenv("SMTP_USE_TLS", "false")
    monkeypatch.setenv("SMTP_USER", "u")
    monkeypatch.setenv("SMTP_PASSWORD", "p")
    settings = _common.smtp_settings()
    assert (settings.host, settings.port, settings.use_tls, settings.user, settings.password) == (
        "relay.invalid",
        2525,
        False,
        "u",
        "p",
    )
    assert settings.insecure_login is True

    seen = {}

    class Recorder(FakeSmtp):
        def __init__(self, host, port, timeout=None):
            super().__init__(host, port, timeout)
            seen["host"] = host

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def send_message(self, message):
            return {}

    patched = _common.SmtpSettings("patched.invalid", 25, False, None, "")
    monkeypatch.setattr(_common, "smtp_settings", lambda: patched)
    monkeypatch.setattr(smtplib, "SMTP", Recorder)
    _deliver()
    assert seen["host"] == "patched.invalid"
    seen.clear()
    _common.send_smtp_email("a@example.invalid", "s", "b")
    assert seen["host"] == "patched.invalid"


def test_a_malformed_port_is_never_parsed_without_a_host(monkeypatch):
    from app.auth._common import smtp_configured

    monkeypatch.delenv("SMTP_HOST", raising=False)
    monkeypatch.setenv("SMTP_PORT", "not-a-port")
    assert smtp_configured() is False


def test_a_malformed_port_with_a_host_means_not_configured_not_an_exception(relay, monkeypatch):
    from app.auth._common import smtp_configured

    monkeypatch.setenv("SMTP_PORT", "not-a-port")
    assert smtp_configured() is False
    outcome = _deliver()
    assert outcome.status == "rejected"
    assert relay.instances == []
