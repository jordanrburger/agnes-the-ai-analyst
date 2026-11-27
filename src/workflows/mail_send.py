from __future__ import annotations

import contextlib
import hashlib
import re
import smtplib
import ssl
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from email import errors, policy
from email.headerregistry import Address
from email.message import EmailMessage
from email.utils import format_datetime
from typing import Literal

SMTP_TIMEOUT_SECONDS = 30
MAX_DISPLAY_NAME = 80
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")
_DISPLAY_FORBIDDEN = re.compile(r'[\x00-\x1f\x7f"<>\\]')

Status = Literal["accepted", "rejected", "unknown", "blocked", "not_sent"]


@dataclass(frozen=True)
class MailOutcome:
    status: Status
    detail: str
    queue_response: str | None = None


def display_name(person_name: str, instance_name: str) -> str:
    combined = f"{person_name.strip() or 'Someone'} via {instance_name.strip() or 'Agnes'}"
    cleaned = _DISPLAY_FORBIDDEN.sub(" ", combined)
    cleaned = " ".join(cleaned.split())
    return cleaned[:MAX_DISPLAY_NAME].rstrip()


def valid_address(value: str) -> bool:
    if not isinstance(value, str) or not value.isascii() or _CONTROL.search(value) or " " in value:
        return False
    try:
        address = Address(addr_spec=value)
    except (ValueError, AttributeError, IndexError, errors.MessageError):
        return False
    return bool(address.username) and bool(address.domain) and address.addr_spec == value


def message_id_for(root_run_id: str, invocation_id: str, from_address: str) -> str:
    domain = from_address.rsplit("@", 1)[-1] if "@" in from_address else "localhost"
    digest = hashlib.sha256(f"{root_run_id}:{invocation_id}".encode()).hexdigest()[:32]
    return f"<wf-{digest}@{domain}>"


def build_message(
    *,
    from_name: str,
    from_address: str,
    reply_to: str | list[str],
    to: list[str],
    cc: list[str],
    subject: str,
    body: str,
    message_id: str,
    footer: str = "",
    workflow_id: str,
    sent_at: datetime | None = None,
) -> EmailMessage:
    message = EmailMessage(policy=policy.SMTP)
    message["From"] = Address(display_name=from_name, addr_spec=from_address)
    message["Reply-To"] = [Address(addr_spec=a) for a in ([reply_to] if isinstance(reply_to, str) else reply_to)]
    message["To"] = [Address(addr_spec=a) for a in to]
    if cc:
        message["Cc"] = [Address(addr_spec=a) for a in cc]
    message["Subject"] = subject
    message["Date"] = format_datetime(sent_at or datetime.now(UTC))
    message["Message-ID"] = message_id
    message["X-Agnes-Workflow"] = workflow_id
    message.set_content(f"{body}\n\n-- \n{footer}\n" if footer else body, charset="utf-8", cte="quoted-printable")
    return message


def _wire(message: EmailMessage) -> bytes:
    text = message.as_string()
    quoted = smtplib.quotedata(text)
    if not quoted.endswith("\r\n"):
        quoted += "\r\n"
    return (quoted + ".\r\n").encode("ascii")


def _reply_text(reply: object) -> str:
    if isinstance(reply, bytes):
        return reply.decode("utf-8", "replace")[:300]
    return str(reply)[:300]


def _refusal(code: int) -> Status:
    return "not_sent" if 400 <= code < 500 else "rejected"


def deliver(
    message: EmailMessage,
    *,
    envelope_from: str,
    recipients: list[str],
    before_data: Callable[[], str | None] | None = None,
) -> MailOutcome:
    from app.auth._common import smtp_settings

    settings = smtp_settings()
    if not settings.host or settings.port is None:
        return MailOutcome("rejected", "the instance has no usable mail relay configured")
    if settings.insecure_login:
        return MailOutcome("rejected", "the mail relay needs a login but TLS is off, so nothing was sent")
    wire = _wire(message)
    smtp: smtplib.SMTP | None = None
    phase = "connect"
    abandoned = False
    try:
        smtp = smtplib.SMTP(settings.host, settings.port, timeout=SMTP_TIMEOUT_SECONDS)
        phase = "session"
        smtp.ehlo()
        if settings.use_tls:
            smtp.starttls(context=ssl.create_default_context())
            smtp.ehlo()
        if settings.user:
            smtp.login(settings.user, settings.password)
        code, reply = smtp.mail(envelope_from)
        if code != 250:
            return MailOutcome(_refusal(code), f"the relay refused the sender ({code})")
        refused = []
        for recipient in recipients:
            code, reply = smtp.rcpt(recipient)
            if code not in (250, 251):
                refused.append(recipient)
        if refused:
            with contextlib.suppress(smtplib.SMTPException, OSError):
                smtp.rset()
            return MailOutcome("rejected", f"the relay refused {len(refused)} of {len(recipients)} recipients")
        code, reply = smtp.docmd("DATA")
        if code != 354:
            return MailOutcome(_refusal(code), f"the relay did not accept DATA ({code})")
        if before_data is not None:
            try:
                reason = before_data()
            except Exception:  # noqa: BLE001
                reason = "the authority check could not finish, so nothing was sent"
            if reason:
                abandoned = True
                return MailOutcome("blocked", reason)
        phase = "body_sent"
        smtp.send(wire)
        code, reply = smtp.getreply()
    except (smtplib.SMTPException, OSError, TimeoutError) as exc:
        if isinstance(exc, smtplib.SMTPAuthenticationError):
            return MailOutcome("rejected", f"the relay refused the login ({exc.smtp_code})")
        if phase == "body_sent":
            return MailOutcome("unknown", f"the connection failed after the message was sent: {type(exc).__name__}")
        return MailOutcome("not_sent", f"the relay could not be used: {type(exc).__name__}")
    finally:
        if smtp is not None:
            if not abandoned:
                with contextlib.suppress(smtplib.SMTPException, OSError):
                    smtp.quit()
            with contextlib.suppress(smtplib.SMTPException, OSError):
                smtp.close()
    text = _reply_text(reply)
    if code == 250:
        return MailOutcome("accepted", "the relay accepted the message", text)
    if 400 <= code < 600:
        return MailOutcome("rejected", f"the relay refused the message ({code})", text)
    return MailOutcome("unknown", f"the relay answered {code} after the message was sent", text)
