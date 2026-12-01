"""`agnes library` — the unified Library view, as the web shows it.

A façade (spec §5.1, decision 5): `agnes stack`, `agnes marketplace`,
`agnes my-stack` and `agnes catalog` stay exactly as they are and remain the
specialist commands. This wraps the SAME server model through
`GET /api/library` — it never shells out to another CLI command, and it
never re-derives what the server already decided (the row set, the Access
column's `available`/`reason`, the paging, the default page size).
"""

from __future__ import annotations

import json as json_lib
import re
from pathlib import Path
from typing import NoReturn

import typer

from cli.api_paths import encode_path_value, encode_segment
from cli.auth_errors import AuthError, emit
from cli.query_hints import collection_name_conflict_hint
from cli.v2_client import V2ClientError, api_delete, api_get_json, api_post_json, api_post_multipart

library_app = typer.Typer(
    help=(
        "Browse everything your agents can draw on (the web's Library) — "
        "see `agnes stack`, `agnes marketplace`, `agnes my-stack` and `agnes catalog` for the specialist views"
    )
)


def _unwrap_typed_error(exc: V2ClientError) -> tuple[str, str, str | None]:
    """(code, message, reason) from a server error, unwrapping FastAPI's own
    envelope.

    Every typed error this route family raises is `HTTPException(status,
    detail={"error": <code>, "message": <str>})` (`app/api/library.py`) —
    FastAPI always serializes that as `{"detail": {"error", "message"}}` on
    the wire, so `exc.body` (the raw parsed JSON — see `cli/v2_client.py`'s
    `_parse_error_body`) never has `error`/`message` at its OWN top level.
    task-3-review I-1: a caller that read `exc.body` directly (skipping this
    unwrap) got `code="request_failed"` and a message that was a Python
    dict repr of the whole body, for every 4xx this CLI ever raised.

    `reason` is `None` for every error this CLI raised before Task 4 —
    only `unsupported_action` (the membership refusal, `app/api/
    library.py::_refuse`) carries one (`admin_only`, `required_by_admin`,
    `unsupported_kind`, `interactive_session_required`) — so callers that
    only care about `(code, message)` can keep unpacking two values by
    ignoring the third.

    One shared helper (`agnes library list`, `show`, `add`, `remove`) so the
    unwrap is written, and can drift, in exactly one place — progress.md's
    cross-plan contract: typed CLI errors are `{"error": "<code>",
    "message": "..."}` at top level, `reason` additive when present
    (task-4-review I-1). Falls back to `("request_failed", str(exc), None)`
    for any other shape (a body with no `detail` dict, or one whose
    `detail` isn't a typed error dict) so an unrecognized error still
    degrades to something readable rather than raising.
    """
    raw = exc.body if isinstance(exc.body, dict) else {}
    body = raw["detail"] if isinstance(raw.get("detail"), dict) else raw
    code = body.get("error") or "request_failed"
    message = body.get("message") or str(exc)
    reason = body.get("reason")
    return code, message, reason


