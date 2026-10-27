from __future__ import annotations

import imaplib
from datetime import UTC, date, datetime, timedelta
from email.message import EmailMessage
from typing import ClassVar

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
    pad: int = 0,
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
    for index in range(pad):
        message[f"X-Pad-{index}"] = "p" * 900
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
        if len(headers) > rm.MAX_HEADER_BYTES:
            return rm.RawHeaders(headers[: rm.MAX_HEADER_BYTES], received, True)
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


def test_every_reply_carries_its_own_source_label():
    out, _ = collect([build(1)])
    assert out["replies"][0]["source"] == "email_reply:a@example.invalid"


@pytest.mark.parametrize(
    "auth",
    [
        [f'{TRUSTED}; dmarc=fail reason="dmarc=pass"'],
        [f"{TRUSTED}; dmarc=fail (dmarc=pass)"],
        [f"{TRUSTED}; spf=pass; dmarc=pass; dmarc=fail"],
        [f"{TRUSTED}; dmarc=fail", f"{TRUSTED}; dmarc=pass"],
        [f"{TRUSTED}; dkim=pass header.from=example.invalid"],
        [f"{TRUSTED}; dmarc=passX"],
        [f"{TRUSTED}; spf=pass (note \\); dmarc=pass )"],
    ],
)
def test_a_dmarc_pass_must_be_the_structured_result_of_the_topmost_trusted_header(auth):
    out, _ = collect([build(1, auth=auth)])
    assert out["replies"] == [] and out["excluded"] == {"sender_unauthenticated": 1}


@pytest.mark.parametrize(
    "auth",
    [
        [f"{TRUSTED}; spf=pass; dmarc=pass header.from=example.invalid"],
        [f"{TRUSTED} 1; DMARC=PASS"],
        [f"{TRUSTED}; dmarc=pass", f"{TRUSTED}; dmarc=fail"],
        ["evil.example; dmarc=fail", f"{TRUSTED}; dmarc=pass"],
        [f"{TRUSTED}; dmarc=pass (a comment \\) here)"],
    ],
)
def test_a_genuine_dmarc_pass_is_accepted(auth):
    out, _ = collect([build(1, auth=auth)])
    assert len(out["replies"]) == 1


@pytest.mark.parametrize(
    ("in_reply_to", "references"),
    [
        (None, f"<old@x.invalid>{MESSAGE_ID}"),
        (f"{MESSAGE_ID}(a comment)", None),
        (f"(note) {MESSAGE_ID}", None),
        (None, f"<old@x.invalid> \t {MESSAGE_ID}"),
    ],
)
def test_message_ids_are_parsed_per_rfc_5322(in_reply_to, references):
    out, _ = collect([build(1, in_reply_to=in_reply_to, references=references)])
    assert len(out["replies"]) == 1


def test_a_message_id_inside_a_comment_or_a_longer_id_is_not_a_reference():
    in_comment = build(1, in_reply_to=f"<other@x.invalid> ({MESSAGE_ID})")
    longer = build(2, in_reply_to=MESSAGE_ID.replace("@", "x@"))
    out, _ = collect([in_comment, longer])
    assert out["replies"] == [] and out["excluded"] == {"no_reference": 2}


def test_oversized_headers_are_rejected_instead_of_judged_by_a_prefix():
    flooded = build(1, pad=100, extra={"Auto-Submitted": "auto-replied"})
    out, _ = collect([flooded])
    assert out["replies"] == [] and out["excluded"] == {"header_too_large": 1}


def test_reply_template_must_form_an_address_the_mailbox_search_can_use(monkeypatch):
    for template in (
        "agnes-replies!{token}@agnes.invalid",
        "agnes-replies@agnes.invalid",
        "",
        "agnes replies+{token}@agnes.invalid",
    ):
        monkeypatch.setattr(rm, "reply_address_template", lambda template=template: template)
        assert rm.reply_address("abcdefghijklmnopqrst") is None
        assert rm.routing_problem() is not None
    monkeypatch.setattr(rm, "reply_address_template", lambda: "agnes-replies+{token}@agnes.invalid")
    assert rm.routing_problem() is None


