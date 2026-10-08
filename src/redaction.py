from __future__ import annotations

import base64
import re
from collections.abc import Iterable

AUTH_HEADER_VALUE = re.compile(r"(?i)(authorization|x-api-key|api-key)(['\"]?\s*[:=]\s*['\"]?)[^\r\n'\",;]*")
_URL = re.compile(r"""[a-z][a-z0-9+.\-]*://[^\s'"()<>]+""", re.IGNORECASE)
_SECRET_ASSIGNMENT = re.compile(r"(?i)\b(access_token|api_key|token|key|secret|password)=\S+")
_CONTROL = re.compile(r"[\x00-\x1f\x7f]+")
REDACTED = "[redacted]"


def redact_secret(text: str, secret: str | None) -> str:
    text = AUTH_HEADER_VALUE.sub(lambda m: m.group(1) + m.group(2) + REDACTED, text)
    if not secret:
        return text
    return redact_literals(text, [secret])


def redact_literals(text: str, secrets: Iterable[str]) -> str:
    forms: set[str] = set()
    for secret in secrets:
        if not secret:
            continue
        forms.add(secret)
        forms.add(base64.b64encode(secret.encode()).decode())
    for form in sorted(forms, key=len, reverse=True):
        text = text.replace(form, REDACTED)
    return text


def redact_url_credentials(text: str) -> str:
    return _URL.sub(lambda m: _strip_url(m.group(0)), text)


def _strip_url(url: str) -> str:
    scheme, _, rest = url.partition("://")
    authority, slash, path = rest.partition("/")
    if "@" in authority:
        authority = f"{REDACTED}@{authority.rsplit('@', 1)[1]}"
    path, _, _query = path.partition("?")
    if not slash and "?" in authority:
        authority = authority.split("?", 1)[0]
    return f"{scheme}://{authority}{slash}{path}"


def scrub(text: str, secrets: Iterable[str] = (), *, limit: int) -> str:
    text = redact_literals(text, secrets)
    text = AUTH_HEADER_VALUE.sub(lambda m: m.group(1) + m.group(2) + REDACTED, text)
    text = redact_url_credentials(text)
    text = _SECRET_ASSIGNMENT.sub(lambda m: f"{m.group(1)}={REDACTED}", text)
    text = _CONTROL.sub(" ", text).strip()
    return text[:limit]
