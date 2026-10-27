from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote, urlencode

from src.chat_channels.capabilities import channel_capability_allowed

SQL_MAX_CHARS = 100_000
IDENTIFIER_MAX_CHARS = 400
QUERY_TEXT_MAX_CHARS = 2000
QUERY_ROWS_MAX = 1000
SAMPLE_ROWS_MAX = 100
SEARCH_RESULTS_MAX = 50
FILE_LIST_LIMIT_MAX = 200
PREVIEW_CHARS_MAX = 20_000


class ToolArgumentError(ValueError):
    pass


@dataclass(frozen=True)
class ChannelRequest:
    method: str
    path: str
    body: dict[str, Any] | None = None


@dataclass(frozen=True)
class ChannelTool:
    name: str
    description: str
    input_schema: dict[str, Any]
    build: Callable[[dict[str, Any]], ChannelRequest]


def _string(arguments: dict[str, Any], key: str, *, required: bool, limit: int) -> str | None:
    value = arguments.get(key)
    if value is None:
        if required:
            raise ToolArgumentError(f"{key} is required")
        return None
    if not isinstance(value, str) or not value.strip():
        raise ToolArgumentError(f"{key} must be a non-empty string")
    if len(value) > limit:
        raise ToolArgumentError(f"{key} is longer than {limit} characters")
    if any(ord(ch) < 32 and ch not in "\n\t\r" for ch in value):
        raise ToolArgumentError(f"{key} contains control characters")
    return value


def _segment(arguments: dict[str, Any], key: str) -> str:
    value = _string(arguments, key, required=True, limit=IDENTIFIER_MAX_CHARS)
    assert value is not None
    if "/" in value or "\\" in value or value in (".", "..") or "\n" in value:
        raise ToolArgumentError(f"{key} is not a valid identifier")
    return quote(value, safe="")


def _integer(arguments: dict[str, Any], key: str, *, default: int, maximum: int) -> int:
    value = arguments.get(key)
    if value is None:
        return default
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ToolArgumentError(f"{key} must be a positive integer")
    return min(value, maximum)


def _offset(arguments: dict[str, Any], key: str) -> int | None:
    value = arguments.get(key)
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ToolArgumentError(f"{key} must be a non-negative integer")
    return value


def _optional_limit(arguments: dict[str, Any], key: str, maximum: int) -> int | None:
    if arguments.get(key) is None:
        return None
    return _integer(arguments, key, default=maximum, maximum=maximum)


def _paged(path: str, params: dict[str, Any]) -> str:
    present = {key: value for key, value in params.items() if value is not None}
    return f"{path}?{urlencode(present)}" if present else path


def _reject_unknown(arguments: dict[str, Any], allowed: set[str]) -> None:
    unknown = sorted(set(arguments) - allowed)
    if unknown:
        raise ToolArgumentError("unknown argument: " + ", ".join(unknown))


def _build_query(arguments: dict[str, Any]) -> ChannelRequest:
    _reject_unknown(arguments, {"sql", "limit"})
    sql = _string(arguments, "sql", required=True, limit=SQL_MAX_CHARS)
    limit = _integer(arguments, "limit", default=QUERY_ROWS_MAX, maximum=QUERY_ROWS_MAX)
    return ChannelRequest("POST", "/api/query", {"sql": sql, "limit": limit})


def _build_catalog(arguments: dict[str, Any]) -> ChannelRequest:
    _reject_unknown(arguments, set())
    return ChannelRequest("GET", "/api/v2/catalog")


def _build_schema(arguments: dict[str, Any]) -> ChannelRequest:
    _reject_unknown(arguments, {"table"})
    return ChannelRequest("GET", f"/api/v2/schema/{_segment(arguments, 'table')}")


def _build_sample(arguments: dict[str, Any]) -> ChannelRequest:
    _reject_unknown(arguments, {"table", "rows"})
    rows = _integer(arguments, "rows", default=5, maximum=SAMPLE_ROWS_MAX)
    return ChannelRequest("GET", f"/api/v2/sample/{_segment(arguments, 'table')}?{urlencode({'n': rows})}")


def _build_metrics(arguments: dict[str, Any]) -> ChannelRequest:
    _reject_unknown(arguments, {"id"})
    metric_id = _string(arguments, "id", required=False, limit=IDENTIFIER_MAX_CHARS)
    if metric_id is None:
        return ChannelRequest("GET", "/api/metrics")
    parts = metric_id.split("/")
    if any(part in ("", ".", "..") or "\\" in part for part in parts):
        raise ToolArgumentError("id is not a valid metric id")
    return ChannelRequest("GET", "/api/metrics/" + "/".join(quote(part, safe="") for part in parts))


