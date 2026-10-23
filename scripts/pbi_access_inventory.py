#!/usr/bin/env python3
"""Read-only inventory of Power BI row-level security, app access and source tables.

Many organisations keep their real row-level rules inside Power BI: RLS roles
with DAX filters inside the semantic model, and app audiences mapped to Entra
groups. A warehouse-side consumer that reads the same tables shows more than
Power BI does. This instrument lists what Power BI enforces so a consultant can
count the distinct filter patterns (expected: a handful, not one per
dashboard) and find the rows each keys on, the input for replicating them as
Agnes table access policies while Power BI stays the source of truth. It
enforces nothing and changes nothing in the tenant.

Per workspace and dataset it reports the reports and apps using the dataset,
its data sources with the warehouse tables recovered from the Power Query (M)
expressions (best effort), every RLS role with its members and every table
filter expression, the users and access rights the scan exposes, and a
filter-pattern summary: DAX filters normalised (whitespace and casing folded,
literals abstracted, table and column names kept) and grouped, with the count
and the datasets/roles each pattern covers. App audiences are not exposed by
any Power BI or Fabric REST API; the report marks them
``app_audiences: not_exposed_by_api`` and carries the closest substitute, the
app's users with their access rights.

Read-only by construction: the only calls are the POST that exchanges the
client secret for a token, GET requests, and the POST admin/workspaces/getInfo
that starts a metadata scan (the scanner API's own start verb; it writes
nothing to the tenant). Redirects are never followed, so neither the secret
nor the bearer token can be sent to a host other than the two configured. Documented in
docs/power-bi-access-inventory.md together with the tenant-admin runbook.

Credentials are read from PBI_TENANT_ID, PBI_CLIENT_ID and PBI_CLIENT_SECRET,
or asked for on a hidden prompt; none is accepted on argv or in a URL.

Examples:
  PBI_TENANT_ID=... PBI_CLIENT_ID=... PBI_CLIENT_SECRET=... \\
      scripts/pbi_access_inventory.py --workspaces all --json inventory.json
  scripts/pbi_access_inventory.py --workspaces <id>,<id> --no-redact --raw-out raw.json
  scripts/pbi_access_inventory.py --from-raw raw.json --json inventory.json

Exit codes: 0 the inventory ran, 2 it could not (missing credentials, a
rejected token, an unreachable API, a failed scan).
"""

from __future__ import annotations

import argparse
import getpass
import hashlib
import hmac
import json
import math
import os
import re
import secrets
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, NoReturn

DEFAULT_AUTHORITY = "https://login.microsoftonline.com"
DEFAULT_API_BASE = "https://api.powerbi.com/v1.0/myorg"
POWER_BI_SCOPE = "https://analysis.windows.net/powerbi/api/.default"

SCAN_BATCH_MAX = 100
SCAN_CALLS_PER_HOUR = 500
APP_CALLS_PER_HOUR = 200
APP_USERS_DEFAULT_LIMIT = 150
SCAN_TIMEOUT_SECONDS = 1800.0
SCAN_PARAMS = {
    "lineage": "True",
    "datasourceDetails": "True",
    "datasetSchema": "True",
    "datasetExpressions": "True",
    "getArtifactUsers": "True",
}

AUDIENCES_NOT_EXPOSED = "not_exposed_by_api"
DYNAMIC_FUNCTIONS = frozenset({"USERPRINCIPALNAME", "USERNAME", "CUSTOMDATA", "USEROBJECTID"})

_DAX_TOKEN = re.compile(
    r"'(?:[^']|'')*+'"
    r"|\[[^\]]*+\]"
    r'|"(?:[^"]|"")*+"'
    r"|\d++(?:\.\d++)?+"
    r"|[A-Za-z_][\w.]*+"
    r"|\s++"
    r"|."
)
_DAX_LITERAL_LIST = re.compile(r"\{\s*+(<s>|<n>)(?:\s*+,\s*+(?:<s>|<n>))*+\s*+\}")
_SPACE_BEFORE_CLOSE = re.compile(r"\s++([)}\],])")
_SPACE_AFTER_OPEN = re.compile(r"([({\[])\s++")
_CONNECTION_SECRET = re.compile(
    r"(?i)\b(pwd|password|passwd|secret|token|sas|sig|signature|apikey|api_key|accesskey|access_key|key)\s*+=\s*+[^;&\s\"]*+"
)
_URL_QUERY = re.compile(r"\?[^\s\"]*+")
_OPERATOR_CHARS = frozenset("<>=&|!+-*/^")
_EMAIL = re.compile(r"(?<![\w.+-])[\w.+-]++@[\w-]++(?:\.[\w-]++)++")

_M_TOKEN = re.compile(
    r'#?"(?:[^"]|"")*+"'
    r"|/\*(?:[^*]|\*(?!/))*+(?:\*/)?+"
    r"|//[^\n]*+"
    r"|[A-Za-z_][\w.]*+"
    r"|\s++"
    r"|."
)
_M_SOURCE_VERBS = frozenset(
    {"Database", "Databases", "Catalogs", "Contents", "DataSource", "Workspace", "Lakehouse", "Warehouse", "Tables"}
)
_SQL_TABLE_REF = re.compile(r"\b(?:FROM|JOIN)\s++([\w.\"\[\]$`]++)", re.IGNORECASE)
_M_ESCAPE = re.compile(r"#\(([^()]{1,40})\)")
_M_HEX_ESCAPE = re.compile(r"[0-9A-Fa-f]{4}|[0-9A-Fa-f]{8}")
_M_NAMED_ESCAPES = {"cr": "\r", "lf": "\n", "tab": "\t", "#": "#"}
_WAREHOUSE_SECOND_ARGUMENT = frozenset({"Snowflake.Databases"})

MAX_SHARED_EXPRESSION_DEPTH = 3


