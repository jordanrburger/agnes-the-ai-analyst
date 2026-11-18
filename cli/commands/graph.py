"""`agnes graph search|neighbors|edges|claims` — fact graph over Collections
(read surface, build order step 6 of
docs/superpowers/specs/2026-08-27-fact-graph-over-collections-design.md).

Facts have NO local scope (spec §12) — there is nothing to `agnes pull`, so
every call always runs server-side. That is a deliberate, permanent
deviation from the `--scope auto|local|server` command-UX convention (see
`.claude/skills/agnes-conventions/references/command-ux.md`), not a
degraded fallback — so instead of a `--scope` flag (there is nothing to
switch between) every command labels its origin `[server]` on stderr and
says why.
"""

from __future__ import annotations

import json as json_lib
import re
from typing import Any, List, Optional

import typer

from cli.client import api_get, api_post
from cli.error_render import render_error
from cli.query_hints import graph_not_found_hint

graph_app = typer.Typer(help="Query the fact graph over Collections (server-side only, no local cache)")

_SERVER_LABEL = (
    "[server] facts have no local scope (spec §12) — always queried server-side, "
    "unlike `agnes query`'s local/server auto-routing"
)


def _echo_server_label() -> None:
    typer.echo(_SERVER_LABEL, err=True)


def _echo_marked_json(data: dict) -> None:
    from src.mcp_tooling import mark_knowledge_json

    typer.echo(json_lib.dumps(mark_knowledge_json(data), indent=2, default=str))


def _echo_fenced(lines: List[str]) -> None:
    from src.mcp_tooling import fence_knowledge_text

    typer.echo(fence_knowledge_text("\n".join(lines)))


def _parse_filter(raw: str) -> "tuple[str, Any]":
    """Split one ``--filter key=value`` into ``(key, value)``.

    Splits on the FIRST ``=`` only, so a value that itself contains ``=``
    (a URL, a base64 blob) stays whole. The value is JSON-decoded when
    possible (``--filter age=30`` sends the number ``30``, matching how the
    attribute was likely ingested) and falls back to the raw string
    otherwise (the common case: ``--filter status=active``).
    """
    typed = _TYPED_FILTER_RE.match(raw)
    if typed is not None:
        key, op, value = typed.groups()
        return key, {op: _filter_value(value)}
    if "=" not in raw:
        raise typer.BadParameter(f"--filter must be key=value, got {raw!r}")
    key, _, value = raw.partition("=")
    if not key:
        raise typer.BadParameter(f"--filter key must not be empty, got {raw!r}")
    return key, _filter_value(value)


def _merge_filters(pairs: List["tuple[str, Any]"]) -> dict:
    filters: dict = {}
    for key, value in pairs:
        if key not in filters:
            filters[key] = value
            continue
        both_typed = isinstance(filters[key], dict) and isinstance(value, dict) and _typed_value(filters[key])
        if not both_typed or not _typed_value(value) or set(filters[key]) & set(value):
            raise typer.BadParameter(
                f"--filter names {key!r} twice; combine only different typed ops, such as "
                f"{key}:after=2024-01-01 with {key}:before=2025-01-01"
            )
        filters[key] = {**filters[key], **value}
    return filters


def _typed_value(value: dict) -> bool:
    return bool(value) and all(op in _TYPED_OPS for op in value)


_TYPED_OPS = ("gt", "gte", "lt", "lte", "before", "after", "contains")
_TYPED_FILTER_RE = re.compile(
    r"^(?:(?:node|src|dst|edge|far|via)\.)?([^<>=:]+):(gt|gte|lt|lte|before|after|contains)=(.*)$"
)


def _filter_value(value: str) -> Any:
    try:
        return json_lib.loads(value)
    except (json_lib.JSONDecodeError, ValueError):
        return value


