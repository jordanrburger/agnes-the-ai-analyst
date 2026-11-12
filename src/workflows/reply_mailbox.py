from __future__ import annotations

import base64
import binascii
import contextlib
import hashlib
import hmac
import imaplib
import itertools
import json
import quopri
import re
import ssl
import time
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from email import policy
from email.parser import BytesHeaderParser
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
MAX_PARTS = 50
MAX_DEPTH = 8
MAX_STRUCTURE_BYTES = 64 * 1024
MAX_SUBJECT_CHARS = 300
SKEW = timedelta(minutes=5)
SEARCH_LOOKBACK = timedelta(days=1)
READ_DEADLINE_SECONDS = 25.0
IMAP_TIMEOUT_SECONDS = 20

_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
_INTERNALDATE = re.compile(r'INTERNALDATE "\s*(\d{1,2})-([A-Za-z]{3})-(\d{4}) (\d{2}):(\d{2}):(\d{2}) ([+-]\d{4})"')
_FOLDER = re.compile(r"^[A-Za-z0-9 ._/\-]{1,100}$")
_SEARCH_VALUE = re.compile(r"^[A-Za-z0-9._%+\-@]+$")
_RESULT = re.compile(r"^([A-Za-z0-9._\-]+)(?:/\d+)?\s*=\s*([A-Za-z]+)(?:\s|$)")
_MSG_ID = re.compile(r"<[^<>\s]+>")
_LITERAL_MARK = re.compile(r"\{\d+\+?\}\s*$")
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
    return address if mail_send.valid_address(address) and _SEARCH_VALUE.match(address) else None


