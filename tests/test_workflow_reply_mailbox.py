from __future__ import annotations

import imaplib
from typing import ClassVar
from datetime import UTC, date, datetime, timedelta
from email.message import EmailMessage

import pytest

from src.workflows import reply_mailbox as rm

MESSAGE_ID = "<wf-" + "a" * 32 + "@agnes.invalid>"
REPLY = "agnes-replies+abcdefghijklmnopqrst@agnes.invalid"
SENT = datetime(2026, 10, 27, 12, 0, tzinfo=UTC)
TRUSTED = "mx.agnes.invalid"
GOOD_AUTH = f"{TRUSTED}; dmarc=pass header.from=example.invalid"


def record(**over) -> rm.SendRecord:
    base = {
        "message_id": MESSAGE_ID,
        "reply_address": REPLY,
        "mailbox": "bot@imap.agnes.invalid",
        "recipients": ("a@example.invalid", "b@example.invalid"),
        "send_started_at": SENT,
    }
    base.update(over)
    return rm.SendRecord(**base)


def build(
    uid: int,
    *,
    to: str | None = REPLY,
    cc: str | None = None,
    delivered_to: str | None = None,
    sender: str = "a@example.invalid",
    in_reply_to: str | None = MESSAGE_ID,
    references: str | None = None,
    auth: list[str] | None = None,
    received: datetime | None = None,
    extra: dict[str, str] | None = None,
    body: str = "Thanks, yes.",
    subject: str = "Re: Hello",
    report: bool = False,
) -> tuple[int, bytes, datetime, str]:
    message = EmailMessage()
    for value in GOOD_AUTH_LIST if auth is None else auth:
        message["Authentication-Results"] = value
    if delivered_to:
        message["Delivered-To"] = delivered_to
    message["From"] = sender
    if to:
        message["To"] = to
    if cc:
        message["Cc"] = cc
    message["Subject"] = subject
    if in_reply_to:
        message["In-Reply-To"] = in_reply_to
    if references:
        message["References"] = references
    for key, value in (extra or {}).items():
        message[key] = value
    message.set_content(body)
    raw = message.as_bytes()
    headers = raw.split(b"\n\n", 1)[0] + b"\n\n"
    if report:
        headers = headers.replace(b"Content-Type: text/plain", b"Content-Type: multipart/report")
    return uid, headers, received or SENT + timedelta(minutes=30), body


GOOD_AUTH_LIST = [GOOD_AUTH]


class FakeMailbox:
    def __init__(self, messages: list[tuple[int, bytes, datetime, str]]):
        self.messages = {m[0]: m for m in messages}
        self.fetched_text: list[int] = []
        self.closed = False

    def candidates(self, reply_address: str, since: date) -> list[int]:
        return sorted(self.messages)

    def fetch_headers(self, uid: int) -> rm.RawHeaders:
        _uid, headers, received, _body = self.messages[uid]
        return rm.RawHeaders(headers, received)

    def fetch_text(self, uid: int, limit: int) -> rm.TextResult:
        self.fetched_text.append(uid)
        text = self.messages[uid][3]
        if len(text) > limit:
            return rm.TextResult(text[:limit], True, False)
        return rm.TextResult(text, False, False)

    def close(self) -> None:
        self.closed = True


def collect(messages, **over):
    mailbox = FakeMailbox(messages)
    out = rm.collect_replies(
        mailbox, record(**over.pop("record", {})), trusted_authserv_id=over.pop("trusted", TRUSTED)
    )
    return out, mailbox


def test_a_direct_reply_to_the_reply_address_is_returned():
    out, _ = collect([build(1)])
    assert [r["from"] for r in out["replies"]] == ["a@example.invalid"]
    assert out["replies"][0]["text"] == "Thanks, yes."
    assert out["complete"] is True and out["has_more"] is False
    assert out["excluded"] == {}


@pytest.mark.parametrize(
    "kwargs",
    [{"to": "someone@example.invalid", "cc": REPLY}, {"to": None, "delivered_to": REPLY}],
)
def test_a_reply_only_in_cc_or_delivered_to_is_found(kwargs):
    out, _ = collect([build(1, **kwargs)])
    assert len(out["replies"]) == 1