def _format_attrs(attrs: Optional[dict]) -> str:
    """Render a subject's projected ``attrs`` (or a claim's raw ``attrs``)
    compactly. A projected conflict (``{"conflicted": true, "values": [...]}``)
    renders as ``key=⚠ conflicted (n values)`` instead of picking one value
    silently — the projection genuinely could not resolve it."""
    if not attrs:
        return "-"
    parts = []
    for k, v in attrs.items():
        if isinstance(v, dict) and v.get("conflicted"):
            n = len(v.get("values") or [])
            parts.append(f"{k}=⚠ conflicted ({n} values)")
        elif isinstance(v, dict) and "value" in v:
            parts.append(f"{k}={v['value']}")
        else:
            parts.append(f"{k}={v}")
    return "; ".join(parts)


def _echo_candidates_capped_note() -> None:
    """`candidates_capped: true` — the server ranked only the best N name
    matches for QUERY (a bounded candidate set, see `GraphPgRepository.search`),
    so the page is the best-ranked subset, not every match. Visibility and
    `--filter` are evaluated AFTER that cap, so a filter cannot reach a match
    the cap excluded — only a narrower QUERY or a different TYPE can."""
    typer.echo(
        "(more names match QUERY than the server ranks per call — this is the best-ranked subset, not every "
        "match; narrow QUERY to a longer or more specific name, or pick a narrower TYPE. --filter is applied "
        "after that cap and cannot widen it)",
        err=True,
    )


@graph_app.command("search")
def search_facts(
    fact_type: str = typer.Argument(..., metavar="TYPE", help="Subject type to search (e.g. 'person', 'engagement')"),
    q: Optional[str] = typer.Argument(
        None,
        metavar="[QUERY]",
        help=(
            "Optional free-text name lookup (e.g. a person or organization name). Under four characters it "
            "must start a name token ('llr' finds 'llr-corp' and 'acme-llr', not 'fullrange')."
        ),
    ),
    filter: List[str] = typer.Option(
        [],
        "--filter",
        help=(
            "Attribute filter key=value, or with typed values on key:after=2024-11-18, key:before=..., "
            "key:contains=ASC 606, key:gte=1000 (repeatable)"
        ),
    ),
    limit: int = typer.Option(20, "--limit", min=1, max=100, help="Max results (server caps at 100)"),
    json: bool = typer.Option(False, "--json", help="Emit raw JSON"),
) -> None:
    """Search typed subjects (facts) by type, an optional name, and attribute filters.

    QUERY matches subject ALIASES only (never claim text) — an exact or
    prefix match on the name ranks first. The server ranks a bounded set of
    name matches per call; when more names match than that, the table is
    the best-ranked matches and a note asks you to narrow QUERY. Attributes
    are projected from YOUR
    readable evidence only, per key, latest-`document_date`-wins — a genuine
    tie between two documents shows as `⚠ conflicted (n values)` rather than
    silently picking one. Use `agnes graph claims <id>` on a result to see
    the underlying quotes, or `agnes graph neighbors <id>` to traverse its
    edges.
    """
    filters = _merge_filters([_parse_filter(raw) for raw in filter])

    body: dict = {"type": fact_type, "filters": filters, "limit": limit}
    if q:
        body["q"] = q
    resp = api_post("/api/graph/search", json=body)
    if resp.status_code != 200:
        typer.echo(render_error(resp.status_code, resp.json()), err=True)
        raise typer.Exit(1)

    _echo_server_label()
    data = resp.json()
    if json:
        _echo_marked_json(data)
        return

    subjects = data.get("subjects", [])
    capped = bool(data.get("candidates_capped"))
    if not subjects:
        typer.echo(f"No facts found for type '{fact_type}'{f' matching {q!r}' if q else ''}.")
        if capped:
            # An empty page is not "no matches" when the server capped the
            # name match: the best-ranked candidates all failed visibility or
            # --filter, and matches may exist beyond the cap. Disclose it
            # here exactly as the non-empty branch does.
            _echo_candidates_capped_note()
        else:
            typer.echo(
                "Try a different QUERY or --filter, or drop them entirely to see everything of this type you can read."
            )
        return

    lines = [f"{'ID':20s}  {'TYPE':14s}  {'CLAIMS':6s}  {'QUOTES':6s}  ATTRS"]
    for s in subjects:
        marker = " [revealed]" if s.get("revealed") else ""
        lines.append(
            f"{s['id']:20s}  {s['type']:14s}  {s.get('claim_count', 0):<6d}  "
            f"{s.get('quote_count', 0):<6d}  {_format_attrs(s.get('attrs'))}{marker}"
        )
    _echo_fenced(lines)
    if capped:
        _echo_candidates_capped_note()
    if data.get("limit_applied"):
        typer.echo(
            f"(showing the first {limit} of YOUR visible results — raise --limit for more; "
            "never a signal that grants hid additional matches)",
            err=True,
        )


