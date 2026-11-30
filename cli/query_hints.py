"""Shared hints for "not found" outcomes across CLI surfaces.

Used by `agnes query` (CLI) and the stdio MCP `query_local` tool so both
surfaces explain query_mode='remote' / server_only tables the same way, and
by `agnes graph neighbors|claims` for the fact-graph query surface (spec
`docs/superpowers/specs/2026-08-27-fact-graph-over-collections-design.md`).

``column_not_found_hint``/``unregistered_table_hint`` are re-exported here
from ``src.query_error_hints`` — that module is the actual definition (it
must also be importable from `app/api/query.py`'s server-side error
handler, which never imports from `cli/`), but this file stays the one
place CLI/stdio-MCP code reaches for a query "not found" hint, same as
every other function below.
"""

from __future__ import annotations

import json
import re

from src.query_error_hints import column_not_found_hint, unregistered_table_hint

__all__ = [
    "chat_session_not_found_hint",
    "collection_file_not_found_hint",
    "collection_name_conflict_hint",
    "column_not_found_hint",
    "data_app_error_hint",
    "data_app_not_found_hint",
    "data_app_parent_hint",
    "decision_not_found_hint",
    "graph_not_found_hint",
    "library_not_found_hint",
    "memory_check_not_found_hint",
    "memory_item_not_received_hint",
    "memory_proposal_not_found_hint",
    "missing_table",
    "open_question_not_found_hint",
    "passthrough_copies_removed_notice",
    "artifact_not_found_hint",
    "policied_auto_snapshot_skip_hint",
    "policied_table_snapshot_hint",
    "remote_copies_removed_notice",
    "remote_table_hint",
    "row_scope_note",
    "restricted_line",
    "row_scope_note_from_header",
    "scan_truncated_error",
    "sharepoint_connection_not_found_hint",
    "source_gap_not_found_hint",
    "unregistered_table_hint",
    "volatile_count_lines",
]

_TABLE_MISS_RE = re.compile(r"Table with name ([A-Za-z_][A-Za-z0-9_]*) does not exist")


def missing_table(error_text: str) -> str | None:
    """Extract the unresolvable table name from a DuckDB CatalogException
    message, or None if ``error_text`` doesn't match that shape (e.g. a
    plain syntax error)."""
    m = _TABLE_MISS_RE.search(error_text)
    return m.group(1) if m else None


def remote_table_hint(table: str, *, surface: str = "cli") -> str:
    """Human-readable hint explaining that ``table`` might be a
    `query_mode='remote'` or `server_only` table with no local view.

    ``surface`` picks the wording appropriate to the caller: "cli" points
    the user at `agnes query --remote`; "mcp" points the calling agent at
    the `query` MCP tool.
    """
    if surface == "mcp":
        return (
            f"`{table}` might be a `query_mode='remote'` or `server_only` table — "
            "neither has a local view. Use the `query` tool instead: it runs "
            "server-side and routes local/remote tables automatically — or call "
            "`snapshot_create` (filtered `select`/`where`) to keep a local copy."
        )
    return (
        f"Note: `{table}` might be a `query_mode='remote'` or "
        "`server_only` table. Local DuckDB only holds views for tables "
        "`agnes pull` downloads — `remote` ones live on BigQuery, and "
        "`server_only` ones are kept server-side and not distributed to "
        "the laptop. Both are queryable server-side:\n"
        "  - List all registered tables:    agnes catalog\n"
        "  - Inspect column schema:         agnes schema <name>\n"
        '  - Run it server-side:            agnes query --remote "<SQL>"'
    )


def policied_table_snapshot_hint(table: str, *, surface: str = "cli", policied: bool = True) -> str:
    """Hint for a table that just flipped to `server_only` and dropped out of
    `agnes pull`'s auto-sync -- printed by `agnes pull` (cli/commands/pull.py)
    when `PullResult.server_only_removed` names it.

    `agnes snapshot create` already runs the policy through `/api/v2/scan`
    (app/api/v2_scan.py) for local/materialized AND remote tables alike --
    this is not a new access path, only a nudge that it exists now that the
    raw-parquet auto-sync is gone for this table.

    `server_only` alone does not mean a policy is attached -- a registry
    table can be globally `server_only` with no policy at all, or a package
    can simply be unsubscribed for this analyst. `policied` (from
    `PullResult.server_only_policied`) gates the wording: calling an
    unpolicied fetch "policy-applied" would claim `/api/v2/scan` filters rows
    it does not (Devin review, PR #2519).
    """
    filtered_copy = "your own filtered, policy-applied copy" if policied else "your own copy"
    if surface == "mcp":
        return (
            f"`{table}` is now server_only -- it will not auto-sync via pull. "
            f"Call `snapshot_create` to fetch {filtered_copy}."
        )
    return (
        f"`{table}` is now server_only -- agnes pull will not download its raw "
        f"parquet anymore. Fetch {filtered_copy} instead:\n"
        f'  agnes snapshot create {table} --where "<predicate>" --ttl 4h'
    )