def render_typed_error(
    exc: V2ClientError | AuthError,
    *,
    as_json: bool,
    override: tuple[str, str, str | None] | None = None,
    cleanup: tuple[str, bool] | None = None,
    hint: str | None = None,
) -> NoReturn:
    """Print one typed CLI error and stop.

    A 401 through `cli/v2_client.py` now arrives as `cli.auth_errors.
    AuthError` (`NotSignedIn` / `CredentialExpired`, spec §5.2/§5.8) rather
    than a plain `V2ClientError` — routed here through the SAME renderer
    (`cli.auth_errors.emit`) every other typed-error command uses, so the
    credential vocabulary is defined once and cannot drift between `agnes
    auth`, `agnes library` and `agnes chat`.

    For every other error, under `--json` the top-level `{"error": "<code>",
    "message": "..."}` shape every typed CLI error uses (progress.md
    cross-plan contract), plus `"reason": <reason>` when the server sent one
    (additive — a client that only reads `error`/`message` is unaffected);
    otherwise the plain message text, with the reason (or, lacking one, the
    code) in parentheses — see `_unwrap_typed_error`. Always raises
    `typer.Exit` — there is no return path, only a stop.

    `override` supplies a client-synthesized `(code, message, reason)`
    instead of unwrapping `exc.body` — for a server error shape this route
    family does not itself use (e.g. `POST /api/collections`'s bare-string
    409, see `agnes library upload`'s `_collection_slug_conflict`). Kept on
    this ONE shared renderer (task-11 review M-5) rather than duplicated at
    each call site that needs it, same reasoning as `_unwrap_typed_error`'s
    own "written in exactly one place" docstring.

    `cleanup` reports a best-effort compensating action this caller already
    took before calling in (`agnes library upload`'s orphan-collection
    delete, task-11 review I-1): `(resource_id, succeeded)`. Folded into
    `message` for the human form and added as `collection_id`/
    `collection_deleted` for `--json` — additive, never changes `code` or
    `reason`."""
    if isinstance(exc, AuthError):
        emit(exc, as_json=as_json)
    code, message, reason = override if override is not None else _unwrap_typed_error(exc)
    if cleanup is not None:
        collection_id, deleted = cleanup
        message = (
            f"{message} The collection created for it ({collection_id}) was deleted."
            if deleted
            else (
                f"{message} Could not delete the collection created for it ({collection_id}) — "
                f"remove it yourself: agnes collections rm {collection_id}"
            )
        )
    if as_json:
        body: dict = {"error": code, "message": message}
        if reason:
            body["reason"] = reason
        if cleanup is not None:
            body["collection_id"], body["collection_deleted"] = cleanup
        if hint:
            body["hint"] = hint
        typer.echo(json_lib.dumps(body))
    else:
        # `reason` names WHY a membership refusal happened (`admin_only`,
        # `required_by_admin`, `unsupported_kind`,
        # `interactive_session_required`) — the thing a reader acts on
        # (ask an admin vs. stop asking). Every other typed error (e.g.
        # `list`/`show`'s `not_found`) has no `reason`, so this falls back
        # to the top-level `code` exactly as before Task 4's CLI leg fix.
        typer.echo(f"{message} ({reason or code})", err=True)
        if hint:
            typer.echo(hint, err=True)
    raise typer.Exit(1)


def _continuation_command(
    cursor: str,
    search: str,
    tab: str | None,
    section: str | None,
    filters: list[str],
    sort: str | None,
    in_stack: bool,
    limit: int | None,
) -> str:
    """The `agnes library list ...` line that fetches the NEXT page of THIS
    result set — every option that shaped the current page, plus the cursor.

    A cursor is an offset into one exact ordered result set. Printing it
    alone (the original form) told the caller to apply page two's offset to
    a different, unfiltered list: duplicated, skipped or unrelated rows
    (Devin Review on #2529). Quoted with `shlex.quote` so a term with
    spaces, or a filter value with shell metacharacters, survives being
    pasted back into a shell.
    """
    import shlex

    parts = ["agnes", "library", "list"]
    if search:
        parts.append(shlex.quote(search))
    if tab:
        parts += ["--tab", shlex.quote(tab)]
    if section:
        parts += ["--section", shlex.quote(section)]
    for f in filters:
        parts += ["--filter", shlex.quote(f)]
    if sort:
        parts += ["--sort", shlex.quote(sort)]
    if in_stack:
        parts.append("--in-stack")
    if limit is not None:
        parts += ["--limit", str(limit)]
    parts += ["--cursor", shlex.quote(cursor)]
    return " ".join(parts)