@graph_app.command("type-map")
def facts_type_map(
    json: bool = typer.Option(False, "--json", help="Emit raw JSON"),
) -> None:
    """Show every node type AND every edge (relationship) type in the graph,
    each with a live count of what YOU can see.

    Each node-type row is a way in: pass its TYPE to `agnes graph search` to
    list the subjects behind the number. Each edge-type row is a valid
    `--edge-types` value for `agnes graph neighbors` — check here BEFORE
    traversing a well-connected subject, since omitting `--edge-types`
    returns every relationship type it has. Counts are gated exactly as
    `search`/`neighbors` are, so a number is what you could reach and never
    a total that includes evidence you cannot read. A type you have no
    visible subjects/edges for is omitted entirely rather than shown as 0.
    """
    resp = api_get("/api/graph/type-map")
    if resp.status_code != 200:
        typer.echo(render_error(resp.status_code, resp.json()), err=True)
        raise typer.Exit(1)

    _echo_server_label()
    data = resp.json()
    if json:
        _echo_marked_json(data)
        return

    types = data.get("types", [])
    edge_types = data.get("edge_types", [])
    if not types and not edge_types:
        typer.echo("No node or edge types are visible to you.")
        typer.echo(
            "Either nothing has been extracted into the graph yet, or none of its evidence "
            "is in a collection you can read — ask an admin about collection grants."
        )
        return

    lines: List[str] = []
    if types:
        width = max(len(t["type"]) for t in types)
        lines.append(f"{'TYPE':{width}s}  COUNT")
        lines.extend(f"{t['type']:{width}s}  {t['count']}" for t in types)
        lines.append(f"\n{data.get('total', 0)} subjects across {len(types)} types.")

    if edge_types:
        ewidth = max(len(t["type"]) for t in edge_types)
        lines.append(f"\n{'EDGE TYPE':{ewidth}s}  COUNT")
        lines.extend(f"{t['type']:{ewidth}s}  {t['count']}" for t in edge_types)

    _echo_fenced(lines)
    if types:
        typer.echo("Run `agnes graph search <TYPE>` to list the subjects behind a row.", err=True)
    if edge_types:
        typer.echo("Run `agnes graph neighbors <ID> --edge-types <TYPE>` to traverse just that relationship.", err=True)


@graph_app.command("facets")
def facts_facets(
    types: Optional[str] = typer.Option(
        None, "--types", help="Comma-separated fact types (default: client, industry, service_offering, doc_type)"
    ),
    limit: int = typer.Option(50, "--limit", min=1, max=200, help="Max values per type"),
    json: bool = typer.Option(False, "--json", help="Emit raw JSON"),
) -> None:
    """List the entity values you can filter documents by, with a document count each.

    The vocabulary comes from the extraction pass rather than hand-entered
    tags. Counts cover only documents in collections you can read, so a facet
    never reports files you could not open.
    """
    path = "/api/graph/facets?limit_per_type=" + str(limit)
    if types:
        path += "&types=" + types
    resp = api_get(path)
    if resp.status_code != 200:
        typer.echo(render_error(resp.status_code, resp.json()), err=True)
        raise typer.Exit(1)

    _echo_server_label()
    data = resp.json()
    if json:
        _echo_marked_json(data)
        return

    facets = data.get("facets", {})
    if not any(facets.values()):
        typer.echo("No entity values are visible to you.")
        typer.echo(
            "Either nothing has been extracted into the graph yet, or none of its evidence "
            "is in a collection you can read."
        )
        return

    lines: List[str] = []
    for ftype, values in facets.items():
        if not values:
            continue
        lines.append(f"\n{ftype}")
        lines.extend(f"  {v['document_count']:>5}  {v['label']}" for v in values)
    _echo_fenced(lines)


