from __future__ import annotations

import re

_JWT_RE = re.compile(r"eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]{5,}")

REDACTED_JWT = "[REDACTED-JWT]"


def redact_text(s: str) -> str:
    return _JWT_RE.sub(REDACTED_JWT, s)