def remote_copies_removed_notice(names: list[str]) -> str:
    removed = sorted(names)
    listed = ", ".join(f"`{name}`" for name in removed[:3])
    more = f" (+{len(removed) - 3} more)" if len(removed) > 3 else ""
    return (
        f"{len(removed)} table(s) switched to remote and their local copy was removed: {listed}{more}. "
        "`agnes query` now runs them server-side."
    )


def issue_not_found_hint() -> str:
    """Hint for a `404 issue_not_found` from `agnes issue show|comment` (or the
    `get_issue`/`issue_comment` MCP tools). Deliberately one wording for both
    causes — the id is wrong, or it names someone else's report (the API
    returns 404, not 403, for the second case; see `app/api/issues.py`'s
    `_owned_or_admin`) — so a hint can never be used to probe for an id's
    existence."""
    return "Not found. List your reports: agnes issue list   ·   admins: agnes admin issue list"


def memory_check_not_found_hint() -> str:
    return "No such memory check. List them: agnes admin memory checks list --status active"


def memory_proposal_not_found_hint() -> str:
    return "No such memory proposal. List them: agnes admin memory proposals list"


def open_question_not_found_hint() -> str:
    return "No such open knowledge question. List them: agnes admin memory questions list --all"


def source_gap_not_found_hint() -> str:
    return "No such open source gap. List them: agnes admin memory gaps list"


def memory_item_not_received_hint() -> str:
    return "Not an item you receive. List them: agnes memory items list --include-dismissed"


def artifact_not_found_hint(ref: str) -> str:
    """Hint for a `404 not_found` from `agnes artifact ...` (Task 9 CLI).

    `require_artifact_level` answers `404`, never `403`, for a
    artifact the caller cannot see at all (existence non-leak, same rule
    as `app/api/sharing.py`) — so this hint deliberately never claims the id
    itself is wrong; it names both plausible causes in one sentence, same
    pattern as `facts_not_found_hint` above.
    """
    return (
        f"No artifact {ref} that you can read. List yours with `agnes artifact list`; "
        "an artifact id, its share id or the reader link all work — if it came from a "
        "link, ask the owner to share it with you. A link copied from a chat or an editor "
        "may have lost a trailing _ or -. An admin reaching someone else's "
        "private artifact runs `agnes auth elevate` first."
    )


def library_not_found_hint() -> str:
    """Hint for a `404 not_found` from `agnes library show|add|remove` (spec
    §5.2). One wording for both causes — the kind is wrong, or the id names
    something this caller cannot reach — so the hint can never be used to
    probe for an id's existence."""
    return "Not found. List what you can reach: agnes library list"


_DATA_APP_NEXT_STEPS = {
    "invalid_sha": "Find a commit with: agnes app deployments ls <slug>",
    "invalid_data_package_ids": "Browse the packages you can reach: agnes stack browse",
    "nothing_to_update": "Pass --description, an identity, a data package, or a setting.",
}


def data_app_not_found_hint() -> str:
    return "List the apps you can reach: agnes app list"


def data_app_parent_hint(parent: str) -> str:
    return f"See the drafts of {parent}: agnes app show {parent}. List the apps you can reach: agnes app list"


def data_app_error_hint(code: str) -> str | None:
    return _DATA_APP_NEXT_STEPS.get(code)


def collection_file_not_found_hint(collection_id: str) -> str:
    return f"Not found, or not readable by you. List the files you can reach: agnes collections show {collection_id}"


def collection_name_conflict_hint(name: str, slug: str) -> str:
    """Hint for a `409 collection_slug_conflict` from `POST /api/collections`
    (`app/api/collections.py::create_collection` — a bare string `detail`,
    not the typed `{"error","message"}` shape, so this is entirely a
    client-side classification; see `agnes library upload`, task-11
    review I-2).

    `agnes library upload` defaults the collection name to the uploaded
    file's own (extension-stripped) name, so re-uploading the same
    basename twice is the single most likely real-world trigger of this
    conflict — worth a real hint, not a raw slug string."""
    return (
        f"You already have a Library item named '{name}' (slug '{slug}'). "
        "Retry with `--as <other name>`, or find the existing one: "
        f"agnes library list --query {name!r}"
    )