@library_app.command("list")
def library_list(
    # The canonical search-term shape for a read/find command
    # (`.claude/skills/agnes-conventions/references/command-ux.md` → Flag
    # vocabulary: "search term | positional argument"). `--query` stays as
    # the option form every existing caller and doc already uses.
    term: str = typer.Argument("", help="Search your Library (the same thing --query passes)"),
    query: str = typer.Option("", "--query", help="Option form of the positional search term"),
    tab: str | None = typer.Option(None, "--tab", help="knowledge | capabilities"),
    section: str | None = typer.Option(None, "--section", help="Section key, e.g. data_package, plugin"),
    filters: list[str] = typer.Option([], "--filter", help="kind=<k> | not_added | yours | shared (repeatable)"),
    sort: str | None = typer.Option(None, "--sort", help="Sort key (the web's eight options)"),
    in_stack: bool = typer.Option(False, "--in-stack", help="Only what your agents already use"),
    # None means "let the server pick" (LIBRARY_DEFAULT_PAGE_SIZE,
    # app/library_model.py) — the CLI never mirrors that constant as its own
    # literal, so raising the server default reaches every caller that
    # omits --limit without a matching CLI change (Finding 2, task-2-review).
    limit: int | None = typer.Option(None, "--limit", help="Rows per page (server default when omitted)"),
    cursor: str | None = typer.Option(None, "--cursor", help="Continue from a previous page's next_cursor"),
    as_json: bool = typer.Option(False, "--json", help="Emit the server body verbatim"),
):
    """List your Library — Knowledge and Capabilities, as the web groups them.

    Server-only, like every Library read: these rows are server app-state
    (grants, stack membership, store/marketplace registries), never
    something `agnes pull` mirrors locally, so there is no `--scope` to
    offer — see the command-UX playbook's "Server-only reads" table.

    The search term is positional (`agnes library list plugin`); `--query`
    is the same thing in option form, and the positional wins if both are
    given.
    """
    search = term or query
    params: dict = {"query": search, "filter": list(filters), "in_stack": in_stack}
    if limit is not None:
        params["limit"] = limit
    if tab:
        params["tab"] = tab
    if section:
        params["section"] = section
    if sort:
        params["sort"] = sort
    if cursor:
        params["cursor"] = cursor
    try:
        body = api_get_json("/api/library", **params)
    except (V2ClientError, AuthError) as exc:
        render_typed_error(exc, as_json=as_json)

    if as_json:
        typer.echo(json_lib.dumps(body, indent=2, default=str))
        return

    # A degraded response is still rendered below — everything that DID load
    # is genuinely usable (same principle as the web page's own banner,
    # `library.html`'s `library_load_errors`) — but the caller must be told
    # the list may be short, not left to read a partial Library as a
    # complete one.
    for err in body.get("load_errors", []):
        section_label = err.get("section", "part of your library") if isinstance(err, dict) else str(err)
        typer.echo(f"Warning: {section_label} could not be loaded — the list below may be incomplete.", err=True)

    counts = body.get("counts", {})
    typer.echo(
        f"Knowledge: {counts.get('knowledge', 0)}   Capabilities: {counts.get('capabilities', 0)}   "
        f"Agents use it: {counts.get('in_stack', 0)}"
    )
    for tab_body in body.get("tabs", []):
        typer.echo(f"\n{tab_body['label']}")
        for sec in tab_body.get("sections", []):
            typer.echo(f"  {sec['label']} ({sec['total']})")
            for row in sec.get("rows", []):
                access = row.get("access", {})
                state = access.get("label") or (access.get("actions", {}).get("add", {}).get("label") or "")
                owner_label = (row.get("owner") or {}).get("label") or ""
                sharing_label = (row.get("sharing") or {}).get("label") or ""
                typer.echo(
                    f"    {row['kind']:14s} {row['id']:28s} {row['name']:40.40s} "
                    f"{owner_label:16.16s} {sharing_label:14.14s} {state}"
                )
    if body.get("next_cursor"):
        # The continuation must carry EVERY option that defined this result
        # set, not just the cursor (Devin Review on #2529): the cursor is an
        # offset into the exact ordered set the first request computed, so a
        # bare `--cursor` would apply it to the UNFILTERED Library and hand
        # back rows from a different list entirely.
        more = _continuation_command(body["next_cursor"], search, tab, section, filters, sort, in_stack, limit)
        typer.echo(f"\nMore rows: {more}", err=True)


