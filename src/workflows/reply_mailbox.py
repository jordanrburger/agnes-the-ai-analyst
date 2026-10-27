from __future__ import annotations

import base64
import contextlib
import hashlib
import hmac
import imaplib
import json
import re
import ssl
import time
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from email import policy
from email.parser import BytesHeaderParser, BytesParser
from email.utils import getaddresses
from typing import Any, Protocol

SECRET_NAME = "workflows/reply_mailbox"
TEMPLATE_KEY = "email_reply_address_template"
AUTHSERV_KEY = "email_trusted_authserv_id"
TOKEN_PLACEHOLDER = "{token}"
TOKEN_CHARS = 20

SCAN_LIMIT = 200
MAX_REPLIES = 10
MAX_REPLY_TEXT_BYTES = 8 * 1024
MAX_TOTAL_TEXT_BYTES = 64 * 1024
MAX_HEADER_BYTES = 64 * 1024
MAX_FETCH_BYTES = 128 * 1024
MAX_PARTS = 50
MAX_SUBJECT_CHARS = 300
SKEW = timedelta(minutes=5)
SEARCH_LOOKBACK = timedelta(days=1)
READ_DEADLINE_SECONDS = 25.0
IMAP_TIMEOUT_SECONDS = 20

_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
_INTERNALDATE = re.compile(r'INTERNALDATE "(\d{1,2})-([A-Za-z]{3})-(\d{4}) (\d{2}):(\d{2}):(\d{2}) ([+-]\d{4})"')
_FOLDER = re.compile(r"^[A-Za-z0-9 ._/\-]{1,100}$")
_SEARCH_VALUE = re.compile(r"^[A-Za-z0-9._%+\-@]+$")
_DMARC_PASS = re.compile(r"\bdmarc\s*=\s*pass\b", re.IGNORECASE)
_AUTOMATIC_PRECEDENCE = {"bulk", "auto_reply", "junk"}
_AUTOMATIC_SENDERS = {"mailer-daemon", "postmaster"}
EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


class MailboxChanged(Exception):
    pass


class MailboxError(Exception):
    pass


@dataclass(frozen=True)
class MailboxSecret:
    host: str
    port: int
    username: str
    password: str
    folder: str

    @property
    def identity(self) -> str:
        return f"{self.username}@{self.host}"


def parse_secret(raw: str | None) -> MailboxSecret | None:
    if not raw:
        return None
    try:
        data = json.loads(raw)
        host = str(data["host"]).strip()
        port = int(data.get("port", 993))
        username = str(data["username"])
        password = str(data["password"])
        folder = str(data.get("folder") or "INBOX")
    except (ValueError, KeyError, TypeError):
        return None
    if not host or not username or not password or not (1 <= port <= 65535) or not _FOLDER.match(folder):
        return None
    return MailboxSecret(host, port, username, password, folder)


def load_secret() -> MailboxSecret | None:
    from src.repositories import system_secrets_repo

    return parse_secret(system_secrets_repo().get(SECRET_NAME))


def reply_address_template() -> str:
    from app.instance_config import get_value

    return str(get_value("workflows", TEMPLATE_KEY, default="") or "").strip()


def trusted_authserv_id() -> str:
    from app.instance_config import get_value

    return str(get_value("workflows", AUTHSERV_KEY, default="") or "").strip().lower()


def reply_token(root_run_id: str, invocation_key: str) -> str:
    from src.artifacts.secrets import get_signing_secret

    message = b"\x00".join([b"agnes-workflow-reply:v1", root_run_id.encode(), invocation_key.encode()])
    digest = hmac.new(get_signing_secret().encode(), message, hashlib.sha256).digest()
    return base64.b32encode(digest).decode().rstrip("=").lower()[:TOKEN_CHARS]


def reply_address(token: str) -> str | None:
    from src.workflows import mail_send

    template = reply_address_template()
    if TOKEN_PLACEHOLDER not in template:
        return None
    address = template.replace(TOKEN_PLACEHOLDER, token).strip().lower()
    return address if mail_send.valid_address(address) else None


def reply_domain() -> str:
    template = reply_address_template()
    if TOKEN_PLACEHOLDER not in template or "@" not in template:
        return ""
    return template.rsplit("@", 1)[1].strip().lower()