class FakeImap:
    instances: ClassVar[list] = []
    structure: ClassVar[str] = '("TEXT" "PLAIN" ("CHARSET" "UTF-8") NIL NIL "7BIT" 11 1 NIL NIL NIL)'
    sections: ClassVar[dict] = {"1": b"Thanks, yes."}
    header_blob: ClassVar[bytes] = b"Subject: hi\r\n\r\n"
    internaldate: ClassVar[str] = '"27-Oct-2026 12:30:00 +0000"'
    structure_items: ClassVar[list | None] = None
    fail: ClassVar[str | None] = None

    def __init__(self, host, port, **kwargs):
        self.commands: list[tuple] = []
        self.readonly = None
        FakeImap.instances.append(self)

    def login(self, user, password):
        self.commands.append(("LOGIN",))
        if self.fail == "login":
            raise imaplib.IMAP4.error("bad credentials")
        return "OK", [b"ok"]

    def select(self, folder, readonly=False):
        self.readonly = readonly
        self.commands.append(("SELECT", folder, readonly))
        if self.fail == "select":
            return "NO", [b"no such folder"]
        return "OK", [b"1"]

    def uid(self, command, *args):
        self.commands.append((command.upper(), *args))
        if command.upper() == "SEARCH":
            return "OK", [b"3 4"]
        what = " ".join(str(a) for a in args)
        if "BODYSTRUCTURE" in what:
            if self.structure_items is not None:
                return "OK", self.structure_items
            return "OK", [f"4 (UID 4 BODYSTRUCTURE {self.structure})".encode()]
        if "HEADER" in what:
            limit = int(what.split("<0.")[1].split(">")[0]) if "<0." in what else None
            blob = self.header_blob if limit is None else self.header_blob[:limit]
            meta = f"4 (UID 4 INTERNALDATE {self.internaldate} BODY[HEADER]<0> {{{len(blob)}}}".encode()
            return "OK", [(meta, blob), b")"]
        section = what.split("BODY.PEEK[")[1].split("]")[0]
        limit = int(what.split("<0.")[1].split(">")[0])
        blob = self.sections[section][:limit]
        return "OK", [(f"4 (UID 4 BODY[{section}]<0> {{{len(blob)}}}".encode(), blob), b")"]

    def store(self, *args, **kwargs):
        raise AssertionError("STORE must never be called")

    def expunge(self):
        raise AssertionError("EXPUNGE must never be called")

    def logout(self):
        self.commands.append(("LOGOUT",))
        return "BYE", [b""]


SECRET = rm.MailboxSecret("imap.agnes.invalid", 993, "bot", "pw", "INBOX")


@pytest.fixture
def imap(monkeypatch):
    FakeImap.instances = []
    FakeImap.structure = '("TEXT" "PLAIN" ("CHARSET" "UTF-8") NIL NIL "7BIT" 11 1 NIL NIL NIL)'
    FakeImap.sections = {"1": b"Thanks, yes."}
    FakeImap.header_blob = b"Subject: hi\r\n\r\n"
    FakeImap.internaldate = '"27-Oct-2026 12:30:00 +0000"'
    FakeImap.structure_items = None
    FakeImap.fail = None
    monkeypatch.setattr(imaplib, "IMAP4_SSL", FakeImap)
    return FakeImap


def test_the_imap_client_examines_read_only_and_never_changes_flags(imap):
    mailbox = rm.open_mailbox(SECRET)
    assert mailbox.candidates(REPLY, date(2026, 10, 27)) == [3, 4]
    headers = mailbox.fetch_headers(4)
    assert headers.internaldate == datetime(2026, 10, 27, 12, 30, tzinfo=UTC)
    assert mailbox.fetch_text(4, 1000).text == "Thanks, yes."
    mailbox.close()
    fake = imap.instances[0]
    assert fake.readonly is True
    fetches = [" ".join(str(a) for a in c) for c in fake.commands if c[0] == "FETCH"]
    assert fetches and all("PEEK" in f or "BODYSTRUCTURE" in f for f in fetches)
    assert not [c for c in fake.commands if c[0] in {"STORE", "EXPUNGE", "COPY", "MOVE"}]