@library_app.command("show")
def library_show(
    kind: str = typer.Argument(
        ...,
        help="data_package | memory_domain | files | data_app | data_app_table | recipe | skill | plugin | mcp_source",
    ),
    item_id: str = typer.Argument(..., help="The row id from `agnes library list`"),
    as_json: bool = typer.Option(False, "--json", help="Emit the server body verbatim"),
):
    """Show one Library row — its detail fields and what your agents can do with it."""
    try:
        body = api_get_json(f"/api/library/{encode_segment(kind)}/{encode_path_value(item_id)}")
    except (V2ClientError, AuthError) as exc:
        render_typed_error(exc, as_json=as_json)

    if as_json:
        typer.echo(json_lib.dumps(body, indent=2, default=str))
        return

    # `detail` is `null` on the wire when the server withholds an
    # owner-oriented detail model from a restricted principal (an
    # agent-scoped run) — `or {}` renders the row without a detail block
    # instead of raising on `None.items()`.
    row, detail, access = body["row"], body.get("detail") or {}, body.get("access") or {}
    typer.echo(f"{row['name']}  [{row['kind']}/{row['id']}]")
    if row.get("description"):
        typer.echo(row["description"])
    typer.echo(f"Owner   : {(row.get('owner') or {}).get('label') or '-'}")
    typer.echo(f"Sharing : {(row.get('sharing') or {}).get('label') or '-'}")
    add_label = ((access.get("actions") or {}).get("add") or {}).get("label")
    typer.echo(f"Access  : {access.get('label') or add_label or '-'}")
    for key, value in detail.items():
        if isinstance(value, (str, int, float)) and str(value).strip():
            typer.echo(f"{key:14s}: {value}")
        elif isinstance(value, list) and value:
            typer.echo(f"{key:14s}: {len(value)}")
    if row.get("kind") == "data_app_table":
        for column in detail.get("columns") or []:
            typer.echo(f"  {column.get('name')}  {column.get('type')}")
    if row.get("kind") == "data_package":
        quality = detail.get("quality") or {}
        if quality:
            score = quality.get("score") or {}
            number = f"{score['value']:g}/{score['max']:g} " if score.get("value") is not None else ""
            grade = (quality.get("grade") or {}).get("label") or ""
            provisional = " (provisional)" if quality.get("provisional") else ""
            typer.echo(f"Quality : {quality.get('source') or '-'} {number}{grade}{provisional}".rstrip())
            notice = quality.get("notice") or {}
            if notice.get("label"):
                typer.echo(f"          {notice['label']}: {notice.get('text') or ''}".rstrip())
        for table in detail.get("tables") or []:
            name = table.get("display_name") or table.get("name") or table["id"]
            label = name if name == table["id"] else f"{name}  {table['id']}"
            state = table.get("sync_state")
            typer.echo(f"  {label}  ({state})" if state else f"  {label}")
    if row.get("kind") == "mcp_source":
        for tool in detail.get("tools") or []:
            marker = "changes data" if tool.get("mutating") else "read-only"
            if not tool.get("allowed", True):
                marker += ", not allowed for your groups"
            elif tool.get("agents_refusal") == "mutating_not_allowed":
                marker += ", writes not allowed for your groups: agents you create cannot call it"
            elif not tool.get("agents_allowed", True):
                marker += ", not granted to your groups: agents you create cannot call it"
            typer.echo(f"  {tool['name']}  ({marker})  {tool.get('description') or ''}".rstrip())
        connection = row.get("connection") or {}
        if connection.get("state") in ("sign_in_needed", "expired") and connection.get("connect_path"):
            typer.echo(f"Sign in at {connection['connect_path']} in the web app before your agents can use this.")


_BUILTIN_PLUGIN_ID_RE = re.compile(r"agnes-builtin/[A-Za-z0-9][A-Za-z0-9._-]*")


def _switched_off_plugin_hint(item_id: str) -> str:
    target = item_id if _BUILTIN_PLUGIN_ID_RE.fullmatch(item_id) else "agnes-builtin/<plugin>"
    return (
        "If this is a built-in plugin whose feature is switched off, "
        f"take it out of your stack with: agnes marketplace remove {target}"
    )


def _membership(kind: str, item_id: str, *, adding: bool, as_json: bool) -> None:
    """Shared body of `agnes library add|remove` — POST/DELETE the
    membership route and render the resulting row, the same wire shape
    `agnes library show` renders (spec §5.2)."""
    path = f"/api/library/{encode_segment(kind)}/{encode_path_value(item_id)}/membership"
    try:
        body = api_post_json(path, {}) if adding else api_delete(path)
    except (V2ClientError, AuthError) as exc:
        hint = None
        if not adding and kind == "plugin" and isinstance(exc, V2ClientError):
            if _unwrap_typed_error(exc)[0] == "not_found":
                hint = _switched_off_plugin_hint(item_id)
        render_typed_error(exc, as_json=as_json, hint=hint)

    if as_json:
        typer.echo(json_lib.dumps(body, indent=2, default=str))
        return
    row = body["row"]
    state = "your agents use this" if row["access"]["member"] else "not in your agents' stack"
    typer.echo(f"{row['name']} [{row['kind']}/{row['id']}] — {state}")