def _die(msg: str) -> NoReturn:
    print(f"error: {msg}", file=sys.stderr)
    raise SystemExit(2)


def _utcnow() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat()


def check_https(value: str, flag: str) -> str:
    parsed = urllib.parse.urlsplit(value)
    if parsed.scheme != "https" or not parsed.hostname:
        _die(f"{flag} must be an https:// URL; a token must never travel in the clear")
    return value.rstrip("/")


def read_credentials(
    env: dict[str, str], prompt: Callable[[str], str], secret_prompt: Callable[[str], str]
) -> tuple[str, str, str]:
    tenant = env.get("PBI_TENANT_ID") or prompt("Entra tenant id: ")
    client = env.get("PBI_CLIENT_ID") or prompt("App registration client id: ")
    secret = env.get("PBI_CLIENT_SECRET") or secret_prompt("Client secret (hidden): ")
    if not (tenant and client and secret):
        _die("PBI_TENANT_ID, PBI_CLIENT_ID and PBI_CLIENT_SECRET are required (environment or interactive prompt)")
    return tenant.strip(), client.strip(), secret


def _no_tty_prompt(label: str) -> str:
    _die(f"{label.strip().rstrip(':')} not set and no terminal to ask on; set the PBI_* environment variables")


def acquire_token(authority: str, tenant: str, client_id: str, secret: str) -> str:
    body = urllib.parse.urlencode(
        {
            "client_id": client_id,
            "scope": POWER_BI_SCOPE,
            "client_secret": secret,
            "grant_type": "client_credentials",
        }
    ).encode()
    request = urllib.request.Request(
        f"{authority}/{urllib.parse.quote(tenant)}/oauth2/v2.0/token",
        data=body,
        method="POST",
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    )
    try:
        with _OPENER.open(request, timeout=60) as response:
            payload = json.load(response)
    except urllib.error.HTTPError as exc:
        detail = _error_detail(exc)
        _die(f"token request refused ({exc.code}): {detail}")
    except (urllib.error.URLError, TimeoutError) as exc:
        _die(f"token endpoint unreachable: {exc}")
    token = payload.get("access_token")
    if not isinstance(token, str) or not token:
        _die("token response carried no access_token")
    return token


def _error_detail(exc: urllib.error.HTTPError) -> str:
    try:
        raw = exc.read().decode("utf-8", "replace")
    except (OSError, ValueError):
        return exc.reason if isinstance(exc.reason, str) else str(exc.reason)
    try:
        parsed = json.loads(raw)
    except ValueError:
        return raw[:300]
    if isinstance(parsed, dict):
        if isinstance(parsed.get("error"), dict):
            inner = parsed["error"]
            return f"{inner.get('code', '')} {inner.get('message', '')}".strip()
        return f"{parsed.get('error', '')} {parsed.get('error_description', '')}".strip()[:300]
    return raw[:300]


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(
        self, req: urllib.request.Request, fp: Any, code: int, msg: str, headers: Any, newurl: str
    ) -> None:
        return None


_OPENER = urllib.request.build_opener(_NoRedirect())


class PowerBiAdminApi:
    def __init__(self, base: str, token: str, sleep: Callable[[float], None] = time.sleep) -> None:
        self.base = base
        self._token = token
        self._sleep = sleep
        self.calls: Counter[str] = Counter()

    def get(self, path: str, params: dict[str, str] | None = None) -> Any:
        return self._call("GET", path, params, None)

    def post(self, path: str, params: dict[str, str] | None, body: dict[str, Any]) -> Any:
        return self._call("POST", path, params, body)

    def _call(self, method: str, path: str, params: dict[str, str] | None, body: dict[str, Any] | None) -> Any:
        url = f"{self.base}/{path}"
        if params:
            url = f"{url}?{urllib.parse.urlencode(params)}"
        data = json.dumps(body).encode() if body is not None else None
        headers = {"Authorization": f"Bearer {self._token}", "Accept": "application/json"}
        if data is not None:
            headers["Content-Type"] = "application/json"
        self.calls[f"{method} {path.split('/')[0]}/{path.split('/')[1] if '/' in path else ''}".rstrip("/")] += 1
        for attempt in range(6):
            request = urllib.request.Request(url, data=data, method=method, headers=headers)
            try:
                with _OPENER.open(request, timeout=120) as response:
                    raw = response.read()
                    return json.loads(raw) if raw else {}
            except urllib.error.HTTPError as exc:
                if exc.code == 429 and attempt < 5:
                    retry_after = exc.headers.get("Retry-After", "")
                    delay = min(float(retry_after), 300.0) if retry_after.strip().isdigit() else 30.0 * (attempt + 1)
                    print(f"[rate-limit] {method} {path}: waiting {delay:.0f}s", file=sys.stderr)
                    self._sleep(delay)
                    continue
                raise ApiError(exc.code, f"{method} {path}: {_error_detail(exc)}") from exc
            except (urllib.error.URLError, TimeoutError) as exc:
                raise ApiError(0, f"{method} {path}: {exc}") from exc
        raise ApiError(429, f"{method} {path}: still rate-limited after retries")


class ApiError(Exception):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status


def list_workspace_ids(api: PowerBiAdminApi, include_personal: bool) -> list[str]:
    params = {"excludeInActiveWorkspaces": "True"}
    if not include_personal:
        params["excludePersonalWorkspaces"] = "True"
    payload = api.get("admin/workspaces/modified", params)
    if not isinstance(payload, list):
        _die("admin/workspaces/modified returned an unexpected shape")
    return [item["id"] for item in payload if isinstance(item, dict) and isinstance(item.get("id"), str)]