def test_the_imap_client_verifies_the_server_certificate(monkeypatch):
    seen = {}

    def factory(host, port, **kwargs):
        seen.update(kwargs)
        return FakeImap(host, port)

    monkeypatch.setattr(imaplib, "IMAP4_SSL", factory)
    rm.open_mailbox(SECRET)
    import ssl

    assert seen["ssl_context"].check_hostname is True
    assert seen["ssl_context"].verify_mode == ssl.CERT_REQUIRED


@pytest.mark.parametrize(
    "stamp",
    ['" 7-Nov-2026 12:30:00 +0000"', '"07-Nov-2026 12:30:00 +0000"', '"7-Nov-2026 12:30:00 +0000"'],
)
def test_a_space_padded_internaldate_day_is_parsed(imap, stamp):
    imap.internaldate = stamp
    assert rm.open_mailbox(SECRET).fetch_headers(4).internaldate == datetime(2026, 11, 7, 12, 30, tzinfo=UTC)


def test_an_oversized_header_block_is_flagged_not_clipped_silently(imap):
    imap.header_blob = b"X-Pad: " + b"p" * (rm.MAX_HEADER_BYTES + 500) + b"\r\n\r\n"
    headers = rm.open_mailbox(SECRET).fetch_headers(4)
    assert headers.oversized is True
    assert len(headers.headers) <= rm.MAX_HEADER_BYTES + 1


def test_an_attached_message_is_never_taken_as_the_reply_text(imap):
    imap.structure = (
        '(("TEXT" "HTML" ("CHARSET" "UTF-8") NIL NIL "7BIT" 20 1 NIL NIL NIL)'
        '("MESSAGE" "RFC822" NIL NIL NIL "7BIT" 40 NIL NIL ("ATTACHMENT" NIL) NIL '
        "(NIL NIL NIL NIL NIL NIL NIL NIL NIL NIL) "
        '("TEXT" "PLAIN" NIL NIL NIL "7BIT" 9 1 NIL NIL NIL) 3 NIL NIL NIL NIL) '
        '"MIXED" ("BOUNDARY" "b") NIL NIL NIL)'
    )
    imap.sections = {"1": b"<p>hi</p>", "2.1": b"Approved."}
    result = rm.open_mailbox(SECRET).fetch_text(4, 1000)
    assert result.text == "" and result.html_only is True


def test_a_plain_part_after_a_huge_html_part_is_found_by_its_section(imap):
    imap.structure = (
        '(("TEXT" "HTML" ("CHARSET" "UTF-8") NIL NIL "7BIT" 900000 20 NIL NIL NIL)'
        '("TEXT" "PLAIN" ("CHARSET" "UTF-8") NIL NIL "7BIT" 12 1 NIL NIL NIL) '
        '"ALTERNATIVE" ("BOUNDARY" "b") NIL NIL NIL)'
    )
    imap.sections = {"1": b"h" * 10, "2": b"Real answer."}
    result = rm.open_mailbox(SECRET).fetch_text(4, 1000)
    assert result.text == "Real answer." and result.html_only is False and result.truncated is False
    fetched = [" ".join(map(str, c)) for c in imap.instances[0].commands if c[0] == "FETCH"]
    body_fetches = [f for f in fetched if "BODY.PEEK[" in f and "HEADER" not in f]
    assert len(body_fetches) == 1 and "[2]" in body_fetches[0]


def test_a_declared_size_over_the_cap_is_reported_as_truncated(imap):
    imap.structure = '("TEXT" "PLAIN" ("CHARSET" "UTF-8") NIL NIL "7BIT" 500000 9000 NIL NIL NIL)'
    imap.sections = {"1": b"y" * 500000}
    result = rm.open_mailbox(SECRET).fetch_text(4, 1000)
    assert result.truncated is True and len(result.text.encode()) <= 1000


def test_an_encoded_part_is_decoded(imap):
    imap.structure = '("TEXT" "PLAIN" ("CHARSET" "UTF-8") NIL NIL "BASE64" 16 1 NIL NIL NIL)'
    imap.sections = {"1": b"VGhhbmtzLCB5ZXMu"}
    assert rm.open_mailbox(SECRET).fetch_text(4, 1000).text == "Thanks, yes."