@library_app.command("add")
def library_add(
    kind: str = typer.Argument(..., help="Row kind from `agnes library list`"),
    item_id: str = typer.Argument(..., help="Row id from `agnes library list`"),
    as_json: bool = typer.Option(False, "--json", help="Emit the resulting row as JSON"),
):
    """Add a Library row to what your agents can use."""
    _membership(kind, item_id, adding=True, as_json=as_json)


@library_app.command("remove")
def library_remove(
    kind: str = typer.Argument(..., help="Row kind from `agnes library list`"),
    item_id: str = typer.Argument(..., help="Row id from `agnes library list`"),
    as_json: bool = typer.Option(False, "--json", help="Emit the resulting row as JSON"),
):
    """Remove a Library row from what your agents can use."""
    _membership(kind, item_id, adding=False, as_json=as_json)


_EXT_STRIP_RE = re.compile(r"\.[^.]+$")


def _default_row_name(filename: str) -> str:
    """The collection's default name for a single-file `library upload`,
    matching the web upload modal EXACTLY (`library.html`'s upload submit
    handler: `files[0].name.replace(/\\.[^.]+$/, '') || files[0].name`,
    task-11 review I-4) — strip the LAST extension only (`notes.md` ->
    `notes`, `report.tar.gz` -> `report.tar`), falling back to the
    untouched filename when nothing would be left (a dotfile like `.env`
    strips to `''`, so the original name wins, same as the JS `||`)."""
    return _EXT_STRIP_RE.sub("", filename) or filename


def _collection_slug_conflict(exc: V2ClientError) -> str | None:
    """Recover the slug from `POST /api/collections`'s 409 body
    (`app/api/collections.py::create_collection`:
    `HTTPException(409, detail=f"collection_slug_conflict:{slug}")`) — a
    bare STRING `detail`, not the `{"error","message"}` dict
    `_unwrap_typed_error` understands, so left alone it degrades to a
    generic `request_failed` with no `reason` and no next step (task-11
    review I-2). `agnes library upload` names the collection from the
    filename by default, so re-uploading the same basename twice is the
    single most likely real-world failure of this command. Returns `None`
    for any other body shape (the caller falls back to the generic typed
    renderer)."""
    body = exc.body if isinstance(exc.body, dict) else {}
    detail = body.get("detail")
    if isinstance(detail, str) and detail.startswith("collection_slug_conflict:"):
        return detail.split(":", 1)[1]
    return None


def _processing_detail_reason(file_row: dict) -> str | None:
    """Best-effort `reason` out of one `corpus_files` row's
    `processing_detail` (JSON text on the wire, `app/api/
    collections.py::_file_out`) — used only to annotate a rejected file in
    `library upload`'s human-readable output; the row itself is already
    authoritative without this (task-11 review I-1/I-3)."""
    detail = file_row.get("processing_detail")
    if isinstance(detail, str):
        try:
            detail = json_lib.loads(detail)
        except (json_lib.JSONDecodeError, TypeError):
            return None
    return detail.get("reason") if isinstance(detail, dict) else None


def _cleanup_orphan_collection(collection_id: str) -> bool:
    """Best-effort `DELETE` of a collection `library upload` just created,
    called only when the follow-up file upload failed for a reason that is
    NOT itself business-legitimate (task-11 review I-1) — a 422 rejection
    is not one of those: the collection is exactly what the web modal
    keeps in that case (`library.html`'s upload handler treats 422 as
    success), so this is never called for it. Returns whether the delete
    actually succeeded; NEVER raises — the caller always reports the
    ORIGINAL upload failure, and the cleanup outcome is additive
    information folded into that report, never a reason to change it."""
    try:
        api_delete(f"/api/collections/{encode_segment(collection_id)}")
        return True
    except Exception:  # noqa: BLE001 — best-effort cleanup, never fatal
        return False


