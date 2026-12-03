"""`agnes collections` — manage file corpora (Collections Slice 2).

Commands:
  create  --name ... [--description ...] [--json]
  edit    <id> [--name ...] [--description ...] [--slug ...] [--json]
  list    [--json]
  show    <id>       [--limit N] [--offset N] [--q TERM] [--json]
  upload    <id> <path...>   (multipart POST per file)
  cat       <id> <file_id>   [--offset N] [--limit N] [--json] [--raw]  (whole file by default)
  reingest  <id> <file_id>   (re-run ingestion for one file)
  rm        <id>       [--yes]
  rm-file   <id> <file_id>   [--yes]
"""

from __future__ import annotations

import json as json_lib
import time
from pathlib import Path
from typing import NoReturn

import typer

from cli.api_paths import encode_segment
from cli.commands.library import render_typed_error
from cli.query_hints import collection_file_not_found_hint
from cli.v2_client import (
    V2ClientError,
    api_delete,
    api_get_json,
    api_get_stream,
    api_patch_json,
    api_post_json,
    api_post_multipart,
)

collections_app = typer.Typer(help="Manage file collections (upload corpora)")


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _source_label(col: dict) -> str:
    """The connected system a collection mirrors, as the server labels it
    (``source.label`` — "SharePoint · Corp · Shared Documents/00_Customers"),
    or "uploaded" for a collection people add files to by hand. Shown on
    every list/show line so an analyst (and an agent reading the output)
    can tell a SharePoint mirror from an upload without opening it."""
    source = col.get("source") or {}
    return source.get("label") or "uploaded"


def _fmt_collection(col: dict) -> str:
    desc = col.get("description") or ""
    return f"{col['id']:20s}  {col.get('slug', ''):20s}  {_source_label(col):32s}  {col['name']}  {desc}"


# ---------------------------------------------------------------------------
# create
# ---------------------------------------------------------------------------


@collections_app.command("create", rich_help_panel="Manage Collections")
def create_collection(
    name: str = typer.Option(..., "--name", help="Collection name"),
    description: str | None = typer.Option(None, "--description", "-d", help="Description"),
    slug: str | None = typer.Option(None, "--slug", help="URL-safe slug (auto-generated if omitted)"),
    as_json: bool = typer.Option(False, "--json", help="Emit raw JSON"),
):
    """Create a new file collection (any signed-in user; you own what you create)."""
    payload: dict = {"name": name}
    if description is not None:
        payload["description"] = description
    if slug is not None:
        payload["slug"] = slug
    try:
        body = api_post_json("/api/collections", payload)
    except V2ClientError as exc:
        if as_json:
            render_typed_error(exc, as_json=True)
        typer.echo(str(exc), err=True)
        raise typer.Exit(1) from exc

    if as_json:
        typer.echo(json_lib.dumps(body, indent=2, default=str))
        return
    typer.echo(f"Created: id={body['id']}  slug={body.get('slug', '')}  name={body['name']}")


# ---------------------------------------------------------------------------
# edit
# ---------------------------------------------------------------------------


@collections_app.command("edit", rich_help_panel="Manage Collections")
def edit_collection(
    collection_id: str = typer.Argument(..., help="Collection id (col_...) from `collections list`"),
    name: str | None = typer.Option(None, "--name", help="New display name"),
    description: str | None = typer.Option(
        None,
        "--description",
        "-d",
        help='New description; pass an empty string ("") to clear it',
    ),
    slug: str | None = typer.Option(
        None, "--slug", help="New URL slug (normalized to \\[a-z0-9-]); changes the /library/<slug> URL"
    ),
    as_json: bool = typer.Option(False, "--json", help="Emit raw JSON"),
):
    """Edit a collection's name, description or slug.

    Allowed for the owner, or an admin on a full-surface credential (browser
    session, regular personal access token or --as-admin workspace).

    Only the options you pass are changed — anything omitted is left alone.
    Renaming does NOT move the slug, so links already handed out keep working;
    pass --slug as well when you want the URL to follow the name.
    """
    payload: dict = {}
    # Presence, not truthiness: `--description ""` is a deliberate clear, and
    # dropping it here would make that the one edit the CLI cannot express.
    if name is not None:
        payload["name"] = name
    if description is not None:
        payload["description"] = description
    if slug is not None:
        payload["slug"] = slug
    if not payload:
        typer.echo(
            "Nothing to change. Pass at least one of --name, --description, --slug "
            f"— e.g. agnes collections edit {collection_id} --name 'Q3 contracts'",
            err=True,
        )
        raise typer.Exit(1)

    try:
        body = api_patch_json(f"/api/collections/{collection_id}", payload)
    except V2ClientError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1) from exc

    if as_json:
        typer.echo(json_lib.dumps(body, indent=2, default=str))
        return
    typer.echo(
        f"Updated: id={body['id']}  slug={body.get('slug', '')}  name={body['name']}"
        f"  changed={','.join(sorted(payload))}"
    )


