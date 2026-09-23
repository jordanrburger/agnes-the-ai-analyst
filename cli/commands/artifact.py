"""`agnes artifact …` — CLI over the Artifacts REST surface (plan Task 9).

Every subcommand is a thin 1:1 wrapper around one `/api/artifacts*` route
(`app/api/artifacts.py`, `app/api/artifact_comments.py`) plus the
publication axis of the generic sharing endpoint (`app/api/sharing.py`).
No business logic lives here — the server is the single source of truth for
levels, quotas and state transitions; this module only shapes CLI flags into
the JSON body the route expects and renders the JSON response back.

Error rendering: the Artifacts error envelope is always
``{"error": <code>, "message": <prose>, "hint": <next step>?}`` (nested under
``detail`` — see ``src/artifacts/errors.py::PublicationError.as_dict``),
except the A3 PG-first-ratchet ``501`` which puts ``error``/``feature`` at the
TOP level and ``detail`` is a plain string (``app/main.py``'s
``RequiresPostgresBackend`` handler). :func:`_fail` renders both shapes.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import typer

from cli.client import api_delete, api_get, api_patch, api_post, api_put
from cli.deprecation import deprecated_group_notice
from cli.query_hints import publication_not_found_hint

artifact_app = typer.Typer(help="Publish and manage self-contained HTML/Markdown artifacts", no_args_is_help=True)

_BASE = "/api/artifacts"


def _resolve_ref(ctx: typer.Context, value: str) -> str:
    """An artifact id, a share id or a link -> the artifact's API id.

    Every command's artifact argument runs through here, so "here is
    Pavel's link" works on all of them. Parsing is
    :func:`src.artifacts.refs.parse_artifact_ref`; a share id is turned into
    the id by the read-gated ``GET /api/artifacts/by-share/{share_id}``. A
    bare token may be either (both have the same shape), so it is tried as a
    share id first and used as the id when that finds nothing.
    """
    from src.artifacts.refs import ArtifactRefError, parse_artifact_ref

    if ctx.resilient_parsing or value is None:
        return value
    try:
        kind, token = parse_artifact_ref(value)
    except ArtifactRefError as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(2) from exc
    if kind == "id":
        return token
    resp = api_get(f"{_BASE}/by-share/{token}")
    if resp.status_code == 200:
        return str(resp.json().get("id") or token)
    if resp.status_code == 404 and kind == "bare":
        return token
    _fail(resp, ref=value)
    return token  # unreachable: _fail exits


#: The artifact argument every command takes: an id, a share id or a link.
_ARTIFACT_REF = typer.Argument(
    ...,
    metavar="ARTIFACT",
    callback=_resolve_ref,
    help="Artifact id, share id, or link (https://<reader host>/p/<share_id>)",
)


def _fail(resp, *, ref: str | None = None) -> None:
    """Render a non-2xx response and exit(1). See module docstring for the
    two envelope shapes this has to handle."""
    try:
        body = resp.json()
    except Exception:  # noqa: BLE001 — error rendering must never itself crash
        body = None
    detail = body.get("detail") if isinstance(body, dict) else None
    if isinstance(detail, dict):
        message = detail.get("message") or detail.get("error") or f"HTTP {resp.status_code}"
        typer.echo(f"Error: {message} (HTTP {resp.status_code})", err=True)
        hint = detail.get("hint")
        if hint:
            typer.echo(f"  hint: {hint}", err=True)
    elif isinstance(detail, str) and detail:
        typer.echo(f"Error: {detail} (HTTP {resp.status_code})", err=True)
    elif isinstance(body, dict) and body.get("error"):
        typer.echo(f"Error: {body['error']} (HTTP {resp.status_code})", err=True)
    else:
        typer.echo(f"Error (HTTP {resp.status_code}): {resp.text or ''}", err=True)
    if resp.status_code == 404 and ref is not None:
        typer.echo(publication_not_found_hint(ref), err=True)
    raise typer.Exit(1)


def _content_body(html: Path | None, markdown: Path | None, markdown_source: Path | None) -> dict:
    if (html is None) == (markdown is None):
        typer.echo("Send exactly one of --html or --markdown.", err=True)
        raise typer.Exit(2)
    body: dict[str, Any] = {}
    if html is not None:
        body["html"] = html.read_text(encoding="utf-8")
    else:
        body["markdown"] = markdown.read_text(encoding="utf-8")
    if markdown_source is not None:
        body["markdown_source"] = markdown_source.read_text(encoding="utf-8")
    return body


def _print_publish_result(row: dict, *, as_json: bool) -> None:
    if as_json:
        typer.echo(json.dumps(row, indent=2, default=str))
        return
    url = row.get("url")
    typer.echo(f"id={row.get('id')} title={row.get('title')!r} head_version={row.get('head_version')}")
    if url:
        typer.echo(url)


def _queries_body(queries: Path | None) -> list[dict] | None:
    """Read ``--queries FILE.json`` — ``{"schema": 1, "queries": [...]}`` per
    spec §2.2 — and return the list the REST body's ``queries`` field wants.
    Server-side validation (``src/artifacts/queries.py``) is the source of
    truth; this only parses the file and extracts the array."""
    if queries is None:
        return None
    try:
        data = json.loads(queries.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        typer.echo(f"Could not read --queries {queries}: {exc}", err=True)
        raise typer.Exit(2) from exc
    if isinstance(data, dict) and "queries" in data:
        return data["queries"]
    if isinstance(data, list):
        return data
    typer.echo('--queries file must be {"schema": 1, "queries": [...]} or a bare array.', err=True)
    raise typer.Exit(2)


def _summary_text(summary: str | None, summary_file: Path | None) -> str | None:
    """``--summary TEXT`` or ``--summary-file FILE`` — never both."""
    if summary is not None and summary_file is not None:
        typer.echo("Send one of --summary or --summary-file, not both.", err=True)
        raise typer.Exit(2)
    if summary_file is not None:
        return summary_file.read_text(encoding="utf-8")
    return summary


def _keywords_list(keywords: str | None) -> list[str] | None:
    """``--keywords a,b,c`` as a list; the server trims, lower-cases and
    de-duplicates, so this only splits."""
    if keywords is None:
        return None
    return [k for k in (part.strip() for part in keywords.split(",")) if k]


def _add_summary(body: dict, summary: str | None, summary_file: Path | None, keywords: str | None) -> None:
    text = _summary_text(summary, summary_file)
    if text is not None:
        body["summary"] = text
    kw = _keywords_list(keywords)
    if kw is not None:
        body["keywords"] = kw


_SUMMARY_HELP = "One or two sentences about this version — shown in the list and searched"
_SUMMARY_FILE_HELP = "Read the summary from a file"
_KEYWORDS_HELP = "Comma-separated search keywords, e.g. revenue,q3"


@artifact_app.command("create")
def create(
    html: Path | None = typer.Option(None, "--html", exists=True, dir_okay=False, help="HTML source file"),
    markdown: Path | None = typer.Option(None, "--markdown", exists=True, dir_okay=False, help="Markdown source file"),
    markdown_source: Path | None = typer.Option(
        None, "--markdown-source", exists=True, dir_okay=False, help="Original Markdown, kept alongside --html"
    ),
    title: str | None = typer.Option(None, "--title"),
    visibility: str | None = typer.Option(None, "--visibility", help="instance | public"),
    audience: str | None = typer.Option(None, "--audience", help="everyone | shared"),
    accept_versions: str | None = typer.Option(None, "--accept-versions", help="off | anyone | shared"),
    comments: str | None = typer.Option(None, "--comments", help="anyone | shared | off"),
    password: bool = typer.Option(False, "--password", help="Prompt (hidden) for a password (public links only)"),
    design_system: str | None = typer.Option(None, "--design-system", help="Design system id or slug"),
    queries: Path | None = typer.Option(
        None, "--queries", exists=True, dir_okay=False, help="queries.json — live-data bundle (spec §2.2)"
    ),
    summary: str | None = typer.Option(None, "--summary", help=_SUMMARY_HELP),
    summary_file: Path | None = typer.Option(
        None, "--summary-file", exists=True, dir_okay=False, help=_SUMMARY_FILE_HELP
    ),
    keywords: str | None = typer.Option(None, "--keywords", help=_KEYWORDS_HELP),
    as_json: bool = typer.Option(False, "--json"),
):
    """Publish a new document. Prints the reader url on success."""
    body = _content_body(html, markdown, markdown_source)
    if title is not None:
        body["title"] = title
    if visibility is not None:
        body["visibility"] = visibility
    if audience is not None:
        body["instance_audience"] = audience
    if accept_versions is not None:
        body["accept_versions_mode"] = accept_versions
    if comments is not None:
        body["comments_mode"] = comments
    if design_system is not None:
        body["design_system"] = design_system
    if password:
        body["password"] = typer.prompt("Password", hide_input=True)
    q = _queries_body(queries)
    if q is not None:
        body["queries"] = q
    _add_summary(body, summary, summary_file, keywords)
    resp = api_post(_BASE, json=body)
    if resp.status_code != 201:
        _fail(resp)
    _print_publish_result(resp.json(), as_json=as_json)


def _submit_version(
    publication_id: str,
    *,
    html: Path | None,
    markdown: Path | None,
    markdown_source: Path | None,
    title: str | None,
    note: str | None,
    base_version: int,
    design_system: str | None,
    queries: Path | None = None,
    summary: str | None = None,
    summary_file: Path | None = None,
    keywords: str | None = None,
    as_json: bool,
) -> None:
    body = _content_body(html, markdown, markdown_source)
    body["base_version"] = base_version
    if title is not None:
        body["title"] = title
    if note is not None:
        body["note"] = note
    if design_system is not None:
        body["design_system"] = design_system
    q = _queries_body(queries)
    if q is not None:
        body["queries"] = q
    _add_summary(body, summary, summary_file, keywords)
    resp = api_post(f"{_BASE}/{publication_id}/versions", json=body)
    if resp.status_code != 201:
        _fail(resp, ref=publication_id)
    row = resp.json()
    if as_json:
        typer.echo(json.dumps(row, indent=2, default=str))
        return
    typer.echo(f"v{row.get('number')} — {row.get('state')}")
    url = row.get("url")
    if url:
        typer.echo(url)


@artifact_app.command("update")
def update(
    publication_id: str = _ARTIFACT_REF,
    html: Path | None = typer.Option(None, "--html", exists=True, dir_okay=False),
    markdown: Path | None = typer.Option(None, "--markdown", exists=True, dir_okay=False),
    markdown_source: Path | None = typer.Option(None, "--markdown-source", exists=True, dir_okay=False),
    title: str | None = typer.Option(None, "--title"),
    note: str | None = typer.Option(None, "--note"),
    base_version: int = typer.Option(..., "--base-version", help="Version this edit was made against"),
    design_system: str | None = typer.Option(None, "--design-system"),
    queries: Path | None = typer.Option(
        None, "--queries", exists=True, dir_okay=False, help="queries.json — live-data bundle (spec §2.2)"
    ),
    summary: str | None = typer.Option(None, "--summary", help=_SUMMARY_HELP),
    summary_file: Path | None = typer.Option(
        None, "--summary-file", exists=True, dir_okay=False, help=_SUMMARY_FILE_HELP
    ),
    keywords: str | None = typer.Option(None, "--keywords", help=_KEYWORDS_HELP),
    as_json: bool = typer.Option(False, "--json"),
):
    """Submit a new version. Lands `live` for a manager, `proposed` otherwise."""
    _submit_version(
        publication_id,
        html=html,
        markdown=markdown,
        markdown_source=markdown_source,
        title=title,
        note=note,
        base_version=base_version,
        design_system=design_system,
        queries=queries,
        summary=summary,
        summary_file=summary_file,
        keywords=keywords,
        as_json=as_json,
    )


@artifact_app.command("propose")
def propose(
    publication_id: str = _ARTIFACT_REF,
    html: Path | None = typer.Option(None, "--html", exists=True, dir_okay=False),
    markdown: Path | None = typer.Option(None, "--markdown", exists=True, dir_okay=False),
    markdown_source: Path | None = typer.Option(None, "--markdown-source", exists=True, dir_okay=False),
    title: str | None = typer.Option(None, "--title"),
    note: str | None = typer.Option(None, "--note"),
    base_version: int = typer.Option(..., "--base-version"),
    design_system: str | None = typer.Option(None, "--design-system"),
    queries: Path | None = typer.Option(
        None, "--queries", exists=True, dir_okay=False, help="queries.json — live-data bundle (spec §2.2)"
    ),
    summary: str | None = typer.Option(None, "--summary", help=_SUMMARY_HELP),
    summary_file: Path | None = typer.Option(
        None, "--summary-file", exists=True, dir_okay=False, help=_SUMMARY_FILE_HELP
    ),
    keywords: str | None = typer.Option(None, "--keywords", help=_KEYWORDS_HELP),
    as_json: bool = typer.Option(False, "--json"),
):
    """Alias of `update` — same endpoint; lands as a proposal unless you manage it."""
    _submit_version(
        publication_id,
        html=html,
        markdown=markdown,
        markdown_source=markdown_source,
        title=title,
        note=note,
        base_version=base_version,
        design_system=design_system,
        queries=queries,
        summary=summary,
        summary_file=summary_file,
        keywords=keywords,
        as_json=as_json,
    )


@artifact_app.command("promote")
def promote(
    publication_id: str = _ARTIFACT_REF,
    number: int = typer.Argument(...),
    expected_head: int | None = typer.Option(None, "--expected-head"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Turn a proposed version into the live one."""
    body = {"expected_head": expected_head} if expected_head is not None else {}
    resp = api_post(f"{_BASE}/{publication_id}/versions/{number}/promote", json=body)
    if resp.status_code != 200:
        _fail(resp, ref=publication_id)
    row = resp.json()
    if as_json:
        typer.echo(json.dumps(row, indent=2, default=str))
        return
    typer.echo(f"v{number} promoted — head_version={row.get('head_version')}")