def _build_documentation(arguments: dict[str, Any]) -> ChannelRequest:
    _reject_unknown(arguments, {"slug"})
    if arguments.get("slug") is None:
        return ChannelRequest("GET", "/api/documentation")
    return ChannelRequest("GET", f"/api/documentation/{_segment(arguments, 'slug')}")


def _build_collections_list(arguments: dict[str, Any]) -> ChannelRequest:
    _reject_unknown(arguments, set())
    return ChannelRequest("GET", "/api/collections")


def _build_collections_search(arguments: dict[str, Any]) -> ChannelRequest:
    _reject_unknown(arguments, {"query", "limit", "collection_id", "path_prefix"})
    params: dict[str, Any] = {
        "q": _string(arguments, "query", required=True, limit=QUERY_TEXT_MAX_CHARS),
        "k": _integer(arguments, "limit", default=10, maximum=SEARCH_RESULTS_MAX),
    }
    corpus = _string(arguments, "collection_id", required=False, limit=IDENTIFIER_MAX_CHARS)
    if corpus is not None:
        params["corpus_id"] = corpus
    prefix = _string(arguments, "path_prefix", required=False, limit=IDENTIFIER_MAX_CHARS)
    if prefix is not None:
        params["path_prefix"] = prefix
    return ChannelRequest("GET", f"/api/collections/search?{urlencode(params)}")


def _build_collection_get(arguments: dict[str, Any]) -> ChannelRequest:
    _reject_unknown(arguments, {"collection_id"})
    return ChannelRequest("GET", f"/api/collections/{_segment(arguments, 'collection_id')}")


def _build_collection_files(arguments: dict[str, Any]) -> ChannelRequest:
    _reject_unknown(arguments, {"collection_id", "offset", "limit", "name_contains"})
    path = f"/api/collections/{_segment(arguments, 'collection_id')}/files"
    params = {
        "offset": _offset(arguments, "offset"),
        "limit": _optional_limit(arguments, "limit", FILE_LIST_LIMIT_MAX),
        "q": _string(arguments, "name_contains", required=False, limit=IDENTIFIER_MAX_CHARS),
    }
    return ChannelRequest("GET", _paged(path, params))


def _build_collection_file_preview(arguments: dict[str, Any]) -> ChannelRequest:
    _reject_unknown(arguments, {"collection_id", "file_id", "offset", "limit"})
    collection = _segment(arguments, "collection_id")
    file_id = _segment(arguments, "file_id")
    params = {
        "offset": _offset(arguments, "offset"),
        "limit": _optional_limit(arguments, "limit", PREVIEW_CHARS_MAX),
    }
    return ChannelRequest("GET", _paged(f"/api/collections/{collection}/files/{file_id}/preview", params))


def _schema(properties: dict[str, Any], required: list[str] | None = None) -> dict[str, Any]:
    return {
        "type": "object",
        "properties": properties,
        "required": required or [],
        "additionalProperties": False,
    }


_TEXT = {"type": "string"}
_TABLE = {"type": "string", "description": "Table id as listed by the catalog tool."}

CHANNEL_TOOLS: tuple[ChannelTool, ...] = (
    ChannelTool(
        "query",
        "Run one read-only SQL query over the tables this channel may read. Returns columns and rows.",
        _schema(
            {
                "sql": {"type": "string", "description": "One SELECT statement."},
                "limit": {"type": "integer", "minimum": 1, "maximum": QUERY_ROWS_MAX},
            },
            ["sql"],
        ),
        _build_query,
    ),
    ChannelTool("catalog", "List the tables this channel may read.", _schema({}), _build_catalog),
    ChannelTool(
        "schema", "Show the columns and types of one table.", _schema({"table": _TABLE}, ["table"]), _build_schema
    ),
    ChannelTool(
        "sample",
        "Show a few real rows of one table.",
        _schema(
            {"table": _TABLE, "rows": {"type": "integer", "minimum": 1, "maximum": SAMPLE_ROWS_MAX}},
            ["table"],
        ),
        _build_sample,
    ),
    ChannelTool(
        "metrics",
        "List the business metric definitions, or read one by id (for example revenue/mrr).",
        _schema({"id": _TEXT}),
        _build_metrics,
    ),
    ChannelTool(
        "documentation",
        "List the user documentation pages, or read one by slug.",
        _schema({"slug": _TEXT}),
        _build_documentation,
    ),
    ChannelTool(
        "collections_list", "List the collections this channel may read.", _schema({}), _build_collections_list
    ),
    ChannelTool(
        "collections_search",
        "Search the text of the collections this channel may read.",
        _schema(
            {
                "query": _TEXT,
                "limit": {"type": "integer", "minimum": 1, "maximum": SEARCH_RESULTS_MAX},
                "collection_id": _TEXT,
                "path_prefix": _TEXT,
            },
            ["query"],
        ),
        _build_collections_search,
    ),
    ChannelTool(
        "collection_get",
        "Show one collection.",
        _schema({"collection_id": _TEXT}, ["collection_id"]),
        _build_collection_get,
    ),
    ChannelTool(
        "collection_files",
        "List the files of one collection, a page at a time.",
        _schema(
            {
                "collection_id": _TEXT,
                "offset": {"type": "integer", "minimum": 0},
                "limit": {"type": "integer", "minimum": 1, "maximum": FILE_LIST_LIMIT_MAX},
                "name_contains": _TEXT,
            },
            ["collection_id"],
        ),
        _build_collection_files,
    ),
    ChannelTool(
        "collection_file_preview",
        "Read the text preview of one file of a collection. Continue with offset set to next_offset until it is null.",
        _schema(
            {
                "collection_id": _TEXT,
                "file_id": _TEXT,
                "offset": {"type": "integer", "minimum": 0},
                "limit": {"type": "integer", "minimum": 1, "maximum": PREVIEW_CHARS_MAX},
            },
            ["collection_id", "file_id"],
        ),
        _build_collection_file_preview,
    ),
)