def run_scan(
    api: PowerBiAdminApi,
    workspace_ids: list[str],
    poll_interval: float,
    sleep: Callable[[float], None],
    scan_timeout: float = SCAN_TIMEOUT_SECONDS,
) -> dict[str, Any]:
    started = api.post("admin/workspaces/getInfo", SCAN_PARAMS, {"workspaces": workspace_ids})
    scan_id = started.get("id") if isinstance(started, dict) else None
    if not isinstance(scan_id, str):
        _die("getInfo returned no scan id")
    state: dict[str, Any] = started
    waited = 0.0
    while state.get("status") != "Succeeded":
        if state.get("status") == "Failed":
            _die(f"scan {scan_id} failed: {state.get('error')}")
        if waited >= scan_timeout:
            _die(f"scan {scan_id} not finished after {scan_timeout:.0f}s (last status {state.get('status')!r})")
        sleep(poll_interval)
        waited += poll_interval
        polled = api.get(f"admin/workspaces/scanStatus/{scan_id}")
        if not isinstance(polled, dict):
            _die(f"scanStatus/{scan_id} returned an unexpected shape")
        state = polled
    result = api.get(f"admin/workspaces/scanResult/{scan_id}")
    if not isinstance(result, dict):
        _die(f"scanResult/{scan_id} returned an unexpected shape")
    result["_scan_id"] = scan_id
    result["_requested_workspaces"] = list(workspace_ids)
    return result


def scan_workspaces(
    api: PowerBiAdminApi,
    workspace_ids: list[str],
    batch_size: int,
    poll_interval: float,
    sleep: Callable[[float], None] = time.sleep,
    scan_timeout: float = SCAN_TIMEOUT_SECONDS,
) -> list[dict[str, Any]]:
    batch_size = max(1, min(batch_size, SCAN_BATCH_MAX))
    batches = [workspace_ids[i : i + batch_size] for i in range(0, len(workspace_ids), batch_size)]
    if len(batches) > SCAN_CALLS_PER_HOUR - 50:
        _die(
            f"{len(workspace_ids)} workspaces need {len(batches)} scan calls; the scanner API allows "
            f"{SCAN_CALLS_PER_HOUR} per hour. Pass --workspaces with a subset and run again later."
        )
    results = []
    for index, batch in enumerate(batches, 1):
        print(f"[scan] batch {index}/{len(batches)}: {len(batch)} workspaces", file=sys.stderr)
        results.append(run_scan(api, batch, poll_interval, sleep, scan_timeout))
    return results


def list_apps(api: PowerBiAdminApi) -> list[dict[str, Any]]:
    apps: list[dict[str, Any]] = []
    skip = 0
    page = 5000
    while True:
        params = {"$top": str(page)}
        if skip:
            params["$skip"] = str(skip)
        payload = api.get("admin/apps", params)
        value = payload.get("value") if isinstance(payload, dict) else None
        if not isinstance(value, list) or not value:
            break
        apps.extend(item for item in value if isinstance(item, dict))
        if len(value) < page:
            break
        skip += page
    return apps


def fetch_app_users(
    api: PowerBiAdminApi, apps: list[dict[str, Any]], limit: int, workspace_ids: set[str] | None = None
) -> dict[str, Any]:
    requested = workspace_ids or set()
    ordered = sorted(apps, key=lambda app: app.get("workspaceId") not in requested)
    users: dict[str, Any] = {}
    for index, app in enumerate(ordered):
        app_id = app.get("id")
        if not isinstance(app_id, str):
            continue
        if index >= limit:
            users[app_id] = {"status": "skipped_rate_limit"}
            continue
        try:
            payload = api.get(f"admin/apps/{app_id}/users")
        except ApiError as exc:
            users[app_id] = {"status": f"error_{exc.status or 'network'}"}
            continue
        value = payload.get("value") if isinstance(payload, dict) else None
        users[app_id] = (
            {"status": "listed", "value": value} if isinstance(value, list) else {"status": "invalid_response"}
        )
    return users


def normalize_dax(expression: str) -> dict[str, Any]:
    tokens = [m.group(0) for m in _DAX_TOKEN.finditer(expression)]
    pattern_parts: list[str] = []
    shape_parts: list[str] = []
    functions: list[str] = []
    for index, token in enumerate(tokens):
        head = token[0]
        if head == "'":
            pattern_parts.append(token)
            shape_parts.append("'<t>'")
        elif head == "[":
            pattern_parts.append(token)
            shape_parts.append("[<c>]")
        elif head == '"':
            pattern_parts.append("<s>")
            shape_parts.append("<s>")
        elif head.isdigit():
            pattern_parts.append("<n>")
            shape_parts.append("<n>")
        elif head.isalpha() or head == "_":
            name = token.upper()
            if _next_significant(tokens, index) == "(":
                functions.append(name)
            pattern_parts.append(name)
            shape_parts.append(name)
        elif token.isspace():
            continue
        else:
            pattern_parts.append(token)
            shape_parts.append(token)
    pattern = _tidy_dax(_join_dax(pattern_parts))
    shape = _tidy_dax(_join_dax(shape_parts))
    distinct_functions = sorted(set(functions))
    return {
        "pattern": pattern,
        "shape": shape,
        "functions": distinct_functions,
        "dynamic": any(name in DYNAMIC_FUNCTIONS for name in distinct_functions),
    }


def _next_significant(tokens: list[str], index: int) -> str | None:
    for token in tokens[index + 1 :]:
        if not token.isspace():
            return token
    return None


def _join_dax(parts: list[str]) -> str:
    out: list[str] = []
    for part in parts:
        previous = out[-1] if out else ""
        glue_operator = (
            len(part) == 1 and len(previous) == 1 and part in _OPERATOR_CHARS and previous in _OPERATOR_CHARS
        )
        glue_column = part.startswith("[") and previous.startswith("'")
        glue_call = part == "(" and (previous[:1].isalpha() or previous[:1] == "_")
        if previous and (glue_operator or glue_column or glue_call):
            out[-1] += part
        else:
            out.append(part)
    return " ".join(out)