# ---------------------------------------------------------------------------
# list
# ---------------------------------------------------------------------------


@collections_app.command("list", rich_help_panel="Find and read")
def list_collections(
    as_json: bool = typer.Option(False, "--json", help="Emit raw JSON"),
):
    """List collections accessible to you (RBAC-filtered)."""
    try:
        body = api_get_json("/api/collections")
    except V2ClientError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1) from exc

    if as_json:
        typer.echo(json_lib.dumps(body, indent=2, default=str))
        return

    items = body.get("items", [])
    if not items:
        typer.echo("No collections found.")
        return
    typer.echo(f"{'ID':20s}  {'SLUG':20s}  {'SOURCE':32s}  NAME")
    for col in items:
        typer.echo(_fmt_collection(col))


# ---------------------------------------------------------------------------
# search
# ---------------------------------------------------------------------------


@collections_app.command("document-counts", rich_help_panel="Find and read")
def document_counts(
    collection_id: str = typer.Argument(..., help="Collection ID."),
    name: str | None = typer.Argument(
        None, help="Filename or title prefix, ignoring the prepared extension. Omit for every file."
    ),
    match: str = typer.Option("exact", help="Filename match: exact or prefix."),
    date_from: str | None = typer.Option(None, help="Earliest date in the filename, YYYY-MM-DD (inclusive)."),
    date_to: str | None = typer.Option(None, help="Latest date in the filename, YYYY-MM-DD (inclusive)."),
    word: str | None = typer.Option(None, help="Count whole-word occurrences, case-insensitive."),
    as_json: bool = typer.Option(False, "--json", help="Print counts and per-file evidence as JSON."),
):
    """Count matching files, distinct contents and whole-word occurrences.

    Server-only: the server holds the current Collection inventory and prepared text.
    """
    from cli.lib.document_query import document_counts_payload, protect_document_counts

    try:
        result = api_post_json(
            f"/api/collections/{encode_segment(collection_id)}/document-counts",
            document_counts_payload(name, match, date_from, date_to, word),
        )
    except V2ClientError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1) from exc
    output = protect_document_counts(result)
    if as_json:
        typer.echo(json_lib.dumps(output, ensure_ascii=False, indent=2))
        return
    if result["status"] != "complete":
        typer.echo(f"Incomplete ({result['reason']}).")
        typer.echo("source: server")
        return
    typer.echo(
        f"Matched {result['matched_files']} of {result['inventory_files']} visible files. "
        f"Distinct contents: {result['distinct_contents']}."
    )
    if word is not None:
        typer.echo(f"Occurrences: {result['total_occurrences']} in {result['files_with_word']} files.")
    for file in output["files"]:
        count = f"  {file['occurrences']}" if word is not None else ""
        typer.echo(f"{file['filename']}  {file['file_id']}{count}  {file['source_url'] or ''}")
    typer.echo("source: server")