@dataclass(frozen=True)
class SendRecord:
    message_id: str
    reply_address: str
    mailbox: str
    recipients: tuple[str, ...]
    send_started_at: datetime
    simulated: bool = False

    @staticmethod
    def from_output(output: dict[str, Any]) -> SendRecord:
        if output.get("simulated") is True:
            return SendRecord(str(output.get("message_id") or ""), "", "", (), EPOCH, True)
        try:
            started = datetime.fromisoformat(str(output["send_started_at"]))
            recipients = tuple(str(a).strip().lower() for a in output["recipients"])
            record = SendRecord(
                str(output["message_id"]),
                str(output["reply_address"]).strip().lower(),
                str(output["mailbox"]),
                recipients,
                started if started.tzinfo else started.replace(tzinfo=UTC),
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError("the send carries no reply address or mailbox, so its replies cannot be read") from exc
        if not record.message_id or not record.reply_address or not record.mailbox or not record.recipients:
            raise ValueError("the send carries no reply address or mailbox, so its replies cannot be read")
        return record


def require_same_mailbox(record: SendRecord, secret: MailboxSecret) -> None:
    if record.mailbox != secret.identity:
        raise MailboxChanged("the reply mailbox is not the one this email was sent with")


@dataclass(frozen=True)
class RawHeaders:
    headers: bytes
    internaldate: datetime | None


@dataclass(frozen=True)
class TextResult:
    text: str
    truncated: bool
    html_only: bool


class Mailbox(Protocol):
    def candidates(self, reply_address: str, since: date) -> list[int]: ...

    def fetch_headers(self, uid: int) -> RawHeaders: ...

    def fetch_text(self, uid: int, limit: int) -> TextResult: ...

    def close(self) -> None: ...


def _imap_date(value: date) -> str:
    return f"{value.day:02d}-{_MONTHS[value.month - 1]}-{value.year}"


def _parse_internaldate(meta: bytes) -> datetime | None:
    found = _INTERNALDATE.search(meta.decode("ascii", "replace"))
    if not found:
        return None
    day, month, year, hour, minute, second, zone = found.groups()
    try:
        month_number = [m.lower() for m in _MONTHS].index(month.lower()) + 1
        offset = timedelta(hours=int(zone[1:3]), minutes=int(zone[3:5]))
        offset = -offset if zone[0] == "-" else offset
        local = datetime(int(year), month_number, int(day), int(hour), int(minute), int(second), tzinfo=UTC)
    except ValueError:
        return None
    return local - offset


def _literal(data: list[Any]) -> tuple[bytes, bytes]:
    for item in data:
        if isinstance(item, tuple) and len(item) >= 2:
            return item[0], item[1]
    raise MailboxError("the mailbox returned no message data")


class ImapMailbox:
    def __init__(self, connection: Any):
        self.connection = connection

    def candidates(self, reply_address: str, since: date) -> list[int]:
        if not _SEARCH_VALUE.match(reply_address):
            raise MailboxError("the reply address holds characters a mailbox search cannot take")
        quoted = f'"{reply_address}"'
        typ, data = self.connection.uid(
            "SEARCH",
            None,
            "OR",
            "OR",
            "TO",
            quoted,
            "CC",
            quoted,
            "HEADER",
            "Delivered-To",
            quoted,
            "SINCE",
            _imap_date(since),
        )
        if typ != "OK":
            raise MailboxError("the mailbox search failed")
        found = (data[0] or b"").split() if data else []
        return sorted(int(x) for x in found if x.isdigit())

    def fetch_headers(self, uid: int) -> RawHeaders:
        typ, data = self.connection.uid("FETCH", str(uid), "(INTERNALDATE BODY.PEEK[HEADER])")
        if typ != "OK":
            raise MailboxError("the mailbox fetch failed")
        meta, body = _literal(data)
        return RawHeaders(body[:MAX_HEADER_BYTES], _parse_internaldate(meta))

    def fetch_text(self, uid: int, limit: int) -> TextResult:
        typ, data = self.connection.uid("FETCH", str(uid), f"(BODY.PEEK[]<0.{MAX_FETCH_BYTES}>)")
        if typ != "OK":
            raise MailboxError("the mailbox fetch failed")
        _meta, body = _literal(data)
        cut = len(body) > MAX_FETCH_BYTES
        message = BytesParser(policy=policy.default).parsebytes(body[:MAX_FETCH_BYTES])
        plain: str | None = None
        has_html = False
        for index, part in enumerate(message.walk()):
            if index >= MAX_PARTS:
                cut = True
                break
            if part.is_multipart() or part.get_content_disposition() == "attachment":
                continue
            kind = part.get_content_type()
            if kind == "text/plain" and plain is None:
                try:
                    plain = part.get_content()
                except (LookupError, ValueError, UnicodeError):
                    payload = part.get_payload(decode=True)
                    plain = (payload if isinstance(payload, bytes) else b"").decode("utf-8", "replace")
            elif kind == "text/html":
                has_html = True
        if plain is None:
            return TextResult("", cut, has_html)
        encoded = plain.encode("utf-8")
        if len(encoded) > limit:
            return TextResult(encoded[:limit].decode("utf-8", "ignore"), True, False)
        return TextResult(plain, cut, False)

    def close(self) -> None:
        with contextlib.suppress(imaplib.IMAP4.error, OSError):
            self.connection.logout()


def open_mailbox(secret: MailboxSecret) -> Mailbox:
    context = ssl.create_default_context()
    try:
        connection = imaplib.IMAP4_SSL(secret.host, secret.port, ssl_context=context, timeout=IMAP_TIMEOUT_SECONDS)
        connection.login(secret.username, secret.password)
        typ, _ = connection.select(secret.folder, readonly=True)
    except (imaplib.IMAP4.error, OSError, ssl.SSLError) as exc:
        raise MailboxError(f"the reply mailbox could not be opened ({type(exc).__name__})") from exc
    if typ != "OK":
        raise MailboxError("the reply mailbox folder could not be opened read-only")
    return ImapMailbox(connection)


def _addresses(message: Any, *names: str) -> set[str]:
    values: list[str] = []
    for name in names:
        values.extend(str(h) for h in message.get_all(name, []))
    return {a.strip().lower() for _n, a in getaddresses(values) if a}


def _is_automatic(message: Any) -> bool:
    auto = message.get("Auto-Submitted")
    if auto is not None and str(auto).strip().lower() != "no":
        return True
    if str(message.get("Precedence") or "").strip().lower() in _AUTOMATIC_PRECEDENCE:
        return True
    senders = _addresses(message, "From")
    if any(a.split("@", 1)[0] in _AUTOMATIC_SENDERS for a in senders):
        return True
    return message.get_content_type() == "multipart/report"


def _authenticated(message: Any, trusted: str) -> bool:
    if not trusted:
        return False
    for header in message.get_all("Authentication-Results", []):
        text = str(header)
        authserv = text.split(";", 1)[0].strip().split()
        if authserv and authserv[0].lower() == trusted:
            return bool(_DMARC_PASS.search(text))
    return False


def _references(message: Any) -> set[str]:
    tokens: set[str] = set()
    for name in ("In-Reply-To", "References"):
        for header in message.get_all(name, []):
            tokens.update(str(header).split())
    return tokens


def collect_replies(mailbox: Mailbox, record: SendRecord, *, trusted_authserv_id: str) -> dict[str, Any]:
    deadline = time.monotonic() + READ_DEADLINE_SECONDS
    since = (record.send_started_at - SEARCH_LOOKBACK).date()
    uids = sorted(mailbox.candidates(record.reply_address, since), reverse=True)
    has_more = len(uids) > SCAN_LIMIT
    scanned = uids[:SCAN_LIMIT]
    recipients = set(record.recipients)
    excluded: dict[str, int] = {}
    replies: list[dict[str, Any]] = []
    used = 0
    parser = BytesHeaderParser(policy=policy.default)

    def exclude(reason: str) -> None:
        excluded[reason] = excluded.get(reason, 0) + 1

    for uid in scanned:
        if time.monotonic() > deadline or len(replies) >= MAX_REPLIES or used >= MAX_TOTAL_TEXT_BYTES:
            has_more = True
            break
        raw = mailbox.fetch_headers(uid)
        message = parser.parsebytes(raw.headers)
        if _is_automatic(message):
            exclude("automatic")
            continue
        if record.reply_address not in _addresses(message, "To", "Cc", "Delivered-To", "X-Original-To"):
            exclude("not_addressed")
            continue
        if raw.internaldate is None or raw.internaldate < record.send_started_at - SKEW:
            exclude("before_send")
            continue
        if record.message_id not in _references(message):
            exclude("no_reference")
            continue
        senders = _addresses(message, "From")
        if len(senders) != 1 or not (senders & recipients):
            exclude("not_a_recipient")
            continue
        if not _authenticated(message, trusted_authserv_id):
            exclude("sender_unauthenticated")
            continue
        limit = min(MAX_REPLY_TEXT_BYTES, MAX_TOTAL_TEXT_BYTES - used)
        text = mailbox.fetch_text(uid, limit)
        encoded = text.text.encode("utf-8")
        truncated = text.truncated
        if len(encoded) > limit:
            encoded = encoded[:limit]
            truncated = True
        clipped = encoded.decode("utf-8", "ignore")
        used += len(encoded)
        replies.append(
            {
                "from": next(iter(senders)),
                "received_at": raw.internaldate.isoformat(),
                "subject": str(message.get("Subject") or "")[:MAX_SUBJECT_CHARS],
                "text": clipped,
                "truncated": truncated,
                "html_only": text.html_only,
                "uid": uid,
            }
        )
    return {
        "replies": replies,
        "excluded": excluded,
        "complete": not has_more,
        "has_more": has_more,
    }