@artifact_app.command("reject")
def reject(publication_id: str = _ARTIFACT_REF, number: int = typer.Argument(...)):
    """Withdraw/reject a proposed version, or delete a live one."""
    resp = api_delete(f"{_BASE}/{publication_id}/versions/{number}")
    if resp.status_code != 204:
        _fail(resp, ref=publication_id)
    typer.echo(f"v{number} removed")


@artifact_app.command("head")
def head(
    publication_id: str = _ARTIFACT_REF,
    value: str = typer.Argument(..., help='"latest" or a version number'),
):
    """Pin the head to a specific version, or back to the latest live one."""
    if value == "latest":
        body = {"mode": "latest"}
    else:
        try:
            number = int(value)
        except ValueError as exc:
            typer.echo('VALUE must be "latest" or an integer version number.', err=True)
            raise typer.Exit(2) from exc
        body = {"mode": "pinned", "number": number}
    resp = api_put(f"{_BASE}/{publication_id}/head", json=body)
    if resp.status_code != 200:
        _fail(resp, ref=publication_id)
    row = resp.json()
    typer.echo(f"head_version={row.get('head_version')}")


_VIEWS = ("mine", "shared", "all", "instance")
_SORTS = ("updated", "created", "opens", "title")


@artifact_app.command("list")
def list_publications(
    query: str | None = typer.Argument(
        None, help="Search title, owner name/email, your own tags and the current summary and keywords"
    ),
    view: str = typer.Option(
        "all", "--view", help="mine | shared | all | instance (instance = every artifact, admins only)"
    ),
    tag: str | None = typer.Option(None, "--tag", help="Only artifacts carrying this one of your tags"),
    keyword: str | None = typer.Option(None, "--keyword", help="Only artifacts whose current version has this keyword"),
    status: str | None = typer.Option(None, "--status", help="draft | final | trashed"),
    live: bool = typer.Option(False, "--live", help="Only artifacts that carry live-data queries"),
    sort: str = typer.Option("updated", "--sort", help="updated | created | opens | title"),
    limit: int = typer.Option(50, "--limit"),
    offset: int = typer.Option(0, "--offset", help="Skip this many rows (page with --limit)"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Artifacts you own and those shared with you. Server-only: artifacts are
    server app-state and are never pulled locally, so there is no --scope."""
    if view not in _VIEWS:
        typer.echo(f"Error: --view must be one of {', '.join(_VIEWS)}", err=True)
        raise typer.Exit(2)
    if sort not in _SORTS:
        typer.echo(f"Error: --sort must be one of {', '.join(_SORTS)}", err=True)
        raise typer.Exit(2)
    params: dict = {"limit": limit, "view": view, "sort": sort}
    if offset:
        params["offset"] = offset
    if query:
        params["q"] = query
    if tag:
        params["tag"] = tag
    if keyword:
        params["keyword"] = keyword
    if status is not None:
        params["status"] = status
    if live:
        params["has_live_data"] = True
    resp = api_get(_BASE, params=params)
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    rows = body.get("data", [])
    if as_json:
        typer.echo(json.dumps(rows, indent=2, default=str))
        return
    if not rows:
        if query or tag or keyword or status or live:
            typer.echo("No artifacts match. Drop the search term, --tag, --keyword, --status or --live to see more.")
        elif view == "shared":
            typer.echo("Nothing shared with you yet.")
        else:
            typer.echo("No artifacts yet. Publish one with: agnes artifact create --markdown <file>")
        typer.echo("source: server")
        return
    typer.echo(f"{'ID':<22}{'STATUS':<9}{'OPENS':<8}{'UPDATED':<12}{'OWNER':<22}TITLE")
    for r in rows:
        opens = r.get("opens_total")
        owner = r.get("owner_name") or r.get("owner_email") or r.get("owner_user_id") or ""
        updated = str(r.get("updated_at") or "")[:10]
        tags = r.get("my_tags") or []
        title = str(r.get("title") or "") + (f"  [{', '.join(tags)}]" if tags else "")
        typer.echo(
            f"{r.get('id', ''):<22}{r.get('status', ''):<9}{('-' if opens is None else str(opens)):<8}"
            f"{updated:<12}{owner[:21]:<22}{title}"
        )
        head_summary = r.get("head_summary")
        if head_summary:
            line = " ".join(str(head_summary).split())
            typer.echo(f"{'':<22}{line[:100] + ('…' if len(line) > 100 else '')}")
    total = body.get("total")
    if isinstance(total, int) and offset + len(rows) < total:
        typer.echo(f"… showing {offset + 1}-{offset + len(rows)} of {total} — use --offset {offset + len(rows)}")
    typer.echo("source: server")


@artifact_app.command("tags")
def my_tags(as_json: bool = typer.Option(False, "--json")):
    """Your private artifact tags with how many artifacts carry each."""
    resp = api_get(f"{_BASE}/tags")
    if resp.status_code != 200:
        _fail(resp)
    rows = resp.json().get("data", [])
    if as_json:
        typer.echo(json.dumps(rows, indent=2, default=str))
        return
    if not rows:
        typer.echo("No tags yet. Add one with: agnes artifact tag <id> --add <tag>")
        return
    for r in rows:
        typer.echo(f"{r.get('count', 0):>4}  {r.get('tag')}")


@artifact_app.command("tag")
def tag_artifact(
    publication_id: str = _ARTIFACT_REF,
    add: list[str] = typer.Option([], "--add", help="Tag to add (repeatable)"),
    remove: list[str] = typer.Option([], "--remove", help="Tag to remove (repeatable)"),
    clear: bool = typer.Option(False, "--clear", help="Remove all your tags first"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Set YOUR private tags on an artifact — labels only you see.

    Trimmed and lower-cased, 1-40 characters, at most 20 per artifact.
    """
    if not (add or remove or clear):
        typer.echo("Error: pass --add, --remove or --clear", err=True)
        raise typer.Exit(2)
    payload: dict = {"add": list(add), "remove": list(remove)}
    if clear:
        payload["tags"] = []
    resp = api_put(f"{_BASE}/{publication_id}/tags", json=payload)
    if resp.status_code != 200:
        _fail(resp, ref=publication_id)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2, default=str))
        return
    tags = body.get("tags") or []
    typer.echo(f"tags: {', '.join(tags)}" if tags else "tags: (none)")