@collections_app.command("exhaustive-query", rich_help_panel="Find and read")
def exhaustive_query(
    collection_id: str = typer.Argument(..., help="Primary pilot Collection ID."),
    operation: str = typer.Argument(..., help="list, sum, or join"),
    table: str = typer.Option(..., help="Named evidence table."),
    key: str = typer.Option(..., help="Unique record key in that table."),
    field: str = typer.Option(..., help="Value to list, sum, or resolve in the other table."),
    unit: str | None = typer.Option(None, help="Required for sum, e.g. USD."),
    unit_field: str | None = typer.Option(None, help="Column containing the unit for sum, e.g. currency."),
    join_table: str | None = typer.Option(None),
    join_key: str | None = typer.Option(None),
    join_field: str | None = typer.Option(None),
    version_field: str | None = typer.Option(None, help="Integer record revision column."),
    where_field: str | None = typer.Option(None, help="Column used to select records after revision resolution."),
    where_values: list[str] | None = typer.Option(
        None, "--where-value", help="Exact value in the selected column. Repeat for each required value."
    ),
    as_json: bool = typer.Option(False, "--json", help="Print the complete machine-readable result."),
    additional_collection_ids: list[str] | None = typer.Option(
        None, "--also", help="Include a second pilot Collection. Repeat as needed."
    ),
):
    """Compute a cited list, sum or relationship across complete evidence tables."""
    from cli.lib.document_query import document_query_payload, protect_document_query_result
    from src.mcp_tooling import fence_knowledge_text

    payload = document_query_payload(
        operation,
        table,
        key,
        field,
        unit,
        join_table,
        join_key,
        join_field,
        version_field,
        additional_collection_ids,
        unit_field=unit_field,
        where_field=where_field,
        where_values=where_values or None,
    )
    try:
        result = api_post_json(f"/api/collections/{encode_segment(collection_id)}/exhaustive-query", payload)
    except V2ClientError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1) from exc
    if as_json:
        typer.echo(json_lib.dumps(protect_document_query_result(result), ensure_ascii=False, indent=2))
        return
    if result["status"] != "complete":
        typer.echo(f"Incomplete ({result['reason']}).")
        return
    if result.get("total") is not None:
        typer.echo(f"Total: {result['total']} {result['unit']}")
    if not result["items"]:
        typer.echo("No matching records.")
    for item in result["items"]:
        values = json_lib.dumps(item["values"], ensure_ascii=False)
        citations = ", ".join(f"{c['file_id']}:{c['line']} @ {c['revision']}" for c in item["citations"])
        typer.echo(f"{fence_knowledge_text(values)}  {citations}")


def _echo_mentions(mentions: dict) -> None:
    from cli.lib.terminal_text import terminal_plain
    from src.artifacts.agent_access import fence_untrusted
    from src.mcp_tooling import KNOWLEDGE_CONTENT_NOTICE

    status = mentions["status"]
    if reason := mentions.get("reason"):
        status = f"{status}: {reason}"
    if "documents" not in mentions:
        typer.echo(f"No count ({status}).")
        return
    documents, listed = mentions["documents"], mentions["listed"]
    typer.echo(f"{documents} document(s) mention a counted word or phrase ({status}).")
    if mentions.get("unread_files"):
        typer.echo(f"  {mentions['unread_files']} file(s) have no searchable text and were not counted.")
    typer.echo(KNOWLEDGE_CONTENT_NOTICE)
    typer.echo("  Counted: " + fence_untrusted(terminal_plain(json_lib.dumps(mentions["counted"], ensure_ascii=False))))
    if len(listed) < documents:
        typer.echo(f"  Showing {len(listed)} of {documents} documents.")
    for item in listed:
        typer.echo(f"  {item['file_id']}  " + fence_untrusted(terminal_plain(f"{item['filename']}: {item['snippet']}")))