def test_a_message_not_addressed_to_the_reply_address_is_excluded():
    out, _ = collect([build(1, to="other@agnes.invalid")])
    assert out["replies"] == [] and out["excluded"] == {"not_addressed": 1}


def test_a_message_from_before_the_send_is_excluded_and_after_is_included():
    old = build(1, received=SENT - timedelta(minutes=30))
    fresh = build(2, received=SENT + timedelta(seconds=5))
    skewed = build(3, received=SENT - timedelta(minutes=2))
    out, _ = collect([old, fresh, skewed])
    assert sorted(r["uid"] for r in out["replies"]) == [2, 3]
    assert out["excluded"] == {"before_send": 1}


def test_a_forged_authentication_results_header_from_another_server_is_ignored():
    forged_only = build(1, auth=["evil.example; dmarc=pass header.from=example.invalid"])
    forged_on_top = build(
        2,
        auth=["evil.example; dmarc=pass", f"{TRUSTED}; dmarc=fail header.from=example.invalid"],
    )
    genuine_on_top = build(3, auth=[GOOD_AUTH, "evil.example; dmarc=fail"])
    none_at_all = build(4, auth=[])
    out, _ = collect([forged_only, forged_on_top, genuine_on_top, none_at_all])
    assert [r["uid"] for r in out["replies"]] == [3]
    assert out["excluded"] == {"sender_unauthenticated": 3}


def test_without_a_trusted_server_id_no_reply_is_accepted():
    out, _ = collect([build(1)], trusted="")
    assert out["replies"] == [] and out["excluded"] == {"sender_unauthenticated": 1}


def test_a_message_that_does_not_reference_our_message_id_is_excluded_and_counted():
    unrelated = build(1, in_reply_to=None)
    other_thread = build(2, in_reply_to="<other@example.invalid>")
    by_references = build(3, in_reply_to=None, references=f"<x@y> {MESSAGE_ID}")
    out, _ = collect([unrelated, other_thread, by_references])
    assert [r["uid"] for r in out["replies"]] == [3]
    assert out["excluded"] == {"no_reference": 2}


def test_a_sender_who_was_not_a_recipient_is_excluded():
    out, _ = collect([build(1, sender="mallory@example.invalid")])
    assert out["excluded"] == {"not_a_recipient": 1}


@pytest.mark.parametrize(
    "build_kwargs",
    [
        {"extra": {"Auto-Submitted": "auto-replied"}},
        {"extra": {"Precedence": "bulk"}},
        {"extra": {"Precedence": "auto_reply"}},
        {"sender": "MAILER-DAEMON@example.invalid"},
        {"report": True},
    ],
)
def test_automatic_replies_and_bounces_are_excluded(build_kwargs):
    recipients = ("a@example.invalid", "mailer-daemon@example.invalid")
    out, _ = collect([build(1, **build_kwargs)], record={"recipients": recipients})
    assert out["replies"] == [] and out["excluded"] == {"automatic": 1}


def test_auto_submitted_no_is_not_automatic():
    out, _ = collect([build(1, extra={"Auto-Submitted": "no"})])
    assert len(out["replies"]) == 1


def test_two_hundred_newer_junk_messages_make_the_result_incomplete_not_empty():
    junk = [build(uid, in_reply_to=None) for uid in range(2, 203)]
    real = build(1)
    out, mailbox = collect([real, *junk])
    assert out["replies"] == []
    assert out["has_more"] is True and out["complete"] is False
    assert len(mailbox.messages) == 202
    assert sum(out["excluded"].values()) == rm.SCAN_LIMIT


def test_replies_and_text_are_capped():
    big = "x" * (rm.MAX_REPLY_TEXT_BYTES * 3)
    many = [build(uid, body=big) for uid in range(1, 15)]
    out, _ = collect(many)
    assert len(out["replies"]) <= rm.MAX_REPLIES
    assert sum(len(r["text"].encode()) for r in out["replies"]) <= rm.MAX_TOTAL_TEXT_BYTES
    assert all(r["truncated"] for r in out["replies"])
    assert out["has_more"] is True


