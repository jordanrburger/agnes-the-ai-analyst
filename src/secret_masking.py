from __future__ import annotations

import json
import re
from typing import Any

_HEADER_CONTAINER_RE = re.compile(r"headers$", re.IGNORECASE)
_SENSITIVE_HEADER_RE = re.compile(
    r"(^|[-_])(authorization|cookie|set-cookie|token|secret|api[-_]?key|password|signature|payment)($|[-_])",
    re.IGNORECASE,
)
_HEADER_LINE_RE = re.compile(r"([ \t]*)([A-Za-z0-9][A-Za-z0-9_-]*)([ \t]*:[ \t]*)([^\n]+)")
_CREDENTIAL_HEADER_RE = re.compile(
    r"(proxy-)?authorization|(set-)?cookie|(x[-_])?api[-_]?key|x-payment(-response)?|payment-signature",
    re.IGNORECASE,
)
_CREDENTIAL_SUFFIX_RE = re.compile(r".+[-_](token|secret|key|password|signature)", re.IGNORECASE)
_CREDENTIAL_VALUE_RE = re.compile(r"([A-Za-z][A-Za-z0-9-]*[ \t]+)?\S+")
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


def _mask_header_line(line: str) -> str:
    ending = "\r" if line.endswith("\r") else ""
    body = line[: len(line) - len(ending)]
    match = _HEADER_LINE_RE.fullmatch(body)
    if match is None or not match.group(4).strip():
        return line
    name, value = match.group(2), match.group(4).strip()
    exact = _CREDENTIAL_HEADER_RE.fullmatch(name) is not None
    suffixed = _CREDENTIAL_SUFFIX_RE.fullmatch(name) is not None and _CREDENTIAL_VALUE_RE.fullmatch(value) is not None
    if not exact and not suffixed:
        return line
    return f"{match.group(1)}{match.group(2)}{match.group(3)}{MASKED_HEADER_VALUE}{ending}"


def _mask_header_lines(text: str) -> str:
    lines = text.split("\n")
    masked = [_mask_header_line(line) for line in lines]
    return text if masked == lines else "\n".join(masked)


def mask_secret_headers(value: Any) -> Any:
    if isinstance(value, str):
        head = value.lstrip()[:1]
        if head in ("{", "["):
            try:
                parsed = json.loads(value)
            except ValueError:
                return _mask_header_lines(value)
            masked = mask_secret_headers(parsed)
            return value if masked is parsed else json.dumps(masked, indent=2, ensure_ascii=False)
        return _mask_header_lines(value)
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