def _tidy_dax(text: str) -> str:
    text = _SPACE_BEFORE_CLOSE.sub(r"\1", text)
    text = _SPACE_AFTER_OPEN.sub(r"\1", text)
    text = _DAX_LITERAL_LIST.sub(r"{\1, ...}", text)
    return text


def pattern_id(pattern: str) -> str:
    return "p-" + hashlib.sha256(pattern.encode()).hexdigest()[:10]


def scrub_connection_secrets(value: str) -> str:
    value = _CONNECTION_SECRET.sub(r"\1=<redacted>", value)
    return _URL_QUERY.sub("?<redacted>", value)


def _m_escape(match: re.Match[str]) -> str:
    decoded = []
    for part in match.group(1).split(","):
        name = part.strip()
        if name in _M_NAMED_ESCAPES:
            decoded.append(_M_NAMED_ESCAPES[name])
        elif _M_HEX_ESCAPE.fullmatch(name) and int(name, 16) <= 0x10FFFF:
            decoded.append(chr(int(name, 16)))
        else:
            return match.group(0)
    return "".join(decoded)


def _unquote_m(literal: str) -> str:
    body = literal[2:-1] if literal.startswith("#") else literal[1:-1]
    return _M_ESCAPE.sub(_m_escape, body.replace('""', '"'))


def parameter_values(shared: dict[str, str]) -> dict[str, str]:
    values: dict[str, str] = {}
    for name, expression in shared.items():
        tokens = _m_tokens(expression[:2000])
        if len(tokens) >= 2 and tokens[0].startswith('"') and tokens[1] == "meta":
            values[name] = _unquote_m(tokens[0])
    return values


def _m_identifier(token: str) -> str:
    return _unquote_m(token) if token.startswith('#"') else token


def _m_text(token: str, params: dict[str, str]) -> str | None:
    if token.startswith('"'):
        return _unquote_m(token)
    return params.get(_m_identifier(token))


def _m_tokens(expression: str) -> list[str]:
    return [
        m.group(0)
        for m in _M_TOKEN.finditer(expression)
        if not m.group(0).isspace() and not m.group(0).startswith(("/*", "//"))
    ]


def _is_m_string(token: str) -> bool:
    return token.startswith(('"', '#"'))


def _call_arguments(tokens: list[str], open_index: int) -> tuple[list[list[str]], int]:
    arguments: list[list[str]] = [[]]
    depth = 0
    for index in range(open_index, len(tokens)):
        token = tokens[index]
        if token in ("(", "[", "{"):
            depth += 1
            if depth == 1:
                continue
        elif token in (")", "]", "}"):
            depth -= 1
            if depth == 0:
                return arguments, index
        elif token == "," and depth == 1:
            arguments.append([])
            continue
        arguments[-1].append(token)
    return arguments, len(tokens)


def _source_calls(tokens: list[str], params: dict[str, str]) -> list[dict[str, Any]]:
    calls: list[dict[str, Any]] = []
    for index, token in enumerate(tokens[:-1]):
        if token[0] == '"' or token[0] == "#" or "." not in token or tokens[index + 1] != "(":
            continue
        vendor, _, verb = token.rpartition(".")
        if verb not in _M_SOURCE_VERBS or not vendor[:1].isupper():
            continue
        arguments, _ = _call_arguments(tokens, index + 1)
        values = [_m_text(argument[0], params) if argument else None for argument in arguments]
        texts = [scrub_connection_secrets(value) if value is not None else None for value in values]
        second = texts[1] if len(texts) > 1 else None
        has_warehouse = token in _WAREHOUSE_SECOND_ARGUMENT
        calls.append(
            {
                "connector": token,
                "server": texts[0] if texts else None,
                "warehouse": second if has_warehouse else None,
                "database": None if has_warehouse else second,
                "schema": None,
                "item": None,
                "native_query_tables": [],
                "via_shared_expression": None,
            }
        )
    return calls


def _navigation_steps(tokens: list[str], params: dict[str, str]) -> dict[str, Any]:
    navigation: dict[str, Any] = {"items": [], "names": []}
    for index, token in enumerate(tokens[:-1]):
        if token != "{" or tokens[index + 1] != "[":
            continue
        fields: dict[str, str] = {}
        cursor = index + 2
        while cursor + 2 < len(tokens) and tokens[cursor] != "]":
            name, equals, value = tokens[cursor], tokens[cursor + 1], tokens[cursor + 2]
            text = _m_text(value, params) if equals == "=" else None
            if text is not None:
                fields[name] = text
            cursor += 1
        kind = fields.get("Kind")
        step_name = fields.get("Name")
        if kind == "Database" and step_name:
            navigation.setdefault("Database", step_name)
        elif kind == "Schema" and step_name:
            navigation.setdefault("Schema", step_name)
        elif kind in ("Table", "View") and step_name:
            navigation["items"].append((navigation.get("Schema"), step_name))
        elif fields.get("Item"):
            navigation["items"].append((fields.get("Schema") or navigation.get("Schema"), fields["Item"]))
        elif fields.get("Schema"):
            navigation.setdefault("Schema", fields["Schema"])
        elif step_name and kind is None:
            navigation["names"].append(step_name)
    return navigation


def _native_query_tables(tokens: list[str]) -> list[str]:
    tables: list[str] = []
    for index, token in enumerate(tokens[:-1]):
        if token != "Value.NativeQuery" or tokens[index + 1] != "(":
            continue
        arguments, _ = _call_arguments(tokens, index + 1)
        if len(arguments) > 1 and arguments[1] and _is_m_string(arguments[1][0]):
            tables.extend(_SQL_TABLE_REF.findall(_unquote_m(arguments[1][0])))
    return tables