@collections_app.command("search", rich_help_panel="Find and read")
def search_collections(
    query: str = typer.Argument(..., help="Search query"),
    k: int = typer.Option(10, "--k", "--limit", help="Max results"),
    collection_id: str | None = typer.Option(None, "--collection", "-c", help="Restrict to one collection id"),
    path_prefix: str | None = typer.Option(
        None,
        "--path-prefix",
        help="Restrict to files under this folder path (e.g. '00_Customers/Acme/')",
    ),
    formats: list[str] | None = typer.Option(
        None,
        "--format",
        help="Only files of this format (extension without the dot, e.g. pdf); repeat for several",
    ),
    count_mentions: list[str] | None = typer.Option(
        None,
        "--count-mentions",
        help="Also count the documents that mention this word or phrase; repeat for other words or word forms",
    ),
    as_json: bool = typer.Option(False, "--json", help="Emit raw JSON"),
):
    """Hybrid search across your accessible collections (RBAC-filtered).

    `--path-prefix` narrows to one folder inside the collections in scope. A
    crawled bucket is routinely ONE collection holding every client's
    documents, so `--collection` alone cannot separate them; list the files
    first (`agnes collections show <id> --q <client>`) to see the paths.
    """
    params: dict = {"q": query, "k": k}
    if collection_id:
        params["corpus_id"] = collection_id
    # Blank means "no filter", never "match nothing" — same rule as `--q` on
    # `collections show` and as `corpus_id` server-side.
    prefix_clean = (path_prefix or "").strip()
    if prefix_clean:
        params["path_prefix"] = prefix_clean
    format_clean = [f.strip() for f in (formats or []) if f and f.strip()]
    if format_clean:
        params["format"] = format_clean
    if count_mentions:
        params["count_mentions"] = count_mentions
    try:
        body = api_get_json("/api/collections/search", **params)
    except V2ClientError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1) from exc

    from src.mcp_tooling import fence_knowledge_text, mark_knowledge_json

    if as_json:
        typer.echo(json_lib.dumps(mark_knowledge_json(body), indent=2, default=str))
        return
    results = body.get("results", [])
    if note := (body.get("indexing") or {}).get("note"):
        typer.echo(note, err=True)
    if mentions := body.get("mentions"):
        _echo_mentions(mentions)
    if not results:
        # Name the narrowing that was in effect. The command-UX standard's
        # "silent partial scope is forbidden" rule applies here even though
        # the user asked for the narrowing: a bare "No matches." cannot be
        # told apart from "your prefix matched no folder", which sends
        # someone rewording a query when the path was the problem.
        if prefix_clean:
            typer.echo(f"No matches under '{prefix_clean}'.")
            typer.echo("  (searched only files whose path starts with that prefix — it is matched")
            typer.echo("   literally and is case-sensitive. Drop --path-prefix to search everything,")
            typer.echo("   or `agnes collections show <id> --q <term>` to see the real paths.)")
        else:
            typer.echo("No matches.")
        if format_clean and body.get("searched_collections"):
            listed = ", ".join(f.lstrip(".").upper() for f in format_clean)
            typer.echo(f"  (searched only {listed} files. Drop --format to search every format.)")
        return
    lines = []
    for r in results:
        loc = r.get("filename") or r.get("file_id")
        page = f" p.{r['page']}" if r.get("page") else ""
        changed = " · ".join(str(v) for v in (str(r.get("modified_at") or "")[:10], r.get("modified_by")) if v)
        changed = f" ({changed})" if changed else ""
        lines.append(f"[{r.get('score')}] {loc} #{r.get('ordinal')}{page}{changed}: {(r.get('text') or '')[:120]}")
    typer.echo(fence_knowledge_text("\n".join(lines)))


# ---------------------------------------------------------------------------
# show
# ---------------------------------------------------------------------------


@collections_app.command("show", rich_help_panel="Find and read")
def show_collection(
    collection_id: str = typer.Argument(..., help="Collection ID (e.g. col_abc123)"),
    limit: int = typer.Option(25, "--limit", help="Max files to show in this page (server clamps to 1-200)"),
    offset: int = typer.Option(0, "--offset", help="Skip this many files (for pagination)"),
    q: str | None = typer.Option(None, "--q", help="Filter files by a filename/path substring (case-insensitive)"),
    as_json: bool = typer.Option(False, "--json", help="Emit raw JSON"),
):
    """Show detail + a page of files for a collection.

    The file list is paginated (default 25) — a large collection can hold
    far more files than fit on one page. When the footer says the list was
    cut short, pass the suggested `--offset` for the next page. `--q`
    filters by a filename/path substring; it does not search file
    CONTENTS — use `agnes collections search` for that.
    """
    try:
        detail = api_get_json(f"/api/collections/{collection_id}")
    except V2ClientError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1) from exc

    # A blank `--q` means "no filter", never "match nothing" — omit it
    # entirely rather than sending `q=""` to the server.
    q_clean = (q or "").strip()
    params: dict = {"limit": limit, "offset": offset}
    if q_clean:
        params["q"] = q_clean
    try:
        files_page = api_get_json(f"/api/collections/{collection_id}/files", **params)
    except V2ClientError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1) from exc

    files = files_page.get("files", [])
    total = files_page.get("total", len(files))
    page_limit = files_page.get("limit", limit)
    page_offset = files_page.get("offset", offset)

    if as_json:
        out = dict(detail)
        out.pop("files_total", None)
        out.pop("files_truncated", None)
        out["files"] = files
        out["total"] = total
        out["limit"] = page_limit
        out["offset"] = page_offset
        typer.echo(json_lib.dumps(out, indent=2, default=str))
        return

    typer.echo(f"ID:          {detail['id']}")
    typer.echo(f"Slug:        {detail.get('slug', '')}")
    typer.echo(f"Name:        {detail['name']}")
    if detail.get("description"):
        typer.echo(f"Description: {detail['description']}")
    typer.echo(f"Source:      {_source_label(detail)}")
    typer.echo(f"Created by:  {detail.get('created_by', '')}")

    typer.echo(f"\nFiles ({total}):")
    if not files:
        if q_clean:
            typer.echo(f"  (none matched --q {q_clean!r} — try a different term, or drop --q to see all files)")
        elif page_offset and total:
            # Paged past the end. "(none)" here would contradict the count on
            # the line above and read as an empty collection, which is the
            # expensive thing to misdiagnose (Devin Review on #2062).
            typer.echo(
                f"  (no files at --offset {page_offset} — the collection holds {total}; use --offset 0 to start over)"
            )
        else:
            typer.echo("  (none)")
        return
    typer.echo(f"  {'FILE_ID':20s}  {'STATUS':10s}  {'SIZE':8s}  FILENAME")
    for f in files:
        size = f.get("size_bytes") or 0
        typer.echo(f"  {f['file_id']:20s}  {f['processing_status']:10s}  {size:8d}  {f['filename']}")

    shown_through = page_offset + len(files)
    if shown_through < total:
        typer.echo(f"\nShowing {len(files)} of {total} files. Use --offset {shown_through} for the next page.")