@artifact_app.command("summary")
def summary_cmd(
    publication_id: str = _ARTIFACT_REF,
    version: int | None = typer.Option(None, "--version", help="Version to edit (default: the current head)"),
    set_text: str | None = typer.Option(None, "--set", help=_SUMMARY_HELP),
    summary_file: Path | None = typer.Option(
        None, "--summary-file", exists=True, dir_okay=False, help=_SUMMARY_FILE_HELP
    ),
    keywords: str | None = typer.Option(None, "--keywords", help=_KEYWORDS_HELP + " (replaces the current set)"),
    clear: bool = typer.Option(False, "--clear", help="Remove the summary"),
    suggest: bool = typer.Option(
        False, "--suggest", help="Ask the server-side model for a summary and keywords (printed, not saved)"
    ),
    apply: bool = typer.Option(False, "--apply", help="With --suggest: save the suggestion as-is"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Show or edit one version's summary and keywords.

    With no --set/--summary-file/--keywords/--clear it prints them. Editing is
    for the version's author or a manager of the artifact. --suggest asks the
    instance's server-side model for a suggestion and prints it; --apply also
    saves it (stored as model-written, `summary_source: llm`).
    """
    if apply and not suggest:
        typer.echo("--apply only goes with --suggest.", err=True)
        raise typer.Exit(2)
    if suggest and (clear or set_text is not None or summary_file is not None or keywords is not None):
        typer.echo("--suggest cannot be combined with --set, --summary-file, --keywords or --clear.", err=True)
        raise typer.Exit(2)
    if version is None:
        resp = api_get(f"{_BASE}/{publication_id}")
        if resp.status_code != 200:
            _fail(resp, ref=publication_id)
        version = resp.json().get("head_version")
        if version is None:
            typer.echo("This artifact has no live version yet; pass --version.", err=True)
            raise typer.Exit(2)
    if suggest:
        _suggest_summary(publication_id, version, apply=apply, as_json=as_json)
        return
    body: dict[str, Any] = {}
    if clear:
        if set_text is not None or summary_file is not None:
            typer.echo("--clear cannot be combined with --set or --summary-file.", err=True)
            raise typer.Exit(2)
        body["summary"] = None
    else:
        text = _summary_text(set_text, summary_file)
        if text is not None:
            body["summary"] = text
    kw = _keywords_list(keywords)
    if kw is not None:
        body["keywords"] = kw
    if body:
        resp = api_patch(f"{_BASE}/{publication_id}/versions/{version}/summary", json=body)
    else:
        resp = api_get(f"{_BASE}/{publication_id}/versions/{version}")
    if resp.status_code != 200:
        _fail(resp, ref=publication_id)
    row = resp.json()
    if as_json:
        typer.echo(json.dumps(row, indent=2, default=str))
        return
    source = row.get("summary_source")
    typer.echo(f"v{row.get('number')} summary{f' ({source})' if source else ''}: {row.get('summary') or '(none)'}")
    kws = row.get("keywords") or []
    typer.echo(f"keywords: {', '.join(kws) if kws else '(none)'}")


def _suggest_summary(publication_id: str, version: int, *, apply: bool, as_json: bool) -> None:
    """``summary --suggest``: one model call on the server (up to its own
    budget, ~60 s by default), so the request waits longer than the usual 30 s."""
    resp = api_post(f"{_BASE}/{publication_id}/versions/{version}/summary/suggest", json={}, timeout=120.0)
    if resp.status_code != 200:
        _fail(resp, ref=publication_id)
    suggestion = resp.json()
    if apply:
        resp = api_patch(
            f"{_BASE}/{publication_id}/versions/{version}/summary",
            json={
                "summary": suggestion.get("summary"),
                "keywords": suggestion.get("keywords") or [],
                "suggestion_token": suggestion.get("suggestion_token"),
            },
        )
        if resp.status_code != 200:
            _fail(resp, ref=publication_id)
        row = resp.json()
        if as_json:
            typer.echo(json.dumps(row, indent=2, default=str))
            return
        typer.echo(f"v{row.get('number')} summary saved ({row.get('summary_source')}): {row.get('summary')}")
        kws = row.get("keywords") or []
        typer.echo(f"keywords: {', '.join(kws) if kws else '(none)'}")
        return
    if as_json:
        typer.echo(json.dumps({"summary": suggestion.get("summary"), "keywords": suggestion.get("keywords")}, indent=2))
        return
    typer.echo(f"suggested summary for v{version}: {suggestion.get('summary')}")
    kws = suggestion.get("keywords") or []
    typer.echo(f"suggested keywords: {', '.join(kws) if kws else '(none)'}")
    typer.echo("Not saved. Re-run with --apply to save it, or edit it with --set / --keywords.", err=True)


@artifact_app.command("show")
def show(
    publication_id: str = _ARTIFACT_REF,
    version: int | None = typer.Option(None, "--version", help="Show one version instead of the publication"),
    as_json: bool = typer.Option(False, "--json"),
):
    """One publication's metadata, or one of its versions with --version."""
    path = f"{_BASE}/{publication_id}" if version is None else f"{_BASE}/{publication_id}/versions/{version}"
    resp = api_get(path)
    if resp.status_code != 200:
        _fail(resp, ref=publication_id)
    row = resp.json()
    if as_json:
        typer.echo(json.dumps(row, indent=2, default=str))
        return
    if version is not None:
        typer.echo(f"v{row.get('number')} — {row.get('state')} — {row.get('created_at')}")
        return
    typer.echo(f"id={row.get('id')}")
    typer.echo(f"title={row.get('title')!r}")
    typer.echo(f"status={row.get('status')} visibility={row.get('visibility')} head_version={row.get('head_version')}")
    if row.get("head_summary"):
        typer.echo(f"summary={row.get('head_summary')!r}")
    if row.get("head_keywords"):
        typer.echo(f"keywords={', '.join(row['head_keywords'])}")
    url = row.get("url")
    if url:
        typer.echo(url)


@artifact_app.command("versions")
def versions(publication_id: str = _ARTIFACT_REF, as_json: bool = typer.Option(False, "--json")):
    """List a publication's live/proposed versions."""
    resp = api_get(f"{_BASE}/{publication_id}/versions")
    if resp.status_code != 200:
        _fail(resp, ref=publication_id)
    body = resp.json()
    rows = body.get("data", [])
    if as_json:
        typer.echo(json.dumps(body, indent=2, default=str))
        return
    if not rows:
        typer.echo("No versions.")
        return
    typer.echo(f"{'V':<5}{'STATE':<10}{'OUTDATED':<10}{'AUTHOR':<24}NOTE")
    for v in rows:
        typer.echo(
            f"{v.get('number', ''):<5}{v.get('state', ''):<10}{v.get('outdated', '')!s:<10}"
            f"{v.get('author_user_id', ''):<24}{v.get('note') or ''}"
        )


@artifact_app.command("diff")
def diff(
    publication_id: str = _ARTIFACT_REF,
    spec: str = typer.Argument(..., metavar="A..B", help="e.g. 1..3"),
    fmt: str = typer.Option("unified", "--format", help="unified | json | html"),
):
    """Diff two versions."""
    resp = api_get(f"{_BASE}/{publication_id}/diff/{spec}", params={"fmt": fmt})
    if resp.status_code != 200:
        _fail(resp, ref=publication_id)
    typer.echo(resp.text)


@artifact_app.command("comments")
def comments(
    publication_id: str = _ARTIFACT_REF,
    version: int | None = typer.Option(None, "--version"),
    as_json: bool = typer.Option(False, "--json"),
):
    """List comment threads, optionally scoped to one version."""
    params = {"version": version} if version is not None else None
    resp = api_get(f"{_BASE}/{publication_id}/comments", params=params)
    if resp.status_code != 200:
        _fail(resp, ref=publication_id)
    body = resp.json()
    rows = body.get("data", [])
    if as_json:
        typer.echo(json.dumps(body, indent=2, default=str))
        return
    if not rows:
        typer.echo("No comment threads.")
        return
    for t in rows:
        resolved = "resolved" if t.get("resolved") else "open"
        typer.echo(f"[{t.get('id')}] v{t.get('version_number')} {resolved} — {t.get('body', '')[:80]}")


@artifact_app.command("comment")
def comment(
    publication_id: str = _ARTIFACT_REF,
    version: int | None = typer.Option(None, "--version", help="Required to open a new thread"),
    quote: str | None = typer.Option(None, "--quote", help="Exact quoted text to anchor the thread"),
    body_text: str | None = typer.Option(None, "--body"),
    prefix: str = typer.Option("", "--prefix"),
    suffix: str = typer.Option("", "--suffix"),
    thread: str | None = typer.Option(None, "--thread", help="Reply to (or, with --delete, remove) an existing thread"),
    delete: bool = typer.Option(False, "--delete", help="Delete the thread named by --thread instead of replying"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Open a new comment thread, reply to one with --thread, or remove one with --thread --delete."""
    if delete:
        if thread is None:
            typer.echo("--thread is required with --delete.", err=True)
            raise typer.Exit(2)
        resp = api_delete(f"{_BASE}/{publication_id}/comments/{thread}")
        if resp.status_code != 204:
            _fail(resp, ref=publication_id)
        typer.echo(f"thread {thread} deleted")
        return
    if body_text is None:
        typer.echo("--body is required.", err=True)
        raise typer.Exit(2)
    if thread is not None:
        resp = api_post(f"{_BASE}/{publication_id}/comments/{thread}/replies", json={"body": body_text})
    else:
        if version is None or quote is None:
            typer.echo("--version and --quote are required to open a new thread (or pass --thread to reply).", err=True)
            raise typer.Exit(2)
        selector = {"exact": quote, "prefix": prefix, "suffix": suffix}
        resp = api_post(
            f"{_BASE}/{publication_id}/comments", json={"version": version, "selector": selector, "body": body_text}
        )
    if resp.status_code != 201:
        _fail(resp, ref=publication_id)
    row = resp.json()
    if as_json:
        typer.echo(json.dumps(row, indent=2, default=str))
        return
    typer.echo(f"thread {row.get('id') or row.get('thread_id')} — comment added")


@artifact_app.command("resolve")
def resolve(
    publication_id: str = _ARTIFACT_REF,
    thread_id: str = typer.Argument(...),
    reopen: bool = typer.Option(False, "--reopen", help="Reopen an already-resolved thread"),
):
    """Resolve (or reopen with --reopen) a comment thread."""
    resp = api_post(f"{_BASE}/{publication_id}/comments/{thread_id}/resolve", json={"resolved": not reopen})
    if resp.status_code != 200:
        _fail(resp, ref=publication_id)
    typer.echo(f"thread {thread_id} — {'reopened' if reopen else 'resolved'}")


@artifact_app.command("share")
def share(
    publication_id: str = _ARTIFACT_REF,
    group: str | None = typer.Option(None, "--group", help='Group id to grant, or "everyone"'),
    level: str | None = typer.Option(None, "--level", help="read | contribute | manage"),
    remove: str | None = typer.Option(None, "--remove", help="Group id to revoke"),
):
    """Grant or revoke a group's read/contribute/manage level; no flags shows the current sharing."""
    if not group and not remove and level is None:
        resp = api_get(f"/api/sharing/publication/{publication_id}")
        if resp.status_code != 200:
            _fail(resp, ref=publication_id)
        state = resp.json()
        levels = state.get("levels") or {}
        group_ids = state.get("group_ids") or []
        typer.echo(f"visibility={state.get('visibility')}")
        if not group_ids:
            typer.echo(
                "Not shared with any group. Grant one with: agnes artifact share ARTIFACT --group G --level read"
            )
        for gid in group_ids:
            typer.echo(f"  {gid}  {levels.get(gid, 'read')}")
        return
    if bool(group) == bool(remove):
        typer.echo("Pass exactly one of --group (with --level) or --remove.", err=True)
        raise typer.Exit(2)
    if group is not None and level not in ("read", "contribute", "manage"):
        typer.echo("--level must be one of: read, contribute, manage", err=True)
        raise typer.Exit(2)
    resp = api_get(f"/api/sharing/publication/{publication_id}")
    if resp.status_code != 200:
        _fail(resp, ref=publication_id)
    state = resp.json()
    group_ids = set(state.get("group_ids") or [])
    levels = dict(state.get("levels") or {})
    if remove is not None:
        group_ids.discard(remove)
        levels.pop(remove, None)
    else:
        group_ids.add(group)
        if level == "read":
            levels.pop(group, None)
        else:
            levels[group] = level
    resp = api_put(
        f"/api/sharing/publication/{publication_id}",
        json={"group_ids": sorted(group_ids), "levels": levels},
    )
    if resp.status_code not in (200, 202):
        _fail(resp, ref=publication_id)
    result = resp.json()
    typer.echo(f"group_ids={result.get('group_ids')} levels={result.get('levels')}")


_SETTINGS_CHOICES: dict[str, tuple[str, ...]] = {
    "--status": ("draft", "final"),
    "--visibility": ("instance", "public"),
    "--audience": ("everyone", "shared"),
    "--accept-versions": ("off", "anyone", "shared"),
    "--comments": ("anyone", "shared", "off"),
}


@artifact_app.command("settings")
def settings(
    publication_id: str = _ARTIFACT_REF,
    title: str | None = typer.Option(None, "--title", help="Rename the artifact"),
    status: str | None = typer.Option(None, "--status", help="draft | final (final freezes versions and comments)"),
    visibility: str | None = typer.Option(None, "--visibility", help="instance | public (owner only)"),
    audience: str | None = typer.Option(
        None, "--audience", help="everyone | shared: which signed-in users may open an instance link"
    ),
    accept_versions: str | None = typer.Option(None, "--accept-versions", help="off | anyone | shared"),
    comments: str | None = typer.Option(None, "--comments", help="anyone | shared | off"),
    reader_menu: bool | None = typer.Option(
        None, "--reader-menu/--no-reader-menu", help="Show the menu on the reader page"
    ),
    readership: bool | None = typer.Option(
        None, "--readership/--no-readership", help="Record who opens the artifact (see `artifact reads`)"
    ),
    as_json: bool = typer.Option(False, "--json"),
):
    """Show or change an artifact's settings (the detail page's Settings section).

    With no option it prints the current settings. --visibility goes through
    its own owner-only route first, exactly like the page's single Save.
    """
    for flag, value in (
        ("--status", status),
        ("--visibility", visibility),
        ("--audience", audience),
        ("--accept-versions", accept_versions),
        ("--comments", comments),
    ):
        if value is not None and value not in _SETTINGS_CHOICES[flag]:
            typer.echo(f"Error: {flag} must be one of {', '.join(_SETTINGS_CHOICES[flag])}", err=True)
            raise typer.Exit(2)
    fields = {
        k: v
        for k, v in (
            ("title", title),
            ("status", status),
            ("instance_audience", audience),
            ("accept_versions_mode", accept_versions),
            ("comments_mode", comments),
            ("reader_menu", reader_menu),
            ("readership_enabled", readership),
        )
        if v is not None
    }
    row: dict | None = None
    if visibility is not None:
        resp = api_put(f"{_BASE}/{publication_id}/visibility", json={"visibility": visibility})
        if resp.status_code != 200:
            _fail(resp, ref=publication_id)
        row = resp.json()
    if fields:
        resp = api_patch(f"{_BASE}/{publication_id}", json=fields)
        if resp.status_code != 200:
            _fail(resp, ref=publication_id)
        row = resp.json()
    if row is None:
        resp = api_get(f"{_BASE}/{publication_id}")
        if resp.status_code != 200:
            _fail(resp, ref=publication_id)
        row = resp.json()
    if as_json:
        typer.echo(json.dumps(row, indent=2, default=str))
        return
    for key in (
        "title",
        "status",
        "visibility",
        "instance_audience",
        "accept_versions_mode",
        "comments_mode",
        "reader_menu",
        "readership_enabled",
        "has_password",
    ):
        if key in row:
            typer.echo(f"{key}={row[key]}")


@artifact_app.command("links")
def links(publication_id: str = _ARTIFACT_REF, as_json: bool = typer.Option(False, "--json")):
    """Print every link to an artifact (the detail page's Open / Copy link buttons).

    The reader-host links also answer a request carrying
    `Authorization: Bearer <PAT>`, so a script can fetch the Markdown export
    with the same token the CLI uses.
    """
    resp = api_get(f"{_BASE}/{publication_id}")
    if resp.status_code != 200:
        _fail(resp, ref=publication_id)
    row = resp.json()
    url = row.get("url")
    out = {
        "url": url,
        "raw_url": row.get("raw_url"),
        "review_url": row.get("review_url"),
        "meta_url": row.get("meta_url"),
        "versions_url": row.get("versions_url"),
        "export_markdown": f"{url}/export/markdown" if url else None,
        "api": f"{_BASE}/{row.get('id') or publication_id}",
    }
    if as_json:
        typer.echo(json.dumps(out, indent=2))
        return
    if not url:
        typer.echo("This artifact has no reader link (no reader host is configured, or it is in the trash).")
    for key, value in out.items():
        if value:
            typer.echo(f"{key:<16}{value}")


@artifact_app.command("visibility")
def visibility(publication_id: str = _ARTIFACT_REF, value: str = typer.Argument(..., help="instance | public")):
    """Set a publication's visibility."""
    resp = api_put(f"{_BASE}/{publication_id}/visibility", json={"visibility": value})
    if resp.status_code != 200:
        _fail(resp, ref=publication_id)
    typer.echo(f"visibility={value}")


@artifact_app.command("password")
def password(
    publication_id: str = _ARTIFACT_REF,
    clear: bool = typer.Option(False, "--clear", help="Remove the password lock"),
):
    """Set (prompts, hidden) or clear (--clear) the password on a public link.

    A password protects a public link only: on a signed-in-only artifact the
    server refuses it (409 password_requires_public_link), because sharing
    already decides who may open it. --clear works on any artifact.
    """
    if clear:
        resp = api_delete(f"{_BASE}/{publication_id}/password")
        if resp.status_code != 204:
            _fail(resp, ref=publication_id)
        typer.echo("password cleared")
        return
    value = typer.prompt("Password", hide_input=True)
    resp = api_put(f"{_BASE}/{publication_id}/password", json={"password": value})
    if resp.status_code != 200:
        _fail(resp, ref=publication_id)
    typer.echo("password set")


@artifact_app.command("rotate-link")
def rotate_link(publication_id: str = _ARTIFACT_REF):
    """Burn the current share link and mint a new one."""
    resp = api_post(f"{_BASE}/{publication_id}/rotate-link")
    if resp.status_code != 200:
        _fail(resp, ref=publication_id)
    row = resp.json()
    typer.echo(row.get("url") or f"share_id={row.get('share_id')}")


@artifact_app.command("trash")
def trash(publication_id: str = _ARTIFACT_REF):
    """Move a publication to trash (recoverable with `restore`)."""
    resp = api_delete(f"{_BASE}/{publication_id}")
    if resp.status_code != 204:
        _fail(resp, ref=publication_id)
    typer.echo(f"{publication_id} trashed")


@artifact_app.command("restore")
def restore(publication_id: str = _ARTIFACT_REF):
    """Restore a trashed publication."""
    resp = api_post(f"{_BASE}/{publication_id}/restore")
    if resp.status_code != 200:
        _fail(resp, ref=publication_id)
    typer.echo(f"{publication_id} restored")


@artifact_app.command("purge")
def purge(
    publication_id: str = _ARTIFACT_REF,
    yes: bool = typer.Option(False, "--yes", help="Required — this is irreversible"),
):
    """Permanently delete a publication and its blobs. Irreversible."""
    if not yes:
        typer.echo("Purging is irreversible. Pass --yes to confirm.", err=True)
        raise typer.Exit(2)
    resp = api_delete(f"{_BASE}/{publication_id}/purge")
    if resp.status_code != 204:
        _fail(resp, ref=publication_id)
    typer.echo(f"{publication_id} purged")


@artifact_app.command("invite")
def invite(
    publication_id: str = _ARTIFACT_REF,
    name: str = typer.Option(..., "--name"),
    propose: bool = typer.Option(
        True, "--propose/--no-propose", help="Whether this guest may submit proposed versions (spec §4)"
    ),
):
    """Mint a guest invitation. The guest link is shown ONCE — save it now."""
    resp = api_post(f"{_BASE}/{publication_id}/invitations", json={"name": name, "may_propose": propose})
    if resp.status_code != 201:
        _fail(resp, ref=publication_id)
    row = resp.json()
    typer.echo(f"invitation {row.get('id')} — {name}")
    guest_url = row.get("guest_url")
    if guest_url:
        typer.echo(guest_url)
        typer.echo("(shown once — save it now)")


@artifact_app.command("invitation-update")
def invitation_update(
    publication_id: str = _ARTIFACT_REF,
    invitation_id: str = typer.Argument(...),
    propose: bool = typer.Option(..., "--may-propose/--no-may-propose", help="Whether this guest may propose versions"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Flip whether a guest invitation may submit proposed versions."""
    resp = api_patch(f"{_BASE}/{publication_id}/invitations/{invitation_id}", json={"may_propose": propose})
    if resp.status_code != 200:
        _fail(resp, ref=publication_id)
    row = resp.json()
    if as_json:
        typer.echo(json.dumps(row, indent=2, default=str))
        return
    typer.echo(f"invitation {invitation_id} — may_propose={row.get('may_propose')}")


@artifact_app.command("invitations")
def invitations(publication_id: str = _ARTIFACT_REF, as_json: bool = typer.Option(False, "--json")):
    """List a publication's guest invitations."""
    resp = api_get(f"{_BASE}/{publication_id}/invitations")
    if resp.status_code != 200:
        _fail(resp, ref=publication_id)
    body = resp.json()
    rows = body.get("data", [])
    if as_json:
        typer.echo(json.dumps(body, indent=2, default=str))
        return
    if not rows:
        typer.echo("No invitations.")
        return
    for i in rows:
        status = "revoked" if i.get("revoked_at") else "open"
        propose = "may propose" if i.get("may_propose", True) else "no propose"
        typer.echo(f"[{i.get('id')}] {i.get('name')} — {status} ({propose})")


@artifact_app.command("revoke-invite")
def revoke_invite(publication_id: str = _ARTIFACT_REF, invitation_id: str = typer.Argument(...)):
    """Revoke a guest invitation."""
    resp = api_delete(f"{_BASE}/{publication_id}/invitations/{invitation_id}")
    if resp.status_code != 204:
        _fail(resp, ref=publication_id)
    typer.echo(f"invitation {invitation_id} revoked")


# ---------------------------------------------------------------------------
# live data (wave 2 Task 7, spec §2/§6)
# ---------------------------------------------------------------------------


@artifact_app.command("data")
def data(
    publication_id: str = _ARTIFACT_REF,
    refresh: bool = typer.Option(False, "--refresh", help="Enqueue a refresh first, then show the manifest"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Show the artifact's live-data manifest and current snapshots
    (`shared` mode only — `viewer` snapshots belong to one reader, spec
    §2.3). Pass --refresh to enqueue a refresh (manager-only) first."""
    if refresh:
        resp = api_post(f"{_BASE}/{publication_id}/data/refresh")
        if resp.status_code != 202:
            _fail(resp, ref=publication_id)
        typer.echo(f"refresh queued: job_id={resp.json().get('job_id')}", err=True)
    resp = api_get(f"{_BASE}/{publication_id}/data")
    if resp.status_code != 200:
        _fail(resp, ref=publication_id)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2, default=str))
        return
    # GET /data answers the manifest's ``mode``; ``data_mode`` is the
    # settings-route name for the same value.
    typer.echo(f"data_mode={body.get('mode')}")
    for q in body.get("queries") or []:
        snap = (body.get("snapshots") or {}).get(q.get("name")) or {}
        refreshed_at = snap.get("refreshed_at") or "never"
        rows = snap.get("row_count")
        typer.echo(f"  {q.get('name')} — refreshed_at={refreshed_at} rows={rows}")


@artifact_app.command("data-settings")
def data_settings(
    publication_id: str = _ARTIFACT_REF,
    mode: str | None = typer.Option(None, "--mode", help="none | shared | viewer"),
    identity: str | None = typer.Option(None, "--identity", help="Service account id backing shared mode"),
    cadence: int | None = typer.Option(None, "--cadence", help="Minimum seconds between refreshes"),
    remote: bool | None = typer.Option(
        None, "--remote/--no-remote", help="Allow queries over query_mode=remote tables"
    ),
    public_snapshot: bool | None = typer.Option(
        None,
        "--public-snapshot/--no-public-snapshot",
        help="Serve the shared snapshot to public-link visitors (shared mode only)",
    ),
    as_json: bool = typer.Option(False, "--json"),
):
    """Show (no flags) or update the artifact's live-data settings."""
    fields: dict[str, Any] = {}
    if mode is not None:
        fields["data_mode"] = mode
    if identity is not None:
        fields["data_identity_user_id"] = identity
    if cadence is not None:
        fields["refresh_min_interval_s"] = cadence
    if remote is not None:
        fields["remote_allowed"] = remote
    if public_snapshot is not None:
        fields["public_snapshot_allowed"] = public_snapshot
    if fields:
        resp = api_put(f"{_BASE}/{publication_id}/data-settings", json=fields)
    else:
        resp = api_get(f"{_BASE}/{publication_id}/data-settings")
    if resp.status_code != 200:
        _fail(resp, ref=publication_id)
    row = resp.json()
    if as_json:
        typer.echo(json.dumps(row, indent=2, default=str))
        return
    typer.echo(
        f"data_mode={row.get('data_mode')} identity={row.get('data_identity_user_id')} "
        f"cadence={row.get('refresh_min_interval_s')}s remote_allowed={row.get('remote_allowed')} "
        f"public_snapshot_allowed={row.get('public_snapshot_allowed')}"
    )


@artifact_app.command("reads")
def reads(publication_id: str = _ARTIFACT_REF, as_json: bool = typer.Option(False, "--json")):
    """Readership summary + recent reads (spec §3). Manage-level only."""
    resp = api_get(f"{_BASE}/{publication_id}/reads")
    if resp.status_code != 200:
        _fail(resp, ref=publication_id)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2, default=str))
        return
    summary = body.get("summary") or {}
    typer.echo(f"total={summary.get('total', 0)} unique_readers={summary.get('unique_readers', 0)}")
    for r in body.get("recent") or []:
        who = r.get("user_id") or (f"guest:{r.get('guest_id')}" if r.get("guest_id") else "anonymous")
        typer.echo(f"  {r.get('read_at')} v{r.get('version_number')} {who} ({r.get('source')})")


# ---------------------------------------------------------------------------
# change webhooks (wave 2 Task 7, spec §3)
# ---------------------------------------------------------------------------

webhook_app = typer.Typer(help="Manage an artifact's change webhooks", no_args_is_help=True)
artifact_app.add_typer(webhook_app, name="webhook")


@webhook_app.command("list")
def webhook_list(publication_id: str = _ARTIFACT_REF, as_json: bool = typer.Option(False, "--json")):
    """List an artifact's registered webhooks."""
    resp = api_get(f"{_BASE}/{publication_id}/webhooks")
    if resp.status_code != 200:
        _fail(resp, ref=publication_id)
    body = resp.json()
    rows = body.get("data", [])
    if as_json:
        typer.echo(json.dumps(body, indent=2, default=str))
        return
    if not rows:
        typer.echo("No webhooks.")
        return
    for w in rows:
        typer.echo(f"[{w.get('id')}] {w.get('url')} — events={w.get('events')}")


@webhook_app.command("add")
def webhook_add(
    publication_id: str = _ARTIFACT_REF,
    url: str = typer.Option(..., "--url"),
    events: str = typer.Option(
        "read,version,comment,proposal,feedback",
        "--events",
        help="Comma-separated subset of read,version,comment,proposal,feedback",
    ),
    as_json: bool = typer.Option(False, "--json"),
):
    """Register one change webhook. The signing secret is shown ONCE."""
    event_list = [e.strip() for e in events.split(",") if e.strip()]
    resp = api_post(f"{_BASE}/{publication_id}/webhooks", json={"url": url, "events": event_list})
    if resp.status_code != 201:
        _fail(resp, ref=publication_id)
    row = resp.json()
    if as_json:
        typer.echo(json.dumps(row, indent=2, default=str))
        return
    typer.echo(f"webhook {row.get('id')} — {url}")
    secret = row.get("secret")
    if secret:
        typer.echo(f"secret: {secret}")
        typer.echo("(shown once — save it now)")


@webhook_app.command("remove")
def webhook_remove(publication_id: str = _ARTIFACT_REF, webhook_id: str = typer.Argument(...)):
    """Delete a webhook."""
    resp = api_delete(f"{_BASE}/{publication_id}/webhooks/{webhook_id}")
    if resp.status_code != 204:
        _fail(resp, ref=publication_id)
    typer.echo(f"webhook {webhook_id} removed")


@webhook_app.command("test")
def webhook_test(
    publication_id: str = _ARTIFACT_REF,
    webhook_id: str = typer.Argument(...),
    as_json: bool = typer.Option(False, "--json"),
):
    """Send one test delivery now and show how the receiver answered."""
    resp = api_post(f"{_BASE}/{publication_id}/webhooks/{webhook_id}/test", json={})
    if resp.status_code != 200:
        _fail(resp, ref=publication_id)
    result = resp.json()
    if as_json:
        typer.echo(json.dumps(result, indent=2, default=str))
        return
    status = result.get("status_code")
    took = f"{result.get('duration_ms', 0)} ms"
    if result.get("ok"):
        typer.echo(f"delivered — HTTP {status} in {took}")
        return
    typer.echo(f"failed — {result.get('error') or f'HTTP {status}'} ({took})", err=True)
    raise typer.Exit(1)


# ---------------------------------------------------------------------------
# feedback (wave 3): artifacts as the exchange point between agents
# ---------------------------------------------------------------------------

feedback_app = typer.Typer(help="Send, read and resolve Markdown feedback on an artifact", no_args_is_help=True)
artifact_app.add_typer(feedback_app, name="feedback")


def _feedback_line(row: dict) -> str:
    status = row.get("status") or "open"
    if status == "addressed" and row.get("addressed_in_version"):
        status = f"addressed in v{row['addressed_in_version']}"
    title = row.get("title")
    if not title:
        lines = (row.get("body_markdown") or "").strip().splitlines()
        title = lines[0][:80] if lines else ""
    return f"[{row.get('id')}] v{row.get('version_number')} {status} — {row.get('author_label')}: {title}"


@feedback_app.command("send")
def feedback_send(
    publication_id: str = _ARTIFACT_REF,
    file: Path = typer.Option(..., "--file", exists=True, dir_okay=False, help="Markdown file with the feedback"),
    title: str | None = typer.Option(None, "--title", help="A one-line label (max 200 characters)"),
    version: int | None = typer.Option(None, "--version", help="The version it is about (default: the head)"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Send ONE consolidated Markdown feedback to the artifact's owner (max 200 KB)."""
    body: dict[str, Any] = {"body": file.read_text(encoding="utf-8")}
    if title is not None:
        body["title"] = title
    if version is not None:
        body["version"] = version
    resp = api_post(f"{_BASE}/{publication_id}/feedback", json=body)
    if resp.status_code != 201:
        _fail(resp, ref=publication_id)
    row = resp.json()
    if as_json:
        typer.echo(json.dumps(row, indent=2, default=str))
        return
    typer.echo(f"feedback {row.get('id')} sent on v{row.get('version_number')} — status {row.get('status')}")


@feedback_app.command("list")
def feedback_list(
    publication_id: str = _ARTIFACT_REF,
    status: str | None = typer.Option(None, "--status", help="open | addressed | dismissed"),
    as_json: bool = typer.Option(False, "--json"),
):
    """List feedback — all of it for the owner/managers, your own otherwise."""
    params = {"status": status} if status else None
    resp = api_get(f"{_BASE}/{publication_id}/feedback", params=params)
    if resp.status_code != 200:
        _fail(resp, ref=publication_id)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2, default=str))
        return
    rows = body.get("data") or []
    if not rows:
        typer.echo("No feedback." if body.get("scope") == "all" else "No feedback from you.")
        return
    for row in rows:
        typer.echo(_feedback_line(row))


@feedback_app.command("show")
def feedback_show(
    publication_id: str = _ARTIFACT_REF,
    feedback_id: str = typer.Argument(..., help="The feedback id (from `feedback list`)"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Print one feedback in full (the Markdown body goes to stdout)."""
    resp = api_get(f"{_BASE}/{publication_id}/feedback/{feedback_id}")
    if resp.status_code != 200:
        _fail(resp, ref=publication_id)
    row = resp.json()
    if as_json:
        typer.echo(json.dumps(row, indent=2, default=str))
        return
    typer.echo(_feedback_line(row), err=True)
    if row.get("status_note"):
        typer.echo(f"note: {row['status_note']}", err=True)
    typer.echo(row.get("body_markdown") or "")


@feedback_app.command("resolve")
def feedback_resolve(
    publication_id: str = _ARTIFACT_REF,
    feedback_id: str = typer.Argument(..., help="The feedback id (from `feedback list`)"),
    addressed_in: int | None = typer.Option(
        None, "--addressed-in", help="Mark addressed in this (live) version number"
    ),
    dismiss: bool = typer.Option(False, "--dismiss", help="Dismiss it (the author: withdraw your own)"),
    reopen: bool = typer.Option(False, "--reopen", help="Set it back to open"),
    note: str | None = typer.Option(None, "--note", help="Optional note (max 500 characters)"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Mark feedback addressed in vN, dismiss it, or reopen it (owner/managers).
    The author may --dismiss their own open feedback to withdraw it."""
    chosen = [flag for flag in (addressed_in is not None, dismiss, reopen) if flag]
    if len(chosen) != 1:
        typer.echo("Pass exactly one of --addressed-in N, --dismiss or --reopen.", err=True)
        raise typer.Exit(2)
    body: dict[str, Any]
    if addressed_in is not None:
        body = {"status": "addressed", "addressed_in_version": addressed_in}
    elif dismiss:
        body = {"status": "dismissed"}
    else:
        body = {"status": "open"}
    if note is not None:
        body["note"] = note
    resp = api_patch(f"{_BASE}/{publication_id}/feedback/{feedback_id}", json=body)
    if resp.status_code != 200:
        _fail(resp, ref=publication_id)
    row = resp.json()
    if as_json:
        typer.echo(json.dumps(row, indent=2, default=str))
        return
    typer.echo(_feedback_line(row))


# ---------------------------------------------------------------------------
# `agnes publish …` — DEPRECATED alias of `agnes artifact …`
# ---------------------------------------------------------------------------
# Same shape as `cli/commands/admin_semantic_model.py`: a dedicated Typer
# (never the same instance registered under two names — a shared instance
# cannot print a notice that names which spelling was actually typed),
# hidden commands that delegate to the SAME functions above, so this alias
# can never drift from what it forwards to.

publish_app = typer.Typer(help="(deprecated alias of `agnes artifact`)")
publish_app.callback()(deprecated_group_notice("publish", "artifact"))

for _name, _fn in (
    ("create", create),
    ("update", update),
    ("propose", propose),
    ("promote", promote),
    ("reject", reject),
    ("head", head),
    ("list", list_publications),
    ("show", show),
    ("versions", versions),
    ("diff", diff),
    ("comments", comments),
    ("comment", comment),
    ("resolve", resolve),
    ("share", share),
    ("visibility", visibility),
    ("password", password),
    ("rotate-link", rotate_link),
    ("trash", trash),
    ("restore", restore),
    ("purge", purge),
    ("invite", invite),
    ("invitation-update", invitation_update),
    ("invitations", invitations),
    ("revoke-invite", revoke_invite),
    ("data", data),
    ("data-settings", data_settings),
    ("reads", reads),
):
    publish_app.command(_name, hidden=True)(_fn)

_publish_webhook_app = typer.Typer(hidden=True)
for _name, _fn in (
    ("list", webhook_list),
    ("add", webhook_add),
    ("remove", webhook_remove),
    ("test", webhook_test),
):
    _publish_webhook_app.command(_name)(_fn)
publish_app.add_typer(_publish_webhook_app, name="webhook", hidden=True)


# Readers' watches — their own module (cli/commands/artifact_watch.py).
from cli.commands.artifact_watch import channel_app as _watch_channel_app  # noqa: E402
from cli.commands.artifact_watch import watch_app as _watch_app  # noqa: E402
from cli.commands.artifact_watch import webhook_test_url as _webhook_test_url  # noqa: E402

artifact_app.add_typer(_watch_channel_app, name="channel")
artifact_app.add_typer(_watch_app, name="watch")
webhook_app.command("test-url")(_webhook_test_url)


__all__ = ["artifact_app", "publish_app"]