@graph_app.command("neighbors")
def facts_neighbors(
    subject_id: str = typer.Argument(..., help="Node id to traverse from (from `agnes graph search`)"),
    edge_types: str = typer.Option(
        "", "--edge-types", help="Comma-separated edge type filter — see `agnes graph type-map` (default: all)"
    ),
    depth: int = typer.Option(1, "--depth", min=1, max=2, help="Traversal depth, 1 (default) or 2"),
    claims: int = typer.Option(
        0, "--claims", min=0, max=3, help="Attach this many newest readable quotes per edge inline (0-3)"
    ),
    json: bool = typer.Option(False, "--json", help="Emit raw JSON"),
) -> None:
    """Bounded graph traversal from one subject (depth <= 2).

    Pass --edge-types when you know it — a well-connected subject can carry
    many relationship types, and omitting --edge-types returns ALL of them.
    Run `agnes graph type-map` first for a cheap list of valid edge type
    names with a count each. To list one relationship type across subjects
    (up to 100, not a total), use `agnes graph edges <edge_type>` instead.

    Re-checks visibility at EVERY hop: an edge into a subject whose claims
    you cannot read is dropped silently, never revealed as "there but
    hidden" (spec §5 rule 3).
    """
    body: dict = {"subject_id": subject_id, "depth": depth}
    if edge_types:
        body["edge_types"] = [t.strip() for t in edge_types.split(",") if t.strip()]
    if claims:
        body["include_claims"] = claims

    resp = api_post("/api/graph/neighbors", json=body)
    if resp.status_code == 404:
        typer.echo(graph_not_found_hint(subject_id, surface="cli"), err=True)
        raise typer.Exit(1)
    if resp.status_code != 200:
        typer.echo(render_error(resp.status_code, resp.json()), err=True)
        raise typer.Exit(1)

    _echo_server_label()
    data = resp.json()
    if json:
        _echo_marked_json(data)
        return

    nodes = data.get("nodes", [])
    edges = data.get("edges", [])
    typer.echo(f"{len(nodes)} node(s), {len(edges)} edge(s)")
    lines = [f"{'ID':20s}  TYPE"]
    for n in nodes:
        marker = " [revealed]" if n.get("revealed") else ""
        lines.append(f"{n['id']:20s}  {n.get('type', '')}{marker}")
    if edges:
        lines.append("")
        lines.extend(_edge_table_lines(edges))
    _echo_fenced(lines)
    _echo_not_tracked(data)

    truncated = data.get("truncated") or {}
    hit = [k for k, v in truncated.items() if v]
    if hit:
        typer.echo(f"(truncated: {', '.join(hit)} — narrow --edge-types, lower --depth or --claims)", err=True)


def _echo_not_tracked(data: dict) -> None:
    for entry in data.get("not_tracked") or []:
        typer.echo(
            f"{entry.get('label', entry.get('kind'))}: {entry.get('dependents', 'unknown')}. {entry.get('reason', '')}"
        )