# ---------------------------------------------------------------------------
# upload
# ---------------------------------------------------------------------------


@collections_app.command("upload", rich_help_panel="Manage files")
def upload_files(
    collection_id: str = typer.Argument(..., help="Collection ID"),
    paths: list[Path] = typer.Argument(
        ...,
        exists=True,
        file_okay=True,
        dir_okay=False,
        readable=True,
        help="One or more local file paths to upload",
    ),
    logical_path: str | None = typer.Option(
        None,
        "--path",
        help="Logical id for upsert (single file only). Re-uploading the same "
        "--path REPLACES the existing file instead of adding a duplicate.",
    ),
):
    """Upload one or more files into a collection.

    Each file is sent as a separate request.  The server's extension
    allowlist determines whether a file lands as ``pending`` (tier1/tier2)
    or ``rejected`` (unsupported type).

    Pass ``--path`` to give a single file a stable logical identity so
    re-uploading it upserts (replaces) rather than duplicates.
    """
    if logical_path is not None and len(paths) != 1:
        typer.echo("--path can only be used when uploading a single file", err=True)
        raise typer.Exit(2)
    any_error = False
    for path in paths:
        fname = path.name
        file_bytes = path.read_bytes()
        files = {
            "files": (fname, file_bytes, "application/octet-stream"),
        }
        data = {"paths": logical_path} if logical_path is not None else None
        try:
            results = api_post_multipart(f"/api/collections/{collection_id}/files", files=files, data=data)
        except V2ClientError as exc:
            # api_post_multipart raises on ALL 4xx, INCLUDING 422. The upload
            # endpoint returns 422 with the full per-file result list when some
            # files are rejected — recover it from the error body so the user
            # still sees which files succeeded vs were rejected.
            if exc.status_code == 422 and isinstance(exc.body, list):
                results = exc.body
                any_error = True
            else:
                typer.echo(f"  {fname}: ERROR — {exc}", err=True)
                any_error = True
                continue

        # results is the per-file list (200, or 422 recovered above).
        if isinstance(results, list):
            for row in results:
                status = row.get("processing_status", "?")
                fid = row.get("file_id", "?")
                typer.echo(f"  {row.get('filename', fname)}: {status} (file_id={fid})")
                if status == "rejected":
                    any_error = True
        else:
            typer.echo(str(results))

    if any_error:
        raise typer.Exit(1)


# ---------------------------------------------------------------------------
# reingest
# ---------------------------------------------------------------------------


# One page of a file's text as the server hands it out — the per-call cap
# `GET …/preview` enforces so a single read cannot flood a context window.
# `cat` follows `next_offset` across pages, so this is a page size, not a
# limit on what the command prints.
PREVIEW_PAGE_CHARS = 20_000


