"""Percent-encoding for values the CLI puts INTO a request path.

One helper, used by every path builder that interpolates a caller-supplied
id — a Library `kind`/`item_id`, a collection id, a conversation id (Devin
Review on #2529, round 11). Raw interpolation is wrong twice over: an id
holding `/`, `?`, `#` or a space either breaks the request or silently
reroutes it (`?` starts the query string; `..` climbs a path level), and the
MCP tools that call the very same endpoints already encode
(`app/api/mcp/foundation_tools.py::_library_path`), so the two surfaces
answered differently for the same id.

`encode_path_value` deliberately mirrors that MCP helper rather than
re-deciding the rules: each `/`-delimited component is encoded on its own,
so a Library plugin id (`<marketplace_id>/<plugin_name>`, whose slash IS a
separator for the route's `:path` converter) keeps working while a component
that happens to contain a reserved character is escaped.
"""

from __future__ import annotations

from urllib.parse import quote

__all__ = ["encode_segment", "encode_path_value"]


def encode_segment(value: str) -> str:
    """One path segment, with everything reserved escaped — `/` included.

    A dot-segment (`.`/`..`) is encoded rather than passed through: a
    relative path component is resolved by the client/server before any
    route sees it, which is how an id becomes a request for a different
    endpoint.
    """
    raw = str(value)
    if raw in (".", ".."):
        return raw.replace(".", "%2E")
    return quote(raw, safe="")


def encode_path_value(value: str) -> str:
    """A value whose `/` are real separators (a Library plugin id), with
    every component escaped individually — the same rule the `library_*`
    MCP tools apply."""
    return "/".join(encode_segment(part) for part in str(value).split("/"))