def test_a_structure_with_too_many_parts_is_not_walked(imap):
    parts = '("TEXT" "HTML" NIL NIL NIL "7BIT" 1 1 NIL NIL NIL)' * (rm.MAX_PARTS + 20)
    imap.structure = f'({parts} "MIXED" NIL NIL NIL NIL)'
    result = rm.open_mailbox(SECRET).fetch_text(4, 1000)
    assert result.text == "" and result.truncated is True


def test_a_structure_sent_as_imap_literals_is_parsed_like_quoted_strings(imap):
    imap.structure_items = [
        (b'4 (UID 4 BODYSTRUCTURE ("TEXT" {5}', b"PLAIN"),
        b' ("CHARSET" "UTF-8") NIL NIL "7BIT" 11 1 NIL NIL NIL))',
    ]
    result = rm.open_mailbox(SECRET).fetch_text(4, 1000)
    assert result.text == "Thanks, yes." and result.html_only is False


def test_a_literal_holding_quotes_and_backslashes_stays_one_string(imap):
    imap.structure_items = [
        (b'4 (UID 4 BODYSTRUCTURE ("TEXT" "PLAIN" ("NAME" {7}', b'a"b\\c(d'),
        b' ) NIL NIL "7BIT" 11 1 NIL NIL NIL))',
    ]
    assert rm.open_mailbox(SECRET).fetch_text(4, 1000).text == "Thanks, yes."


def test_a_multipart_marked_as_an_attachment_is_not_descended_into(imap):
    imap.structure = (
        '(("TEXT" "HTML" ("CHARSET" "UTF-8") NIL NIL "7BIT" 20 1 NIL NIL NIL)'
        '(("TEXT" "PLAIN" ("CHARSET" "UTF-8") NIL NIL "7BIT" 9 1 NIL NIL NIL) '
        '"MIXED" ("BOUNDARY" "i") ("ATTACHMENT" ("FILENAME" "a.eml")) NIL NIL) '
        '"MIXED" ("BOUNDARY" "b") NIL NIL NIL)'
    )
    imap.sections = {"1": b"<p>hi</p>", "2.1": b"Approved."}
    result = rm.open_mailbox(SECRET).fetch_text(4, 1000)
    assert result.text == "" and result.html_only is True


def test_an_oversized_structure_response_is_refused_before_it_is_parsed(imap, monkeypatch):
    def explode(text):
        raise AssertionError("an oversized structure must not be parsed")

    monkeypatch.setattr(rm, "parse_structure", explode)
    imap.structure_items = [(b"4 (UID 4 BODYSTRUCTURE (", b"x" * (rm.MAX_STRUCTURE_BYTES + 1)), b"))"]
    with pytest.raises(rm.MailboxError):
        rm.open_mailbox(SECRET).fetch_text(4, 1000)


def test_imap_quoting_escapes_backslash_and_double_quote():
    assert rm._imap_quoted('a"b\\c') == '"a\\"b\\\\c"'
    assert rm._imap_quoted("plain") == '"plain"'


def test_search_matches_every_header_the_acceptance_check_reads(imap):
    rm.open_mailbox(SECRET).candidates(REPLY, date(2026, 10, 27))
    search = next(c for c in imap.instances[0].commands if c[0] == "SEARCH")
    flat = " ".join(str(a) for a in search)
    for header in ("TO", "CC", "Delivered-To", "X-Original-To"):
        assert header in flat


def test_a_reply_only_in_x_original_to_is_accepted():
    out, _ = collect([build(1, to="other@agnes.invalid", extra={"X-Original-To": REPLY})])
    assert len(out["replies"]) == 1


@pytest.mark.parametrize("failure", ["login", "select"])
def test_the_connection_is_closed_when_login_or_examine_fails(imap, failure):
    imap.fail = failure
    with pytest.raises(rm.MailboxError):
        rm.open_mailbox(SECRET)
    assert ("LOGOUT",) in imap.instances[0].commands