def _build_context(arguments: dict[str, Any]) -> ChannelRequest:
    _reject_unknown(arguments, set())
    return ChannelRequest("GET", "/api/v1/channel-seat/context")


def _build_context_read(arguments: dict[str, Any]) -> ChannelRequest:
    _reject_unknown(arguments, {"contribution_id", "item"})
    path = f"/api/v1/channel-seat/context/{_segment(arguments, 'contribution_id')}"
    item = _string(arguments, "item", required=False, limit=300)
    if item:
        path += "?" + urlencode({"item": item})
    return ChannelRequest("GET", path)


def _build_contributed_tool(arguments: dict[str, Any]) -> ChannelRequest:
    _reject_unknown(arguments, {"contribution_id", "tool", "arguments"})
    contribution = _segment(arguments, "contribution_id")
    tool = _string(arguments, "tool", required=True, limit=IDENTIFIER_MAX_CHARS)
    inner = arguments.get("arguments")
    if inner is None:
        inner = {}
    if not isinstance(inner, dict):
        raise ToolArgumentError("arguments must be an object")
    return ChannelRequest(
        "POST", f"/api/v1/channel-seat/context/{contribution}/call", {"tool": tool, "arguments": inner}
    )


CONTRIBUTED_TOOLS: tuple[ChannelTool, ...] = (
    ChannelTool(
        "channel_context",
        "List what the channel's members contributed and you may use now (data, connections, skills, files, notes, "
        "instructions), each with who contributed it, plus contributions that stopped working and why.",
        _schema({}),
        _build_context,
    ),
    ChannelTool(
        "channel_context_read",
        "Read one contribution by id: instructions, a note, a skill, a file's text, or how to use a contributed "
        "data item or connection. The text starts with who contributed it. For a lent harness, `item` reads one "
        "piece of the member's view as the harness listing names it: `note:<id>`, `skill:<id>`, `instructions` "
        "or `job_description`.",
        _schema({"contribution_id": _TEXT, "item": _TEXT}, ["contribution_id"]),
        _build_context_read,
    ),
    ChannelTool(
        "channel_contributed_tool",
        "Call one tool of a contributed connection (see channel_context). It runs as the member who contributed "
        "the connection, and only read-only tools they picked are available.",
        _schema(
            {"contribution_id": _TEXT, "tool": _TEXT, "arguments": {"type": "object"}},
            ["contribution_id", "tool"],
        ),
        _build_contributed_tool,
    ),
)

_BY_NAME = {tool.name: tool for tool in CHANNEL_TOOLS}
_CONTRIBUTED_BY_NAME = {tool.name: tool for tool in CONTRIBUTED_TOOLS}


def channel_tool(name: Any, *, contributed: bool = False) -> ChannelTool | None:
    if not isinstance(name, str):
        return None
    if contributed and name in _CONTRIBUTED_BY_NAME:
        return _CONTRIBUTED_BY_NAME[name]
    return _BY_NAME.get(name)


def channel_tools(*, contributed: bool = False) -> tuple[ChannelTool, ...]:
    return CHANNEL_TOOLS + CONTRIBUTED_TOOLS if contributed else CHANNEL_TOOLS


def build_request(tool: ChannelTool, arguments: Any) -> ChannelRequest:
    if arguments is None:
        arguments = {}
    if not isinstance(arguments, dict):
        raise ToolArgumentError("arguments must be an object")
    request = tool.build(arguments)
    if not channel_capability_allowed(request.method, request.path.split("?", 1)[0]):
        raise ToolArgumentError("the request is outside the channel capabilities")
    return request
