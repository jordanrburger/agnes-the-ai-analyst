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
_CLI_HEADER_START_RE = re.compile(r"(?:^|[ \t])(?:-H|--header)[ \t]*(?:=[ \t]*)?", re.MULTILINE)
_AUTH_SCHEME_RE = re.compile(r"bearer|basic|token|digest|negotiate|bot", re.IGNORECASE)
_HEADER_NAME_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]*")
MASKED_HEADER_VALUE = "•" * 8


def _is_credential_name(name: str) -> bool:
    return _CREDENTIAL_HEADER_RE.fullmatch(name) is not None or _CREDENTIAL_SUFFIX_RE.fullmatch(name) is not None


class _ShellArg:
    __slots__ = ("end", "name", "value", "colon_at", "quote_at_colon")

    def __init__(self, end: int, name: str, value: str, colon_at: int, quote_at_colon: str) -> None:
        self.end = end
        self.name = name
        self.value = value
        self.colon_at = colon_at
        self.quote_at_colon = quote_at_colon


def _continuation_length(text: str, i: int) -> int:
    if text[i + 1 : i + 2] == "\n":
        return 2
    return 3 if text[i + 1 : i + 3] == "\r\n" else 0


_QUOTE_MAX_LINES = 4
_QUOTE_MAX_CHARS = 4096


def _quote_closes(text: str, start: int, quote: str, escapes: bool) -> bool:
    limit = min(len(text), start + _QUOTE_MAX_CHARS)
    lines = 0
    j = start
    while j < limit:
        ch = text[j]
        if ch == "\n":
            lines += 1
            if lines > _QUOTE_MAX_LINES:
                return False
        if ch == "\\" and escapes:
            j += 2
        elif ch == quote:
            return True
        else:
            j += 1
    return False


def _scan_shell_arg(text: str, start: int) -> _ShellArg:
    n = len(text)
    i = start
    quote = ""
    ansi = False
    name: list[str] = []
    value: list[str] = []
    colon_at = -1
    quote_at_colon = ""

    def take(ch: str, nxt: int) -> None:
        nonlocal colon_at, quote_at_colon
        if colon_at >= 0:
            value.append(ch)
        elif ch == ":":
            colon_at = nxt
            quote_at_colon = quote
        else:
            name.append(ch)

    while i < n:
        c = text[i]
        if quote:
            if c == quote:
                quote = ""
                ansi = False
                i += 1
            elif c == "\\" and (quote == '"' or ansi) and i + 1 < n:
                skip = _continuation_length(text, i)
                if not skip:
                    take(text[i + 1], i + 2)
                i += skip or 2
            else:
                if c == "\n" and not _quote_closes(text, i, quote, quote == '"' or ansi):
                    break
                take(c, i + 1)
                i += 1
        elif c in " \t\r\n":
            break
        elif c == "\\" and i + 1 < n:
            skip = _continuation_length(text, i)
            if not skip:
                take(text[i + 1], i + 2)
            i += skip or 2
        elif c == "$" and text[i + 1 : i + 2] == "'":
            quote = "'"
            ansi = True
            i += 2
        elif c in "\"'":
            quote = c
            i += 1
        else:
            take(c, i + 1)
            i += 1
    return _ShellArg(i, "".join(name), "".join(value), colon_at, quote_at_colon)


def _skip_blanks(text: str, start: int) -> int:
    i = start
    while i < len(text) and text[i] in " \t":
        i += 1
    return i


def _mask_cli_header_arg(line: str, start: int) -> tuple[int, str]:
    arg = _scan_shell_arg(line, start)
    raw = line[start : arg.end]
    if arg.colon_at < 0 or _HEADER_NAME_RE.fullmatch(arg.name) is None or not _is_credential_name(arg.name):
        return arg.end, raw
    if arg.value.strip():
        value_start = min(_skip_blanks(line, arg.colon_at), arg.end)
        closer = arg.quote_at_colon
        if not closer and value_start < arg.end and line[value_start] in "\"'":
            closer = line[value_start]
            value_start += 1
        breaks = "".join(ch for ch in line[value_start : arg.end] if ch in "\r\n")
        return arg.end, line[start:value_start] + MASKED_HEADER_VALUE + breaks + closer
    if arg.value != "" or arg.quote_at_colon or arg.colon_at != arg.end:
        return arg.end, raw
    nxt = _skip_blanks(line, arg.end)
    if nxt >= len(line) or line[nxt] in "\r\n":
        return arg.end, raw
    scheme_end = _scan_shell_arg(line, nxt).end
    if _AUTH_SCHEME_RE.fullmatch(line[nxt:scheme_end]) is None:
        return arg.end, raw
    credential = _skip_blanks(line, scheme_end)
    has_credential = credential < len(line) and line[credential] not in "-\r\n"
    end = _scan_shell_arg(line, credential).end if has_credential else scheme_end
    return end, raw + line[arg.end : nxt] + MASKED_HEADER_VALUE