def _step_references(tokens: list[str], shared: dict[str, str]) -> list[str]:
    names: list[str] = []
    for index, token in enumerate(tokens):
        name = _m_identifier(token)
        if name in shared and index > 0 and tokens[index - 1] == "=":
            names.append(name)
    return names


def recover_sources(
    expression: str,
    shared: dict[str, str] | None = None,
    params: dict[str, str] | None = None,
    _depth: int = 0,
) -> list[dict[str, Any]]:
    shared = shared or {}
    if params is None:
        params = parameter_values(shared)
    tokens = _m_tokens(expression)
    sources = _source_calls(tokens, params)
    navigation = _navigation_steps(tokens, params)
    native_tables = _native_query_tables(tokens)
    if sources:
        return _attach_navigation(sources, navigation, native_tables)
    if _depth >= MAX_SHARED_EXPRESSION_DEPTH:
        return []
    for name in _step_references(tokens, shared):
        inherited = [
            dict(source, via_shared_expression=name)
            for source in recover_sources(shared[name], shared, params, _depth + 1)
        ]
        if inherited:
            return _attach_navigation(inherited, navigation, native_tables)
    return []


def _attach_navigation(
    sources: list[dict[str, Any]], navigation: dict[str, Any], native_tables: list[str]
) -> list[dict[str, Any]]:
    target = sources.pop()
    if target["database"] is None:
        target["database"] = navigation.get("Database")
    if target["database"] is None and target["connector"] in _WAREHOUSE_SECOND_ARGUMENT and navigation["names"]:
        target["database"] = navigation["names"][0]
    items: list[tuple[str | None, str]] = navigation["items"] or (
        [] if target["item"] else [(navigation.get("Schema"), "")]
    )
    merged_native = sorted(set(target["native_query_tables"]) | set(native_tables))
    for schema, item in items:
        expanded = dict(target)
        expanded["schema"] = schema or target["schema"]
        expanded["item"] = item or target["item"]
        expanded["native_query_tables"] = merged_native
        sources.append(expanded)
    if not items:
        target["native_query_tables"] = merged_native
        sources.append(target)
    return sources


def source_table_names(source: dict[str, Any]) -> list[str]:
    names: list[str] = []
    if source.get("item"):
        schema = source.get("schema")
        names.append(f"{schema}.{source['item']}" if schema else str(source["item"]))
    names.extend(source.get("native_query_tables") or [])
    return names


def source_table_name(source: dict[str, Any]) -> str | None:
    names = source_table_names(source)
    return ", ".join(names) if names else None


class Redactor:
    def __init__(self, enabled: bool, key: bytes | None = None) -> None:
        self.enabled = enabled
        self.key = key or secrets.token_bytes(32)

    def principal(self, value: Any) -> Any:
        if not self.enabled or not isinstance(value, str) or not value:
            return value
        digest = hmac.new(self.key, value.strip().lower().encode(), hashlib.sha256).hexdigest()[:16]
        return f"h:{digest}"

    def expression(self, value: Any) -> Any:
        if not self.enabled or not isinstance(value, str):
            return value
        return _EMAIL.sub("<email>", value)


def _user_entry(raw: dict[str, Any], redactor: Redactor) -> dict[str, Any]:
    access = next((raw[key] for key in raw if key.endswith("AccessRight")), None)
    identifier = raw.get("identifier")
    return {
        "principal": redactor.principal(raw.get("emailAddress") or identifier or raw.get("displayName")),
        "display_name": redactor.principal(raw.get("displayName")),
        "principal_type": raw.get("principalType"),
        "graph_id": raw.get("graphId"),
        "access_right": access,
    }


def _datasource_entry(instance: dict[str, Any]) -> dict[str, Any]:
    raw_details = instance.get("connectionDetails")
    details: dict[str, Any] = raw_details if isinstance(raw_details, dict) else {}
    return {
        "datasource_id": instance.get("datasourceId"),
        "type": instance.get("datasourceType"),
        "server": details.get("server"),
        "database": details.get("database"),
        "url": details.get("url"),
        "path": details.get("path"),
        "kind": details.get("kind"),
        "gateway_id": instance.get("gatewayId"),
    }