def _edge_table_lines(edges: List[dict]) -> List[str]:
    """The shared edge rendering for `neighbors` and `edges`: one row per
    edge, then any inline claims (``--claims``) indented under it."""
    lines = [f"{'EDGE':20s}  {'TYPE':14s}  {'SRC':20s}  DST"]
    for e in edges:
        lines.append(f"{e['id']:20s}  {e.get('type', ''):14s}  {e.get('src', ''):20s}  {e.get('dst', '')}")
        for c in e.get("claims") or []:
            doc = c.get("document") or {}
            quote = c.get("quote") or "(quote withheld)"
            suffix = " …" if c.get("quote_truncated") else ""
            lines.append(
                f"    [{c.get('id', '?')}] {doc.get('name', '?')} ({c.get('document_date') or 'undated'}): {quote}{suffix}"
            )
            record = c.get("source_record")
            if record:
                lines.append(f"    {record['kind']} {record['label']}: {record['url'] or record['id']}")
    return lines


@graph_app.command("edges")
def facts_edges(
    edge_type: str = typer.Argument(..., help="Relationship type to list — see `agnes graph type-map` for the names"),
    src_type: str = typer.Option("", "--src-type", help="Only edges whose source fact has this type"),
    dst_type: str = typer.Option("", "--dst-type", help="Only edges whose destination fact has this type"),
    src_id: str = typer.Option("", "--src", help="Only edges out of this fact id"),
    dst_id: str = typer.Option("", "--dst", help="Only edges into this fact id"),
    extend: str = typer.Option(
        "", "--extend", help="Second relationship type to follow one hop from each edge's --extend-from endpoint"
    ),
    extend_from: str = typer.Option("dst", "--extend-from", help="Endpoint the extension starts from: dst or src"),
    claims: int = typer.Option(
        0, "--claims", min=0, max=3, help="Attach this many newest readable quotes per edge inline (0-3)"
    ),
    limit: Optional[int] = typer.Option(None, "--limit", min=1, max=100, help="Max edges per hop (server caps at 100)"),
    json: bool = typer.Option(False, "--json", help="Emit raw JSON"),
) -> None:
    """Up to 100 readable relationships of ONE type, both ends included, in
    one call (TCRD-295) — the shape of "which A relate to which B": list the
    type, optionally filter by endpoint type or anchor on one id, follow a
    second type one hop with --extend, and get the quotes to cite with
    --claims. Use `agnes graph neighbors` only when you start from ONE
    known subject.

    No paging, count or sum: a `(truncated: ...)` note naming `result`,
    `extension` or `output` means edges were cut, so don't report the list as
    a total. `agnes graph type-map` has the exact count per type.

    Edges and both endpoints are filtered to what YOU can read; an unknown
    or unreadable type is an empty page, not an error (spec §5 rule 2).
    """
    body: dict = {"edge_type": edge_type}
    if src_type:
        body["src_type"] = src_type
    if dst_type:
        body["dst_type"] = dst_type
    if src_id:
        body["src_id"] = src_id
    if dst_id:
        body["dst_id"] = dst_id
    if extend:
        body["extend_edge_type"] = extend
        body["extend_from"] = extend_from
    if claims:
        body["include_claims"] = claims
    if limit is not None:
        body["limit"] = limit

    resp = api_post("/api/graph/edges", json=body)
    if resp.status_code != 200:
        typer.echo(render_error(resp.status_code, resp.json()), err=True)
        raise typer.Exit(1)

    _echo_server_label()
    data = resp.json()
    if json:
        _echo_marked_json(data)
        return

    nodes = data.get("nodes", [])
    edges = data.get("edges", [])
    typer.echo(f"{len(nodes)} node(s), {len(edges)} edge(s)")
    if not edges:
        typer.echo(
            f"No readable '{edge_type}' edges. Check the relationship name with `agnes graph type-map` — "
            "an unknown type and one outside your access look the same on purpose."
        )
        return
    lines = [f"{'ID':20s}  {'TYPE':14s}  ALIASES"]
    for n in nodes:
        marker = " [revealed]" if n.get("revealed") else ""
        aliases = ", ".join(n.get("aliases") or [])
        lines.append(f"{n['id']:20s}  {n.get('type', ''):14s}  {aliases}{marker}")
    lines.append("")
    lines.extend(_edge_table_lines(edges))
    _echo_fenced(lines)
    _echo_not_tracked(data)

    truncated = data.get("truncated") or {}
    hit = [k for k, v in truncated.items() if v]
    if hit:
        typer.echo(
            f"(truncated: {', '.join(hit)} — narrow with --src-type/--dst-type/--src/--dst, or lower --claims)",
            err=True,
        )