def _mask_cli_headers(line: str) -> str:
    if "-H" not in line and "--header" not in line:
        return line
    out: list[str] = []
    pos = 0
    search = 0
    while True:
        match = _CLI_HEADER_START_RE.search(line, search)
        if match is None:
            break
        start = match.end()
        end, text = _mask_cli_header_arg(line, start)
        out.append(line[pos:start])
        out.append(text)
        pos = end
        search = end
    out.append(line[pos:])
    return "".join(out)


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
    if not _is_credential_name(match.group(2)):
        return line
    return f"{match.group(1)}{match.group(2)}{match.group(3)}{MASKED_HEADER_VALUE}{ending}"


def _mask_header_lines(text: str) -> str:
    joined = "\n".join(_mask_header_line(line) for line in _mask_cli_headers(text).split("\n"))
    return text if joined == text else joined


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


HIDDEN_FIELD_VALUE = "(hidden)"


_NAME_WORD_RE = re.compile(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+|\d+")
_CREDENTIAL_WORDS = frozenset(
    {
        "token",
        "tokens",
        "secret",
        "secrets",
        "password",
        "passwords",
        "passwd",
        "passphrase",
        "credential",
        "credentials",
        "authorization",
        "cookie",
        "signature",
        "bearer",
        "pat",
        "jwt",
    }
)
_CREDENTIAL_PAIRS = frozenset(
    {
        ("api", "key"),
        ("private", "key"),
        ("access", "key"),
        ("secret", "key"),
        ("client", "key"),
        ("signing", "key"),
        ("auth", "key"),
        ("service", "key"),
        ("account", "key"),
    }
)
_URL_USERINFO_RE = re.compile(r"([A-Za-z][A-Za-z0-9+.-]*://)[^/\s@?#]+@")
_URL_QUERY_CREDENTIAL_RE = re.compile(
    r"([?&;][^=&;\s#]*(?:token|secret|password|passwd|passphrase|key|signature|sig|auth|credential|jwt|bearer)"
    r"[^=&;\s#]*=)[^&;\s#]*",
    re.IGNORECASE,
)
_PAIR_NAME_KEYS = ("name", "key", "header", "field")


def is_credential_key(name: str) -> bool:
    if _is_credential_name(name):
        return True
    words = [w.lower() for w in _NAME_WORD_RE.findall(name)]
    if any(w in _CREDENTIAL_WORDS for w in words):
        return True
    return any(pair in _CREDENTIAL_PAIRS for pair in zip(words, words[1:], strict=False)) or "".join(words) in {
        "apikey",
        "privatekey",
        "accesskey",
    }


def mask_url_credentials(text: str) -> tuple[str, int]:
    masked, userinfo = _URL_USERINFO_RE.subn(lambda m: f"{m.group(1)}{HIDDEN_FIELD_VALUE}@", text)
    masked, query = _URL_QUERY_CREDENTIAL_RE.subn(lambda m: f"{m.group(1)}{HIDDEN_FIELD_VALUE}", masked)
    return masked, userinfo + query


def _pair_names_credential(node: dict) -> bool:
    if "value" not in node:
        return False
    return any(isinstance(node.get(k), str) and is_credential_key(node[k]) for k in _PAIR_NAME_KEYS)


def mask_credential_fields(value: Any) -> tuple[Any, int]:
    if isinstance(value, str):
        return mask_url_credentials(value)
    if isinstance(value, dict):
        out: dict[Any, Any] = {}
        hidden = 0
        pair = _pair_names_credential(value)
        for key, child in value.items():
            if isinstance(key, str) and (is_credential_key(key) or (pair and key == "value")):
                out[key] = HIDDEN_FIELD_VALUE
                hidden += 1
                continue
            masked, count = mask_credential_fields(child)
            out[key] = masked
            hidden += count
        return out, hidden
    if isinstance(value, (list, tuple)):
        items = [mask_credential_fields(child) for child in value]
        return [item for item, _ in items], sum(count for _, count in items)
    return value, 0