def build_inventory(
    scan_results: list[dict[str, Any]],
    apps: list[dict[str, Any]],
    app_users: dict[str, Any],
    redact: bool,
    source: str,
    api_calls: dict[str, int] | None = None,
) -> dict[str, Any]:
    redactor = Redactor(redact)
    instances: dict[str, dict[str, Any]] = {}
    requested: set[str] = set()
    for result in scan_results:
        requested.update(result.get("_requested_workspaces") or [])
        for key in ("datasourceInstances", "misconfiguredDatasourceInstances"):
            for instance in result.get(key) or []:
                if isinstance(instance, dict) and isinstance(instance.get("datasourceId"), str):
                    instances[instance["datasourceId"]] = instance
    raw_workspaces = [ws for result in scan_results for ws in (result.get("workspaces") or []) if isinstance(ws, dict)]
    reports_by_dataset: dict[str, list[dict[str, Any]]] = {}
    for ws in raw_workspaces:
        for report in ws.get("reports") or []:
            if isinstance(report, dict) and isinstance(report.get("datasetId"), str):
                reports_by_dataset.setdefault(report["datasetId"], []).append(
                    {
                        "id": report.get("id"),
                        "name": report.get("name"),
                        "workspace_id": ws.get("id"),
                        "app_id": report.get("appId"),
                        "report_type": report.get("reportType"),
                    }
                )
    apps_by_id = {app["id"]: app for app in apps if isinstance(app.get("id"), str)}
    patterns: dict[str, dict[str, Any]] = {}
    shapes: dict[str, dict[str, Any]] = {}
    workspaces_out: list[dict[str, Any]] = []
    totals: Counter[str] = Counter()
    table_statuses: Counter[str] = Counter()
    resolved_tables: set[str] = set()
    schema_errors: Counter[str] = Counter()
    for ws in raw_workspaces:
        datasets_out: list[dict[str, Any]] = []
        for dataset in ws.get("datasets") or []:
            if not isinstance(dataset, dict):
                continue
            totals["datasets"] += 1
            dataset_id = dataset.get("id")
            shared = {
                e["name"]: e["expression"]
                for e in dataset.get("expressions") or []
                if isinstance(e, dict) and isinstance(e.get("name"), str) and isinstance(e.get("expression"), str)
            }
            params = parameter_values(shared)
            tables_out = []
            for table in dataset.get("tables") or []:
                if not isinstance(table, dict):
                    continue
                table_sources: list[dict[str, Any]] = []
                expressions = [
                    src["expression"]
                    for src in table.get("source") or []
                    if isinstance(src, dict) and isinstance(src.get("expression"), str)
                ]
                for expression in expressions:
                    table_sources.extend(recover_sources(expression, shared, params))
                names = sorted({name for s in table_sources for name in source_table_names(s)})
                resolved_tables.update(names)
                if names:
                    status = "resolved"
                elif table_sources:
                    status = "connector_without_table"
                elif expressions:
                    status = "no_connector"
                else:
                    status = "no_expression"
                table_statuses[status] += 1
                tables_out.append(
                    {
                        "name": table.get("name"),
                        "is_hidden": table.get("isHidden"),
                        "source_status": status,
                        "source_tables": names,
                        "sources": table_sources,
                    }
                )
            roles_out = []
            for role in dataset.get("roles") or []:
                if not isinstance(role, dict):
                    continue
                totals["roles"] += 1
                members_out = []
                for member in role.get("members") or []:
                    if not isinstance(member, dict):
                        continue
                    totals["members"] += 1
                    totals[f"members_{str(member.get('memberType', 'unknown')).lower()}"] += 1
                    members_out.append(
                        {
                            "name": redactor.principal(member.get("memberName")),
                            "id": member.get("memberId"),
                            "type": member.get("memberType"),
                            "identity_provider": member.get("identityProvider"),
                        }
                    )
                filters_out = []
                for permission in role.get("tablePermissions") or []:
                    if not isinstance(permission, dict) or not isinstance(permission.get("filterExpression"), str):
                        continue
                    totals["filters"] += 1
                    normalized = normalize_dax(permission["filterExpression"])
                    pid = pattern_id(normalized["pattern"])
                    use = {
                        "workspace_id": ws.get("id"),
                        "dataset_id": dataset_id,
                        "dataset_name": dataset.get("name"),
                        "role": role.get("name"),
                        "table": permission.get("name"),
                    }
                    entry = patterns.setdefault(
                        normalized["pattern"],
                        {
                            "pattern_id": pid,
                            "pattern": normalized["pattern"],
                            "shape": normalized["shape"],
                            "dynamic": normalized["dynamic"],
                            "functions": normalized["functions"],
                            "count": 0,
                            "uses": [],
                        },
                    )
                    entry["count"] += 1
                    entry["uses"].append(use)
                    shape_entry = shapes.setdefault(
                        normalized["shape"], {"shape": normalized["shape"], "count": 0, "pattern_ids": set()}
                    )
                    shape_entry["count"] += 1
                    shape_entry["pattern_ids"].add(pid)
                    filters_out.append(
                        {
                            "table": permission.get("name"),
                            "expression": redactor.expression(permission["filterExpression"]),
                            "pattern_id": pid,
                            "dynamic": normalized["dynamic"],
                        }
                    )
                roles_out.append(
                    {
                        "name": role.get("name"),
                        "model_permission": role.get("modelPermission"),
                        "members": members_out,
                        "table_filters": filters_out,
                    }
                )
            if roles_out:
                totals["datasets_with_rls"] += 1
            schema_error = dataset.get("schemaRetrievalError")
            if isinstance(schema_error, str) and schema_error:
                schema_errors[schema_error] += 1
            elif not dataset.get("tables"):
                schema_errors[
                    "no tables returned (not refreshed since the setting was enabled, or schema setting off)"
                ] += 1
            dataset_reports = reports_by_dataset.get(dataset_id, []) if isinstance(dataset_id, str) else []
            app_ids = sorted({r["app_id"] for r in dataset_reports if isinstance(r.get("app_id"), str)})
            datasources = [
                _datasource_entry(instances[u["datasourceInstanceId"]])
                for u in dataset.get("datasourceUsages") or []
                if isinstance(u, dict) and u.get("datasourceInstanceId") in instances
            ]
            datasets_out.append(
                {
                    "id": dataset_id,
                    "name": dataset.get("name"),
                    "configured_by": redactor.principal(dataset.get("configuredBy")),
                    "storage_mode": dataset.get("targetStorageMode"),
                    "content_provider_type": dataset.get("ContentProviderType"),
                    "schema_retrieval_error": schema_error,
                    "reports": dataset_reports,
                    "apps": [{"id": a, "name": apps_by_id.get(a, {}).get("name")} for a in app_ids],
                    "datasources": datasources,
                    "tables": tables_out,
                    "roles": roles_out,
                    "users": [_user_entry(u, redactor) for u in dataset.get("users") or [] if isinstance(u, dict)],
                }
            )
        workspaces_out.append(
            {
                "id": ws.get("id"),
                "name": ws.get("name"),
                "type": ws.get("type"),
                "state": ws.get("state"),
                "capacity_id": ws.get("capacityId"),
                "users": [_user_entry(u, redactor) for u in ws.get("users") or [] if isinstance(u, dict)],
                "reports": [
                    {
                        "id": r.get("id"),
                        "name": r.get("name"),
                        "dataset_id": r.get("datasetId"),
                        "dataset_workspace_id": r.get("datasetWorkspaceId"),
                        "app_id": r.get("appId"),
                        "report_type": r.get("reportType"),
                        "users": [_user_entry(u, redactor) for u in r.get("users") or [] if isinstance(u, dict)],
                    }
                    for r in ws.get("reports") or []
                    if isinstance(r, dict)
                ],
                "datasets": datasets_out,
            }
        )
    apps_out = []
    for app in apps:
        app_id = app.get("id")
        state = (
            app_users.get(app_id, {"status": "not_fetched"}) if isinstance(app_id, str) else {"status": "not_fetched"}
        )
        apps_out.append(
            {
                "id": app_id,
                "name": app.get("name"),
                "workspace_id": app.get("workspaceId"),
                "published_by": redactor.principal(app.get("publishedBy")),
                "last_update": app.get("lastUpdate"),
                "app_audiences": AUDIENCES_NOT_EXPOSED,
                "users_status": state.get("status"),
                "users": [_user_entry(u, redactor) for u in state.get("value") or [] if isinstance(u, dict)],
            }
        )
    pattern_list = sorted(patterns.values(), key=lambda p: (-p["count"], p["pattern"]))
    shape_list = [
        {"shape": s["shape"], "count": s["count"], "pattern_ids": sorted(s["pattern_ids"])}
        for s in sorted(shapes.values(), key=lambda s: (-s["count"], s["shape"]))
    ]
    return {
        "generated_at": _utcnow(),
        "read_only": True,
        "redacted": redact,
        "source": source,
        "scope": {
            "workspaces_requested": len(requested),
            "workspaces_scanned": len(raw_workspaces),
            "scan_batches": len(scan_results),
        },
        "capabilities": {
            "rls_roles": "scanner_api",
            "rls_members": "scanner_api",
            "rls_filters": "scanner_api_dataset_expressions",
            "source_tables": "best_effort_from_mashup_expressions",
            "app_users": "admin_apps_users",
            "app_audiences": AUDIENCES_NOT_EXPOSED,
        },
        "summary": {
            "datasets": totals["datasets"],
            "datasets_with_rls": totals["datasets_with_rls"],
            "roles": totals["roles"],
            "members": totals["members"],
            "members_users": totals["members_user"],
            "members_groups": totals["members_group"],
            "filters": totals["filters"],
            "distinct_patterns": len(pattern_list),
            "distinct_shapes": len(shape_list),
            "dynamic_patterns": sum(1 for p in pattern_list if p["dynamic"]),
            "resolved_source_tables": len(resolved_tables),
            "unresolved_tables": table_statuses["connector_without_table"],
            "tables_by_source_status": dict(table_statuses),
            "apps": len(apps_out),
            "apps_with_users_listed": sum(1 for a in apps_out if a["users_status"] == "listed"),
            "datasets_without_schema": dict(schema_errors),
        },
        "filter_patterns": pattern_list,
        "filter_shapes": shape_list,
        "workspaces": workspaces_out,
        "apps": apps_out,
        "api_calls": dict(api_calls or {}),
    }


