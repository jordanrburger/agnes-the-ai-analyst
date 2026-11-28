"""Id generators for Artifacts (spec §5, §9-§12).

Every id here is opaque and url-safe: artifact/share ids and design-system
ids are ``secrets.token_urlsafe``-derived (unguessable, generated server-side
only — see Global Constraints in the plan), while thread/reply/outbox ids
use the shorter ``prefixed()`` form for readability in logs and
URLs where a full 18-byte token would be overkill.
"""

from __future__ import annotations

import secrets
import uuid

#: Bytes of randomness handed to ``secrets.token_urlsafe`` for an artifact
#: or design-system id — matches the plan's Global Constraints (`Ids`).
_TOKEN_BYTES = 18


def new_id() -> str:
    """A fresh, unguessable id for an artifact or its ``share_id``."""
    token = secrets.token_urlsafe(_TOKEN_BYTES)
    while token.startswith("-") or token.endswith(("_", "-")):
        token = secrets.token_urlsafe(_TOKEN_BYTES)
    return token


def new_design_system_id() -> str:
    """A fresh design-system id: ``ds_`` + the same url-safe token shape."""
    return "ds_" + new_id()


def prefixed(prefix: str) -> str:
    """A short, prefixed id (e.g. ``pct_``, ``pcr_``, ``pbd_``)."""
    return f"{prefix}_{uuid.uuid4().hex[:16]}"