def test_a_mailbox_identity_that_changed_since_the_send_is_refused():
    secret = rm.MailboxSecret("imap.agnes.invalid", 993, "other-bot", "pw", "INBOX")
    with pytest.raises(rm.MailboxChanged):
        rm.require_same_mailbox(record(), secret)
    same = rm.MailboxSecret("imap.agnes.invalid", 993, "bot", "pw", "INBOX")
    rm.require_same_mailbox(record(), same)


def test_the_reply_token_is_stable_per_invocation_and_differs_between_invocations():
    first = rm.reply_token("root", "do[0].note#0")
    assert first == rm.reply_token("root", "do[0].note#0")
    assert first != rm.reply_token("root", "do[0].note#1")
    assert first != rm.reply_token("other-root", "do[0].note#0")
    assert len(first) == 20 and first.isalnum() and first == first.lower()


def test_the_reply_address_needs_the_token_placeholder(monkeypatch):
    monkeypatch.setattr(rm, "reply_address_template", lambda: "agnes-replies+{token}@agnes.invalid")
    assert rm.reply_address("abc") == "agnes-replies+abc@agnes.invalid"
    monkeypatch.setattr(rm, "reply_address_template", lambda: "agnes-replies@agnes.invalid")
    assert rm.reply_address("abc") is None
    monkeypatch.setattr(rm, "reply_address_template", lambda: "")
    assert rm.reply_address("abc") is None


class FakeImap:
    instances: ClassVar[list] = []

    def __init__(self, host, port, **kwargs):
        self.commands: list[tuple] = []
        self.readonly = None
        FakeImap.instances.append(self)

    def login(self, user, password):
        self.commands.append(("LOGIN",))
        return "OK", [b"ok"]

    def select(self, folder, readonly=False):
        self.readonly = readonly
        self.commands.append(("SELECT", folder, readonly))
        return "OK", [b"1"]

    def uid(self, command, *args):
        self.commands.append((command.upper(), *args))
        if command.upper() == "SEARCH":
            return "OK", [b"3 4"]
        if "HEADER" in " ".join(str(a) for a in args):
            meta = b'4 (UID 4 INTERNALDATE "27-Oct-2026 12:30:00 +0000" BODY[HEADER] {20}'
            return "OK", [(meta, b"Subject: hi\r\n\r\n"), b")"]
        meta = b"4 (UID 4 BODY[]<0> {%d}" % len(self.big)
        return "OK", [(meta, self.big), b")"]

    big = b"Content-Type: text/plain\r\n\r\n" + b"y" * 400000

    def store(self, *args, **kwargs):
        raise AssertionError("STORE must never be called")

    def expunge(self):
        raise AssertionError("EXPUNGE must never be called")

    def logout(self):
        self.commands.append(("LOGOUT",))
        return "BYE", [b""]


def test_the_imap_client_examines_read_only_and_never_changes_flags(monkeypatch):
    FakeImap.instances = []
    monkeypatch.setattr(imaplib, "IMAP4_SSL", FakeImap)
    secret = rm.MailboxSecret("imap.agnes.invalid", 993, "bot", "pw", "INBOX")
    mailbox = rm.open_mailbox(secret)
    assert mailbox.candidates(REPLY, date(2026, 10, 27)) == [3, 4]
    headers = mailbox.fetch_headers(4)
    assert headers.internaldate == datetime(2026, 10, 27, 12, 30, tzinfo=UTC)
    text = mailbox.fetch_text(4, 1000)
    mailbox.close()
    fake = FakeImap.instances[0]
    assert fake.readonly is True
    fetches = [c for c in fake.commands if c[0] == "FETCH"]
    assert fetches and all("PEEK" in " ".join(str(a) for a in c) for c in fetches)
    assert not [c for c in fake.commands if c[0] in {"STORE", "EXPUNGE", "COPY", "MOVE"}]
    assert text.truncated is True and len(text.text) <= 1000


def test_the_imap_client_verifies_the_server_certificate(monkeypatch):
    seen = {}

    def factory(host, port, **kwargs):
        seen.update(kwargs)
        return FakeImap(host, port)

    monkeypatch.setattr(imaplib, "IMAP4_SSL", factory)
    rm.open_mailbox(rm.MailboxSecret("imap.agnes.invalid", 993, "bot", "pw", "INBOX"))
    context = seen["ssl_context"]
    assert context.check_hostname is True
    import ssl

    assert context.verify_mode == ssl.CERT_REQUIRED