def render_text(inventory: dict[str, Any], limit: int = 25) -> str:
    s = inventory["summary"]
    scope = inventory["scope"]
    lines = [
        (
            f"Power BI access inventory (read-only) — generated {inventory['generated_at']}, "
            f"source {inventory['source']}, redacted {'yes' if inventory['redacted'] else 'no'}"
        ),
        (
            f"Scope: {scope['workspaces_requested']} workspaces requested, {scope['workspaces_scanned']} scanned "
            f"in {scope['scan_batches']} scan batch(es)"
        ),
        (
            f"Datasets: {s['datasets']} total, {s['datasets_with_rls']} with RLS roles, "
            f"{sum(s['datasets_without_schema'].values())} without schema metadata"
        ),
        f"Roles: {s['roles']} roles, {s['members']} members ({s['members_users']} users, {s['members_groups']} groups)",
        "",
        (
            f"FILTER PATTERNS: {s['distinct_patterns']} distinct (table/column names kept), "
            f"{s['distinct_shapes']} shapes (names abstracted), {s['dynamic_patterns']} dynamic, "
            f"over {s['filters']} filter expressions"
        ),
    ]
    for index, pattern in enumerate(inventory["filter_patterns"][:limit], 1):
        kind = "dynamic" if pattern["dynamic"] else "static"
        uses = sorted({f"{u['dataset_name']}/{u['role']}" for u in pattern["uses"]})
        shown = ", ".join(uses[:4]) + (f" (+{len(uses) - 4} more)" if len(uses) > 4 else "")
        lines.append(f"  {index:>2}. x{pattern['count']:<3} {kind:<7} {pattern['pattern']}")
        lines.append(f"      used by: {shown}")
    if len(inventory["filter_patterns"]) > limit:
        lines.append(f"  ... {len(inventory['filter_patterns']) - limit} more in the JSON")
    lines += [
        "",
        (
            f"SOURCE TABLES: {s['resolved_source_tables']} distinct warehouse tables recovered from M expressions, "
            f"{s['unresolved_tables']} model tables with a connector but no table name (see tables[].sources in the JSON)"
        ),
        "  model tables by source status: "
        + ", ".join(f"{k}={v}" for k, v in sorted(s["tables_by_source_status"].items())),
        "",
        (
            f"APPS: {s['apps']} apps, users listed for {s['apps_with_users_listed']}; "
            f"app audiences: {AUDIENCES_NOT_EXPOSED} (no Power BI or Fabric REST endpoint lists an app's audiences; "
            "the app's users with access rights are the closest substitute)"
        ),
    ]
    for app in inventory["apps"][:limit]:
        lines.append(f"  - {app['name']} ({app['id']}): users {app['users_status']}, {len(app['users'])} principals")
    if s["datasets_without_schema"]:
        lines.append("")
        lines.append("DATASETS WITHOUT SCHEMA METADATA (roles may still be present, tables and filters are not):")
        for reason, count in sorted(s["datasets_without_schema"].items(), key=lambda kv: -kv[1]):
            lines.append(f"  - {count}: {reason}")
    if inventory["api_calls"]:
        lines.append("")
        lines.append("API calls: " + ", ".join(f"{k}={v}" for k, v in sorted(inventory["api_calls"].items())))
    return "\n".join(lines)


