from __future__ import annotations

import json
import re
from typing import Any

_HEADER_CONTAINER_RE = re.compile(r"headers$", re.IGNORECASE)
_SENSITIVE_HEADER_RE = re.compile(
    r"(^|[-_])(authorization|cookie|set-cookie|token|secret|api[-_]?key|password|signature|payment)($|[-_])",
    re.IGNORECASE,
)
MASKED_HEADER_VALUE = "•" * 8


def _mask_header_map(headers: dict[str, Any]) -> dict[str, Any]:
    out = headers
    for name, value in headers.items():
        if not _SENSITIVE_HEADER_RE.search(str(name)) or value is None or value == "":
            continue
        if out is headers:
            out = dict(headers)
        out[name] = MASKED_HEADER_VALUE
    return out


def mask_secret_headers(value: Any) -> Any:
    if isinstance(value, str):
        head = value.lstrip()[:1]
        if head not in ("{", "["):
            return value
        try:
            parsed = json.loads(value)
        except ValueError:
            return value
        masked = mask_secret_headers(parsed)
        return value if masked is parsed else json.dumps(masked, indent=2, ensure_ascii=False)
    if isinstance(value, list):
        out_list = value
        for i, item in enumerate(value):
            masked_item = mask_secret_headers(item)
            if masked_item is item:
                continue
            if out_list is value:
                out_list = list(value)
            out_list[i] = masked_item
        return out_list
    if not isinstance(value, dict) or not value:
        return value
    out = value
    for key, item in value.items():
        is_header_map = bool(_HEADER_CONTAINER_RE.search(str(key))) and isinstance(item, dict) and bool(item)
        masked_item = _mask_header_map(item) if is_header_map else mask_secret_headers(item)
        if masked_item is item:
            continue
        if out is value:
            out = dict(value)
        out[key] = masked_item
    return out