_FILTER_RE = re.compile(r"^(?:(node|src|dst|edge|far|via)\.)?([^<>=.]+)(>=|<=|>|<|=)(.*)$")
_FILTER_OPS = {">=": "gte", "<=": "lte", ">": "gt", "<": "lt", "=": "eq"}


def _parse_period(raw: str) -> dict:
    attribute, separator, value = raw.partition("=")
    if not separator or not attribute or not value:
        raise typer.BadParameter(f"a period must be attribute=value, got {raw!r}")
    return {"attribute": attribute, "value": value}


def _parse_filter_periods(raw_periods: List[str]) -> dict:
    periods: dict = {}
    for raw in raw_periods:
        attribute, separator, period = raw.partition(":")
        if not separator or not attribute:
            raise typer.BadParameter(f"--filter-period must be attribute:period=value, got {raw!r}")
        periods[attribute] = _parse_period(period)
    return periods


def _parse_aggregate_filter(raw: str) -> dict:
    typed = _TYPED_FILTER_RE.match(raw)
    if typed is not None:
        on = raw.split(".", 1)[0] if raw.split(".", 1)[0] in ("node", "src", "dst", "edge", "far", "via") else None
        attribute, op, value = typed.groups()
        item_typed: dict = {"attribute": attribute, "op": op, "value": _filter_value(value)}
        if on:
            item_typed["on"] = on
        return item_typed
    match = _FILTER_RE.match(raw)
    if match is None:
        raise typer.BadParameter(f"--filter must look like src.revenue>=100 or status=active, got {raw!r}")
    on, attribute, op, value = match.groups()
    try:
        parsed: Any = json_lib.loads(value)
    except (json_lib.JSONDecodeError, ValueError):
        parsed = value
    item: dict = {"attribute": attribute, "op": _FILTER_OPS[op], "value": parsed}
    if on:
        item["on"] = on
    return item


def _parse_group_by(raw: str) -> dict:
    if raw in ("src", "dst", "far"):
        return {"node": raw}
    on, separator, attribute = raw.partition(".")
    return {"attribute": attribute, "on": on} if separator else {"attribute": raw}


def _provisional_note(data: dict) -> str:
    if data.get("provisional") is None:
        return ""
    verb = "included" if data.get("provisional_included") else "left out"
    return f", provisional {data['provisional']} ({verb})"