def parse_workspaces(value: str) -> list[str] | None:
    if value.strip().lower() == "all":
        return None
    ids = [part.strip() for part in value.split(",") if part.strip()]
    if not ids:
        _die("--workspaces needs 'all' or a comma-separated list of workspace ids")
    return ids


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument(
        "--workspaces",
        default="all",
        help="'all' (every active non-personal workspace) or comma-separated workspace ids",
    )
    parser.add_argument(
        "--include-personal", action="store_true", help="with --workspaces all, include personal workspaces"
    )
    parser.add_argument("--json", dest="json_out", help="write the full inventory as JSON to this path")
    parser.add_argument(
        "--raw-out",
        help="also save the unredacted raw API payloads here, for --from-raw re-analysis (keep with the client)",
    )
    parser.add_argument("--from-raw", help="rebuild the inventory from a --raw-out file instead of calling the API")
    redact = parser.add_mutually_exclusive_group()
    redact.add_argument(
        "--redact",
        dest="redact",
        action="store_true",
        default=True,
        help="hash user emails and group names, keep object ids (default)",
    )
    redact.add_argument(
        "--no-redact",
        dest="redact",
        action="store_false",
        help="keep principals in clear text; for a bundle that stays with the client",
    )
    parser.add_argument(
        "--batch-size", type=int, default=SCAN_BATCH_MAX, help=f"workspaces per scan call (max {SCAN_BATCH_MAX})"
    )
    parser.add_argument(
        "--poll-interval",
        type=float,
        default=20.0,
        help="seconds between scanStatus polls (Microsoft recommends 30-60)",
    )
    parser.add_argument(
        "--scan-timeout",
        type=float,
        default=SCAN_TIMEOUT_SECONDS,
        help="seconds to wait for one scan batch before giving up",
    )
    parser.add_argument(
        "--app-users-limit",
        type=int,
        default=APP_USERS_DEFAULT_LIMIT,
        help=f"apps whose users to list per run ({APP_CALLS_PER_HOUR}/hour API cap)",
    )
    parser.add_argument("--skip-apps", action="store_true", help="do not list apps or app users")
    parser.add_argument(
        "--authority", default=DEFAULT_AUTHORITY, help="Entra token authority (sovereign clouds differ)"
    )
    parser.add_argument("--api-base", default=DEFAULT_API_BASE, help="Power BI REST base (sovereign clouds differ)")
    parser.add_argument("--quiet", action="store_true", help="print only the summary line count, not the text report")
    return parser


def write_private(path: Path, text: str) -> None:
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "w") as handle:
        handle.write(text)


def load_raw(path: str) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, Any]]:
    try:
        raw = json.loads(Path(path).read_text())
    except (OSError, ValueError) as exc:
        _die(f"--from-raw: cannot read {path}: {exc}")
    if not isinstance(raw, dict) or not isinstance(raw.get("scan_results"), list):
        _die("--from-raw: expected an object with scan_results, apps and app_users as written by --raw-out")
    scan_results: list[dict[str, Any]] = raw["scan_results"]
    apps: list[dict[str, Any]] = raw["apps"] if isinstance(raw.get("apps"), list) else []
    app_users: dict[str, Any] = raw["app_users"] if isinstance(raw.get("app_users"), dict) else {}
    return scan_results, apps, app_users


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if not (args.poll_interval > 0 and args.scan_timeout > 0 and math.isfinite(args.poll_interval + args.scan_timeout)):
        _die("--poll-interval and --scan-timeout must be positive, finite seconds")
    api_calls: dict[str, int] = {}
    if args.from_raw:
        scan_results, apps, app_users = load_raw(args.from_raw)
        source = "replay"
    else:
        authority = check_https(args.authority, "--authority")
        api_base = check_https(args.api_base, "--api-base")
        interactive = sys.stdin.isatty()
        tenant, client_id, secret = read_credentials(
            dict(os.environ),
            input if interactive else _no_tty_prompt,
            getpass.getpass if interactive else _no_tty_prompt,
        )
        token = acquire_token(authority, tenant, client_id, secret)
        del secret
        api = PowerBiAdminApi(api_base, token)
        try:
            ids = parse_workspaces(args.workspaces)
            if ids is None:
                ids = list_workspace_ids(api, args.include_personal)
                print(f"[scope] {len(ids)} workspaces in the tenant", file=sys.stderr)
            scan_results = scan_workspaces(
                api, ids, args.batch_size, args.poll_interval, scan_timeout=args.scan_timeout
            )
            apps = [] if args.skip_apps else list_apps(api)
            app_users = {} if args.skip_apps else fetch_app_users(api, apps, args.app_users_limit, set(ids))
        except ApiError as exc:
            _die(str(exc))
        api_calls = dict(api.calls)
        source = "live"
        if args.raw_out:
            write_private(
                Path(args.raw_out),
                json.dumps(
                    {"fetched_at": _utcnow(), "scan_results": scan_results, "apps": apps, "app_users": app_users},
                    indent=2,
                ),
            )
            print(f"[raw] unredacted payloads written to {args.raw_out}", file=sys.stderr)
    inventory = build_inventory(scan_results, apps, app_users, args.redact, source, api_calls)
    if args.json_out:
        write_private(Path(args.json_out), json.dumps(inventory, indent=2))
    if not args.quiet:
        print(render_text(inventory))
    else:
        print(json.dumps(inventory["summary"]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