@collections_app.command("cat", rich_help_panel="Find and read")
def cat_file(
    collection_id: str = typer.Argument(..., help="Collection id (col_...)"),
    file_id: str = typer.Argument(..., help="File id (cf_...) from `collections show`"),
    chunk_id: str | None = typer.Option(None, "--chunk-id", help="Read a search chunk and its neighbors"),
    offset: int = typer.Option(0, "--offset", min=0, help="Character offset to start reading from"),
    limit: int | None = typer.Option(
        None, "--limit", min=1, help="Print at most N characters (default: the whole file)"
    ),
    as_json: bool = typer.Option(False, "--json", help="Emit one page of the raw preview payload"),
    raw: bool = typer.Option(
        False, "--raw", help="Print the text byte-exact, with no untrusted-content notice or fence (for `> file`)"
    ),
):
    """Read a collection file or the chunks around a search result.

    Use --chunk-id with the chunk_id from collections search --json to read just
    the matching chunk and its neighbors. Offsets then refer to that window.

    The companion to `collections search`: search finds a file when you know
    a word inside it, this reads one you can already name. The server hands
    the text out in pages of ~20k characters; `cat` follows them to the end
    and prints everything. `--offset N` starts N characters in, `--limit N`
    stops after N characters (and says so on stderr rather than handing back
    a silent prefix), `--json` emits a single page as the server sent it.

    The text was written by whoever authored the file, so by default it is
    printed as UNTRUSTED content: a notice line, then the text between two
    ``<<<UNTRUSTED_ARTIFACT_CONTENT <nonce>>>>`` fence lines (unchanged
    between them). ``--raw`` prints the text byte-exact instead, and
    ``--json`` adds ``untrusted`` and ``notice`` to the page.
    """
    from src.mcp_tooling import fence_knowledge_text, mark_knowledge_json, require_chunk_preview

    path = f"/api/collections/{collection_id}/files/{file_id}/preview"

    def _page(at: int, want: int | None) -> dict:
        params: dict = {"offset": at}
        if chunk_id is not None:
            params["chunk_id"] = chunk_id
        if want is not None:
            params["limit"] = min(want, PREVIEW_PAGE_CHARS)
        try:
            return require_chunk_preview(api_get_json(path, **params), chunk_id)
        except (ValueError, V2ClientError) as exc:
            typer.echo(str(exc), err=True)
            raise typer.Exit(1) from exc

    if as_json:
        typer.echo(json_lib.dumps(mark_knowledge_json(_page(offset, limit)), indent=2, default=str))
        return

    out = _page(offset, limit)
    # Key on the TEXT, not on `kind`. `kind` is the browser modal's switch
    # (draw an image, embed a PDF, print text) — a PDF comes back
    # `kind="pdf"` and still carries the ingested text a reader here wants.
    # Gating on `kind == "text"` refused exactly the format this command
    # exists for.
    text = out.get("text")
    if text is None or out.get("reason"):
        # `reason` is the server's own sentence for "indexed yet?", "rejected",
        # "no extractable text" — relaying it beats inventing a summary.
        typer.echo(out.get("reason") or "No text preview is available for this file.", err=True)
        raise typer.Exit(1)
    total = out.get("total_chars") or 0
    if not text and total and offset >= total:
        # An empty PAGE of a file that has text is the caller's offset past
        # the end — not "no text", which is what the sentence above claims.
        typer.echo(
            f"Offset {offset} is past the end of this file's text "
            f"({total} characters; valid offsets are 0..{total - 1}).",
            err=True,
        )
        raise typer.Exit(1)

    at = offset
    remaining = limit
    printed = 0
    pages: list[str] = []
    while True:
        text = out.get("text") or ""
        if raw:
            typer.echo(text, nl=False)
        else:
            pages.append(text)
        printed += len(text)
        if remaining is not None:
            remaining -= len(text)
        nxt = out.get("next_offset")
        # Stop at the end, at the caller's limit, or on a server that does
        # not advance — a page that points at itself must not spin us.
        if nxt is None or nxt <= at or (remaining is not None and remaining <= 0):
            break
        at = nxt
        out = _page(at, remaining)
    if not raw:
        typer.echo(fence_knowledge_text("".join(pages)))

    if out.get("truncated"):
        nxt = out.get("next_offset")
        if nxt is not None:
            hint = f"Re-run the same command with `--offset {nxt}` to continue, or remove `--limit`."
        else:
            # The server's own byte window on a very large plain-text file:
            # the text goes on, but not through this endpoint.
            hint = (
                "The server reads only the beginning of a very large text file; use "
                f"`agnes collections search <term> --collection {collection_id}` to reach the rest."
            )
        typer.echo(f"\n[truncated] Printed {printed} characters from offset {offset}. {hint}", err=True)