@graph_app.command("aggregate")
def facts_aggregate(
    metric: str = typer.Argument(..., help="count, sum, avg, median, min or max"),
    node_type: str = typer.Option("", "--type", help="One node type, from `agnes graph type-map`"),
    edge_type: str = typer.Option("", "--edge-type", help="One relationship type, from `agnes graph type-map`"),
    src_type: str = typer.Option("", "--src-type", help="Only edges whose source has this type"),
    dst_type: str = typer.Option("", "--dst-type", help="Only edges whose destination has this type"),
    src_id: str = typer.Option("", "--src", help="Only edges out of this node id"),
    dst_id: str = typer.Option("", "--dst", help="Only edges into this node id"),
    of: str = typer.Option("", "--of", help="What to count with --edge-type: edge, src or dst"),
    attribute: str = typer.Option("", "--attribute", help="The attribute to calculate over; count takes none"),
    divided_by: str = typer.Option("", "--divided-by", help="Second attribute, for a per-subject ratio"),
    period: str = typer.Option("", "--period", help="attribute=value, exact match, such as fiscal_year=2023"),
    filter: List[str] = typer.Option(
        [],
        "--filter",
        help=(
            "src.revenue>=100 or status=active, or with typed values on start_date:after=2024-11-18 or "
            "standards:contains=ASC 606 (repeatable)"
        ),
    ),
    filter_period: List[str] = typer.Option(
        [], "--filter-period", help="The period one --filter reads, such as revenue:fiscal_year=2023 (repeatable)"
    ),
    group_by: str = typer.Option(
        "", "--group-by", help="An attribute (src.industry, far.region), or an endpoint: src, dst or far"
    ),
    via: str = typer.Option(
        "", "--via", help="Follow one more relationship from the first hop: EDGE_TYPE:src or EDGE_TYPE:dst"
    ),
    far_type: str = typer.Option("", "--far-type", help="With --via, only far ends of this node type"),
    far_id: str = typer.Option("", "--far", help="With --via, only second hops that reach this node id"),
    row_attribute: List[str] = typer.Option(
        [], "--row-attribute", help="Show this attribute of each row's subject (repeatable, at most 5)"
    ),
    limit: int = typer.Option(50, "--limit", min=1, max=1000, help="Rows and groups per page (at most 1000)"),
    rows_after: str = typer.Option("", "--rows-after", help="Next-rows cursor from the last answer"),
    groups_after: str = typer.Option("", "--groups-after", help="Next-groups cursor from the last answer"),
    include_provisional: bool = typer.Option(
        False, "--include-provisional", help="Also count values from draft or other provisional documents"
    ),
    json: bool = typer.Option(False, "--json", help="Emit raw JSON"),
) -> None:
    """Give an exact number over one node or relationship type.

    It covers what YOU can read, so it isn't the company's true number. Facts left out are counted next to it, never guessed at: `conflicted`
    (two values for one subject, or several periods with none named),
    `unparsed` (not a plain number, such as $90,000), `no_value` and, when the
    instance tracks document status, `provisional` (only a draft's value). Rows and
    groups come in pages; the number and its counts always arrive whole.
    """
    body: dict = {"metric": metric, "limit": limit}
    optional = {
        "type": node_type,
        "edge_type": edge_type,
        "src_type": src_type,
        "dst_type": dst_type,
        "src_id": src_id,
        "dst_id": dst_id,
        "of": of,
        "attribute": attribute,
        "divided_by": divided_by,
        "rows_after": rows_after,
        "groups_after": groups_after,
    }
    body.update({key: value for key, value in optional.items() if value})
    if period:
        body["period"] = _parse_period(period)
    filters = [_parse_aggregate_filter(raw) for raw in filter]
    periods = _parse_filter_periods(filter_period)
    unknown = sorted(set(periods) - {item["attribute"] for item in filters})
    if unknown:
        raise typer.BadParameter(f"--filter-period names no --filter attribute: {', '.join(unknown)}")
    if filters:
        body["filters"] = [
            {**item, "period": periods[item["attribute"]]} if item["attribute"] in periods else item for item in filters
        ]
    if group_by:
        body["group_by"] = _parse_group_by(group_by)
    if via:
        via_type, separator, side = via.rpartition(":")
        if not separator or not via_type or side not in ("src", "dst"):
            raise typer.BadParameter(f"--via must be EDGE_TYPE:src or EDGE_TYPE:dst, got {via!r}")
        body["via"] = {"edge_type": via_type, "from": side}
        if far_type:
            body["via"]["far_type"] = far_type
        if far_id:
            body["via"]["far_id"] = far_id
    elif far_type or far_id:
        raise typer.BadParameter("--far-type and --far need --via")
    if row_attribute:
        body["row_attributes"] = list(row_attribute)
    if include_provisional:
        body["include_provisional"] = True

    resp = api_post("/api/graph/aggregate", json=body)
    if resp.status_code != 200:
        typer.echo(render_error(resp.status_code, resp.json()), err=True)
        raise typer.Exit(1)

    _echo_server_label()
    data = resp.json()
    if json:
        _echo_marked_json(data)
        return

    typer.echo(f"{data['metric']}: {data['value']}")
    typer.echo(
        f"counted {data['counted']}, conflicted {data['conflicted']}, unparsed {data['unparsed']}, "
        f"no value {data['no_value']}"
        + (f", no second hop {data['no_via']}" if "no_via" in data else "")
        + _provisional_note(data)
    )
    units = data.get("units") or []
    if len(units) > 1:
        typer.echo(
            "by unit: "
            + "; ".join(f"{u.get('unit') or 'no unit'} {u.get('value')} (counted {u['counted']})" for u in units)
        )
    typer.echo(data["scope_note"], err=True)
    if data.get("groups_overlap"):
        typer.echo("One subject can sit in several groups, so the groups can add up to more than the number.", err=True)
    lines: List[str] = []
    for group in data.get("groups") or []:
        lines.append(
            f"{group.get('group')}: {group.get('value')} (counted {group['counted']}, "
            f"conflicted {group['conflicted']}, unparsed {group['unparsed']}, no value {group['no_value']}"
            + (", mixed units" if group.get("mixed_units") else "")
            + ")"
        )
    for row in data.get("rows") or []:
        name = ", ".join(row.get("aliases") or [])
        shown = ", ".join(f"{key}={value}" for key, value in (row.get("attributes") or {}).items())
        marker = "provisional" if row.get("provisional") else ""
        value = f"{row.get('value', '')} {row['unit']}" if row.get("unit") else row.get("value", "")
        parts = (row["id"], value, row.get("group", ""), name, shown, marker)
        lines.append("  ".join(str(part) for part in parts).rstrip())
    if lines:
        _echo_fenced(lines)
    if data.get("next_groups_after"):
        typer.echo(f"(more groups: --groups-after {data['next_groups_after']})", err=True)
    if data.get("next_rows_after"):
        typer.echo(f"(more rows: --rows-after {data['next_rows_after']})", err=True)