def chat_session_not_found_hint() -> str:
    """Hint for a `404` from `agnes chat sessions <verb> <id>` /
    `agnes chat transcript <id>` (spec §5.3). The routes answer 404 for both
    a wrong id and someone else's conversation, never 403 — so this wording
    covers both without confirming which."""
    return "Not found. List your conversations: agnes chat sessions"


def sharepoint_connection_not_found_hint(connection_id: str) -> str:
    """Hint for a `404 connection_not_found` from an `agnes admin sharepoint
    <connection_id> ...` subcommand — the id is wrong, or it names a
    connection that isn't a SharePoint one (see `_sharepoint_connection_or_
    404`, `app/api/admin_extraction.py`)."""
    return (
        f"No SharePoint connection '{connection_id}'. Check the id with "
        "`agnes admin connection list --source-type sharepoint`."
    )


def decision_not_found_hint() -> str:
    return "No such decision, or you cannot see it. List the decisions you can see: agnes decision list"


def decision_request_not_found_hint() -> str:
    return "No such decision request, or you cannot see it. List yours: agnes decision-request list"


def graph_not_found_hint(subject_id: str, *, surface: str = "cli") -> str:
    """Hint for a `404` from `agnes graph neighbors|claims` (or the
    `graph_neighbors`/`graph_claims` MCP tools).

    Deliberately covers THREE causes in one honest sentence rather than
    branching on which applies: the id is wrong, it exists but you have no
    readable claim for it (spec §5 rule 2 — these two must be
    indistinguishable, on purpose, so a caller can never probe for
    existence), or the `facts` feature is off on this instance entirely.
    Never special-case the response body to tell these apart — that would
    reopen the existence oracle the repository closes.
    """
    base = (
        f"No readable node/edge '{subject_id}'. This means one of: the id "
        "is wrong, you don't have access to any of its evidence, or the "
        "`graph` feature isn't enabled on this instance."
    )
    if surface == "mcp":
        return base + " Use the `graph_search` tool to find a valid id, or ask an admin about the `graph` feature flag."
    return base + " Check the id with `agnes graph search <type>`, or ask an admin whether `graph` is enabled here."


def policied_auto_snapshot_skip_hint(table_id: str, *, estimated_scan_bytes: int | None = None) -> str:
    """Hint printed by `agnes pull` (#2536, follow-up to #1979) when it
    declines to auto-snapshot an access-policied `server_only` table
    because the estimated scan either exceeds `access_policies.
    max_bytes_per_auto_snapshot` or could not be priced at all.

    `pull` never silently skips a policied table the way it silently skips
    an ordinary `server_only` one -- it names the table and points at the
    manual escape hatch with a narrower shape.
    """
    if estimated_scan_bytes is not None:
        reason = f"the estimated scan ({estimated_scan_bytes:,} bytes) exceeds the configured cost cap"
    else:
        reason = "its scan cost could not be estimated"
    return (
        f"`{table_id}` carries an access policy and has no local copy, but {reason}, "
        "so `agnes pull` did not auto-fetch it. Fetch a narrower slice yourself: "
        f'agnes snapshot create {table_id} --select ... --where "..."'
    )


def passthrough_copies_removed_notice(
    names: list[str], unattributed: list[str] | tuple[str, ...] = (), quarantine: str | None = None
) -> str:
    untraceable = sorted(set(unattributed))
    known = sorted(set(names) - set(untraceable))
    parts: list[str] = []
    if known:
        parts.append(
            f"Removed {len(known)} local copies of BigQuery data (BigQuery now reads as you): "
            f"{', '.join(known)}. Read them live with `agnes query`."
        )
    if untraceable:
        one = len(untraceable) == 1
        noun = "snapshot" if one else "snapshots"
        lead = f"Also moved {len(untraceable)} {noun}" if known else f"Moved {len(untraceable)} {noun}"
        tail = "" if known else " (BigQuery now reads as you)"
        where = quarantine or "user/snapshots/.passthrough-quarantine/"
        parts.append(
            f"{lead} whose source could not be told apart from BigQuery{tail} to {where}: "
            f"{', '.join(untraceable)}. Move {'it' if one else 'them'} back into user/snapshots/ if "
            f"{'it' if one else 'they'} came from another source."
        )
    return " ".join(parts)