@collections_app.command("download", rich_help_panel="Find and read")
def download_file(
    collection_id: str = typer.Argument(..., help="Collection id (col_...)"),
    file_id: str = typer.Argument(..., help="File id (cf_...) from `collections show`"),
    out: Path | None = typer.Option(
        None,
        "--out",
        help="Where to save: a file path, or a directory (default: the file's own name in the current directory)",
    ),
    force: bool = typer.Option(False, "--force", help="Overwrite an existing local file"),
    as_json: bool = typer.Option(False, "--json", help="Emit the saved path and size as JSON"),
):
    """Save one file's original bytes to disk (requires access to the collection).

    `cat` prints the text Agnes extracted; this writes the file exactly as it
    was uploaded — a docx, xlsx, pptx, csv, zip, eml or any other format —
    streaming to disk without holding it in memory.
    """
    base = f"/api/collections/{encode_segment(collection_id)}/files/{encode_segment(file_id)}"

    def _fail(exc: V2ClientError) -> NoReturn:
        typer.echo(str(exc), err=True)
        if exc.status_code == 404:
            typer.echo(collection_file_not_found_hint(collection_id), err=True)
        raise typer.Exit(1)

    dest = out
    if dest is None or dest.is_dir():
        try:
            filename = api_get_json(f"{base}/preview", limit=1).get("filename") or file_id
        except V2ClientError as exc:
            _fail(exc)
        name = Path(str(filename).replace("\\", "/")).name or file_id
        dest = (dest or Path()) / name
    if dest.exists() and not force:
        typer.echo(f"'{dest}' already exists. Use --force to overwrite or --out to pick another path.", err=True)
        raise typer.Exit(1)
    try:
        written = api_get_stream(f"{base}/raw", str(dest), overwrite=force)
    except FileExistsError:
        typer.echo(f"'{dest}' already exists. Use --force to overwrite or --out to pick another path.", err=True)
        raise typer.Exit(1) from None
    except V2ClientError as exc:
        _fail(exc)
    if as_json:
        typer.echo(json_lib.dumps({"path": str(dest), "size_bytes": written}, indent=2))
    else:
        typer.echo(f"Downloaded {written:,} bytes to {dest}")


@collections_app.command("reingest", rich_help_panel="Manage files")
def reingest_file(
    collection_id: str = typer.Argument(..., help="Collection id (col_...)"),
    file_id: str = typer.Argument(..., help="File id (cf_...) from `collections show`"),
):
    """Re-run ingestion for one file (requires access to the collection; after fixing the file or config)."""
    try:
        out = api_post_json(f"/api/collections/{collection_id}/files/{file_id}/reingest", {})
    except V2ClientError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1) from exc
    typer.echo(f"reingest queued: {out.get('file_id', file_id)} status={out.get('processing_status', '?')}")


_REINDEX_POLL_S = 3.0
_REINDEX_WAIT_S = 20 * 60
_REINDEX_SIZE_NOTES = {
    "notice": "Reindexing it may take several minutes. A subfolder is faster.",
    "warning": "Reindexing it may take hours. Reindex a subfolder instead if you can.",
}


def _reindex_status_line(status: dict) -> str:
    counts = status.get("counts") or {}
    line = f"{status['job_id']}  {status['state']}  {status.get('path', '')}"
    if counts:
        line += (
            f"  indexed={counts['files_indexed']} unchanged={counts['files_unchanged']}"
            f" removed={counts['files_removed']} failed={counts['files_failed']}"
        )
    if status.get("error"):
        line += f"  error={status['error']}"
    if status.get("up_to_date_as_of"):
        line += f"  up_to_date_as_of={status['up_to_date_as_of']}"
    if status.get("permission_check") == "waiting":
        line += "  new and changed files appear after a permission check"
    return line


