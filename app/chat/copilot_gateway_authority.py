from __future__ import annotations

import re
from typing import Any

GATEWAY_PROTOCOL_VERSION = 5
GATEWAY_REF_PREFIX = "copilot-gateway:"
GATEWAY_SCOPE_PREFIX = "copilot_gateway:"
_REFERENCE = re.compile(r"copilot-gateway:[0-9a-f]{32}\Z")


def gateway_reference(value: Any) -> bool:
    return isinstance(value, str) and _REFERENCE.fullmatch(value) is not None
