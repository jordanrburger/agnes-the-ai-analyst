from __future__ import annotations

import re
from typing import Any

_CONNECTION_SECRET = re.compile(
    r"(?i)\b(pwd|password|passwd|secret|token|sas|sig|signature|apikey|api_key|accesskey|access_key|key)\s*+=\s*+[^;&\s\"]*+"
)
_URL_QUERY = re.compile(r"\?[^\s\"]*+")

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
