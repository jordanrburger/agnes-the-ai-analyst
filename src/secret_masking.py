from __future__ import annotations

import json
import re
from typing import Any

_HEADER_CONTAINER_RE = re.compile(r"headers$", re.IGNORECASE)
_SENSITIVE_HEADER_RE = re.compile(
    r"(^|[-_])(authorization|cookie|set-cookie|token|secret|api[-_]?key|password|signature|payment)($|[-_])",
    re.IGNORECASE,
)
_HEADER_LINE_RE = re.compile(r"([ \t]*(?:[<>*][ \t]*)?)([A-Za-z0-9][A-Za-z0-9_-]*)([ \t]*:[ \t]*)([^\n]+)")
_CREDENTIAL_HEADER_RE = re.compile(
    r"(proxy-)?authorization|(set-)?cookie|(x[-_])?api[-_]?key|x-payment(-response)?|payment-signature"
    r"|token|secret|password|passwd",
    re.IGNORECASE,
)
_CREDENTIAL_SUFFIX_RE = re.compile(r".+[-_](token|secret|key|password|signature)", re.IGNORECASE)
_CLI_HEADER_QUOTED_RE = re.compile(
    r"""((?:^|[ \t])(?:-H|--header)[ \t]*(?:=[ \t]*)?(["']))"""
    r"""([A-Za-z0-9][A-Za-z0-9_-]*)([ \t]*:[ \t]*)((?:\\.|(?!\2)[^\n\\])*)"""
)
_CLI_HEADER_BARE_RE = re.compile(
    r"""((?:^|[ \t])(?:-H|--header)[ \t]*(?:=[ \t]*)?)([A-Za-z0-9][A-Za-z0-9_-]*)(:[ \t]*)"""
    r"""(?:(["'])((?:\\.|(?!\4)[^\n\\])*)|([^\s"']+(?:[ \t]+(?!-)[^\s"']+)*))"""
)
MASKED_HEADER_VALUE = "•" * 8


def _is_credential_name(name: str) -> bool:
    return _CREDENTIAL_HEADER_RE.fullmatch(name) is not None or _CREDENTIAL_SUFFIX_RE.fullmatch(name) is not None


def _mask_cli_headers(line: str) -> str:
    if "-H" not in line and "--header" not in line:
        return line

    def quoted(m: re.Match[str]) -> str:
        if not m.group(5).strip() or not _is_credential_name(m.group(3)):
            return m.group(0)
        return f"{m.group(1)}{m.group(3)}{m.group(4)}{MASKED_HEADER_VALUE}"

    def bare(m: re.Match[str]) -> str:
        quote = m.group(4)
        value = m.group(5) if quote else m.group(6)
        if not (value or "").strip() or not _is_credential_name(m.group(2)):
            return m.group(0)
        return f"{m.group(1)}{m.group(2)}{m.group(3)}{quote or ''}{MASKED_HEADER_VALUE}"

    return _CLI_HEADER_BARE_RE.sub(bare, _CLI_HEADER_QUOTED_RE.sub(quoted, line))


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
        return _mask_cli_headers(line)
    if not _is_credential_name(match.group(2)):
        return _mask_cli_headers(line)
    return f"{match.group(1)}{match.group(2)}{match.group(3)}{MASKED_HEADER_VALUE}{ending}"


def _mask_header_lines(text: str) -> str:
    lines = text.split("\n")
    masked = [_mask_header_line(line) for line in lines]
    return text if masked == lines else "\n".join(masked)


def _mask_header_pairs(items: list[Any]) -> list[Any]:
    out = items
    for i, item in enumerate(items):
        is_pair = (
            isinstance(item, dict)
            and isinstance(item.get("name"), str)
            and isinstance(item.get("value"), str)
            and item["value"] != ""
            and _is_credential_name(item["name"])
        )
        if not is_pair:
            continue
        if out is items:
            out = list(items)
        out[i] = {**item, "value": MASKED_HEADER_VALUE}
    return out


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
        in_header_key = bool(_HEADER_CONTAINER_RE.search(str(key)))
        is_header_map = in_header_key and isinstance(item, dict) and bool(item)
        if is_header_map:
            masked_item = _mask_header_map(item)
        elif in_header_key and isinstance(item, list):
            masked_item = mask_secret_headers(_mask_header_pairs(item))
        else:
            masked_item = mask_secret_headers(item)
        if masked_item is item:
            continue
        if out is value:
            out = dict(value)
        out[key] = masked_item
    return out