def routing_problem() -> str | None:
    template = reply_address_template()
    if not template:
        return "workflows.email_reply_address_template is not set"
    if TOKEN_PLACEHOLDER not in template:
        return "workflows.email_reply_address_template must contain {token}"
    if reply_address("a" * TOKEN_CHARS) is None:
        return "workflows.email_reply_address_template does not form an address the reply mailbox can search"
    return None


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
    def from_record(record: dict[str, Any]) -> SendRecord:
        try:
            started = datetime.fromisoformat(str(record["send_started_at"]))
            built = SendRecord(
                str(record["message_id"]),
                str(record["reply_address"]).strip().lower(),
                str(record["mailbox"]),
                tuple(str(a).strip().lower() for a in record["recipients"]),
                started if started.tzinfo else started.replace(tzinfo=UTC),
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError("the send has no durable record, so its replies cannot be read") from exc
        if not built.message_id or not built.reply_address or not built.mailbox or not built.recipients:
            raise ValueError("the send has no durable record, so its replies cannot be read")
        return built


def require_same_mailbox(record: SendRecord, secret: MailboxSecret) -> None:
    if record.mailbox != secret.identity:
        raise MailboxChanged("the reply mailbox is not the one this email was sent with")


@dataclass(frozen=True)
class RawHeaders:
    headers: bytes
    internaldate: datetime | None
    oversized: bool = False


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


def _imap_quoted(value: str) -> str:
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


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
        quoted = _imap_quoted(reply_address)
        typ, data = self.connection.uid(
            "SEARCH",
            None,
            "OR",
            "OR",
            "OR",
            "TO",
            quoted,
            "CC",
            quoted,
            "HEADER",
            "Delivered-To",
            quoted,
            "HEADER",
            "X-Original-To",
            quoted,
            "SINCE",
            _imap_date(since),
        )
        if typ != "OK":
            raise MailboxError("the mailbox search failed")
        found = (data[0] or b"").split() if data else []
        return sorted(int(x) for x in found if x.isdigit())

    def fetch_headers(self, uid: int) -> RawHeaders:
        typ, data = self.connection.uid(
            "FETCH", str(uid), f"(INTERNALDATE BODY.PEEK[HEADER]<0.{MAX_HEADER_BYTES + 1}>)"
        )
        if typ != "OK":
            raise MailboxError("the mailbox fetch failed")
        meta, body = _literal(data)
        return RawHeaders(body[:MAX_HEADER_BYTES], _parse_internaldate(meta), len(body) > MAX_HEADER_BYTES)

    def _structure(self, uid: int) -> list[Any]:
        typ, data = self.connection.uid("FETCH", str(uid), "(BODYSTRUCTURE)")
        if typ != "OK":
            raise MailboxError("the mailbox fetch failed")
        received = sum(len(i[0]) + len(i[1]) if isinstance(i, tuple) else len(i or b"") for i in data)
        if received > MAX_STRUCTURE_BYTES:
            raise MailboxError("the message structure is too large to read")
        chunks: list[str] = []
        for item in data:
            if isinstance(item, tuple):
                chunks.append(
                    _LITERAL_MARK.sub("", item[0].decode("latin-1")) + _imap_quoted(item[1].decode("latin-1"))
                )
            elif isinstance(item, bytes):
                chunks.append(item.decode("latin-1"))
        joined = "".join(chunks)
        marker = joined.find("BODYSTRUCTURE")
        if marker < 0:
            raise MailboxError("the message structure could not be read")
        return parse_structure(joined[marker + len("BODYSTRUCTURE") :])

    def fetch_text(self, uid: int, limit: int) -> TextResult:
        choice = pick_text_part(self._structure(uid))
        if choice.section is None:
            return TextResult("", choice.overflow, choice.html_only)
        want = limit * 4 + 64
        typ, data = self.connection.uid("FETCH", str(uid), f"(BODY.PEEK[{choice.section}]<0.{want}>)")
        if typ != "OK":
            raise MailboxError("the mailbox fetch failed")
        _meta, blob = _literal(data)
        blob = blob[:want]
        raw = decode_transfer(blob, choice.encoding)
        try:
            text = raw.decode(choice.charset, "replace")
        except LookupError:
            text = raw.decode("utf-8", "replace")
        encoded = text.encode("utf-8")
        truncated = choice.size > len(blob) or len(encoded) > limit
        if len(encoded) > limit:
            text = encoded[:limit].decode("utf-8", "ignore")
        return TextResult(text, truncated, False)

    def close(self) -> None:
        with contextlib.suppress(imaplib.IMAP4.error, OSError):
            self.connection.logout()


def _tokenize(text: str) -> list[Any]:
    tokens: list[Any] = []
    index = 0
    length = len(text)
    while index < length:
        char = text[index]
        if char in "() ":
            if char != " ":
                tokens.append(char)
            index += 1
        elif char == '"':
            index += 1
            out: list[str] = []
            while index < length and text[index] != '"':
                if text[index] == "\\" and index + 1 < length:
                    index += 1
                out.append(text[index])
                index += 1
            index += 1
            tokens.append(("s", "".join(out)))
        else:
            start = index
            while index < length and text[index] not in '() "':
                index += 1
            atom = text[start:index]
            tokens.append(("n", None if atom.upper() == "NIL" else int(atom) if atom.isdigit() else atom))
    return tokens


def parse_structure(text: str) -> list[Any]:
    stack: list[list[Any]] = []
    root: list[Any] | None = None
    for token in _tokenize(text):
        if token == "(":
            stack.append([])
        elif token == ")":
            if not stack:
                raise MailboxError("the message structure is malformed")
            done = stack.pop()
            if stack:
                stack[-1].append(done)
            else:
                root = done
                break
        elif stack:
            stack[-1].append(token[1])
    if root is None:
        raise MailboxError("the message structure is malformed")
    return root


@dataclass(frozen=True)
class TextChoice:
    section: str | None
    encoding: str = "7bit"
    charset: str = "utf-8"
    size: int = 0
    html_only: bool = False
    overflow: bool = False


def _params(value: Any) -> dict[str, str]:
    found: dict[str, str] = {}
    if isinstance(value, list):
        for key, val in zip(value[0::2], value[1::2], strict=False):
            if isinstance(key, str) and isinstance(val, str):
                found[key.lower()] = val
    return found


def pick_text_part(structure: list[Any]) -> TextChoice:
    state = {"count": 0, "html": False, "overflow": False}
    result: list[TextChoice] = []

    def visit(node: list[Any], section: str, depth: int) -> None:
        if result or state["overflow"]:
            return
        state["count"] += 1
        if state["count"] > MAX_PARTS or depth > MAX_DEPTH:
            state["overflow"] = True
            return
        if node and isinstance(node[0], list):
            children = list(itertools.takewhile(lambda child: isinstance(child, list), node))
            tail = node[len(children) :]
            disposition = tail[2] if len(tail) > 2 else None
            if isinstance(disposition, list) and disposition and str(disposition[0] or "").lower() == "attachment":
                return
            for number, child in enumerate(children, start=1):
                visit(child, f"{section}.{number}" if section else str(number), depth + 1)
            return
        kind = str(node[0] or "").lower() if node else ""
        sub = str(node[1] or "").lower() if len(node) > 1 else ""
        if kind != "text":
            return
        disposition = node[9] if len(node) > 9 else None
        if isinstance(disposition, list) and disposition and str(disposition[0] or "").lower() == "attachment":
            return
        if sub == "html":
            state["html"] = True
            return
        if sub != "plain":
            return
        params = _params(node[2] if len(node) > 2 else None)
        size = node[6] if len(node) > 6 and isinstance(node[6], int) else 0
        result.append(
            TextChoice(
                section or "1",
                str(node[5] or "7bit").lower() if len(node) > 5 else "7bit",
                params.get("charset", "utf-8"),
                size,
            )
        )

    visit(structure, "", 0)
    if result:
        return result[0]
    return TextChoice(None, html_only=bool(state["html"]), overflow=bool(state["overflow"]))


def decode_transfer(blob: bytes, encoding: str) -> bytes:
    if encoding == "base64":
        cleaned = bytes(b for b in blob if b not in b" \r\n\t")
        cleaned = cleaned[: len(cleaned) - len(cleaned) % 4]
        try:
            return base64.b64decode(cleaned)
        except (binascii.Error, ValueError):
            return b""
    if encoding == "quoted-printable":
        return quopri.decodestring(blob)
    return blob


def open_mailbox(secret: MailboxSecret) -> Mailbox:
    context = ssl.create_default_context()
    try:
        connection = imaplib.IMAP4_SSL(secret.host, secret.port, ssl_context=context, timeout=IMAP_TIMEOUT_SECONDS)
    except (imaplib.IMAP4.error, OSError, ssl.SSLError) as exc:
        raise MailboxError(f"the reply mailbox could not be opened ({type(exc).__name__})") from exc
    opened = False
    try:
        connection.login(secret.username, secret.password)
        typ, _ = connection.select(secret.folder, readonly=True)
        if typ != "OK":
            raise MailboxError("the reply mailbox folder could not be opened read-only")
        opened = True
    except (imaplib.IMAP4.error, OSError, ssl.SSLError) as exc:
        raise MailboxError(f"the reply mailbox could not be opened ({type(exc).__name__})") from exc
    finally:
        if not opened:
            with contextlib.suppress(imaplib.IMAP4.error, OSError):
                connection.logout()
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


def _strip_noise(text: str) -> str:
    out: list[str] = []
    depth = 0
    index = 0
    length = len(text)
    while index < length:
        char = text[index]
        if depth:
            if char == "\\":
                index += 1
            elif char == "(":
                depth += 1
            elif char == ")":
                depth -= 1
                if not depth:
                    out.append(" ")
        elif char == "(":
            depth = 1
        elif char == '"':
            index += 1
            while index < length and text[index] != '"':
                if text[index] == "\\":
                    index += 1
                index += 1
            out.append('""')
        else:
            out.append(char)
        index += 1
    return "".join(out)


def _dmarc_results(header: str, trusted: str) -> list[str] | None:
    parts = [p.strip() for p in _strip_noise(header).split(";")]
    head = parts[0].split()
    if not head or head[0].lower() != trusted:
        return None
    results: list[str] = []
    for clause in parts[1:]:
        found = _RESULT.match(clause)
        if found and found.group(1).lower() == "dmarc":
            results.append(found.group(2).lower())
    return results


def _authenticated(message: Any, trusted: str) -> bool:
    if not trusted:
        return False
    for header in message.get_all("Authentication-Results", []):
        results = _dmarc_results(str(header), trusted)
        if results is not None:
            return bool(results) and all(r == "pass" for r in results)
    return False


def _references(message: Any) -> set[str]:
    found: set[str] = set()
    for name in ("In-Reply-To", "References"):
        for header in message.get_all(name, []):
            found.update(_MSG_ID.findall(_strip_noise(str(header))))
    return found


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
        if raw.oversized:
            exclude("header_too_large")
            continue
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
                "source": f"email_reply:{next(iter(senders))}",
                "uid": uid,
            }
        )
    return {
        "replies": replies,
        "excluded": excluded,
        "complete": not has_more,
        "has_more": has_more,
    }