@library_app.command("upload")
def library_upload(
    path: Path = typer.Argument(
        ...,
        exists=True,
        file_okay=True,
        dir_okay=False,
        readable=True,
        help="Local file to upload into your Library",
    ),
    name: str | None = typer.Option(
        None,
        "--as",
        help="Name for the Library row (default: the file name with its extension stripped, matching the web)",
    ),
    as_json: bool = typer.Option(
        False, "--json", help="Emit the {row, detail, access} envelope `agnes library show` emits"
    ),
):
    """Upload a file to your Library. Your agents can search it, and a CSV or Excel file also becomes a table.

    This is NOT the chat composer's "Attach a file" (spec §5.10): that puts
    a file into one conversation's workspace. This stores it as a file in
    your Library (the web's + Add, Upload a file). No new endpoint: it
    composes the same two calls that modal itself posts to (`POST /api/collections` then `POST
    /api/collections/{id}/files`, already exercised by `agnes collections
    create`/`upload`) and reads the resulting row back through `GET
    /api/library/{kind}/{id}` (5.2), so `--json` prints the exact
    `{row, detail, access}` envelope `agnes library show` does — `detail
    .files` already carries each uploaded file's own `processing_status`/
    `processing_detail`, which is how a rejected file's reason reaches the
    output without a second, bespoke shape.

    The collection's name defaults to the file's own name with its last
    extension stripped (`notes.md` -> `notes`), exactly like the web
    modal's single-file default; `--as` overrides it without changing
    what's actually uploaded — the file on disk keeps its own real
    filename in the multipart body.

    Mirrors the web modal's own success/failure split for the second call:
    a `422` (one or more files rejected — wrong type, over the size cap,
    …) is treated as SUCCESS, same as the web, because the collection it
    just created is exactly what the web keeps in that case — the command
    prints the row and flags the rejected file's reason. Any OTHER failure
    of that second call (413, 415, a network error, 5xx) is not
    business-legitimate: the just-created collection would otherwise be an
    orphan the caller never asked for and cannot see coming, so this
    deletes it best-effort (`DELETE /api/collections/{id}`) and reports
    whether that cleanup succeeded alongside the original typed error. A
    `409` naming-conflict on the FIRST call (this caller already has a
    collection with that name) gets its own typed `reason` and a next
    step, never a raw server string.
    """
    # OPENED before any request (task-11 review M-3: an unreadable path must
    # fail before a collection is created — opening establishes that), but
    # never READ into memory: the handle goes to the multipart client, which
    # streams it (Devin Review on #2529). `path.read_bytes()` here meant a
    # 2 GB upload cost 2 GB of RSS before the first byte left.
    with path.open("rb") as fh:
        title = name or _default_row_name(path.name)
        try:
            collection = api_post_json("/api/collections", {"name": title})
        except (V2ClientError, AuthError) as exc:
            slug = _collection_slug_conflict(exc) if isinstance(exc, V2ClientError) and exc.status_code == 409 else None
            if slug is not None:
                render_typed_error(
                    exc,
                    as_json=as_json,
                    override=("collection_name_conflict", collection_name_conflict_hint(title, slug), "slug_conflict"),
                )
            render_typed_error(exc, as_json=as_json)

        try:
            api_post_multipart(
                f"/api/collections/{encode_segment(collection['id'])}/files",
                files={"files": (path.name, fh, "application/octet-stream")},
            )
        except (V2ClientError, AuthError) as exc:
            if not (isinstance(exc, V2ClientError) and exc.status_code == 422):
                cleanup_ok = _cleanup_orphan_collection(collection["id"])
                render_typed_error(exc, as_json=as_json, cleanup=(collection["id"], cleanup_ok))
            # 422: one or more files were rejected but the collection exists —
            # same as the web modal. Fall through to the normal success path so
            # the caller sees the row (and, via `detail.files`, the rejected
            # file's own status/reason) instead of losing the collection.
        except Exception:
            # A non-HTTP failure (e.g. a network error) below `V2ClientError`'s
            # own classification — still not business-legitimate, still worth
            # best-effort cleanup, but this command does not invent a new
            # typed-error shape for it: re-raise and let `cli.main`'s top-level
            # handler report it exactly as it does for every other command.
            _cleanup_orphan_collection(collection["id"])
            raise

    body = api_get_json(f"/api/library/files/{encode_segment(collection['id'])}")
    row = body["row"]
    if as_json:
        typer.echo(json_lib.dumps(body, indent=2, default=str))
        return
    typer.echo(f"Uploaded {path.name} -> {row['name']} [{row['kind']}/{row['id']}]")
    for file_row in (body.get("detail") or {}).get("files", []):
        if file_row.get("processing_status") != "rejected":
            continue
        reason = _processing_detail_reason(file_row)
        suffix = f" ({reason})" if reason else ""
        typer.echo(f"  {file_row.get('filename', path.name)}: rejected{suffix}", err=True)