def scan_truncated_error(table_id: str) -> str:
    """Shared error text for a `/api/v2/scan` response that carried
    `X-Agnes-Scan-Truncated: 1` (Devin review, PR #2618, rounds 6-7):
    `/api/v2/scan` silently truncates near `api.scan.max_result_bytes`
    (default 2 GiB), independent of any narrower cost cap a caller applied
    up front -- passing a cost check is never the same guarantee as
    getting the whole result back. Every caller that can end up writing
    this result to disk as if it were complete (`agnes pull`'s
    auto-snapshot, `agnes snapshot create`/`refresh`) shares this one
    message rather than three near-identical ones.
    """
    return (
        f"the server truncated `{table_id}`'s scan result before the whole table could be "
        f"fetched -- refusing to store an incomplete slice. Narrow the shape yourself with "
        f"--select/--where, or ask an admin to raise api.scan.max_result_bytes."
    )


def row_scope_note(row_scope: dict | None) -> str | None:
    """Render the `[scope]` disclosure line (table access policies §10) for
    an already-parsed ``row_scope`` envelope
    (``src/access_policy.py::row_scope_payload``), or ``None`` if absent.

    The single wording source every CLI surface that can read a policied
    table's rows shares -- `agnes query` (``row_scope`` in the JSON body),
    `agnes describe` (``sample.row_scope``), `agnes snapshot create`/`refresh`
    (parsed from the ``X-Agnes-Row-Scope`` header via
    :func:`row_scope_note_from_header`) -- so the note never drifts between
    them. Always render to stderr at the call site: "silent partial scope
    is forbidden" (command-ux.md) applies to row filtering exactly like it
    does to source scope, so json/csv stdout must stay clean.
    """
    if not isinstance(row_scope, dict):
        return None
    note = row_scope.get("note")
    if not note:
        return None
    return scope_line(note)


RESTRICTED_PREFIX = "[restricted] "


def restricted_line(row_scope: dict | None) -> str | None:
    """Render the machine-readable ``[restricted] <JSON array>`` stderr line
    for the tables ``row_scope.restricted_tables`` lists, or ``None`` when
    there are none.

    Each entry carries only ``table``, ``state``, ``card`` and ``packages``
    (``[{"slug", "name"}]``): the web chat parses it to show its access card
    for a Bash read (``web/src/features/package-access/packageAccessCardResult.ts``).
    """
    if not isinstance(row_scope, dict):
        return None
    entries = []
    for entry in row_scope.get("restricted_tables") or []:
        if not isinstance(entry, dict) or not entry.get("table"):
            continue
        line = {"table": entry["table"], "state": entry.get("state"), "card": entry.get("card")}
        if "request_access_packages" in entry:
            line["packages"] = [
                {"slug": p.get("slug"), "name": p.get("name")}
                for p in entry.get("request_access_packages") or []
                if isinstance(p, dict) and p.get("slug")
            ]
        entries.append(line)
    if not entries:
        return None
    return RESTRICTED_PREFIX + json.dumps(entries, separators=(",", ":"), ensure_ascii=False)


def row_scope_note_from_header(header_value: str | None) -> str | None:
    """Same disclosure line as :func:`row_scope_note`, for a caller that only
    has the raw ``X-Agnes-Row-Scope`` response header.

    ``POST /api/v2/scan`` (what `agnes snapshot create`/`refresh` call) has
    no JSON body to carry ``row_scope`` in, so it ships the same envelope as
    a JSON-encoded header instead (see ``app/api/v2_scan.py``). A missing or
    malformed header returns ``None`` rather than raising -- a disclosure
    header must never crash a snapshot fetch.
    """
    if not header_value:
        return None
    try:
        row_scope = json.loads(header_value)
    except (ValueError, TypeError):
        return None
    return row_scope_note(row_scope)


def refuse_profile_mismatch(exc, command: str) -> None:
    import typer

    from cli.profile import active_profile

    active = active_profile()
    typer.echo(f"error: {exc.user_message}", err=True)
    typer.echo(f"Run it on profile '{active}' server-side instead: agnes --profile {active} {command}", err=True)
    if exc.hint:
        typer.echo(exc.hint, err=True)
    raise typer.Exit(2)


def scope_line(text: str) -> str:
    from cli.profile import scope_prefix

    return f"[scope] {scope_prefix()}{text}"


_PURCHASED_ACCESS_HINTS = {
    "access_not_found": "No Purchased Access with that id that you can use. List yours: agnes wallet access list",
    "no_purchased_access": (
        "No Purchased Access you can use for this tool. Ask its manager to share one with you,"
        " or have an agent buy one: agnes wallet access buy"
    ),
    "access_tool_unknown": "Unknown tool. See an access's tools: agnes wallet access show <access_id>",
}


def purchased_access_hint(code: str) -> str | None:
    return _PURCHASED_ACCESS_HINTS.get(code)


def volatile_count_lines(counts: list[dict]) -> list[str]:
    return [
        f"Hard-coded count: '{count.get('excerpt', '')}'. Point to a metric or a query instead." for count in counts
    ]
