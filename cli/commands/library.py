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
from pathlib import Path
from typing import NoReturn

import typer

from cli.auth_errors import AuthError, emit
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


def _render_typed_error(exc: V2ClientError | AuthError, *, as_json: bool) -> NoReturn:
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
    `typer.Exit` — there is no return path, only a stop."""
    if isinstance(exc, AuthError):
        emit(exc, as_json=as_json)
    code, message, reason = _unwrap_typed_error(exc)
    if as_json:
        body: dict = {"error": code, "message": message}
        if reason:
            body["reason"] = reason
        typer.echo(json_lib.dumps(body))
    else:
        # `reason` names WHY a membership refusal happened (`admin_only`,
        # `required_by_admin`, `unsupported_kind`,
        # `interactive_session_required`) — the thing a reader acts on
        # (ask an admin vs. stop asking). Every other typed error (e.g.
        # `list`/`show`'s `not_found`) has no `reason`, so this falls back
        # to the top-level `code` exactly as before Task 4's CLI leg fix.
        typer.echo(f"{message} ({reason or code})", err=True)
    raise typer.Exit(1)


@library_app.command("list")
def library_list(
    query: str = typer.Option("", "--query", help="Search the caller's Library rows server-side"),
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
    """List your Library — Knowledge and Capabilities, as the web groups them."""
    params: dict = {"query": query, "filter": list(filters), "in_stack": in_stack}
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
        _render_typed_error(exc, as_json=as_json)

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
        typer.echo(f"\nMore rows: agnes library list --cursor {body['next_cursor']}", err=True)


@library_app.command("show")
def library_show(
    kind: str = typer.Argument(
        ..., help="data_package | memory_domain | files | data_app | recipe | skill | plugin | agent_template"
    ),
    item_id: str = typer.Argument(..., help="The row id from `agnes library list`"),
    as_json: bool = typer.Option(False, "--json", help="Emit the server body verbatim"),
):
    """Show one Library row — its detail fields and what your agents can do with it."""
    try:
        body = api_get_json(f"/api/library/{kind}/{item_id}")
    except (V2ClientError, AuthError) as exc:
        _render_typed_error(exc, as_json=as_json)

    if as_json:
        typer.echo(json_lib.dumps(body, indent=2, default=str))
        return

    row, detail, access = body["row"], body.get("detail", {}), body.get("access", {})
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


def _membership(kind: str, item_id: str, *, adding: bool, as_json: bool) -> None:
    """Shared body of `agnes library add|remove` — POST/DELETE the
    membership route and render the resulting row, the same wire shape
    `agnes library show` renders (spec §5.2)."""
    path = f"/api/library/{kind}/{item_id}/membership"
    try:
        body = api_post_json(path, {}) if adding else api_delete(path)
    except (V2ClientError, AuthError) as exc:
        _render_typed_error(exc, as_json=as_json)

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


def _rejected_upload_error(exc: V2ClientError) -> tuple[str, str, str | None] | None:
    """Recover a typed error from `POST /api/collections/{id}/files`'s own
    422 shape (spec §5.10 upload; `app/api/collections.py::upload_files`).

    That endpoint never raises a plain `{"error", "message"}` detail (the
    shape `_unwrap_typed_error` understands) — a rejected file (oversize,
    unsupported extension, …) instead comes back as **the whole per-file
    result LIST**, each row carrying `processing_status` and a
    `processing_detail` (JSON text) naming why. `agnes library upload`
    always sends exactly one file, so the first (only) entry is the one
    that matters. Returns `None` when `exc` is not this shape at all (a
    caller falls back to `_unwrap_typed_error`/`_render_typed_error`).
    """
    if not isinstance(exc.body, list) or not exc.body:
        return None
    row = exc.body[0]
    if not isinstance(row, dict) or row.get("processing_status") != "rejected":
        return None
    detail = row.get("processing_detail")
    if isinstance(detail, str):
        try:
            detail = json_lib.loads(detail)
        except (json_lib.JSONDecodeError, TypeError):
            detail = None
    reason = detail.get("reason") if isinstance(detail, dict) else None
    filename = row.get("filename", "the file")
    message = f"{filename} was rejected" + (f" ({reason})" if reason else "")
    return "upload_rejected", message, reason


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
    name: str | None = typer.Option(None, "--as", help="Name for the Library row (default: the file name)"),
    as_json: bool = typer.Option(False, "--json", help="Emit the new Library row as JSON"),
):
    """Upload a file to your Library — yours alone, and your agents can search it.

    This is NOT the chat composer's "Attach a file" (spec §5.10): that puts
    a file into one conversation's workspace. This stores it as your own
    artifact, visible in Library -> Artifacts (web's "+ Add -> Upload a
    file"). No new endpoint: it composes the same two calls `agnes
    collections create` + `agnes collections upload` make (`POST
    /api/collections` then `POST /api/collections/{id}/files`) and reads
    the resulting row back through `GET /api/library/{kind}/{id}` so the
    output is the exact wire shape `agnes library list|show` render.

    The collection's name defaults to the file's own name; `--as` overrides
    it without changing what's actually uploaded (the file on disk keeps
    its own filename in the multipart body). A file the server rejects
    (unsupported type, over the size cap, …) or a caller whose Library
    refuses the upload outright both stop before anything else happens and
    print the server's own typed reason — this command never invents one.
    """
    title = name or path.name
    try:
        collection = api_post_json("/api/collections", {"name": title})
        api_post_multipart(
            f"/api/collections/{collection['id']}/files",
            files={"files": (path.name, path.read_bytes(), "application/octet-stream")},
        )
        body = api_get_json(f"/api/library/files/{collection['id']}")
    except V2ClientError as exc:
        rejected = _rejected_upload_error(exc)
        if rejected is not None:
            code, message, reason = rejected
            if as_json:
                out: dict = {"error": code, "message": message}
                if reason:
                    out["reason"] = reason
                typer.echo(json_lib.dumps(out))
            else:
                typer.echo(f"{message} ({reason or code})", err=True)
            raise typer.Exit(1) from None
        _render_typed_error(exc, as_json=as_json)
    except AuthError as exc:
        _render_typed_error(exc, as_json=as_json)

    row = body["row"]
    if as_json:
        typer.echo(json_lib.dumps(row, indent=2, default=str))
        return
    typer.echo(f"Uploaded {path.name} -> {row['name']} [{row['kind']}/{row['id']}]")