@collections_app.command("reindex-folder", rich_help_panel="Manage files")
def reindex_folder(
    collection_id: str = typer.Argument(..., help="Collection id (col_...)"),
    path: str = typer.Argument(
        "", help="Folder path inside the SharePoint library (e.g. Projects/Aurora), or a SharePoint link to the folder"
    ),
    job: str = typer.Option("", "--job", help="Show (or --wait for) an earlier reindex instead of starting one"),
    wait: bool = typer.Option(False, "--wait", help="Wait until the reindex has finished"),
    yes: bool = typer.Option(False, "--yes", help="Start even when the folder holds more than 5,000 files"),
    as_json: bool = typer.Option(False, "--json", help="Print the API response as JSON"),
):
    """Reindex one SharePoint folder of a collection now, apart from the background sync (any reader of the collection)."""
    base = f"/api/collections/{encode_segment(collection_id)}/folder-reindex"
    if not job and not path:
        typer.echo("Give a folder path to reindex, or --job <id> to follow an earlier reindex.", err=True)
        raise typer.Exit(2)
    try:
        if not job:
            target = {"link": path} if path.startswith("https://") else {"path": path}
            queued = api_post_json(base, {**target, "confirm_large": yes})
            job = queued["job_id"]
            if not as_json:
                typer.echo(
                    f"reindex queued: {job}  about {queued['files_in_folder']:,} file(s) in {queued.get('path') or 'the folder'}"
                )
                if queued.get("size_level"):
                    typer.echo(_REINDEX_SIZE_NOTES[queued["size_level"]])
        status = api_get_json(f"{base}/{encode_segment(job)}")
        deadline = time.monotonic() + _REINDEX_WAIT_S
        while wait and status["state"] in ("queued", "running") and time.monotonic() < deadline:
            time.sleep(_REINDEX_POLL_S)
            status = api_get_json(f"{base}/{encode_segment(job)}")
    except V2ClientError as exc:
        body = exc.body if isinstance(exc.body, dict) else {}
        if exc.status_code == 409 and body.get("error") == "folder_is_large":
            if as_json:
                typer.echo(json_lib.dumps(body, indent=2))
                raise typer.Exit(1) from None
            typer.echo(
                f"{body.get('path') or 'The folder'} holds about {body['files_in_folder']:,} files. "
                f"{_REINDEX_SIZE_NOTES[body['size_level']]} Nothing was started; add --yes to start it anyway.",
                err=True,
            )
            raise typer.Exit(1) from None
        typer.echo(str(exc), err=True)
        if "folder_not_reindexable" in str(exc):
            typer.echo(
                "Use a folder path the collection shows in its file paths "
                f"(`agnes collections show {collection_id}`), inside a part you can read.",
                err=True,
            )
        raise typer.Exit(1) from None
    if as_json:
        typer.echo(json_lib.dumps(status, indent=2))
    else:
        typer.echo(_reindex_status_line(status))
    if status["state"] == "failed":
        raise typer.Exit(1)
    if wait and status["state"] in ("queued", "running"):
        typer.echo(
            f"Still {status['state']} after {_REINDEX_WAIT_S // 60} minutes; "
            f"follow it with `agnes collections reindex-folder {collection_id} --job {job} --wait`.",
            err=True,
        )
        raise typer.Exit(1)


# ---------------------------------------------------------------------------
# rm
# ---------------------------------------------------------------------------


@collections_app.command("rm", rich_help_panel="Manage Collections")
def remove_collection(
    collection_id: str = typer.Argument(..., help="Collection ID to delete"),
    yes: bool = typer.Option(False, "--yes", "-y", help="Skip confirmation"),
):
    """Delete a collection and purge its documents.

    The collection leaves the Library at once. Its text, chunks, stored files
    and the graph claims taken from them are deleted in the background and
    cannot be restored.

    Allowed for the owner, or an admin on a full-surface credential (browser
    session, regular personal access token or --as-admin workspace).
    """
    if not yes:
        confirmed = typer.confirm(f"Delete collection {collection_id} and permanently remove its documents?")
        if not confirmed:
            raise typer.Abort()
    try:
        api_delete(f"/api/collections/{collection_id}")
    except V2ClientError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1) from exc
    typer.echo(f"Deleted: {collection_id} (its documents are being purged in the background)")


# ---------------------------------------------------------------------------
# rm-file
# ---------------------------------------------------------------------------


@collections_app.command("rm-file", rich_help_panel="Manage files")
def remove_file(
    collection_id: str = typer.Argument(..., help="Collection id (col_...)"),
    file_id: str = typer.Argument(..., help="File id (cf_...) from `collections show`"),
    yes: bool = typer.Option(False, "--yes", "-y", help="Skip confirmation"),
):
    """Delete one file from a collection (requires access to the collection)."""
    if not yes:
        confirmed = typer.confirm(f"Delete file {file_id} from {collection_id}?")
        if not confirmed:
            raise typer.Abort()
    try:
        api_delete(f"/api/collections/{collection_id}/files/{file_id}")
    except V2ClientError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1) from exc
    typer.echo(f"Deleted file: {file_id}")