@graph_app.command("claims")
def facts_claims(
    subject_id: str = typer.Argument(..., help="Node or edge id (from `agnes graph search`/`neighbors`/`edges`)"),
    limit: Optional[int] = typer.Option(
        None, "--limit", min=1, max=200, help="Max claims, newest first (server default 25, cap 200)"
    ),
    json: bool = typer.Option(False, "--json", help="Emit raw JSON"),
) -> None:
    """Show YOUR readable evidence for one subject — quote, document, date.

    Newest first, capped (default 25) — a note says when more exist.
    `404` (never `403`) whether the id is wrong or you simply have no
    readable claim for it — see the hint printed below for the next step.
    """
    path = f"/api/graph/{subject_id}/claims"
    if limit is not None:
        path += f"?limit={limit}"
    resp = api_get(path)
    if resp.status_code == 404:
        typer.echo(graph_not_found_hint(subject_id, surface="cli"), err=True)
        raise typer.Exit(1)
    if resp.status_code != 200:
        typer.echo(render_error(resp.status_code, resp.json()), err=True)
        raise typer.Exit(1)

    _echo_server_label()
    data = resp.json()
    if json:
        _echo_marked_json(data)
        return

    claims = data.get("claims", [])
    if data.get("revealed"):
        typer.echo("(this subject is under an admin 'revealed' correction — quotes are withheld for everyone)")
    if not claims:
        typer.echo("No readable claims.")
        return

    lines: List[str] = []
    for c in claims:
        doc = c.get("document") or {}
        lines.append(f"[{c['id']}] {doc.get('name', '?')} ({c.get('document_date') or 'undated'})")
        record = c.get("source_record")
        if record:
            lines.append(f"  {record['kind']} {record['label']}: {record['url'] or record['id']}")
        quote = c.get("quote") or ""
        lines.append(f"  {quote}" if quote else "  (quote withheld)")
        attrs = c.get("attrs")
        if attrs:
            lines.append(f"  attrs: {_format_attrs(attrs)}")
    _echo_fenced(lines)
    if data.get("limit_applied"):
        typer.echo(
            f"(showing the newest {len(claims)} — more readable claims exist; raise --limit for older evidence)",
            err=True,
        )
