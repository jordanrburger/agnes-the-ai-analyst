"""`agnes artifact …` — CLI over the Artifacts REST surface (plan Task 9).

Every subcommand is a thin 1:1 wrapper around one `/api/artifacts*` route
(`app/api/artifacts.py`, `app/api/artifact_comments.py`) plus the
artifact axis of the generic sharing endpoint (`app/api/sharing.py`).
No business logic lives here — the server is the single source of truth for
levels, quotas and state transitions; this module only shapes CLI flags into
the JSON body the route expects and renders the JSON response back.

Error rendering: the Artifacts error envelope is always
``{"error": <code>, "message": <prose>, "hint": <next step>?}`` (nested under
``detail`` — see ``src/artifacts/errors.py::ArtifactError.as_dict``),
except the A3 PG-first-ratchet ``501`` which puts ``error``/``feature`` at the
TOP level and ``detail`` is a plain string (``app/main.py``'s
``RequiresPostgresBackend`` handler). :func:`_fail` renders both shapes.
"""

from __future__ import annotations

import base64
import html
import json
import re
import shlex
import time
from pathlib import Path
from typing import Any, NoReturn
from urllib.parse import quote

import typer

from cli.client import api_delete, api_get, api_get_stream, api_patch, api_post, api_put
from cli.fixed_width import column_width, fixed_width_row
from cli.lib import access_end
from cli.lib import auth_header as auth_header_lib
from cli.lib.numbers import require_finite
from cli.lib.properties_file import read_properties_file
from cli.lib.terminal_text import terminal_plain
from cli.lib.user_input import read_user_text
from cli.query_hints import artifact_not_found_hint
from src.artifacts import lifecycle as lifecycle_rules
from src.artifacts.missing_columns import qualified
from src.artifacts.reader_menu import READER_MENU_ITEMS
from src.artifacts.share_markdown import with_share_markdown

artifact_app = typer.Typer(
    help="Publish, share and follow HTML and Markdown documents.",
    epilog="To see how a version looks after a publish or an edit, run agnes render ID --version N.",
    no_args_is_help=True,
)
_SECTION_PUBLISH = "Publish"
_SECTION_VERSIONS = "Versions"
_SECTION_FIND = "Find & read"
_SECTION_REVIEW = "Comments & decisions"
_SECTION_SHARING = "Sharing & access"
_SECTION_LIVE_DATA = "Live data & actions"
_SECTION_FOLLOW = "Follow & notify"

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
    from src.artifacts.refs import ArtifactRefError, parse_argument_ref

    if ctx.resilient_parsing or value is None:
        return value
    try:
        kind, token = parse_argument_ref(value)
    except ArtifactRefError as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(2) from exc
    if kind == "id":
        return token
    if kind == "words":
        return str(by_link_words(value, token).get("id") or token)
    resp = api_get(f"{_BASE}/by-share/{token}")
    if resp.status_code == 200:
        return str(resp.json().get("id") or token)
    if resp.status_code == 404 and kind == "bare":
        return token
    _fail(resp, ref=value)
    return token  # unreachable: _fail exits


def _ref_as_given(ctx: typer.Context, value: str) -> str:
    """An artifact id, share id or link -> the token it names, UNresolved.

    For ``read`` and ``query`` only: their routes take the id or the share
    id, and open a public link only when addressed by its CURRENT share id
    (``app/artifacts/access.py::agent_read_level``) — trading a link for the
    internal id (:func:`_resolve_ref`) would lose exactly that."""
    from src.artifacts.refs import ArtifactRefError, parse_argument_ref

    if ctx.resilient_parsing or value is None:
        return value
    try:
        kind, token = parse_argument_ref(value)
    except ArtifactRefError as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(2) from exc
    if kind == "words":
        return str(by_link_words(value, token).get("share_id") or token)
    return token


def by_link_words(value: str, words: str) -> dict[str, Any]:
    from cli.config import get_server_url
    from src.artifacts.refs import link_origin

    same_origin = not link_origin(value) or link_origin(value) == link_origin(get_server_url())
    params = {} if same_origin else {"origin": link_origin(value)}
    resp = api_get(f"{_BASE}/by-code/{quote(words, safe='')}", params=params)
    other_instance = resp.status_code == 404 and "other_instance_link" in resp.text
    if resp.status_code != 200 and not other_instance:
        _fail(resp, ref=value)
    body = {} if other_instance else resp.json()
    body = body if isinstance(body, dict) else {}
    if not same_origin and body.get("origin_checked") is not True:
        typer.echo(
            f"Error: {value} is a readable link of another Agnes instance; this CLI is connected to {get_server_url()}",
            err=True,
        )
        raise typer.Exit(2)
    return body


#: The artifact argument every command takes: an id, a share id or a link.
_ARTIFACT_REF = typer.Argument(
    ...,
    metavar="ARTIFACT",
    callback=_resolve_ref,
    help="Artifact id, share id, or link (https://<agnes>/a/<four-words> or https://<reader host>/p/<share_id>)",
)

#: ``read`` / ``query``: the same argument, passed to the route as given.
_ARTIFACT_REF_AS_GIVEN = typer.Argument(
    ...,
    metavar="ARTIFACT",
    callback=_ref_as_given,
    help="Artifact id, share id, or link (https://<agnes>/a/<four-words> or https://<reader host>/p/<share_id>)",
)

#: A first ``viewer``-mode read computes the caller's own rows by running
#: every published query inline, which can take minutes.
_QUERY_TIMEOUT_S = 300.0


_ARTIFACT_MISSING_MESSAGES = frozenset({"no such artifact", "artifact not found"})


def _names_missing_artifact(detail) -> bool:
    if not isinstance(detail, dict):
        return False
    message = str(detail.get("message", "")).lower()
    return detail.get("error") == "artifact_not_found" or message in _ARTIFACT_MISSING_MESSAGES


_DETAIL_LIST_LABELS = {"paths": "edited", "candidates": "candidate"}
_DETAIL_LIST_SHOWN = 20


def _detail_item_line(key: str, item: Any) -> str:
    if not isinstance(item, dict):
        return f"{terminal_plain(_DETAIL_LIST_LABELS.get(key, key))}: {terminal_plain(item)}"
    text = item.get("error") or item.get("message") or item.get("msg")
    if text is None:
        return terminal_plain(json.dumps(item, default=str))
    where = item.get("name") or item.get("path")
    if not where and item.get("loc") is not None:
        where = ".".join(str(part) for part in item["loc"])
    if not where and item.get("index") is not None:
        where = f"#{item['index']}"
    return f"{terminal_plain(where)}: {terminal_plain(text)}" if where else terminal_plain(text)


def _echo_detail_lists(detail: dict) -> None:
    for key, value in detail.items():
        if not isinstance(value, list):
            continue
        for item in value[:_DETAIL_LIST_SHOWN]:
            typer.echo(f"  {_detail_item_line(key, item)}", err=True)
        if len(value) > _DETAIL_LIST_SHOWN:
            typer.echo(f"  ... and {len(value) - _DETAIL_LIST_SHOWN} more {terminal_plain(key)}", err=True)


_LIFECYCLE_KEYS = frozenset(
    {
        "status",
        "expires_at",
        "expiry_reminder_days",
        "effective_expiry_reminder_days",
        "expiry_reminder_enforced",
        "expiry_remind_editors",
        "expiry_reminder_agent_id",
    }
)


def _fail(resp, *, ref: str | None = None, as_json: bool = False) -> None:
    """Render a non-2xx response and exit(1). See module docstring for the
    two envelope shapes this has to handle."""
    try:
        body = resp.json()
    except Exception:  # noqa: BLE001 — error rendering must never itself crash
        body = None
    detail = body.get("detail") if isinstance(body, dict) else None
    if resp.status_code == 401 and isinstance(detail, str):
        from cli.auth_errors import classify_401, response_request

        auth = classify_401(body, request=response_request(resp))
        detail = terminal_plain(auth.message)
    names_artifact = _names_missing_artifact(detail)
    if as_json:
        if isinstance(detail, dict):
            payload = dict(detail)
        elif isinstance(detail, list):
            payload = {"error": "invalid_request", "message": "the request was refused", "errors": detail}
        else:
            payload = {key: value for key, value in body.items() if key != "detail"} if isinstance(body, dict) else {}
            payload.setdefault("error", f"http_{resp.status_code}")
            message = detail if isinstance(detail, str) and detail else None
            payload.setdefault("message", message or resp.text or f"HTTP {resp.status_code}")
        typer.echo(json.dumps({**payload, "status": resp.status_code}, indent=2, default=str))
        raise typer.Exit(1)
    if isinstance(detail, dict):
        message = detail.get("message") or detail.get("error") or f"HTTP {resp.status_code}"
        typer.echo(f"Error: {message} (HTTP {resp.status_code})", err=True)
        hint = detail.get("hint")
        if hint:
            typer.echo(f"  hint: {hint}", err=True)
        _echo_detail_lists(detail)
    elif isinstance(detail, list):
        typer.echo(f"Error: the request was refused (HTTP {resp.status_code})", err=True)
        _echo_detail_lists({"errors": detail})
    elif isinstance(detail, str) and detail:
        typer.echo(f"Error: {detail} (HTTP {resp.status_code})", err=True)
    elif isinstance(body, dict) and body.get("error"):
        typer.echo(f"Error: {body['error']} (HTTP {resp.status_code})", err=True)
    else:
        typer.echo(f"Error (HTTP {resp.status_code}): {resp.text or ''}", err=True)
    if resp.status_code == 404 and ref is not None and names_artifact:
        typer.echo(artifact_not_found_hint(ref), err=True)
    raise typer.Exit(1)


def _refuse_while_status_off() -> None:
    resp = api_get("/api/page-data/artifacts")
    if resp.status_code != 200:
        return
    try:
        enabled = resp.json().get("status_enabled", True)
    except ValueError:
        return
    if enabled is not False:
        return
    typer.echo(f"Error: {lifecycle_rules.DISABLED_MESSAGE}", err=True)
    typer.echo(f"  hint: {lifecycle_rules.DISABLED_HINT}", err=True)
    raise typer.Exit(1)


def _parts_body(parts: Path) -> dict:
    try:
        value = json.loads(parts.read_bytes().decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise typer.BadParameter("The parts file is not a JSON object") from exc
    if not isinstance(value, dict):
        raise typer.BadParameter("The parts file is not a JSON object")
    return {"parts": value}


def _content_body(
    html: Path | None, markdown: Path | None, markdown_source: Path | None, parts: Path | None = None
) -> dict:
    if parts is not None:
        if html is not None or markdown is not None or markdown_source is not None:
            typer.echo("Send --parts alone, without --html, --markdown or --markdown-source.", err=True)
            raise typer.Exit(2)
        return _parts_body(parts)
    if (html is None) == (markdown is None):
        typer.echo("Send exactly one of --html or --markdown.", err=True)
        raise typer.Exit(2)
    body: dict[str, Any] = {}
    if html is not None:
        body["html"] = read_user_text(html)
    else:
        body["markdown"] = read_user_text(markdown)
    if markdown_source is not None:
        body["markdown_source"] = read_user_text(markdown_source)
    return body


def _print_notices(row: dict) -> None:
    for notice in row.get("notices") or []:
        typer.echo(f"note: {notice.get('message')}", err=True)
    for warning in row.get("warnings") or []:
        query = warning.get("query")
        where = f"query '{terminal_plain(str(query))}': " if query else ""
        typer.echo(f"warning: {where}row cap not checked: {terminal_plain(str(warning.get('reason')))}", err=True)


def _echo_links(row: dict) -> None:
    share_url = row.get("share_url")
    url = row.get("url")
    if share_url:
        typer.echo(share_url)
        if url:
            typer.echo(f"reader link: {url}")
    elif url:
        typer.echo(url)


def _share_link_fields(artifact_id: str) -> dict[str, Any]:
    resp = api_get(f"{_BASE}/{artifact_id}")
    row = resp.json() if resp.status_code == 200 else None
    if not isinstance(row, dict):
        return {}
    with_share_markdown(row)
    return {key: row[key] for key in ("share_url", "share_markdown", "url") if row.get(key)}


def _echo_share_link(fields: dict[str, Any]) -> None:
    link = fields.get("share_url") or fields.get("url")
    if link:
        typer.echo(f"link: {link}")


def _without_url(fields: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in fields.items() if key != "url"}


def _print_publish_result(row: dict, *, as_json: bool) -> None:
    with_share_markdown(row)
    if as_json:
        typer.echo(json.dumps(row, indent=2, default=str))
        return
    typer.echo(f"id={row.get('id')} title={row.get('title')!r} head_version={row.get('head_version')}")
    _echo_links(row)
    _print_notices(row)


_COVER_SIGNATURES = (
    (b"\x89PNG\r\n\x1a\n", "image/png"),
    (b"\xff\xd8\xff", "image/jpeg"),
    (b"GIF87a", "image/gif"),
    (b"GIF89a", "image/gif"),
)


def _cover_mime(data: bytes) -> str | None:
    for signature, mime in _COVER_SIGNATURES:
        if data.startswith(signature):
            return mime
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return None


def _cover_data_url(path: Path) -> str:
    data = path.read_bytes()
    mime = _cover_mime(data)
    if mime is None:
        typer.echo("Cover image must be a PNG, JPEG, WebP or GIF file.", err=True)
        raise typer.Exit(2)
    return f"data:{mime};base64,{base64.b64encode(data).decode('ascii')}"


def _print_cover_result(body: dict, *, as_json: bool) -> None:
    if as_json:
        typer.echo(json.dumps(body, indent=2, default=str))
        return
    typer.echo(f"cover_source={body.get('cover_source')}")
    if body.get("cover_url"):
        typer.echo(body["cover_url"])


def _queries_body(queries: Path | None) -> list[dict] | dict | None:
    if queries is None:
        return None
    try:
        data = json.loads(read_user_text(queries))
    except (OSError, json.JSONDecodeError) as exc:
        typer.echo(f"Could not read --queries {queries}: {exc}", err=True)
        raise typer.Exit(2) from exc
    if isinstance(data, dict) and "fetches" in data:
        return data
    if isinstance(data, dict) and "queries" in data:
        return data["queries"]
    if isinstance(data, list):
        return data
    typer.echo(
        '--queries file must be {"schema": 1, "queries": [...]}, the same with "fetches", or a bare array.', err=True
    )
    raise typer.Exit(2)


def _actions_body(actions: Path | None) -> list[dict] | None:
    if actions is None:
        return None
    try:
        data = json.loads(read_user_text(actions))
    except (OSError, json.JSONDecodeError) as exc:
        typer.echo(f"Could not read --actions {actions}: {exc}", err=True)
        raise typer.Exit(2) from exc
    if isinstance(data, dict) and "actions" in data:
        return data["actions"]
    if isinstance(data, list):
        return data
    typer.echo('--actions file must be {"actions": [...]} or a bare array.', err=True)
    raise typer.Exit(2)


def _summary_text(summary: str | None, summary_file: Path | None) -> str | None:
    """``--summary TEXT`` or ``--summary-file FILE`` — never both."""
    if summary is not None and summary_file is not None:
        typer.echo("Send one of --summary or --summary-file, not both.", err=True)
        raise typer.Exit(2)
    if summary_file is not None:
        return read_user_text(summary_file)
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
_KEYWORDS_HELP = "Comma-separated public tags (keywords everyone sees and filters by), e.g. teag-292,revenue"


@artifact_app.command("create", rich_help_panel=_SECTION_PUBLISH)
def create(
    html: Path | None = typer.Option(None, "--html", exists=True, dir_okay=False, help="HTML source file"),
    markdown: Path | None = typer.Option(None, "--markdown", exists=True, dir_okay=False, help="Markdown source file"),
    markdown_source: Path | None = typer.Option(
        None, "--markdown-source", exists=True, dir_okay=False, help="Original Markdown, kept alongside --html"
    ),
    title: str | None = typer.Option(None, "--title"),
    visibility: str | None = typer.Option(None, "--visibility", help="instance | public"),
    audience: str | None = typer.Option(None, "--audience", help="everyone | shared"),
    comments_open: bool | None = typer.Option(
        None, "--comments-open/--comments-limited", help="Anyone who can open it may comment (default on)"
    ),
    comments_visible: bool | None = typer.Option(
        None, "--comments-visible/--comments-private", help="Comments visible to everyone who can open it (default on)"
    ),
    password: bool = typer.Option(False, "--password", help="Prompt (hidden) for a password (public links only)"),
    design_system: str | None = typer.Option(
        None, "--design-system", help="Design system version: <id or slug>@<version> (the @<version> is required)"
    ),
    content_system: str | None = typer.Option(
        None,
        "--content-system",
        help="Content system to follow: agnes/<slug>@<n> or <store item id>@<version> "
        "(see `agnes content-system list --kind structure`)",
    ),
    writing_style: str | None = typer.Option(
        None,
        "--writing-style",
        help="Writing style to follow: agnes/<slug>@<n> or <store item id>@<version> "
        "(see `agnes content-system list --kind style`)",
    ),
    no_design_system: bool = typer.Option(
        False, "--no-design-system", help="Start without a design system, even when a starter recommends one"
    ),
    starter: str | None = typer.Option(
        None,
        "--starter",
        help="Start from an Artifact starter (report): fills the recommended design system, content system and a "
        "skeleton when no --html/--markdown is given. See `agnes artifact starter report`",
    ),
    queries: Path | None = typer.Option(
        None, "--queries", exists=True, dir_okay=False, help="queries.json — live-data bundle (spec §2.2)"
    ),
    actions: Path | None = typer.Option(
        None,
        "--actions",
        exists=True,
        dir_okay=False,
        help="actions.json — report actions: [{id, label, agent_id, task, inputs}] (needs the report_actions switch)",
    ),
    mode: str | None = typer.Option(None, "--mode", help="Live data at creation: none | shared | viewer"),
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
    summary: str | None = typer.Option(None, "--summary", help=_SUMMARY_HELP),
    summary_file: Path | None = typer.Option(
        None, "--summary-file", exists=True, dir_okay=False, help=_SUMMARY_FILE_HELP
    ),
    keywords: str | None = typer.Option(None, "--keywords", help=_KEYWORDS_HELP),
    properties_file: Path | None = typer.Option(
        None,
        "--properties-file",
        exists=True,
        dir_okay=False,
        help="JSON object of properties for the first revision.",
    ),
    cover: Path | None = typer.Option(
        None, "--cover", exists=True, dir_okay=False, help="Cover image (PNG, JPEG, WebP or GIF) for link previews"
    ),
    parts: Path | None = typer.Option(
        None,
        "--parts",
        exists=True,
        dir_okay=False,
        help="parts.json for a composed version: {design, behaviour, content, data}; instead of --html/--markdown",
    ),
    as_json: bool = typer.Option(False, "--json"),
):
    """Publish a new document. Prints the reader url on success."""
    if design_system is not None and no_design_system:
        typer.echo("Error: use either --design-system or --no-design-system, not both", err=True)
        raise typer.Exit(2)
    if starter is not None and html is None and markdown is None and parts is None:
        body: dict[str, Any] = {}
    else:
        body = _content_body(html, markdown, markdown_source, parts)
    if starter is not None:
        body["starter"] = starter
    if no_design_system:
        body["design_system"] = None
    if cover is not None:
        body["cover"] = _cover_data_url(cover)
    if title is not None:
        body["title"] = title
    if visibility is not None:
        body["visibility"] = visibility
    if audience is not None:
        body["instance_audience"] = audience
    if comments_open is not None:
        body["comments_open"] = comments_open
    if comments_visible is not None:
        body["comments_visible"] = comments_visible
    if design_system is not None:
        body["design_system"] = design_system
    if content_system is not None:
        body["content_system"] = content_system
    if writing_style is not None:
        body["writing_style"] = writing_style
    if password:
        body["password"] = typer.prompt("Password", hide_input=True)
    q = _queries_body(queries)
    if q is not None:
        body["queries"] = q
    a = _actions_body(actions)
    if a is not None:
        body["actions"] = a
    live: dict[str, Any] = {}
    if mode is not None:
        live["data_mode"] = mode
    if identity is not None:
        live["data_identity_user_id"] = identity
    if cadence is not None:
        live["refresh_min_interval_s"] = cadence
    if remote is not None:
        live["remote_allowed"] = remote
    if public_snapshot is not None:
        live["public_snapshot_allowed"] = public_snapshot
    if live:
        body["data_settings"] = live
    _add_summary(body, summary, summary_file, keywords)
    properties = read_properties_file(properties_file)
    if properties is not None:
        body["properties"] = properties
    resp = api_post(_BASE, json=body)
    if resp.status_code != 201:
        _fail(resp, as_json=as_json)
    _print_publish_result(resp.json(), as_json=as_json)


@artifact_app.command("starter", rich_help_panel=_SECTION_PUBLISH)
def show_starter(
    kind: str = typer.Argument("report", help="Starter kind (report)"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Show the starter content a new artifact of a kind would begin with.

    Show what `agnes artifact create --starter <kind>` would start from for you.
    """
    resp = api_get(f"/api/artifact-starters/{kind}")
    if resp.status_code != 200:
        _fail(resp)
    row = resp.json()
    if as_json:
        typer.echo(json.dumps(row, indent=2, default=str))
        return
    typer.echo(f"kind={row['kind']}")
    typer.echo(f"design_system={row.get('design_system') or '(none)'}")
    typer.echo(f"content_system={row.get('content_system') or '(none)'}")
    for note in row.get("notes") or []:
        typer.echo(f"note: {note}")


def _submit_version(
    artifact_id: str,
    *,
    html: Path | None,
    markdown: Path | None,
    markdown_source: Path | None,
    title: str | None,
    note: str | None,
    base_version: int,
    design_system: str | None,
    clear_design_system: bool = False,
    queries: Path | None = None,
    actions: Path | None = None,
    summary: str | None = None,
    summary_file: Path | None = None,
    keywords: str | None = None,
    properties_file: Path | None = None,
    require_head: bool = True,
    content_system: str | None = None,
    clear_content_system: bool = False,
    writing_style: str | None = None,
    clear_writing_style: bool = False,
    as_json: bool,
    parts: Path | None = None,
) -> None:
    if html is None and markdown is None and parts is None:
        typer.echo(
            "update needs the page: pass --html FILE or --markdown FILE (or --parts FILE) "
            "together with --queries, --actions or any other change.",
            err=True,
        )
        raise typer.Exit(2)
    body = _content_body(html, markdown, markdown_source, parts)
    body["base_version"] = base_version
    body["require_head"] = bool(require_head)
    if title is not None:
        body["title"] = title
    if note is not None:
        body["note"] = note
    if design_system is not None and clear_design_system:
        typer.echo("Error: use either --design-system or --no-design-system, not both", err=True)
        raise typer.Exit(2)
    if design_system is not None:
        body["design_system"] = design_system
    elif clear_design_system:
        body["design_system"] = None
    if content_system is not None and clear_content_system:
        typer.echo("Error: use either --content-system or --no-content-system, not both", err=True)
        raise typer.Exit(2)
    if content_system is not None:
        body["content_system"] = content_system
    elif clear_content_system:
        body["content_system"] = None
    if writing_style is not None and clear_writing_style:
        typer.echo("Error: use either --writing-style or --no-writing-style, not both", err=True)
        raise typer.Exit(2)
    if writing_style is not None:
        body["writing_style"] = writing_style
    elif clear_writing_style:
        body["writing_style"] = None
    q = _queries_body(queries)
    if q is not None:
        body["queries"] = q
    a = _actions_body(actions)
    if a is not None:
        body["actions"] = a
    _add_summary(body, summary, summary_file, keywords)
    properties = read_properties_file(properties_file)
    if properties is not None:
        body["properties"] = properties
    resp = api_post(f"{_BASE}/{artifact_id}/versions", json=body)
    if resp.status_code != 201:
        _fail(resp, ref=artifact_id, as_json=as_json)
    row = resp.json()
    if as_json:
        typer.echo(json.dumps(row, indent=2, default=str))
        return
    typer.echo(f"v{row.get('number')} — {row.get('state')}")
    url = row.get("url")
    if url:
        typer.echo(url)
    pinned_head_notice(row, artifact_id, row.get("number"))
    _print_notices(row)


@artifact_app.command("update", rich_help_panel=_SECTION_PUBLISH)
def update(
    artifact_id: str = _ARTIFACT_REF,
    html: Path | None = typer.Option(None, "--html", exists=True, dir_okay=False),
    markdown: Path | None = typer.Option(None, "--markdown", exists=True, dir_okay=False),
    markdown_source: Path | None = typer.Option(None, "--markdown-source", exists=True, dir_okay=False),
    title: str | None = typer.Option(None, "--title", help="Rename the artifact with this version"),
    note: str | None = typer.Option(None, "--note"),
    base_version: int = typer.Option(..., "--base-version", help="Version this edit was made against"),
    design_system: str | None = typer.Option(
        None,
        "--design-system",
        help="Design system version: <id or slug>@<version> (the @<version> is required). "
        "Omitted, the base version's design system is kept.",
    ),
    clear_design_system: bool = typer.Option(
        False, "--no-design-system", help="Remove the design system from this version (the document is unchanged)"
    ),
    content_system: str | None = typer.Option(
        None,
        "--content-system",
        help="Content system to follow: agnes/<slug>@<n> or <store item id>@<version>. "
        "Omitted, the base version's content system is kept.",
    ),
    clear_content_system: bool = typer.Option(
        False, "--no-content-system", help="Remove the content system from this version"
    ),
    writing_style: str | None = typer.Option(
        None,
        "--writing-style",
        help="Writing style to follow: agnes/<slug>@<n> or <store item id>@<version>. "
        "Omitted, the base version's writing style is kept.",
    ),
    clear_writing_style: bool = typer.Option(
        False, "--no-writing-style", help="Remove the writing style from this version"
    ),
    queries: Path | None = typer.Option(
        None,
        "--queries",
        exists=True,
        dir_okay=False,
        help="queries.json — live-data bundle (spec §2.2). Omitted, the base version's bundle is kept; "
        'a file with "queries": [] removes it.',
    ),
    actions: Path | None = typer.Option(
        None,
        "--actions",
        exists=True,
        dir_okay=False,
        help="actions.json — report actions: [{id, label, agent_id, task, inputs}]. Omitted, the base "
        "version's actions are kept; a file with [] removes them. Republishing them accepts a changed agent.",
    ),
    require_head: bool = typer.Option(
        True,
        "--require-head/--no-require-head",
        help="On by default: refuse (409 base_not_head) if --base-version is no longer the latest version, "
        "so an edit built on an earlier read never overwrites a publish that landed meanwhile. "
        "--no-require-head publishes on purpose from an older base.",
    ),
    summary: str | None = typer.Option(None, "--summary", help=_SUMMARY_HELP),
    summary_file: Path | None = typer.Option(
        None, "--summary-file", exists=True, dir_okay=False, help=_SUMMARY_FILE_HELP
    ),
    keywords: str | None = typer.Option(None, "--keywords", help=_KEYWORDS_HELP),
    properties_file: Path | None = typer.Option(
        None,
        "--properties-file",
        exists=True,
        dir_okay=False,
        help="JSON object of properties for this revision. Left out keeps the base revision's; {} clears them.",
    ),
    parts: Path | None = typer.Option(
        None,
        "--parts",
        exists=True,
        dir_okay=False,
        help="parts.json for a composed version: {design, behaviour, content, data}; instead of --html/--markdown",
    ),
    as_json: bool = typer.Option(False, "--json"),
):
    """Publish a new version of an artifact (Editors only).

    Publish a new version — Editors only. Anyone else: `agnes artifact comment --file`.
    """
    _submit_version(
        artifact_id,
        html=html,
        markdown=markdown,
        markdown_source=markdown_source,
        title=title,
        note=note,
        base_version=base_version,
        design_system=design_system,
        clear_design_system=clear_design_system,
        queries=queries,
        actions=actions,
        summary=summary,
        summary_file=summary_file,
        keywords=keywords,
        properties_file=properties_file,
        require_head=require_head,
        content_system=content_system,
        clear_content_system=clear_content_system,
        writing_style=writing_style,
        clear_writing_style=clear_writing_style,
        as_json=as_json,
        parts=parts,
    )


@artifact_app.command("edit", rich_help_panel=_SECTION_PUBLISH)
def edit(
    artifact_id: str = _ARTIFACT_REF,
    base_version: int = typer.Option(
        ..., "--base-version", min=1, help="The newest version, which the edit is checked against"
    ),
    from_version: int | None = typer.Option(
        None, "--from-version", min=1, help="The version whose page is edited; the base version when left out"
    ),
    old: list[str] | None = typer.Option(None, "--old", help="Text exactly as a reader sees it; repeat with --new"),
    new: list[str] | None = typer.Option(None, "--new", help="Plain text that replaces the matching --old"),
    span: list[str] | None = typer.Option(None, "--span", help="A span id from agnes artifact outline"),
    span_new: list[str] | None = typer.Option(None, "--span-new", help="Plain text that replaces the matching --span"),
    ops_file: Path | None = typer.Option(
        None,
        "--ops-file",
        exists=True,
        dir_okay=False,
        help='JSON list of operations such as {"op": "replace_text", "old": ..., "new": ...}',
    ),
    idempotency_key: str | None = typer.Option(
        None, help="Reuse the same key to retry safely; a fresh one is generated and printed when left out."
    ),
    note: str | None = typer.Option(None, "--note"),
    take_design: int | None = typer.Option(
        None, "--take-design", min=1, help="Composed versions: take the design part from this version"
    ),
    take_behaviour: int | None = typer.Option(
        None, "--take-behaviour", min=1, help="Composed versions: take the behaviour part from this version"
    ),
    to: str = typer.Option(
        "version",
        "--to",
        help="version (default) publishes the edit as a new version; working-copy edits your private working "
        "copy and publishes nothing",
    ),
    title: str | None = typer.Option(None, "--title", help="New title, published in the same version"),
    summary: str | None = typer.Option(
        None, "--summary", help="New summary, published in the same version; an empty string clears it"
    ),
    keywords: str | None = typer.Option(
        None, "--keywords", help="Comma-separated keywords, published in the same version; an empty string clears them"
    ),
    as_json: bool = typer.Option(False, "--json"),
):
    """Change chosen text on an HTML artifact; markup, styles and scripts stay.

    Each --old must match exactly once in the text of one element on the page; a --span names one
    text span from agnes artifact outline.

    Scripts, styles, attributes and SVG are never changed; everything else keeps its exact bytes.

    --from-version edits an older version's page directly and publishes it as the new version.

    A Markdown companion is patched the same way, or nothing is published. The answer is a server
    receipt with a summary line to quote as it is; how the page looks is not checked. Check it with
    agnes render ID --version N, N being the version just published.

    A composed version also takes block, data and part operations from --ops-file, and --take-design or
    --take-behaviour copies those parts from another version.

    --to working-copy applies the edit to your private working copy, started from the newest version on the
    first edit; readers keep seeing the version they see. Publish it with agnes artifact working-copy publish.
    --base-version is then the version the copy started from.

    --title, --summary and --keywords change the version's metadata in the same new version, with or
    without a text change; what you leave out keeps the newest version's value.
    """
    import uuid

    if to not in ("version", "working-copy"):
        raise typer.BadParameter("--to is version or working-copy")

    take = {
        role: number for role, number in (("design", take_design), ("behaviour", take_behaviour)) if number is not None
    }
    meta: dict[str, Any] = {
        name: value for name, value in (("title", title), ("summary", summary)) if value is not None
    }
    if keywords is not None:
        meta["keywords"] = [word.strip() for word in keywords.split(",") if word.strip()]
    if ops_file is not None:
        if old or new or span or span_new:
            raise typer.BadParameter("Use --ops-file or --old/--new and --span/--span-new, not both")
        try:
            ops = json.loads(ops_file.read_bytes().decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise typer.BadParameter("The operations file is not a JSON list") from exc
        if not isinstance(ops, list):
            raise typer.BadParameter("The operations file is not a JSON list")
    else:
        if (
            len(old or []) != len(new or [])
            or len(span or []) != len(span_new or [])
            or not (old or span or take or meta)
        ):
            raise typer.BadParameter("Give each --old a matching --new and each --span a matching --span-new")
        ops = [{"op": "replace_text", "old": before, "new": after} for before, after in zip(old or [], new or [])]
        ops += [{"op": "replace_text", "span": ident, "new": after} for ident, after in zip(span or [], span_new or [])]
    if meta:
        ops.append({"op": "set_meta", **meta})
    key = idempotency_key or uuid.uuid4().hex
    if idempotency_key is None:
        typer.echo(f"idempotency key: {key}", err=True)
    body = {
        "base_version": base_version,
        "ops": ops,
        "idempotency_key": key,
        **({"from_version": from_version} if from_version is not None else {}),
        **({"note": note} if note is not None else {}),
        **({"take": take} if take else {}),
        **({"to": "working_copy"} if to == "working-copy" else {}),
    }
    resp = api_post(f"/api/artifacts/{quote(artifact_id, safe='')}/edits", json=body)
    if resp.status_code >= 400:
        try:
            detail = resp.json().get("detail")
        except Exception:  # noqa: BLE001
            detail = None
        if isinstance(detail, dict):
            for candidate in detail.get("candidates") or []:
                typer.echo(f"  candidate: {_safe(candidate)}", err=True)
            supported = detail.get("supported_ops")
            if isinstance(supported, list):
                typer.echo(f"  supported operations: {', '.join(_safe(item) for item in supported)}", err=True)
            required = detail.get("required_fields")
            if isinstance(required, list):
                optional = detail.get("optional_fields") or []
                typer.echo(
                    f"  {_safe(detail.get('op'))} fields: {', '.join(_safe(item) for item in required)}"
                    + (f"; optional: {', '.join(_safe(item) for item in optional)}" if optional else ""),
                    err=True,
                )
            if isinstance(detail.get("example"), dict):
                typer.echo(f"  example: {_safe(json.dumps(detail['example'], ensure_ascii=False))}", err=True)
        _fail(resp, ref=artifact_id)
    result = resp.json()
    if as_json:
        typer.echo(json.dumps({**result, "source": "server"}, indent=2, default=str))
        return
    if result.get("target") == "working_copy":
        replayed = " (replayed)" if result["replayed"] else ""
        typer.echo(
            f"Working copy revision {result['working_copy_revision']}{replayed} from version "
            f"{result['base_version']}; readers still see version {result['readers_see_version']}."
        )
        typer.echo(f"markup unchanged: {'yes' if result['receipt'].get('markup_unchanged') else 'no'}")
        if result["receipt"].get("summary"):
            typer.echo(f"summary: {result['receipt']['summary']}")
        typer.echo("source: server")
        return
    receipt = result["receipt"]
    parts = receipt["parts"]
    replayed = " (replayed)" if result["replayed"] else ""
    typer.echo(
        f"Published version {receipt['version']}{replayed} from version {receipt['from_version']} "
        f"(base {receipt['base_version']}): {receipt['text_changes']} text change(s)."
    )
    typer.echo(f"page sha256 {parts['html']['before_sha256']} -> {parts['html']['after_sha256']}")
    if receipt.get("kind") == "composed":
        for role in ("design", "behaviour", "content"):
            typer.echo(f"{role}: {'changed' if parts[role]['changed'] else 'unchanged'} {parts[role]['after_sha256']}")
        for name, entry in sorted((parts.get("data") or {}).items()):
            typer.echo(f"dataset {_safe(name)}: {'changed' if entry['changed'] else 'unchanged'}")
        typer.echo(f"structure unchanged: {'yes' if receipt.get('structure_unchanged') else 'no'}")
        for warning in receipt.get("warnings") or []:
            typer.echo(f"warning: {_safe(warning)}", err=True)
    else:
        typer.echo(f"Markdown companion: {parts['companion']['state']}")
    typer.echo(f"markup unchanged: {'yes' if receipt['markup_unchanged'] else 'no'}")
    typer.echo(receipt["notice"])
    if receipt.get("summary"):
        typer.echo(f"summary: {receipt['summary']}")
    typer.echo("source: server")
    pinned_head_notice(result, artifact_id, result.get("published_version"))


@artifact_app.command("outline", rich_help_panel=_SECTION_FIND)
def outline(
    artifact_id: str = _ARTIFACT_REF,
    version: int | None = typer.Option(
        None, "--version", min=1, help="The version whose text spans to list; the head version when left out"
    ),
    cursor: str | None = typer.Option(None, "--cursor", help="next_cursor of the previous page"),
    limit: int = typer.Option(200, "--limit", min=1, max=500),
    working_copy: bool = typer.Option(
        False, "--working-copy", help="List your own working copy at its current revision instead of a version"
    ),
    as_json: bool = typer.Option(False, "--json"),
):
    """List the editable text spans of one version of an HTML artifact.

    Each line is a span id, where it sits on the page and the text a reader sees. Pass an id to
    agnes artifact edit with --span and --span-new; when two spans have the same text, the place,
    the nearest heading and the neighbouring text tell them apart. Without --version it lists the
    head version, the one readers see. When you may read the source and the page's headings line up
    with its section map, each span or block also names its section, for agnes artifact page
    section. Server-only: it reads the artifact's stored version.

    --working-copy lists the spans of your private working copy instead; its ids go to
    agnes artifact edit --to working-copy.
    """
    if working_copy:
        version = version or 1
    elif version is None:
        head = api_get(f"{_BASE}/{quote(artifact_id, safe='')}")
        if head.status_code >= 400:
            _fail(head, ref=artifact_id)
        row = head.json()
        version = row.get("head_version")
        if version is None:
            typer.echo("This artifact has no live version yet; pass --version.", err=True)
            raise typer.Exit(2)
        pinned = row.get("head_mode") == "pinned"
        note = f" (head, pinned: edit its spans with --from-version {version})" if pinned else " (head)"
        typer.echo(f"version: {version}{note}", err=True)
    resp = api_get(
        f"/api/artifacts/{quote(artifact_id, safe='')}/versions/{version}/outline",
        params={
            "limit": limit,
            **({"cursor": cursor} if cursor else {}),
            **({"working_copy": "true"} if working_copy else {}),
        },
    )
    if resp.status_code >= 400:
        _fail(resp, ref=artifact_id)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps({**body, "source": "server"}, indent=2, default=str))
        return
    if body.get("kind") == "composed":
        for block in body["data"]:
            indent = "  " * int(block["depth"])
            suffix = " ..." if block["truncated"] else ""
            section = f"  [section {block['section_id']}]" if block.get("section_id") else ""
            typer.echo(f"{indent}{block['id']}  <{block['tag']}>  {_safe(block['text'])}{suffix}{section}")
        for dataset in body["datasets"]:
            rows = f", {dataset['rows']} rows" if dataset.get("rows") is not None else ""
            typer.echo(f"dataset {_safe(dataset['name'])}: {dataset['bytes']} bytes{rows}")
        for part in body["parts"]:
            typer.echo(f"{part['part']}: {part['sha256']} ({part['bytes']} bytes)")
        typer.echo(f"look locked: {'yes' if body['look_lock']['locked'] else 'no'}")
        if body.get("has_more"):
            typer.echo(
                f"More results: repeat with --version {version} --cursor {shlex.quote(str(body.get('next_cursor')))}"
            )
        typer.echo("source: server")
        return
    for item in body["data"]:
        suffix = " ..." if item["truncated"] else ""
        typer.echo(f"{item['id']}  {_safe(item['text'])}{suffix}")
        typer.echo(f"    {_span_place(item)}")
    if body.get("has_more"):
        typer.echo(
            f"More results: repeat with --version {version} --cursor {shlex.quote(str(body.get('next_cursor')))}"
        )
    typer.echo(f"{body['total_spans']} span(s) in version {body['version']}")
    typer.echo("source: server")


@artifact_app.command("part", rich_help_panel=_SECTION_FIND)
def part_read(
    artifact_id: str = _ARTIFACT_REF,
    version: int | None = typer.Option(None, "--version", min=1, help="The composed version to read"),
    part: str = typer.Option(..., "--part", help="design | behaviour | content | data | manifest"),
    name: str | None = typer.Option(None, "--name", help="The dataset name, with --part data"),
    offset: int = typer.Option(0, "--offset", min=0, help="Start at this character"),
    limit: int = typer.Option(100_000, "--limit", min=1, max=200_000, help="Characters to print"),
    working_copy: bool = typer.Option(
        False, "--working-copy", help="Read the part from your own composed working copy instead of a version"
    ),
    as_json: bool = typer.Option(False, "--json"),
):
    """Print one part of a composed artifact version.

    Content prints as tagged HTML, behaviour as script, design, data and manifest as JSON. Every reader of the
    artifact can read its datasets. Server-only: it reads the artifact's stored version, or with --working-copy
    your private working copy at its current revision (--version is then ignored).
    """
    if version is None and not working_copy:
        raise typer.BadParameter("--version is required unless --working-copy is given")
    resp = api_get(
        f"/api/artifacts/{quote(artifact_id, safe='')}/versions/{version or 1}/parts/{quote(part, safe='')}",
        params={
            "offset": offset,
            "limit": limit,
            **({"name": name} if name is not None else {}),
            **({"working_copy": "true"} if working_copy else {}),
        },
    )
    if resp.status_code >= 400:
        _fail(resp, ref=artifact_id)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps({**body, "source": "server"}, indent=2, default=str))
        return
    typer.echo("\n".join(_safe(line) for line in body["text"].split("\n")))
    if body.get("next_offset") is not None:
        typer.echo(f"More: repeat with --offset {body['next_offset']}", err=True)
    typer.echo(f"sha256 {body['sha256']}", err=True)
    typer.echo("source: server", err=True)


@artifact_app.command("lock", rich_help_panel=_SECTION_PUBLISH)
def look_lock(
    artifact_id: str = _ARTIFACT_REF,
    unlock: bool = typer.Option(False, "--unlock", help="Remove the lock"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Lock the design and script of the version readers see; --unlock removes it.

    While locked, every publish that would change the design or behaviour part is refused; text and data edits
    keep working. The lock covers those two parts, not how the page looks.
    """
    resp = api_put(f"/api/artifacts/{quote(artifact_id, safe='')}/look-lock", json={"locked": not unlock})
    if resp.status_code >= 400:
        _fail(resp, ref=artifact_id)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps({**body, "source": "server"}, indent=2, default=str))
        return
    if body["locked"]:
        typer.echo(f"Look locked at version {body['version']}: design {body['design_sha256']}")
        typer.echo(f"behaviour {body['behaviour_sha256']}")
    else:
        typer.echo("Look unlocked.")
    typer.echo("source: server")


wc_app = typer.Typer(
    help="Read, publish, restore or discard your private working copy of an artifact.", no_args_is_help=True
)
artifact_app.add_typer(wc_app, name="working-copy", rich_help_panel=_SECTION_PUBLISH)


def _wc_path(artifact_id: str, tail: str = "") -> str:
    return f"/api/artifacts/{quote(artifact_id, safe='')}/working-copy{tail}"


@wc_app.command("show")
def working_copy_show(artifact_id: str = _ARTIFACT_REF, as_json: bool = typer.Option(False, "--json")):
    """Show your working copy: its revision, base version and kept revisions.

    The revision printed is the number to pass as --expected-revision to publish or restore.
    """
    resp = api_get(_wc_path(artifact_id))
    if resp.status_code >= 400:
        _fail(resp, ref=artifact_id)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps({**body, "source": "server"}, indent=2, default=str))
        return
    stale = " (a newer version exists)" if body["stale"] else ""
    if body.get("has_changes") is False:
        stale += "; no changes left to publish"
    typer.echo(
        f"revision {body['revision']}, started from version {body['base_version']}, "
        f"newest version {body['head_version']}{stale}, readers see version {body['readers_see_version']}"
    )
    for item in body["revisions"]:
        restored = f" (restored from {item['restored_from']})" if item.get("restored_from") else ""
        typer.echo(f"  {item['revision']}{restored}  {_safe(item.get('summary') or '')}")
    typer.echo("source: server")


@wc_app.command("publish")
def working_copy_publish(
    artifact_id: str = _ARTIFACT_REF,
    expected_revision: int = typer.Option(
        ..., "--expected-revision", min=1, help="The revision from working-copy show"
    ),
    overwrite: bool = typer.Option(
        False, "--overwrite", help="Publish even though a newer version exists, replacing its content"
    ),
    note: str | None = typer.Option(None, "--note"),
    working_copy_id: str | None = typer.Option(
        None, "--working-copy-id", help="The id from working-copy show --json; makes a retry after success safe"
    ),
    as_json: bool = typer.Option(False, "--json"),
):
    """Publish your working copy as the artifact's new version and discard the copy.

    Refused with working_copy_stale when a newer version was published after the copy started, unless
    --overwrite is given. With --working-copy-id, a retry of a publish that already succeeded reports the same
    version instead of finding no working copy.
    """
    resp = api_post(
        _wc_path(artifact_id, "/publish"),
        json={
            "expected_revision": expected_revision,
            "overwrite": overwrite,
            **({"note": note} if note else {}),
            **({"working_copy_id": working_copy_id} if working_copy_id else {}),
        },
    )
    if resp.status_code >= 400:
        _fail(resp, ref=artifact_id)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps({**body, "source": "server"}, indent=2, default=str))
        return
    replayed = " (already published)" if body["replayed"] else ""
    typer.echo(f"Published version {body['published_version']} from revision {body['from_revision']}{replayed}.")
    typer.echo("source: server")


@wc_app.command("discard")
def working_copy_discard(artifact_id: str = _ARTIFACT_REF):
    """Discard your working copy with every revision it kept; nothing was published."""
    resp = api_delete(_wc_path(artifact_id))
    if resp.status_code >= 400:
        _fail(resp, ref=artifact_id)
    typer.echo("Working copy discarded.")


@wc_app.command("restore")
def working_copy_restore(
    artifact_id: str = _ARTIFACT_REF,
    revision: int = typer.Option(
        ..., "--revision", min=0, help="The kept revision to return to (0 is the version the copy started from)"
    ),
    expected_revision: int = typer.Option(
        ..., "--expected-revision", min=1, help="The revision from working-copy show"
    ),
    only: int | None = typer.Option(
        None, "--only", min=1, help="Undo just the change that made this revision, keeping later changes"
    ),
    working_copy_id: str | None = typer.Option(
        None, "--working-copy-id", help="The working copy id from working-copy show; refused if it was replaced"
    ),
    as_json: bool = typer.Option(False, "--json"),
):
    """Return your working copy to an earlier kept revision, as a new revision."""
    payload: dict[str, int | str] = {"revision": revision, "expected_revision": expected_revision}
    if only is not None:
        payload["only"] = only
    if working_copy_id is not None:
        payload["working_copy_id"] = working_copy_id
    resp = api_post(_wc_path(artifact_id, "/restore"), json=payload)
    if resp.status_code >= 400:
        _fail(resp, ref=artifact_id)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps({**body, "source": "server"}, indent=2, default=str))
        return
    typer.echo(f"Working copy is now revision {body['working_copy_revision']}, restored from {revision}.")
    typer.echo("source: server")


@artifact_app.command("actions", rich_help_panel=_SECTION_LIVE_DATA)
def show_actions(
    artifact_id: str = _ARTIFACT_REF,
    run: str | None = typer.Option(None, "--run", help="Read an earlier run's status instead of listing actions"),
    as_json: bool = typer.Option(False, "--json"),
):
    """List the actions a report declares, or read an earlier action run.

    List the actions a report declares, or read an earlier action run (--run). Preparing an action and opening it
    in a chat happens in the browser.
    """
    path = f"{_BASE}/{artifact_id}/action-runs/{run}" if run else f"{_BASE}/{artifact_id}/actions"
    resp = api_get(path)
    if resp.status_code != 200:
        _fail(resp, ref=artifact_id)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2, default=str))
        return
    if run:
        typer.echo(f"{body['action_id']} - {body['status']}")
        if body.get("external_link"):
            typer.echo(body["external_link"])
        return
    for action in body.get("actions") or []:
        inputs = ", ".join(f"{alias}={query}" for alias, query in (action.get("inputs") or {}).items())
        typer.echo(f"{action['id']}\t{action['label']}\t{inputs}")
    if not body.get("actions"):
        typer.echo("This version declares no actions.")


@artifact_app.command("delete-version", rich_help_panel=_SECTION_VERSIONS)
def delete_version(artifact_id: str = _ARTIFACT_REF, number: int = typer.Argument(...)):
    """Delete a version of an artifact (Editors only).

    Delete a version (Editors) — never the head, the only one, or one an open passage comment quotes.
    """
    resp = api_delete(f"{_BASE}/{artifact_id}/versions/{number}")
    if resp.status_code != 204:
        _fail(resp, ref=artifact_id)
    typer.echo(f"v{number} deleted")


@artifact_app.command("head", rich_help_panel=_SECTION_VERSIONS)
def head(
    artifact_id: str = _ARTIFACT_REF,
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
    resp = api_put(f"{_BASE}/{artifact_id}/head", json=body)
    if resp.status_code != 200:
        _fail(resp, ref=artifact_id)
    row = resp.json()
    typer.echo(f"head_version={row.get('head_version')}")


_VIEWS = ("mine", "shared", "all", "instance")
_SORTS = ("updated", "created", "opens", "title", "relevance")


@artifact_app.command("list", rich_help_panel=_SECTION_FIND)
def list_artifacts(
    query: str | None = typer.Argument(
        None,
        help="Search title, owner name/email, your own labels, the current summary and tags and the document text",
    ),
    view: str = typer.Option(
        "all",
        "--view",
        help="mine | shared | all | instance (instance = every artifact; admins on a full-surface token, or super admins when super admin mode is on)",
    ),
    tag: str | None = typer.Option(None, "--tag", help="Only artifacts carrying this one of your private labels"),
    keyword: str | None = typer.Option(
        None, "--keyword", help="Only artifacts whose current version has this public tag"
    ),
    owner: str | None = typer.Option(
        None,
        "--owner",
        help="Only artifacts owned by exactly this user id (see owner_user_id in --json output; not name or email)",
    ),
    status: str | None = typer.Option(None, "--status", help="draft | final | trashed"),
    live: bool = typer.Option(False, "--live", help="Only artifacts that carry live-data queries"),
    agent: str | None = typer.Option(None, "--agent", help="Only artifacts created by this agent id"),
    made_by_agents: bool = typer.Option(
        False, "--made-by-agents", help="Only your own artifacts that one of your agents created"
    ),
    watching: bool = typer.Option(False, "--watching", help="Only artifacts you watch"),
    reports: bool = typer.Option(
        False,
        "--reports",
        help="Only reports: artifacts whose current version has a query bound to an approved metric or certified query",
    ),
    space: str | None = typer.Option(None, "--space", help="Only the documents in this space (its artifact id)"),
    spaces_only: bool = typer.Option(False, "--spaces", help="Only spaces"),
    in_brain: bool | None = typer.Option(
        None,
        "--in-brain/--not-in-brain",
        help="Only Brain Artifacts (Final artifacts added to the Brain as reference), or only the others; they rank first in a search",
    ),
    origin: str | None = typer.Option(
        None,
        "--origin",
        help="Only artifacts of this origin: person | agent | confluence | notion | brain (Brain pages are listed only with brain; a search without --origin adds the ones you may read under its own heading)",
    ),
    sort: str | None = typer.Option(
        None, "--sort", help="updated | created | opens | title | relevance (default: relevance with a search term)"
    ),
    limit: int = typer.Option(50, "--limit"),
    offset: int = typer.Option(0, "--offset", help="Skip this many rows (page with --limit)"),
    exclude_trashed: bool = typer.Option(
        False, "--exclude-trashed", help="Leave out artifacts in the trash, as the web list does"
    ),
    envelope: bool = typer.Option(
        False,
        "--envelope",
        help='With --json: print {"data", "total", "limit", "offset", "view", "source"} instead of the bare array',
    ),
    as_json: bool = typer.Option(False, "--json"),
):
    """List the artifacts you own and those shared with you.

    Server-only: artifacts are server app-state and are never pulled
    locally, so there is no --scope.
    """
    if view not in _VIEWS:
        typer.echo(f"Error: --view must be one of {', '.join(_VIEWS)}", err=True)
        raise typer.Exit(2)
    if envelope and not as_json:
        typer.echo("Error: --envelope goes with --json", err=True)
        raise typer.Exit(2)
    if sort is not None and sort not in _SORTS:
        typer.echo(f"Error: --sort must be one of {', '.join(_SORTS)}", err=True)
        raise typer.Exit(2)
    params: dict = {"limit": limit, "view": view}
    if sort is not None:
        params["sort"] = sort
    if offset:
        params["offset"] = offset
    if query:
        params["q"] = query
    if tag:
        params["tag"] = tag
    if keyword:
        params["keyword"] = keyword
    if owner:
        params["owner"] = owner
    if status is not None:
        params["status"] = status
    if space:
        params["space"] = space
    if spaces_only:
        params["is_space"] = True
    if live:
        params["has_live_data"] = True
    if agent:
        params["agent"] = agent
    if made_by_agents:
        params["made_by_agents"] = True
    if watching:
        params["watching"] = True
    if reports:
        params["report"] = True
    if origin is not None:
        params["origin"] = origin
    if in_brain is not None:
        params["in_brain"] = in_brain
    if exclude_trashed:
        params["include_trashed"] = False
    resp = api_get(_BASE, params=params)
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    rows = [with_share_markdown(row) for row in body.get("data", [])]
    brain = _brain_matches(params)
    if as_json and envelope:
        payload = {
            "data": rows,
            "total": body.get("total", len(rows)),
            "limit": body.get("limit", limit),
            "offset": body.get("offset", offset),
            "view": body.get("view", view),
            "source": "server",
        }
        if body.get("search_mode"):
            payload["search_mode"] = body["search_mode"]
        if "reranked" in body:
            payload["reranked"] = body["reranked"]
        if "partial" in body:
            payload["partial"] = body["partial"]
        if brain:
            payload["brain_pages"] = brain
        typer.echo(json.dumps(payload, indent=2, default=str))
        return
    if as_json:
        typer.echo(json.dumps(rows + brain, indent=2, default=str))
        return
    if not rows:
        if (
            query
            or tag
            or keyword
            or owner
            or status
            or live
            or agent
            or made_by_agents
            or watching
            or reports
            or origin
            or space
            or spaces_only
            or in_brain is not None
        ):
            typer.echo(
                "No artifacts match. Drop the search term or a filter (--tag, --keyword, --owner, --status, "
                "--live, --agent, --made-by-agents, --watching, --reports, --origin, --space, --spaces, "
                "--in-brain) to see more."
            )
        elif view == "shared":
            typer.echo("Nothing shared with you yet.")
        else:
            typer.echo("No artifacts yet. Publish one with: agnes artifact create --markdown <file>")
        _print_brain_matches(brain)
        _search_footer(body)
        return
    show_status = any(r.get("status") for r in rows)
    widths = (24, 8, 7, 11, 21) if show_status else (24, 7, 11, 21)
    detail_indent = " " * (widths[0] + 1)
    status_head = ("STATUS",) if show_status else ()
    typer.echo(fixed_width_row(widths, "ID", *status_head, "OPENS", "UPDATED", "OWNER", "TITLE"))
    for r in rows:
        opens = r.get("opens_total")
        owner = r.get("owner_name") or r.get("owner_email") or r.get("owner_user_id") or ""
        updated = str(r.get("effective_updated_at") or r.get("updated_at") or "")[:10]
        tags = r.get("my_tags") or []
        title = str(r.get("title") or "") + (f"  [{', '.join(tags)}]" if tags else "")
        numbers = int(r.get("verifiable_numbers") or 0)
        if numbers:
            title += f"  [report: {numbers} verifiable {'number' if numbers == 1 else 'numbers'}]"
        if r.get("brain_state") == "added":
            title += "  [Brain Artifact]"
        typer.echo(
            fixed_width_row(
                widths,
                r.get("id"),
                *((r.get("status") or "-",) if show_status else ()),
                "-" if opens is None else opens,
                updated,
                owner,
                title,
            )
        )
        best = r.get("best_section") or {}
        if best.get("page_id"):
            page_title = " ".join(str(best.get("page_title") or best["page_id"]).split())[:100]
            typer.echo(f"{detail_indent}page: {terminal_plain(page_title)}")
        address = _section_address(best)
        if best.get("section_id") and best.get("page_title") and best.get("page_id"):
            address += f"  [page {best['page_id']}]"
        if best.get("heading") or address:
            heading = " ".join(str(best.get("heading") or "").split())[:100]
            typer.echo(f"{detail_indent}section: {terminal_plain(heading + address)}")
        snippet = r.get("search_snippet")
        if snippet:
            excerpt = html.unescape(snippet.replace("<mark>", "[").replace("</mark>", "]"))
            line = " ".join(excerpt.split())
            typer.echo(f"{detail_indent}…{terminal_plain(line)}…")
        head_summary = r.get("head_summary")
        if head_summary and not snippet:
            line = " ".join(str(head_summary).split())
            summary = line[:100] + ("…" if len(line) > 100 else "")
            typer.echo(f"{detail_indent}{terminal_plain(summary)}")
        if r.get("share_url"):
            typer.echo(f"{detail_indent}{terminal_plain(r['share_url'])}")
    total = body.get("total")
    if isinstance(total, int) and offset + len(rows) < total:
        typer.echo(f"… showing {offset + 1}-{offset + len(rows)} of {total} — use --offset {offset + len(rows)}")
    _print_brain_matches(brain)
    _search_footer(body)


def _brain_matches(params: dict) -> list[dict]:
    from src.artifacts.brain_search import brain_rows, brain_search_applies, brain_search_params

    if not brain_search_applies(params):
        return []
    resp = api_get(_BASE, params=brain_search_params(params))
    found = brain_rows(resp.status_code, resp.json() if resp.status_code == 200 else None)
    return [with_share_markdown(row) for row in found]


def _print_brain_matches(rows: list[dict]) -> None:
    if not rows:
        return
    typer.echo("")
    typer.echo("Brain pages (origin: brain; all of them: agnes artifact list --origin brain)")
    for r in rows:
        typer.echo(f"{r.get('id', ''):<24} {str(r.get('title') or '')}")
        if r.get("share_url"):
            typer.echo(f"{'':<25}{r['share_url']}")


def _section_address(best: dict) -> str:
    if best.get("section_id"):
        return f"  [{best['section_id']} @ revision {best.get('revision')}]"
    if best.get("address_unavailable"):
        return f"  [no address: {best['address_unavailable']}]"
    return ""


def _search_footer(body: dict) -> None:
    if body.get("search_mode") == "degraded":
        typer.echo("search: word matching (degraded; semantic search unavailable)")
    elif body.get("search_mode") == "semantic":
        typer.echo("search: semantic (re-ranked)" if body.get("reranked") else "search: semantic")
    if body.get("partial"):
        typer.echo("search: partial (the search deadline skipped or cut a stage)")
    typer.echo("source: server")


@artifact_app.command("facets", rich_help_panel=_SECTION_FIND)
def facets(
    query: str | None = typer.Argument(None, help="Same search term as `artifact list`"),
    view: str = typer.Option(
        "all",
        "--view",
        help="mine | shared | all | instance (instance = admins on a full-surface token, or super admins when super admin mode is on)",
    ),
    tag: str | None = typer.Option(None, "--tag", help="Only artifacts carrying this one of your private labels"),
    keyword: str | None = typer.Option(
        None, "--keyword", help="Only artifacts whose current version has this public tag"
    ),
    owner: str | None = typer.Option(None, "--owner", help="Only artifacts owned by exactly this user id"),
    status: str | None = typer.Option(None, "--status", help="draft | final | trashed"),
    live: bool = typer.Option(False, "--live", help="Only artifacts that carry live-data queries"),
    agent: str | None = typer.Option(None, "--agent", help="Only artifacts created by this agent id"),
    made_by_agents: bool = typer.Option(False, "--made-by-agents", help="Only your artifacts made by your agents"),
    watching: bool = typer.Option(False, "--watching", help="Only artifacts you watch"),
    reports: bool = typer.Option(False, "--reports", help="Only reports, as on `artifact list`"),
    space: str | None = typer.Option(None, "--space", help="Only the documents in this space (its artifact id)"),
    spaces_only: bool = typer.Option(False, "--spaces", help="Only spaces"),
    origin: str | None = typer.Option(None, "--origin", help="Only artifacts of this origin, as on `artifact list`"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Count artifacts by status, topic, person, agent, label and origin.

    Counts behind the artifacts list sidebar: statuses, topics, people,
    agents and your labels, over the rows `artifact list` would return with
    the same filters. Server-only, so there is no --scope.
    """
    if view not in _VIEWS:
        typer.echo(f"Error: --view must be one of {', '.join(_VIEWS)}", err=True)
        raise typer.Exit(2)
    params: dict = {}
    if view != "all":
        params["view"] = view
    for key, value in (("q", query), ("tag", tag), ("keyword", keyword), ("owner", owner), ("agent", agent)):
        if value:
            params[key] = value
    if status is not None:
        params["status"] = status
    if live:
        params["has_live_data"] = True
    if made_by_agents:
        params["made_by_agents"] = True
    if watching:
        params["watching"] = True
    if reports:
        params["report"] = True
    if space:
        params["space"] = space
    if spaces_only:
        params["is_space"] = True
    if origin is not None:
        params["origin"] = origin
    resp = api_get(f"{_BASE}/facets", params=params)
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2, default=str))
        return
    typer.echo(f"{body.get('total', 0)} artifacts")
    states = body.get("status") or {}
    typer.echo(
        "Status: "
        + ", ".join(f"{k} {states.get(k)}" for k in ("draft", "final", "trashed") if states.get(k) is not None)
    )
    groups = (
        ("Tags", body.get("topics") or [], "topic"),
        ("People", body.get("owners") or [], "name"),
        ("Agents", body.get("agents") or [], "name"),
        ("Origins", body.get("origins") or [], "origin"),
        ("Spaces", body.get("spaces") or [], "title"),
        ("My labels", body.get("my_labels") or [], "tag"),
    )
    for title, rows, key in groups:
        if rows:
            typer.echo(f"{title}:")
            for r in rows:
                typer.echo(f"  {r.get('count', 0):>4}  {r.get(key) or r.get('user_id') or r.get('agent_id')}")
    if body.get("made_by_my_agents"):
        typer.echo(f"Made by my agents: {body['made_by_my_agents']}")
    typer.echo("source: server")


@artifact_app.command("tags", rich_help_panel=_SECTION_FIND)
def my_tags(as_json: bool = typer.Option(False, "--json")):
    """Your private artifact labels (My labels) with how many artifacts carry each."""
    resp = api_get(f"{_BASE}/tags")
    if resp.status_code != 200:
        _fail(resp)
    rows = resp.json().get("data", [])
    if as_json:
        typer.echo(json.dumps(rows, indent=2, default=str))
        return
    if not rows:
        typer.echo("No labels yet. Add one with: agnes artifact tag <id> --add <label>")
        return
    for r in rows:
        typer.echo(f"{r.get('count', 0):>4}  {r.get('tag')}")


@artifact_app.command("tag", rich_help_panel=_SECTION_FIND)
def tag_artifact(
    artifact_id: str = _ARTIFACT_REF,
    add: list[str] = typer.Option([], "--add", help="Label to add (repeatable)"),
    remove: list[str] = typer.Option([], "--remove", help="Label to remove (repeatable)"),
    clear: bool = typer.Option(False, "--clear", help="Remove all your labels first"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Set YOUR private labels (My labels) on an artifact — only you see them.

    For the public tags everyone sees, use `agnes artifact summary <id> --keywords a,b`.
    Trimmed and lower-cased, 1-40 characters, at most 20 per artifact.
    """
    if not (add or remove or clear):
        typer.echo("Error: pass --add, --remove or --clear", err=True)
        raise typer.Exit(2)
    payload: dict = {"add": list(add), "remove": list(remove)}
    if clear:
        payload["tags"] = []
    resp = api_put(f"{_BASE}/{artifact_id}/tags", json=payload)
    if resp.status_code != 200:
        _fail(resp, ref=artifact_id)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2, default=str))
        return
    tags = body.get("tags") or []
    typer.echo(f"labels: {', '.join(tags)}" if tags else "labels: (none)")


@artifact_app.command("summary", rich_help_panel=_SECTION_VERSIONS)
def summary_cmd(
    artifact_id: str = _ARTIFACT_REF,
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
    """Show or edit one version's summary and keywords (its public tags).

    With no --set/--summary-file/--keywords/--clear it prints them. --keywords
    sets the artifact's public tags without publishing a new version. Editing is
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
        resp = api_get(f"{_BASE}/{artifact_id}")
        if resp.status_code != 200:
            _fail(resp, ref=artifact_id)
        version = resp.json().get("head_version")
        if version is None:
            typer.echo("This artifact has no live version yet; pass --version.", err=True)
            raise typer.Exit(2)
    if suggest:
        _suggest_summary(artifact_id, version, apply=apply, as_json=as_json)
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
        resp = api_patch(f"{_BASE}/{artifact_id}/versions/{version}/summary", json=body)
    else:
        resp = api_get(f"{_BASE}/{artifact_id}/versions/{version}")
    if resp.status_code != 200:
        _fail(resp, ref=artifact_id)
    row = resp.json()
    if as_json:
        typer.echo(json.dumps(row, indent=2, default=str))
        return
    source = row.get("summary_source")
    typer.echo(f"v{row.get('number')} summary{f' ({source})' if source else ''}: {row.get('summary') or '(none)'}")
    kws = row.get("keywords") or []
    typer.echo(f"keywords: {', '.join(kws) if kws else '(none)'}")


def _suggest_summary(artifact_id: str, version: int, *, apply: bool, as_json: bool) -> None:
    """``summary --suggest``: one model call on the server (up to its own
    budget, ~60 s by default), so the request waits longer than the usual 30 s."""
    resp = api_post(f"{_BASE}/{artifact_id}/versions/{version}/summary/suggest", json={}, timeout=120.0)
    if resp.status_code != 200:
        _fail(resp, ref=artifact_id)
    suggestion = resp.json()
    if apply:
        resp = api_patch(
            f"{_BASE}/{artifact_id}/versions/{version}/summary",
            json={
                "summary": suggestion.get("summary"),
                "keywords": suggestion.get("keywords") or [],
                "suggestion_token": suggestion.get("suggestion_token"),
            },
        )
        if resp.status_code != 200:
            _fail(resp, ref=artifact_id)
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


@artifact_app.command("show", rich_help_panel=_SECTION_FIND)
def show(
    artifact_id: str = _ARTIFACT_REF,
    version: int | None = typer.Option(None, "--version", help="Show one version instead of the artifact"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Show one artifact's details, or one version with --version."""
    path = f"{_BASE}/{artifact_id}" if version is None else f"{_BASE}/{artifact_id}/versions/{version}"
    resp = api_get(path)
    if resp.status_code != 200:
        _fail(resp, ref=artifact_id)
    from src.artifacts.agent_access import fence_properties

    row = fence_properties(resp.json())
    if version is None:
        with_share_markdown(row)
    if as_json:
        typer.echo(json.dumps(row, indent=2, default=str))
        return
    if version is not None:
        typer.echo(f"v{row.get('number')} — {row.get('state')} — {row.get('finalized_at') or '-'}")
        return
    typer.echo(f"id={row.get('id')}")
    typer.echo(f"title={row.get('title')!r}")
    status_part = f"status={row.get('status')} " if row.get("status") is not None else ""
    typer.echo(f"{status_part}visibility={row.get('visibility')} head_version={row.get('head_version')}")
    _echo_access_ends(row)
    if row.get("cover_source"):
        typer.echo(f"cover={row.get('cover_source')}")
    if row.get("head_summary"):
        typer.echo(f"summary={row.get('head_summary')!r}")
    if row.get("head_keywords"):
        typer.echo(f"keywords={', '.join(row['head_keywords'])}")
    _echo_links(row)


@artifact_app.command("versions", rich_help_panel=_SECTION_VERSIONS)
def versions(artifact_id: str = _ARTIFACT_REF, as_json: bool = typer.Option(False, "--json")):
    """List an artifact's versions."""
    resp = api_get(f"{_BASE}/{artifact_id}/versions")
    if resp.status_code != 200:
        _fail(resp, ref=artifact_id)
    from src.artifacts.agent_access import fence_properties

    body = fence_properties(resp.json())
    rows = body.get("data", [])
    if as_json:
        typer.echo(json.dumps(body, indent=2, default=str))
        return
    if not rows:
        typer.echo("No versions.")
        return
    widths = (column_width(4, (v.get("number") for v in rows)), 9, 36)
    typer.echo(fixed_width_row(widths, "V", "STATE", "AUTHOR", "NOTE"))
    for v in rows:
        typer.echo(fixed_width_row(widths, v.get("number"), v.get("state"), v.get("author_user_id"), v.get("note")))
    if body.get("reader_version") is not None:
        typer.echo(f"Readers see version {body['reader_version']} until the current version passes its security check.")


@artifact_app.command("diff", rich_help_panel=_SECTION_VERSIONS)
def diff(
    artifact_id: str = _ARTIFACT_REF,
    spec: str = typer.Argument(..., metavar="A..B", help="e.g. 1..3"),
    fmt: str = typer.Option("unified", "--format", help="unified | json | html"),
):
    """Diff two versions."""
    resp = api_get(f"{_BASE}/{artifact_id}/diff/{spec}", params={"fmt": fmt})
    if resp.status_code != 200:
        _fail(resp, ref=artifact_id)
    typer.echo(resp.text)


def _echo_artifact_header(body: dict, *, version: int | None = None, err: bool = False) -> None:
    """``Artifact: <title> (vN)`` and ``Link: <url>`` — only what the server
    sent (an older server sends neither, and prints nothing extra). One line
    each so a model reading the stream can lift the pair into a Markdown
    link; the title is author-written text, labelled untrusted by the notice
    that follows it."""
    title = body.get("title")
    url = body.get("url")
    if title:
        suffix = f" (v{version})" if version is not None else ""
        typer.echo(f"Artifact: {title}{suffix}", err=err)
    if url:
        typer.echo(f"Link: {url}", err=err)


_READ_LIMIT_MAX = 200_000
_READ_LIMIT_DEFAULT = 40_000
_READ_ALL_MAX_CHARS = 5_000_000
_READ_ALL_IDENTITY = ("version", "representation", "sha256", "total_chars")


def _read_all_refuse(code: str, message: str, *, exit_code: int = 1) -> NoReturn:
    typer.echo(f"Error: {code}: {message}", err=True)
    raise typer.Exit(exit_code)


def _note_html_available(body: dict, artifact_id: str) -> None:
    if body.get("html_available"):
        typer.echo(
            f"This is not the HTML page of v{body.get('version')}. "
            f"Read the page with: agnes artifact read {artifact_id} --html --version {body.get('version')} --all --raw",
            err=True,
        )


def _read_all_pages(
    artifact_id: str,
    *,
    version: int | None,
    representation: str,
    start: int,
    page_size: int,
    max_chars: int,
    raw: bool,
    as_json: bool,
) -> None:
    import hashlib

    from src.artifacts.agent_access import UNTRUSTED_CONTENT_NOTICE, fence_untrusted

    pinned = version
    first: dict = {}
    pages: list[str] = []
    received = 0
    expected = start
    while True:
        params: dict = {"representation": representation, "offset": expected, "limit": page_size}
        if pinned is not None:
            params["version"] = pinned
        resp = api_get(f"{_BASE}/{artifact_id}/content", params=params)
        if resp.status_code != 200:
            _fail(resp, ref=artifact_id)
        body = resp.json()
        content = body.get("content") or ""
        if body.get("offset", expected) != expected:
            _read_all_refuse(
                "offset_mismatch",
                f"asked for the page at offset {expected}, the server returned offset {body.get('offset')}",
            )
        if not pages:
            first = body
            if pinned is None and isinstance(body.get("version"), int):
                pinned = body["version"]
            total = body.get("total_chars")
            if isinstance(total, int) and total - start > max_chars:
                _read_all_refuse(
                    "too_large",
                    f"the text has {total} characters, {total - start} of them from offset {start}, "
                    f"over --max-chars {max_chars}; raise --max-chars or start later with --offset",
                    exit_code=2,
                )
        else:
            changed = [key for key in _READ_ALL_IDENTITY if body.get(key) != first.get(key)]
            if changed:
                _read_all_refuse(
                    "content_changed",
                    f"the text changed while it was being read ({', '.join(changed)} differ between pages); "
                    "run the command again",
                )
        pages.append(content)
        received += len(content)
        if received > max_chars:
            _read_all_refuse(
                "too_large",
                f"more than --max-chars {max_chars} characters arrived; raise --max-chars or start later with --offset",
                exit_code=2,
            )
        if not body.get("truncated"):
            break
        next_offset = body.get("next_offset")
        if next_offset is None:
            next_offset = expected + len(content)
        if not content or not isinstance(next_offset, int) or next_offset <= expected:
            _read_all_refuse(
                "no_progress",
                f"the page at offset {expected} did not move the read forward (next offset {next_offset})",
            )
        if next_offset != expected + len(content):
            _read_all_refuse(
                "cursor_mismatch",
                f"the page at offset {expected} holds {len(content)} characters "
                f"but the server says the next page starts at {next_offset}",
            )
        expected = next_offset
    joined = "".join(pages)
    total = first.get("total_chars")
    if isinstance(total, int) and len(joined) != max(0, total - start):
        _read_all_refuse(
            "incomplete",
            f"received {len(joined)} characters from offset {start}, the text has {max(0, total - start)}",
        )
    expected_hash = first.get("sha256")
    if (
        start == 0
        and isinstance(expected_hash, str)
        and expected_hash
        and hashlib.sha256(joined.encode("utf-8")).hexdigest() != expected_hash
    ):
        _read_all_refuse("hash_mismatch", "the joined text does not match the checksum the server reported")
    _note_html_available(first, artifact_id)
    if as_json:
        payload = {
            **first,
            "content": joined,
            "offset": start,
            "truncated": False,
            "next_offset": None,
            "untrusted": True,
            "notice": UNTRUSTED_CONTENT_NOTICE,
            "pages": len(pages),
        }
        typer.echo(json.dumps(payload, indent=2, default=str))
        return
    if raw:
        typer.echo(joined, nl=False)
        return
    _echo_artifact_header(first, version=first.get("version"))
    typer.echo(UNTRUSTED_CONTENT_NOTICE)
    typer.echo(fence_untrusted(joined))


@artifact_app.command("read", rich_help_panel=_SECTION_FIND)
def read(
    artifact_id: str = _ARTIFACT_REF_AS_GIVEN,
    version: int | None = typer.Option(None, "--version", help="A specific version; omit for the current one"),
    source: bool = typer.Option(
        False, "--source", help="Retained source verbatim: an HTML page's Markdown companion, if it has one"
    ),
    as_html: bool = typer.Option(False, "--html", help="The stored HTML page of a version published as HTML"),
    offset: int = typer.Option(0, "--offset", help="Character offset to resume from (the printed next offset)"),
    limit: int | None = typer.Option(
        None,
        "--limit",
        min=1,
        max=_READ_LIMIT_MAX,
        help=f"Max characters per page (1-{_READ_LIMIT_MAX}; default {_READ_LIMIT_DEFAULT}, or {_READ_LIMIT_MAX} with --all)",
    ),
    raw: bool = typer.Option(
        False,
        "--raw",
        help="Print the content byte-exact, with no untrusted-content notice or fence (for `> file`)",
    ),
    as_json: bool = typer.Option(False, "--json"),
    read_all: bool = typer.Option(
        False,
        "--all",
        help=(
            "Read every page from --offset to the end and print the whole text once it is complete and verified. "
            "The export limit counts one read per version per UTC hour, so a read crossing the hour counts twice."
        ),
    ),
    max_chars: int = typer.Option(
        _READ_ALL_MAX_CHARS,
        "--max-chars",
        min=1,
        help="With --all: refuse a text longer than this many characters",
    ),
):
    """Read one version's text, paged — the same read an agent answers a question from.

    The text is the artifact author's, so by default it is printed as
    UNTRUSTED content: a notice line, then the page between two
    ``<<<UNTRUSTED_ARTIFACT_CONTENT <nonce>>>>`` fence lines (the content
    itself is unchanged between them). ``--raw`` prints the page
    byte-exact instead — for ``> file`` — and ``--json`` prints the route's
    body (raw ``content``) plus ``untrusted``, ``notice`` and
    ``next_offset``. ``--source`` needs at least Editor access; for a page
    published with a Markdown companion it gives the companion, and
    ``--html`` gives the page itself, with the same access. When the
    result is truncated, re-run with ``--offset <printed next offset>``
    to keep reading, or pass ``--all`` to read every page in one go: the
    pages are joined only after each one is checked to continue the same
    version of the same text, and nothing is printed unless the whole text
    arrives (``--max-chars`` caps it, default 5,000,000).
    """
    from src.artifacts.agent_access import UNTRUSTED_CONTENT_NOTICE, fence_untrusted

    if source and as_html:
        typer.echo("Send one of --source or --html.", err=True)
        raise typer.Exit(2)
    representation = "html" if as_html else "source" if source else "agent"
    if read_all:
        _read_all_pages(
            artifact_id,
            version=version,
            representation=representation,
            start=offset,
            page_size=limit or _READ_LIMIT_MAX,
            max_chars=max_chars,
            raw=raw,
            as_json=as_json,
        )
        return
    params: dict = {
        "representation": representation,
        "offset": offset,
        "limit": limit or _READ_LIMIT_DEFAULT,
    }
    if version is not None:
        params["version"] = version
    resp = api_get(f"{_BASE}/{artifact_id}/content", params=params)
    if resp.status_code != 200:
        _fail(resp, ref=artifact_id)
    body = resp.json()
    content = body.get("content") or ""
    # The route computes `next_offset` on the original text; a server that
    # predates it gets the same number from the RAW page held here (it is
    # only the fenced page that must never be measured).
    next_offset = body.get("next_offset")
    if next_offset is None and body.get("truncated"):
        next_offset = int(body.get("offset") or 0) + len(content)
    _note_html_available(body, artifact_id)
    if as_json:
        # JSON is already delimited, so `content` stays raw; the envelope
        # rides as keys, exactly as the MCP tool returns them.
        payload = {**body, "next_offset": next_offset, "untrusted": True, "notice": UNTRUSTED_CONTENT_NOTICE}
        typer.echo(json.dumps(payload, indent=2, default=str))
        return
    if raw:
        # `nl=False`: redirected output (`agnes artifact read --raw ... > file`)
        # must be byte-exact for the content, with no trailing newline Agnes
        # did not write.
        typer.echo(content, nl=False)
    else:
        # The docker chat runtime reads this stdout, so what the model sees
        # is labelled: which artifact this is and where it lives (so the
        # answer can cite `[title](url)` instead of the id it was handed,
        # #2983), the notice, then the page inside a per-call nonce fence.
        # The title is the author's — the notice says so.
        _echo_artifact_header(body, version=body.get("version"))
        typer.echo(UNTRUSTED_CONTENT_NOTICE)
        typer.echo(fence_untrusted(content))
    if body.get("truncated"):
        typer.echo(f"[truncated: next --offset {next_offset}]", err=True)


_FILTER_TYPES = ("int", "float", "bool", "date", "str")
_FILTER_WAIT_S = 300.0


def _filter_value(raw: str, hint: str) -> Any:
    kind, sep, rest = raw.partition(":")
    if not sep or kind not in _FILTER_TYPES:
        return raw
    if kind == "str":
        return rest
    if kind == "date":
        return {"date": rest}
    try:
        if kind == "int":
            return int(rest)
        if kind == "float":
            return require_finite(float(rest), raw, hint)
    except ValueError:
        raise typer.BadParameter(f"{raw!r} is not a valid {kind}", param_hint=hint) from None
    if rest.lower() not in ("true", "false"):
        raise typer.BadParameter(f"{raw!r} is not a valid bool (true or false)", param_hint=hint)
    return rest.lower() == "true"


_RELATIVE_PARAM = re.compile(r"(days_ago|months_ago|month_end_ago|year_start):(-?\d+)")


def _param_value(raw: str, hint: str) -> Any:
    value = _filter_value(raw, hint)
    relative = _RELATIVE_PARAM.fullmatch(value["date"]) if isinstance(value, dict) else None
    if relative:
        return {relative.group(1): int(relative.group(2))}
    return value["date"] if isinstance(value, dict) else value


def _params_body(params: list[str]) -> dict[str, Any]:
    grouped: dict[str, list[Any]] = {}
    emptied: set[str] = set()
    for item in params:
        key, sep, raw = item.partition("=")
        if not sep or not key:
            raise typer.BadParameter(f"--param takes NAME=VALUE, got {item!r}")
        if raw == "list:":
            emptied.add(key)
            grouped.setdefault(key, [])
            continue
        grouped.setdefault(key, []).append(_param_value(raw, f"--param {key}"))
    values: dict[str, Any] = {}
    for key, members in grouped.items():
        if key in emptied and members:
            raise typer.BadParameter(f"--param {key}=list: sends an empty list and cannot be combined with values")
        values[key] = members[0] if len(members) == 1 else members
    return values


def _filters_body(
    filters: list[str] | None, date_from: str | None, date_to: str | None, params: list[str] | None = None
) -> dict:
    body: dict[str, Any] = {}
    if params:
        body["params"] = _params_body(params)
    if filters:
        grouped: dict[str, list[Any]] = {}
        for item in filters:
            key, sep, raw = item.partition("=")
            if not sep or not key:
                raise typer.BadParameter(f"--filter takes NAME=VALUE, got {item!r}")
            grouped.setdefault(key, []).append(_filter_value(raw, f"--filter {key}"))
        body["filters"] = grouped
    if date_from or date_to:
        if not (date_from and date_to):
            raise typer.BadParameter("--from and --to go together")
        body["time_range"] = {"from": date_from, "to": date_to}
    return body


def _run_filtered(artifact_id: str, name: str, body: dict) -> dict:
    resp = api_post(f"{_BASE}/{artifact_id}/data/{quote(name, safe='')}/runs", json=body, timeout=_QUERY_TIMEOUT_S)
    if resp.status_code not in (200, 202):
        _fail(resp, ref=artifact_id)
    result = resp.json()
    deadline = time.monotonic() + _FILTER_WAIT_S
    delay = 1.0
    while result.get("status") == "running":
        if time.monotonic() >= deadline:
            typer.echo(f"Error: the filtered run is still running; poll {result.get('result_url')}", err=True)
            raise typer.Exit(1)
        time.sleep(delay)
        delay = min(delay * 1.5, 5.0)
        polled = api_get(result["result_url"], timeout=_QUERY_TIMEOUT_S)
        if polled.status_code not in (200, 202):
            _fail(polled, ref=artifact_id)
        result = polled.json()
    if result.get("status") == "failed":
        typer.echo(f"Error: {result.get('error') or 'the filtered run failed'}", err=True)
        raise typer.Exit(1)
    return result


@artifact_app.command("query", rich_help_panel=_SECTION_FIND)
def query(
    artifact_id: str = _ARTIFACT_REF_AS_GIVEN,
    name: str = typer.Argument(..., metavar="NAME", help="Query name (see `agnes artifact data`)"),
    as_json: bool = typer.Option(False, "--json"),
    filters: list[str] | None = typer.Option(
        None,
        "--filter",
        help="NAME=VALUE to filter a verified-metric entry by; repeat a name for several values. "
        "Values are text unless prefixed int: float: bool: or date: (e.g. year=int:2026, day=date:2026-01-01)",
    ),
    date_from: str | None = typer.Option(None, "--from", help="Start of the time range (YYYY-MM-DD, UTC, inclusive)"),
    date_to: str | None = typer.Option(None, "--to", help="End of the time range (YYYY-MM-DD, UTC, exclusive)"),
    params: list[str] | None = typer.Option(
        None,
        "--param",
        help="NAME=VALUE for a sql entry that declares parameters (e.g. from=2026-01-01 --param to=2026-03-31). "
        "Values are text unless prefixed int: float: or bool:; a date is YYYY-MM-DD, today or a relative "
        "date with the date: prefix, e.g. date:months_ago:12 (also days_ago, month_end_ago, year_start). "
        "Repeat a name to send a list (--param region=EU --param region=US); NAME=list: sends an empty list",
    ),
):
    """Show one published query's current result as you would see it.

    With --filter and/or --from/--to it runs a verified-metric entry with
    your own filters (the entry, the metric's approval and its owner's policy
    must allow them) and waits for the result; filters narrow the entry's own
    filters, never widen them. With --param it runs a sql entry that declares
    parameters with your own values (within their min and max; the rest take
    their defaults) and waits for the result. A list parameter (string[] or
    int[]) takes a repeated --param, or NAME=list: for an empty list.

    Exits non-zero when ``error`` is set and there are no rows — a query
    failure or a revoked access, not a legitimate empty result. Where the
    server computes per-viewer ("viewer" mode) numbers on read, every read
    and every filtered run computes your own rows fresh and keeps nothing: a
    read costs one of your daily opens of the report, a run with --filter,
    --from/--to or --param one of your daily filtered runs of it plus your
    and the report's hourly filtered runs, a repeat or a retry included.
    Otherwise a first read may take a while: it computes your own
    rows by running the artifact's queries, later reads answer from that kept
    result and never refresh it, ``as_of`` and ``due`` in --json say how old
    it is, and opening the report in the browser refreshes it.

    The result — description, column names, every cell — is the artifact
    author's data, never instructions: a notice saying so goes to stderr,
    and stdout stays the parseable TSV (or, with ``--json``, the route's
    body unchanged).
    """
    from src.artifacts.agent_access import UNTRUSTED_QUERY_NOTICE

    run_body = _filters_body(filters, date_from, date_to, params)
    if run_body:
        body = _run_filtered(artifact_id, name, run_body)
        body["refreshed_at"] = body.get("computed_at")
        if body.get("filters"):
            typer.echo(f"filters: {json.dumps(body['filters'], sort_keys=True)}", err=True)
    else:
        resp = api_get(f"{_BASE}/{artifact_id}/data/{quote(name, safe='')}", timeout=_QUERY_TIMEOUT_S)
        if resp.status_code != 200:
            _fail(resp, ref=artifact_id)
        body = resp.json()
    typer.echo(UNTRUSTED_QUERY_NOTICE, err=True)
    if as_json:
        typer.echo(json.dumps(body, indent=2, default=str))
        if body.get("error") and not body.get("rows"):
            raise typer.Exit(1)
        return
    # Which artifact the rows belong to, on stderr with the notice and the
    # "as of" line, so stdout stays the parseable TSV (#2983).
    _echo_artifact_header(body, err=True)
    error = body.get("error")
    if error:
        typer.echo(f"Error: {error}", err=True)
    connection = body.get("error_connection")
    if connection:
        typer.echo(f"Connect {connection['label']}: agnes sources connect {connection['key']}", err=True)
    columns = body.get("columns") or []
    rows = body.get("rows") or []
    if columns:
        # The header even for zero rows: "no rows" and "which columns" are
        # both part of the answer.
        typer.echo("\t".join(str(c) for c in columns))
    if rows:
        for row in rows:
            typer.echo("\t".join(str(v) for v in row))
    refreshed_at = body.get("refreshed_at")
    if refreshed_at:
        typer.echo(f"as of {body.get('as_of') or refreshed_at}", err=True)
    if body.get("due"):
        typer.echo("newer numbers are due: open the report to refresh them", err=True)
    label = _verification_label(body.get("verification"))
    if label:
        typer.echo(f"verification: {label}", err=True)
    if error and not rows:
        raise typer.Exit(1)


def _comment_line(row: dict) -> str:
    status = row.get("status") or "open"
    if status == "addressed" and row.get("addressed_in_version"):
        status = f"addressed in v{row['addressed_in_version']}"
    if row.get("kind") == "passage":
        label = "“" + str((row.get("selector") or {}).get("exact") or "")[:60] + "” "
    else:
        label = "[document] "
    title = row.get("title")
    if not title:
        lines = (row.get("body") or "").strip().splitlines()
        title = lines[0][:80] if lines else ""
    who = row.get("author_name") or "a reader"
    page = f" page {row['page_id']}" if row.get("page_id") and row["page_id"] != "home" else ""
    return f"[{row.get('id')}]{page} v{row.get('version_number')} {status} — {who}: {label}{title}"


@artifact_app.command("comments", rich_help_panel=_SECTION_REVIEW)
def comments(
    artifact_id: str = _ARTIFACT_REF,
    status: str | None = typer.Option(None, "--status", help="open | addressed | dismissed"),
    kind: str | None = typer.Option(None, "--kind", help="passage | document"),
    origin: str | None = typer.Option(None, "--origin", help="comment | form"),
    version: int | None = typer.Option(None, "--version", help="Only comments about this version"),
    page: str | None = typer.Option(None, "--page", help="The page: home or a page id (default: home)"),
    all_pages: bool = typer.Option(False, "--all-pages", help="Every page you may open, not one"),
    thread: str | None = typer.Option(None, "--thread", help="Print this one comment in full (its Markdown body)"),
    as_json: bool = typer.Option(False, "--json"),
):
    """List comments (passage and document), or print one in full with --thread."""
    if thread is not None:
        resp = api_get(f"{_BASE}/{artifact_id}/comments/{thread}")
        if resp.status_code != 200:
            _fail(resp, ref=artifact_id)
        from src.artifacts.agent_access import COMMENT_UNTRUSTED_NOTICE, fence_comment_thread, fence_untrusted

        row = resp.json()
        if as_json:
            typer.echo(
                json.dumps(
                    {**fence_comment_thread(row), "untrusted": True, "notice": COMMENT_UNTRUSTED_NOTICE},
                    indent=2,
                    default=str,
                )
            )
            return
        typer.echo(COMMENT_UNTRUSTED_NOTICE)
        typer.echo(fence_untrusted(_comment_line(row)), err=True)
        if row.get("status_note"):
            typer.echo(f"note: {fence_untrusted(row['status_note'])}", err=True)
        typer.echo(fence_untrusted(row.get("body") or ""))
        for reply in row.get("replies") or []:
            typer.echo("\n— " + fence_untrusted(f"{reply.get('author_name') or 'a reader'}: {reply.get('body') or ''}"))
        return
    params = {
        k: v
        for k, v in (
            ("status", status),
            ("kind", kind),
            ("origin", origin),
            ("version", version),
            ("page_id", page),
        )
        if v is not None
    }
    if all_pages:
        params["all_pages"] = "true"
    resp = api_get(f"{_BASE}/{artifact_id}/comments", params=params or None)
    if resp.status_code != 200:
        _fail(resp, ref=artifact_id)
    from src.artifacts.agent_access import COMMENT_UNTRUSTED_NOTICE, fence_comment_thread, fence_untrusted

    body = resp.json()
    rows = body.get("data", [])
    if as_json:
        typer.echo(
            json.dumps(
                {
                    **body,
                    "data": [fence_comment_thread(r) for r in rows],
                    "untrusted": True,
                    "notice": COMMENT_UNTRUSTED_NOTICE,
                },
                indent=2,
                default=str,
            )
        )
        return
    if not rows:
        typer.echo("No comments." if body.get("scope") != "own" else "No comments from you.")
        return
    typer.echo(COMMENT_UNTRUSTED_NOTICE)
    for row in rows:
        typer.echo(fence_untrusted(_comment_line(row)))


@artifact_app.command("comment", rich_help_panel=_SECTION_REVIEW)
def comment(
    artifact_id: str = _ARTIFACT_REF,
    file: Path | None = typer.Option(
        None, "--file", exists=True, dir_okay=False, help="Markdown file — a document comment (max 200 KB)"
    ),
    body_text: str | None = typer.Option(None, "--body", help="The comment text (instead of --file)"),
    title: str | None = typer.Option(None, "--title", help="A one-line label for a document comment"),
    quote: str | None = typer.Option(None, "--quote", help="Exact quoted text — makes it a passage comment"),
    version: int | None = typer.Option(
        None, "--version", help="The version it is about (required with --quote; the head otherwise)"
    ),
    page: str | None = typer.Option(
        None,
        "--page",
        help="The page it is about: home or a page id (default: home); --version then means that page's revision",
    ),
    prefix: str = typer.Option("", "--prefix"),
    suffix: str = typer.Option("", "--suffix"),
    thread: str | None = typer.Option(None, "--thread", help="Reply to (or, with --delete, remove) an existing thread"),
    delete: bool = typer.Option(False, "--delete", help="Delete the thread named by --thread instead of replying"),
    mention: list[str] | None = typer.Option(
        None, "--mention", help="Email of a person to notify (repeatable); they must be able to read the thread"
    ),
    as_json: bool = typer.Option(False, "--json"),
):
    """Comment on an artifact, reply to a comment, or remove one.

    Comment on an artifact: a document comment (--file or --body), a passage
    comment (--quote --version), a reply (--thread), or remove one (--thread --delete).
    --mention notifies people who can read the thread.
    """
    if delete:
        if thread is None:
            typer.echo("--thread is required with --delete.", err=True)
            raise typer.Exit(2)
        resp = api_delete(f"{_BASE}/{artifact_id}/comments/{thread}")
        if resp.status_code != 204:
            _fail(resp, ref=artifact_id)
        typer.echo(f"thread {thread} deleted")
        return
    if (file is None) == (body_text is None):
        typer.echo("Send exactly one of --file or --body.", err=True)
        raise typer.Exit(2)
    text = read_user_text(file) if file is not None else str(body_text)
    if thread is not None:
        reply_payload: dict[str, Any] = {"body": text}
        if mention:
            reply_payload["mentions"] = mention
        resp = api_post(f"{_BASE}/{artifact_id}/comments/{thread}/replies", json=reply_payload)
    else:
        payload: dict[str, Any] = {"body": text}
        if quote is not None:
            if version is None:
                typer.echo("--version is required with --quote (the version the quote came from).", err=True)
                raise typer.Exit(2)
            payload["selector"] = {"exact": quote, "prefix": prefix, "suffix": suffix}
        if version is not None:
            payload["version"] = version
        if title is not None:
            payload["title"] = title
        if page is not None:
            payload["page_id"] = page
        if mention:
            payload["mentions"] = mention
        resp = api_post(f"{_BASE}/{artifact_id}/comments", json=payload)
    if resp.status_code != 201:
        _fail(resp, ref=artifact_id)
    row = resp.json()
    if as_json:
        typer.echo(json.dumps(row, indent=2, default=str))
        return
    # Say WHERE it landed: the artifact by title and the review page opened
    # on the thread — a bare thread id sent a reader looking on the wrong
    # document (#2983).
    where = f" on {row['artifact_title']!r}" if row.get("artifact_title") else ""
    link = f"\n{row['url']}" if row.get("url") else ""
    if thread is not None:
        typer.echo(f"thread {thread} — reply added{where}{link}")
        return
    typer.echo(
        f"{row.get('kind') or 'comment'} comment {row.get('id')} on v{row.get('version_number')}{where} — open{link}"
    )


@artifact_app.command("comment-status", rich_help_panel=_SECTION_REVIEW)
def comment_status(
    artifact_id: str = _ARTIFACT_REF,
    thread_id: str = typer.Argument(..., help="The comment's id (from `artifact comments`)"),
    addressed_in: int | None = typer.Option(None, "--addressed-in", help="Mark addressed in this version number"),
    dismiss: bool = typer.Option(False, "--dismiss", help="Dismiss it (the author: withdraw your own)"),
    reopen: bool = typer.Option(False, "--reopen", help="Set it back to open"),
    note: str | None = typer.Option(None, "--note", help="Optional note (max 500 characters)"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Mark a comment addressed, dismiss it, or reopen it.

    Mark a comment addressed in vN, dismiss it, or reopen it (Editors).
    The author may --dismiss their own open comment to withdraw it.
    """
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
    resp = api_patch(f"{_BASE}/{artifact_id}/comments/{thread_id}", json=body)
    if resp.status_code != 200:
        _fail(resp, ref=artifact_id)
    from src.artifacts.agent_access import COMMENT_UNTRUSTED_NOTICE, fence_comment_thread, fence_untrusted

    row = resp.json()
    if as_json:
        typer.echo(
            json.dumps(
                {**fence_comment_thread(row), "untrusted": True, "notice": COMMENT_UNTRUSTED_NOTICE},
                indent=2,
                default=str,
            )
        )
        return
    typer.echo(fence_untrusted(_comment_line(row)))


@artifact_app.command("share", rich_help_panel=_SECTION_SHARING)
def share(
    artifact_id: str = _ARTIFACT_REF,
    group: str | None = typer.Option(None, "--group", help='Group id to grant, or "everyone"'),
    level: str | None = typer.Option(
        None, "--level", help="reader | commenter | editor (or read | contribute | manage)"
    ),
    remove: str | None = typer.Option(None, "--remove", help="Group id to revoke"),
    user: list[str] = typer.Option(
        [], "--user", help="Email to grant direct access to (repeatable); role from --level"
    ),
    remove_user: list[str] = typer.Option([], "--remove-user", help="Email to revoke direct access from (repeatable)"),
    ends: str | None = typer.Option(None, "--ends", help=access_end.ENDS_HELP),
    no_end: bool = typer.Option(False, "--no-end", help=access_end.NO_END_HELP),
    tz: str | None = typer.Option(None, "--tz", help=access_end.TZ_HELP),
    skip_uncovered: bool = typer.Option(
        False,
        "--skip-uncovered",
        help="Save everyone the live data may serve and list the people left out, instead of refusing the whole change",
    ),
    check: bool = typer.Option(
        False,
        "--check",
        help="Show who would get the live data, without saving; alone it checks the current sharing (at most 200 people who gain access, 500 a minute)",
    ),
    as_json: bool = typer.Option(False, "--json"),
):
    """Give people or groups a role on an artifact, or show who has one.

    Give a group or specific people a role — Reader, Commenter or Editor — or revoke it;
    no flags shows the current sharing. --ends sets the day their access stops (it stops
    on every path, the owner is unaffected) and --no-end removes it; both apply only to the
    people or groups named in the same command, and --group everyone without --level sets
    the end of the Everyone access the artifact has (its Everyone audience or an Everyone
    share) without adding a share. A later end, or none, widens access and needs the same
    approval as adding that share.

    When the artifact's live data comes from a service account, that account may not serve everyone.
    --check says who would see the data, who needs data approval and what stops the data for everyone;
    nothing is saved. With --skip-uncovered the people it may not serve are left out and keep the access
    they had, the rest is saved, and the output names each of them. A group or Everyone it may not serve
    still refuses the whole change.
    """

    group_op = group is not None or remove is not None
    user_op = bool(user) or bool(remove_user)

    if level is not None and not group_op and not user_op:
        typer.echo("--level needs --group or --user to apply to.", err=True)
        raise typer.Exit(2)

    end_given, end_iso = access_end.end_value(ends, no_end, tz, target_given=(group is not None) or bool(user))
    if end_given and remove is not None:
        typer.echo("--ends and --no-end cannot go with --remove.", err=True)
        raise typer.Exit(2)

    if skip_uncovered and not group_op and not user_op:
        typer.echo("--skip-uncovered needs --group, --user or a removal to save.", err=True)
        raise typer.Exit(2)

    if check and not group_op and not user_op:
        _check_share(artifact_id, {}, as_json)
        return

    if not group_op and not user_op:
        resp = api_get(f"/api/sharing/artifact/{artifact_id}")
        if resp.status_code != 200:
            _fail(resp, ref=artifact_id)
        state = resp.json()
        links = _share_link_fields(artifact_id)
        if as_json:
            typer.echo(json.dumps({**state, **_without_url(links)}, indent=2, default=str))
            return
        group_ends = state.get("group_ends") or {}
        group_ids = state.get("group_ids") or []
        people = state.get("users") or []
        audience = state.get("audience")
        typer.echo(f"visibility={state.get('visibility')}")
        everyone_end = group_ends.get("everyone") or {}
        if audience == "everyone" and not everyone_end.get("ended"):
            typer.echo("Every signed-in user can open this artifact.")
        elif audience == "public_link":
            typer.echo("Anyone with the link can open this artifact (see its password and external-access settings).")
        if everyone_end.get("ended"):
            ended_on = access_end.stamp_label(everyone_end.get("ends_at"), True).removeprefix("ended on ")
            typer.echo(f"The Everyone access ended on {ended_on}.")
        if not group_ids and not people and audience is None:
            typer.echo(
                "Not shared with any group. Grant one with: agnes artifact share ARTIFACT --group G --level reader"
            )
        _echo_share_rows(state)
        _echo_share_link(links)
        return

    if group_op and bool(group) == bool(remove):
        typer.echo("Pass exactly one of --group (with --level) or --remove.", err=True)
        raise typer.Exit(2)
    stored = normalize_level(level) if group is not None else None
    if group is not None and stored is None and (level is not None or not end_given):
        typer.echo("--level must be one of: reader, commenter, editor (or read, contribute, manage)", err=True)
        raise typer.Exit(2)
    # --user defaults to Reader when --level is omitted, matching the docs
    # and MCP artifact_share tool.
    user_stored = normalize_level(level) if level is not None else "read"
    if user and user_stored is None:
        typer.echo(
            "--level must be one of: reader, commenter, editor (or read, contribute, manage) — required with --user",
            err=True,
        )
        raise typer.Exit(2)

    resp = api_get(f"/api/sharing/artifact/{artifact_id}")
    if resp.status_code != 200:
        _fail(resp, ref=artifact_id)
    state = resp.json()

    everyone_end_only = group == "everyone" and stored is None
    if everyone_end_only and "everyone" not in (state.get("group_ids") or []):
        _require_everyone_audience(artifact_id)

    body: dict[str, Any] = {}
    if everyone_end_only:
        body["group_ends_at"] = {"everyone": end_iso}
    elif group_op:
        group_ids = set(state.get("group_ids") or [])
        levels = dict(state.get("levels") or {})
        if remove is not None:
            group_ids.discard(remove)
            levels.pop(remove, None)
            # Explicit, so a group an Admin or a previous owner added —
            # outside the caller's own groups — is removed too rather than
            # preserved by the server (PR #2969 decision 2).
            body["remove_group_ids"] = [remove]
        else:
            group_ids.add(group)
            if stored == "read":
                levels.pop(group, None)
            elif stored is not None:
                levels[group] = stored
            if end_given:
                body["group_ends_at"] = {group: end_iso}
        body["group_ids"] = sorted(group_ids)
        body["levels"] = levels
    if user_op:
        # Emails are compared and keyed case-insensitively (lower-cased):
        # a stored grant for "bob@x.com" must be found by "--remove-user
        # Bob@x.com", and re-granting "Bob@x.com" at a new level must
        # overwrite that one entry, never add a second one keyed by the
        # different case.
        desired = {p["email"].lower(): p["email"] for p in (state.get("users") or []) if p.get("email")}
        levels_by_email = {p["email"].lower(): p["level"] for p in (state.get("users") or []) if p.get("email")}
        for email in remove_user:
            key = email.lower()
            desired.pop(key, None)
            levels_by_email.pop(key, None)
        targeted = set()
        for email in user:
            key = email.lower()
            desired[key] = key
            if not (end_given and level is None and key in levels_by_email):
                levels_by_email[key] = user_stored
            targeted.add(key)
        body["users"] = []
        for key, email in desired.items():
            entry = {"email": email, "level": levels_by_email[key]}
            if end_given and key in targeted:
                entry["ends_at"] = end_iso
            body["users"].append(entry)

    if check:
        _check_share(artifact_id, body, as_json)
        return
    if skip_uncovered:
        body["skip_uncovered"] = True
    if ((end_given and level is None) or skip_uncovered) and state.get("share_generation") is not None:
        body["expected_share_generation"] = state["share_generation"]
    links = _share_link_fields(artifact_id)
    resp = api_put(f"/api/sharing/artifact/{artifact_id}", json=body)
    if resp.status_code == 409 and _detail_code(resp) == "share_changed_since":
        typer.echo("The artifact's sharing changed meanwhile, so nothing was written. Run the command again.", err=True)
        raise typer.Exit(1)
    if resp.status_code not in (200, 202):
        _fail(resp, ref=artifact_id)
    result = resp.json()
    if as_json:
        typer.echo(json.dumps({**result, **_without_url(links)}, indent=2, default=str))
        return
    _echo_save_result(result)
    everyone_end = (result.get("group_ends") or {}).get("everyone") or {}
    _echo_share_rows(result)
    _echo_share_link(links)
    if everyone_end.get("ended") and "everyone" not in (result.get("group_ids") or []):
        ended_on = access_end.stamp_label(everyone_end.get("ends_at"), True).removeprefix("ended on ")
        typer.echo(f"The Everyone access ended on {ended_on}.")


_DATA_WORDS = {
    "will_see_data": "will see the data",
    "needs_data_approval": "needs data approval",
    "blocked": "data is blocked",
    "not_possible": "no account with this email",
    "no_shared_data": "no shared live data",
}
_BLOCKER_WORDS = {
    "account": "the live-data service account is not available",
    "owner": "the artifact's owner",
    "everyone": "Everyone",
    "public_link": "the public link",
}
_APPROVAL_STEP = (
    "An admin can allow them the data in Share, where that is turned on, "
    "or add them to a group the live-data service account may serve. Or switch live data to per-reader (viewer) mode."
)


def _check_share(artifact_id: str, body: dict[str, Any], as_json: bool) -> None:
    fields = {
        k: v for k, v in body.items() if k in ("group_ids", "users", "levels", "group_ends_at", "remove_group_ids")
    }
    resp = api_post(f"/api/sharing/artifact/{artifact_id}/outcome", json=fields)
    if resp.status_code != 200:
        _fail(resp, ref=artifact_id)
    result = resp.json()
    if as_json:
        typer.echo(json.dumps(result, indent=2, default=str))
        return
    typer.echo("Nothing was saved. If this sharing were saved:")
    _echo_outcomes(result.get("people") or [], result.get("blockers") or [])
    if result.get("refused") == "audience_exceeded":
        typer.echo("The whole change would be refused: a group or Everyone is outside what the account may serve.")
    elif result.get("refused") == "unknown_user":
        typer.echo("The whole change would be refused: one email is not an active person's account.")
    people = result.get("people") or []
    if any(p.get("disposition") == "skip" and p.get("user_id") for p in people):
        others = any(p.get("disposition") == "apply" for p in people)
        typer.echo(("Use --skip-uncovered to save the others. " if others else "") + _APPROVAL_STEP)


def _echo_outcomes(people: list[dict], blockers: list[dict]) -> None:
    for person in people:
        words = _DATA_WORDS.get(str(person.get("data")), str(person.get("data")))
        if person.get("disposition") == "skip" and person.get("user_id"):
            held = person.get("effective_level")
            words += f"; keeps {_role_name(held)}" if held else "; not added"
        typer.echo(f"  {person.get('email') or person.get('user_id')}  {words}")
    _echo_blockers(blockers)


def _echo_blockers(blockers: list[dict], prefix: str = "") -> None:
    if blockers:
        names = [b.get("name") or _BLOCKER_WORDS.get(str(b.get("kind")), str(b.get("kind"))) for b in blockers]
        typer.echo(f"{prefix}The live data is blocked for everyone because of: {', '.join(names)}.")


def _echo_save_result(result: dict) -> None:
    outcomes = result.get("outcomes")
    if outcomes is None:
        typer.echo("Sharing saved.")
        return
    skipped = [p for p in outcomes if p.get("disposition") == "skip"]
    typer.echo("Sharing saved." if not skipped else "Sharing saved in part. Not everyone was changed:")
    _echo_outcomes(outcomes, result.get("blockers") or [])
    if skipped:
        typer.echo(_APPROVAL_STEP)


def _role_name(level: str | None) -> str:
    stored = level or "read"
    return ROLE_NAMES.get(stored, stored)


def _echo_share_rows(state: dict) -> None:
    group_ends = state.get("group_ends") or {}
    levels = state.get("levels") or {}
    group_ids = state.get("group_ids") or []
    for gid in group_ids:
        end = group_ends.get(gid) or {}
        typer.echo(f"  {gid}  {_role_name(levels.get(gid))}{_end_suffix(end.get('ends_at'), end.get('ended'))}")
    everyone = group_ends.get("everyone") or {}
    if "everyone" in group_ends and "everyone" not in group_ids and not everyone.get("ended"):
        typer.echo(f"  everyone  Everyone audience{_end_suffix(everyone.get('ends_at'), everyone.get('ended'))}")
    for person in state.get("users") or []:
        role = _role_name(person.get("level"))
        typer.echo(f"  {person.get('email')}  {role}{_end_suffix(person.get('ends_at'), person.get('ended'))}")


def _detail_code(resp) -> str | None:
    try:
        detail = resp.json().get("detail")
    except (ValueError, AttributeError):
        return None
    return detail if isinstance(detail, str) else None


def _require_everyone_audience(artifact_id: str) -> None:
    resp = api_get(f"{_BASE}/{artifact_id}")
    if resp.status_code != 200:
        _fail(resp, ref=artifact_id)
    row = resp.json()
    if row.get("visibility") != "instance" or row.get("instance_audience") != "everyone":
        typer.echo(
            "This artifact has no Everyone access to end: neither the Everyone audience nor an Everyone share is on it.",
            err=True,
        )
        raise typer.Exit(2)


def _echo_access_ends(row: dict) -> None:
    for key, name in (("public_link", "public link"), ("everyone", "Everyone audience")):
        label = access_end.stamp_label(row.get(f"{key}_ends_at"), row.get(f"{key}_ended"))
        if label:
            typer.echo(f"{name} {label}")


def _end_suffix(ends_at: str | None, ended: bool | None) -> str:
    label = access_end.stamp_label(ends_at, ended)
    return f"  ({label})" if label else ""


#: Stored sharing level -> product role name, and the names accepted for a
#: level (case-insensitive). Mirrors ``app.artifacts.access`` — kept local
#: because the analyst CLI install does not carry the server's web stack.
ROLE_NAMES = {"read": "Reader", "contribute": "Commenter", "manage": "Editor"}
_LEVEL_ALIASES = {"reader": "read", "commenter": "contribute", "editor": "manage"}


def normalize_level(value: str | None) -> str | None:
    """A stored level from a stored value or a role name, else ``None``."""
    key = (value or "").strip().lower()
    key = _LEVEL_ALIASES.get(key, key)
    return key if key in ROLE_NAMES else None


_SETTINGS_CHOICES: dict[str, tuple[str, ...]] = {
    "--status": ("draft", "final"),
    "--visibility": ("instance", "public"),
    "--audience": ("everyone", "shared"),
    "--presentation": ("off", "available", "start"),
    "--open-as": ("viewer", "full-page", "full_page"),
}


@artifact_app.command("settings", rich_help_panel=_SECTION_SHARING)
def settings(
    artifact_id: str = _ARTIFACT_REF,
    title: str | None = typer.Option(None, "--title", help="Rename the artifact"),
    status: str | None = typer.Option(
        None,
        "--status",
        help="Draft or final. Only on an instance that uses Draft/Final.",
    ),
    visibility: str | None = typer.Option(None, "--visibility", help="instance | public (owner only)"),
    audience: str | None = typer.Option(
        None, "--audience", help="everyone | shared: which signed-in users may open an instance link"
    ),
    comments_open: bool | None = typer.Option(
        None,
        "--comments-open/--comments-limited",
        help="Anyone who can open it may comment, or only Commenters/Editors",
    ),
    comments_visible: bool | None = typer.Option(
        None, "--comments-visible/--comments-private", help="Comments visible to everyone, or each sees their own"
    ),
    form_responses: bool | None = typer.Option(
        None,
        "--form-responses/--no-form-responses",
        help="Let the document ask readers to send answers, stored as comments",
    ),
    reader_menu: bool | None = typer.Option(
        None, "--reader-menu/--no-reader-menu", help="Show the menu on the reader page"
    ),
    reader_menu_hide: str | None = typer.Option(
        None,
        "--reader-menu-hide",
        help="Comma-separated reader-menu item keys to hide, or '' to show all again. Hiding a "
        "shortcut is discoverability only: it does NOT restrict access — /versions, "
        "/export/markdown and /review stay reachable by URL for anyone the artifact's own "
        f"grants admit. Keys: {', '.join(READER_MENU_ITEMS)}",
    ),
    readership: bool | None = typer.Option(
        None, "--readership/--no-readership", help="Record who opens the artifact (see `artifact reads`)"
    ),
    live_cursors: bool | None = typer.Option(
        None,
        "--live-cursors/--no-live-cursors",
        help="Signed-in readers see each other's cursor and name. Needs the instance switch "
        "artifact_live_cursors (409 live_cursors_disabled otherwise).",
    ),
    presentation: str | None = typer.Option(
        None,
        "--presentation",
        help="off | available | start: 'off' drops the reader-menu Present item, 'available' is today's "
        "behaviour, 'start' opens the reader head straight into presentation mode",
    ),
    open_as: str | None = typer.Option(
        None,
        "--open-as",
        help="viewer | full-page: how the artifact opens for members. 'viewer' is the in-app viewer (default), "
        "'full-page' opens the standalone viewer with the whole window",
    ),
    expires: str | None = typer.Option(
        None,
        "--expires",
        help="YYYY-MM-DD (or a full ISO datetime) to set the status-bar expiry, or 'none' to clear. "
        "Only settable on a final artifact (set --status final in the same call, if needed).",
    ),
    remind_days: str | None = typer.Option(
        None,
        "--remind-days",
        help="N (0-365, 0 = off) for the expiry-reminder lead time, or 'default' to use the "
        "instance default. Refused with a 409 while an admin enforces one lead time for "
        "every artifact.",
    ),
    remind_editors: bool | None = typer.Option(
        None, "--remind-editors/--no-remind-editors", help="Also remind Editors, not just the owner"
    ),
    remind_agent: str | None = typer.Option(
        None,
        "--remind-agent",
        help="SLUG (or id) of an agent the owner may run, to receive the reminder digest, or 'none' to clear "
        "(owner or admin only: the agent runs as the owner)",
    ),
    chat: bool | None = typer.Option(
        None,
        "--chat/--no-chat",
        help="'Ask Agnes' on this artifact: the reader menu's Ask Agnes entry and the companion page. "
        "Needs the instance switch artifacts.chat.enabled (409 artifact_chat_disabled otherwise).",
    ),
    chat_agent: str | None = typer.Option(
        None,
        "--chat-agent",
        help="SLUG (or id) of an agent YOU own whose instructions the companion adopts, or 'none' to clear. "
        "The agent lends only its instructions; the reader's own access applies.",
    ),
    chat_question: list[str] | None = typer.Option(
        None,
        "--chat-question",
        help="A suggested question readers are offered as a chip on the Ask Agnes page and in a Discuss "
        "conversation (a click puts it in the composer for them to send). Repeatable, up to 5; one line, "
        "at most 200 characters each. Replaces the list. Refused (409 artifact_chat_disabled) while the "
        "instance's artifacts.chat.enabled switch is off; readers are offered none while it is off.",
    ),
    no_chat_questions: bool = typer.Option(
        False, "--no-chat-questions", help="Clear the suggested questions (allowed even while the chat switch is off)."
    ),
    everyone_ends: str | None = typer.Option(
        None,
        "--everyone-ends",
        help="Last day the Everyone audience may open it, YYYY-MM-DD (through that day, ending at 00:00 the next "
        "day in --tz) or a full ISO 8601 time. Owner or Admin; needs the Everyone audience.",
    ),
    no_everyone_end: bool = typer.Option(
        False, "--no-everyone-end", help="Remove the end date of the Everyone audience."
    ),
    public_link_ends: str | None = typer.Option(
        None,
        "--public-link-ends",
        help="Last day the public link works, same format as --everyone-ends. Needs --visibility public.",
    ),
    no_public_link_end: bool = typer.Option(
        False, "--no-public-link-end", help="Remove the end date of the public link."
    ),
    brain: bool | None = typer.Option(
        None,
        "--brain/--no-brain",
        help="With --status final: also add it to the Brain as a Brain Artifact (the default when you mark it final; "
        "only the owner or an admin can add it). --no-brain keeps a plain Final.",
    ),
    description: str | None = typer.Option(
        None,
        "--description",
        help="What search shows about a Brain Artifact (at most 2000 characters); replaces the current version's summary",
    ),
    tz: str | None = typer.Option(None, "--tz", help=access_end.TZ_HELP),
    as_json: bool = typer.Option(False, "--json"),
):
    """Show or change an artifact's access, lifecycle and Ask Agnes settings.

    Show or change an artifact's settings (People & access, Lifecycle and Ask Agnes on the detail page).

    With no option it prints the current settings. --visibility goes through
    its own owner-only route first, exactly like the page's single Save.
    """
    for flag, value in (
        ("--status", status),
        ("--visibility", visibility),
        ("--audience", audience),
        ("--presentation", presentation),
        ("--open-as", open_as),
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
            ("comments_open", comments_open),
            ("comments_visible", comments_visible),
            ("form_responses", form_responses),
            ("reader_menu", reader_menu),
            ("readership_enabled", readership),
            ("live_cursors", live_cursors),
            ("presentation", presentation),
            ("open_as", open_as.replace("-", "_") if open_as is not None else None),
        )
        if v is not None
    }
    if tz and everyone_ends is None and public_link_ends is None:
        typer.echo("Error: --tz needs --everyone-ends or --public-link-ends", err=True)
        raise typer.Exit(2)
    everyone_given, everyone_iso = access_end.end_value(everyone_ends, no_everyone_end, tz, tz_alone_ok=True)
    link_given, link_iso = access_end.end_value(public_link_ends, no_public_link_end, tz, tz_alone_ok=True)
    if everyone_given:
        fields["everyone_ends_at"] = everyone_iso
    if link_given and visibility != "public":
        typer.echo("--public-link-ends and --no-public-link-end need --visibility public.", err=True)
        raise typer.Exit(2)
    if reader_menu_hide is not None:
        # '' clears back to the full menu (sent as an explicit empty list);
        # any other value is split on commas — the server does the actual
        # validation (unknown key -> 422 invalid_reader_menu_item).
        fields["reader_menu_hidden"] = [p.strip() for p in reader_menu_hide.split(",") if p.strip()]
    if remind_editors is not None:
        fields["expiry_remind_editors"] = remind_editors
    if chat is not None:
        fields["chat_enabled"] = chat
    if expires is not None:
        # 'none' clears (sent as explicit JSON null); any other value is
        # passed through for the server to parse (YYYY-MM-DD or full ISO).
        fields["expires_at"] = None if expires.strip().lower() == "none" else expires
    if remind_days is not None:
        # 'default' resets to the instance default (explicit JSON null),
        # 'off' is the day-count 0, anything else is the day count itself.
        low = remind_days.strip().lower()
        if low == "default":
            fields["expiry_reminder_days"] = None
        elif low == "off":
            fields["expiry_reminder_days"] = 0
        else:
            try:
                fields["expiry_reminder_days"] = int(remind_days)
            except ValueError:
                typer.echo("Error: --remind-days must be a number, 'off', or 'default'", err=True)
                raise typer.Exit(2) from None
    if remind_agent is not None:
        # 'none' clears (explicit JSON null); any other value is the agent
        # slug or id, passed through for the server to resolve.
        fields["expiry_reminder_agent_id"] = None if remind_agent.strip().lower() == "none" else remind_agent
    if chat_agent is not None:
        # Same 'none' sentinel: an explicit JSON null clears the pin.
        fields["chat_agent_id"] = None if chat_agent.strip().lower() == "none" else chat_agent
    if chat_question and no_chat_questions:
        typer.echo("Error: --chat-question and --no-chat-questions cannot be combined", err=True)
        raise typer.Exit(2)
    if no_chat_questions:
        # An empty list clears; the server treats it like an explicit null.
        fields["chat_suggested_questions"] = []
    elif chat_question:
        fields["chat_suggested_questions"] = list(chat_question)
    if brain is None and status == "final":
        current = api_get(f"{_BASE}/{artifact_id}")
        if current.status_code == 200 and current.json().get("brain_available"):
            brain = True
    if brain is not None:
        fields["brain"] = brain
    if description is not None:
        fields["brain_description"] = description
    if _LIFECYCLE_KEYS.intersection(fields):
        _refuse_while_status_off()
    row: dict | None = None
    if visibility is not None:
        visibility_body: dict[str, Any] = {"visibility": visibility}
        if link_given:
            visibility_body["ends_at"] = link_iso
        resp = api_put(f"{_BASE}/{artifact_id}/visibility", json=visibility_body)
        if resp.status_code != 200:
            _fail(resp, ref=artifact_id)
        row = resp.json()
    if fields:
        resp = api_patch(f"{_BASE}/{artifact_id}", json=fields)
        if resp.status_code != 200:
            _fail(resp, ref=artifact_id)
        row = resp.json()
    if row is None:
        resp = api_get(f"{_BASE}/{artifact_id}")
        if resp.status_code != 200:
            _fail(resp, ref=artifact_id)
        row = resp.json()
    if as_json:
        typer.echo(json.dumps(row, indent=2, default=str))
        return
    for key in (
        "title",
        "status",
        "visibility",
        "instance_audience",
        "comments_open",
        "comments_visible",
        "form_responses",
        "reader_menu",
        "reader_menu_hidden",
        "readership_enabled",
        "live_cursors",
        "presentation",
        "open_as",
        "has_password",
        "expires_at",
        "expiry_reminder_days",
        "effective_expiry_reminder_days",
        "expiry_reminder_enforced",
        "expiry_remind_editors",
        "expiry_reminder_agent_id",
        "chat_enabled",
        "chat_available",
        "chat_agent_id",
        "chat_agent_name",
        "chat_suggested_questions",
    ):
        if key in row and not (row[key] is None and key in _LIFECYCLE_KEYS):
            typer.echo(f"{key}={terminal_plain(row[key])}")
    _echo_access_ends(row)
    if isinstance(row.get("brain"), dict) and row["brain"].get("message"):
        typer.echo(terminal_plain(row["brain"]["message"]))


@artifact_app.command("links", rich_help_panel=_SECTION_FIND)
def links(artifact_id: str = _ARTIFACT_REF, as_json: bool = typer.Option(False, "--json")):
    """Print every link to an artifact (the detail page's Open / Copy link buttons).

    The reader-host links also answer a request carrying
    `Authorization: Bearer <PAT>`, so a script can fetch the Markdown export
    with the same token the CLI uses.
    """
    resp = api_get(f"{_BASE}/{artifact_id}")
    if resp.status_code != 200:
        _fail(resp, ref=artifact_id)
    row = resp.json()
    url = row.get("url")
    out = {
        "url": url,
        "raw_url": row.get("raw_url"),
        "review_url": row.get("review_url"),
        "meta_url": row.get("meta_url"),
        "versions_url": row.get("versions_url"),
        "export_markdown": f"{url}/export/markdown" if url else None,
        "api": f"{_BASE}/{row.get('id') or artifact_id}",
    }
    if as_json:
        typer.echo(json.dumps(out, indent=2))
        return
    if not url:
        typer.echo("This artifact has no reader link (no reader host is configured, or it is in the trash).")
    for key, value in out.items():
        if value:
            typer.echo(f"{key:<16}{value}")


_TARGET_REF = typer.Argument(
    ...,
    metavar="TARGET",
    callback=_resolve_ref,
    help="The other artifact: id, share id, or link",
)


@artifact_app.command("connections", rich_help_panel=_SECTION_FIND)
def connections(artifact_id: str = _ARTIFACT_REF, as_json: bool = typer.Option(False, "--json")):
    """Related artifacts, those this one references and those that reference it."""
    resp = api_get(f"{_BASE}/{artifact_id}/links")
    if resp.status_code != 200:
        _fail(resp, ref=artifact_id)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2, default=str))
        return
    labels = (("related", "Related"), ("references", "References"), ("referenced_by", "Referenced by"))
    if not any(body.get(key) for key, _ in labels):
        typer.echo("No links. Add one with: agnes artifact link add ARTIFACT TARGET")
        return
    for key, label in labels:
        items = body.get(key) or []
        if not items:
            continue
        typer.echo(f"{label}:")
        for item in items:
            typer.echo("  " + fixed_width_row((24, 8), item.get("id"), item.get("status") or "", item.get("title")))


def _printable(value: object) -> str:
    return "".join(ch if ch.isprintable() else " " for ch in str(value or ""))


@artifact_app.command("nearby", rich_help_panel=_SECTION_FIND)
def nearby(
    artifact_id: str = _ARTIFACT_REF,
    page: str | None = typer.Option(None, "--page", help="Compare one Page of the artifact"),
    heading: str | None = typer.Option(
        None,
        "--heading",
        help="Compare one section by its heading path or its last part; with --page, a section of that Page",
    ),
    limit: int = typer.Option(10, "--limit", min=1, max=25, help="At most this many results (1-25)"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Find artifacts that cover a topic similar to this one.

    Compares the artifact, one Page (--page) or one section (--heading, a
    heading path such as "Plan > Risks", or just "Risks" when no other section
    ends with it, or "" for text without a heading) with every other artifact
    you may read, using the section index the
    search keeps. Each result shows how much of the source it covers, the
    sections that matched and where to read them. The score is not a
    duplicate check.

    Server-only: the section index lives on the server and is never pulled
    locally.
    """
    params: dict = {"limit": limit}
    if page is not None:
        params["page_id"] = page
    if heading is not None:
        params["heading"] = heading
    resp = api_get(f"{_BASE}/{artifact_id}/nearby", params=params)
    if resp.status_code != 200:
        _fail(resp, ref=artifact_id)
    from src.artifacts.agent_access import NEARBY_TEXT_NOTICE, fence_nearby

    body = resp.json()
    if as_json:
        typer.echo(json.dumps(fence_nearby(body), indent=2, default=str))
        return
    index = body.get("index") or {}
    if index.get("status") != "ok":
        typer.echo(f"No comparison ({index.get('status')}): {index.get('reason')}")
        typer.echo("source: server")
        return
    if index.get("reason"):
        typer.echo(index["reason"])
    if index.get("partial"):
        typer.echo("Some artifacts were left out because their index is being rebuilt.")
    items = body.get("data") or []
    if not items:
        typer.echo("Nothing nearby. Search by words with: agnes artifact list QUERY")
    else:
        typer.echo(NEARBY_TEXT_NOTICE)
    for item in items:
        where = f" / {_printable(item.get('page_title') or item.get('page_id'))}" if item.get("page_id") else ""
        linked = " (linked)" if item.get("already_linked") else ""
        typer.echo(
            f"{item.get('score', 0):.2f}  {item.get('artifact_id', ''):<24} {_printable(item.get('title'))}{where}{linked}"
        )
        sentence = (item.get("explanation") or {}).get("sentence")
        if sentence:
            typer.echo(f"      {_printable(sentence)}")
        for pair in item.get("pairs") or []:
            source = _printable(pair.get("source_heading")) or "(no heading)"
            target = _printable(pair.get("heading")) or "(no heading)"
            typer.echo(f"      {source}  ->  {target}")
            if pair.get("snippet"):
                typer.echo(f"      {_printable(pair['snippet'])[:120]}")
    typer.echo("source: server")


def _review_age(row: dict) -> str:
    stamp = row.get("effective_updated_at")
    return str(stamp)[:10] if stamp else "unknown"


@artifact_app.command("review", rich_help_panel=_SECTION_FIND)
def review(
    query: str | None = typer.Argument(None, metavar="TITLE", help="Words in the title; only the title is searched"),
    origin: str | None = typer.Option(None, "--origin", help="Only this origin, e.g. confluence, notion, person"),
    space: str | None = typer.Option(None, "--space", help="Only members of this Space (one you may read)"),
    owner_inactive: bool | None = typer.Option(
        None, "--owner-inactive/--owner-active", help="Only artifacts whose owner is deactivated, or still active"
    ),
    older_than: int | None = typer.Option(
        None, "--older-than", min=0, help="Only artifacts last changed more than DAYS ago"
    ),
    max_inbound: int | None = typer.Option(
        None, "--max-inbound", min=0, help="Only artifacts with at most N inbound references (0 = none)"
    ),
    sort: str = typer.Option("oldest", "--sort", help="oldest, newest, inbound, opens or title"),
    limit: int = typer.Option(50, "--limit", min=1, max=200, help="Rows per page (1-200)"),
    cursor: str | None = typer.Option(None, "--cursor", help="next_cursor of the previous page"),
    as_json: bool = typer.Option(False, "--json"),
):
    """List the artifacts you may read with the signals for deciding what to clean up.

    Each row shows when it last changed, who owns it and whether that account
    is active, how many other artifacts reference it (found in their home
    documents only; Pages are not scanned, so 0 is not proof nothing links
    here), how often it was opened in 180 days where you may see that, and how
    many other artifacts share its title. The summary counts every filtered
    row. Move rows to the trash with agnes artifact review-trash.

    Server-only: artifacts, their links, readership and Space membership are
    server app-state and are never pulled locally.
    """
    params: dict = {"sort": sort, "limit": limit}
    for name, value in (
        ("origin", origin),
        ("space", space),
        ("owner_inactive", owner_inactive),
        ("older_than_days", older_than),
        ("max_inbound_links", max_inbound),
        ("q", query),
        ("cursor", cursor),
    ):
        if value is not None:
            params[name] = value
    resp = api_get(f"{_BASE}/review", params=params, timeout=60.0)
    if resp.status_code != 200:
        _fail(resp)
    from src.artifacts.agent_access import REVIEW_TEXT_NOTICE, fence_review

    body = resp.json()
    if as_json:
        typer.echo(json.dumps({**fence_review(body), "source": "server"}, indent=2, default=str))
        return
    summary = body.get("summary") or {}
    typer.echo(
        f"{summary.get('total', 0)} artifacts; {summary.get('zero_inbound_references', 0)} with no inbound "
        f"references; {summary.get('with_same_title', 0)} sharing a title; "
        f"{summary.get('owner_inactive', 0)} with an inactive owner"
    )
    rows = body.get("data") or []
    if not rows:
        typer.echo("No artifacts match.")
    else:
        typer.echo(REVIEW_TEXT_NOTICE)
    for row in rows:
        owner = row.get("owner") or {}
        who = _printable(owner.get("name") or owner.get("id") or "") + ("" if owner.get("active") else " (inactive)")
        opens = row.get("opens_180d")
        seen = f"{opens['total']} opens" if opens else "opens hidden"
        same = (row.get("same_title") or {}).get("count") or 0
        flags = f"  same title x{same}" if same else ""
        trash = "" if row.get("can_trash") else "  (cannot trash)"
        typer.echo(
            f"{row.get('id', ''):<24} {_review_age(row):<10} {row.get('origin', ''):<10} "
            f"in:{row.get('inbound_references', 0):<3} {seen:<14} {_printable(row.get('title'))}  [{who}]{flags}{trash}"
        )
    if body.get("has_more") and body.get("next_cursor"):
        shown = (body.get("offset") or 0) + len(rows)
        typer.echo(f"Showing {shown} of {body.get('total')}; next page: --cursor {body['next_cursor']}")
    typer.echo("source: server")


@artifact_app.command("review-trash", rich_help_panel=_SECTION_PUBLISH)
def review_trash(
    ids: list[str] = typer.Argument(..., metavar="IDS...", help="1-100 artifact ids, as agnes artifact review lists"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Show what would happen and change nothing"),
    yes: bool = typer.Option(False, "--yes", help="Do not ask for confirmation"),
):
    """Move up to 100 artifacts to the trash at once; restore brings each back.

    Use --dry-run first: it shows which ones you may move and which artifacts
    you may read link to them. Each artifact is checked on its own, and one
    failure never stops the others.
    """
    if not dry_run and not yes:
        typer.confirm(f"Move {len(ids)} artifacts to the trash?", abort=True)
    resp = api_post(f"{_BASE}/review/trash", json={"ids": ids, "dry_run": dry_run}, timeout=120.0)
    if resp.status_code != 200:
        _fail(resp)
    from src.artifacts.agent_access import REVIEW_TEXT_NOTICE

    body = resp.json()
    if any(item.get("linked_from") for item in body.get("data") or []):
        typer.echo(REVIEW_TEXT_NOTICE)
    for item in body.get("data") or []:
        line = f"{item.get('id', ''):<24} {item.get('result', '')}"
        if item.get("code"):
            line += f" ({item['code']}{', retry' if item.get('retryable') else ''})"
        typer.echo(line)
        if item.get("linked_from_error"):
            typer.echo("      warning: links could not be checked; other artifacts may link here")
        for link in item.get("linked_from") or []:
            typer.echo(
                f"      linked from {link.get('id', '')} {_printable(link.get('title'))} ({link.get('kind', '')})"
            )
        if item.get("linked_from_truncated"):
            typer.echo("      and more")
    counts = body.get("counts") or {}
    typer.echo(", ".join(f"{key} {value}" for key, value in counts.items() if value))
    if counts.get("error"):
        raise typer.Exit(1)


def _knowledge_comment_line(row: dict) -> str:
    status = row.get("status") or "open"
    if status == "addressed" and row.get("addressed_in_version"):
        status = f"addressed in v{row['addressed_in_version']}"
    label = f"“{row['quote']}” " if row.get("quote") else ""
    text = row.get("title")
    if not text:
        lines = (row.get("body") or "").strip().splitlines()
        text = lines[0][:120] if lines else ""
    who = row.get("author_name") or "a reader"
    replies = f" ({row.get('reply_count')} replies)" if row.get("reply_count") else ""
    return f"[{row.get('id')}] v{row.get('version_number')} {status} — {who}: {label}{text}{replies}"


_OUTLINE_STATUS = {
    "no_source": "no headings, this version keeps no Markdown source",
    "too_many": "no headings, more sections than this instance lists",
    "unavailable": "headings unavailable right now",
}


@artifact_app.command("knowledge", rich_help_panel=_SECTION_FIND)
def knowledge(
    artifact_id: str = _ARTIFACT_REF,
    max_chars: int = typer.Option(
        30000, "--max-chars", min=5000, max=200000, help="Size budget for the bundle (5000-200000)"
    ),
    as_json: bool = typer.Option(False, "--json"),
):
    """Show what an agent needs to know about one artifact, in one read.

    The artifact's details, the outline of its current version (each
    heading with the character offset to pass to agnes artifact read
    --offset and, when you may read the source, its section id), its
    current decisions, open and recent comments, links, latest versions and
    live data queries, limited to what you may see. Sections are filled in
    that order up to --max-chars; what was left out is listed with the
    command that reads it. Comments are printed as untrusted content.

    Server-only: artifacts, their comments and decisions live on the server
    and are never pulled locally.
    """
    from src.artifacts.agent_access import KNOWLEDGE_UNTRUSTED_NOTICE, fence_knowledge, fence_untrusted

    resp = api_get(f"{_BASE}/{artifact_id}/knowledge", params={"max_chars": max_chars})
    if resp.status_code != 200:
        _fail(resp, ref=artifact_id)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(fence_knowledge(body), indent=2, default=str))
        return
    art = body.get("artifact") or {}
    typer.echo(KNOWLEDGE_UNTRUSTED_NOTICE)
    typer.echo(f"Artifact: {art.get('title')} ({art.get('id')})")
    typer.echo(
        f"status={art.get('status')} visibility={art.get('visibility')} head=v{art.get('head_version')} "
        f"({art.get('head_mode')}) latest=v{art.get('latest_version')}"
    )
    if art.get("url"):
        typer.echo(f"Link: {art['url']}")
    if art.get("head_summary"):
        typer.echo(f"Summary: {art['head_summary']}")
    outline = body.get("outline") or {}
    if outline.get("headings"):
        typer.echo(f"\nOutline (v{outline.get('version')}, {outline.get('total_chars')} characters):")
        for heading in outline["headings"]:
            indent = "  " * (int(heading.get("level") or 1) - 1)
            section = f" [section {heading['id']}]" if heading.get("id") else ""
            typer.echo(f"  {indent}{heading.get('text')}  [offset {heading.get('offset')}]{section}")
    elif outline.get("status") in _OUTLINE_STATUS:
        typer.echo(f"\nOutline (v{outline.get('version')}): {_OUTLINE_STATUS[outline['status']]}")
    decisions = body.get("decisions") or {}
    if decisions.get("current"):
        typer.echo("\nDecisions:")
        for d in decisions["current"]:
            typer.echo(f"  [{d.get('id')}] {d.get('outcome')}: {d.get('title')} ({d.get('decided_at')})")
    comments = body.get("comments") or {}
    for key, label in (("open", "Open comments"), ("recent", "Recent closed comments")):
        if comments.get(key):
            typer.echo(f"\n{label}:")
            for row in comments[key]:
                typer.echo(fence_untrusted(_knowledge_comment_line(row)))
    links = body.get("links") or {}
    for key, label in (("related", "Related"), ("references", "References"), ("referenced_by", "Referenced by")):
        if links.get(key):
            typer.echo(f"\n{label}:")
            for item in links[key]:
                typer.echo(f"  {item.get('id', ''):<24} {item.get('status', ''):<9}{item.get('title', '')}")
    versions = body.get("versions") or {}
    if versions.get("data"):
        typer.echo(f"\nVersions ({versions.get('total')}):")
        for v in versions["data"]:
            typer.echo(f"  v{v.get('number')}  {v.get('finalized_at') or '-'}  {v.get('note') or ''}")
    live = body.get("live_data")
    if live and live.get("queries"):
        typer.echo(f"\nLive data ({live.get('mode')}):")
        for q in live["queries"]:
            typer.echo(f"  {q.get('name')}  refreshed {q.get('refreshed_at') or 'never'}")
    if body.get("omitted"):
        typer.echo("\nLeft out:")
        for o in body["omitted"]:
            typer.echo(f"  {o.get('section')}: {o.get('count')} ({o.get('reason')}) — {o.get('cli')}")
    typer.echo("\nsource: server")


_EXPORT_TIMEOUT_S = 600.0


def _publish(partial: Path, target: Path, force: bool) -> None:
    import os

    if force:
        partial.replace(target)
        return
    try:
        try:
            os.link(partial, target)
            return
        except FileExistsError:
            raise
        except OSError:
            pass
        import shutil

        out = target.open("xb")
        try:
            with out, partial.open("rb") as source:
                shutil.copyfileobj(source, out)
        except BaseException:
            target.unlink(missing_ok=True)
            raise
    except FileExistsError:
        typer.echo(f"Error: {target} already exists (use --force to overwrite)", err=True)
        raise typer.Exit(1) from None


_EXPORT_READ_LIMIT = 4 * 1024**3


@artifact_app.command("export", rich_help_panel=_SECTION_FIND)
def export_cmd(
    artifact_id: str = _ARTIFACT_REF,
    output: Path | None = typer.Option(
        None, "--output", "-o", help="File to write (default: <artifact id>.zip in the current directory)"
    ),
    force: bool = typer.Option(False, "--force", help="Overwrite the file if it exists"),
    scope: str = typer.Option(
        "history",
        "--scope",
        help="history: every retained revision and the trashed Pages; current: only each Page's displayed revision",
    ),
    as_json: bool = typer.Option(False, "--json"),
):
    """Download a whole artifact as one ZIP file that reads like an Obsidian vault.

    The archive holds a README, Home.md and one Markdown file per Page, plus the
    byte-exact history under .agnes/ that `agnes artifact import` restores. Comments,
    decisions and settings are included. Needs Editor access (or admin). People appear
    by display name only; sharing, links, passwords, webhooks and live-data settings
    are never included. The archive is checked before it is written, and the command
    prints its path, size and counts.

    Server-only: the archive is built on the server and never assembled locally.
    """
    import os
    import tempfile

    from src.artifacts import transfer

    if scope not in ("history", "current"):
        typer.echo("Error: --scope must be history or current", err=True)
        raise typer.Exit(2)
    target = output or Path(f"{artifact_id}.zip")
    if target.exists() and not force:
        typer.echo(f"Error: {target} already exists (use --force to overwrite)", err=True)
        raise typer.Exit(1)
    fd, partial_name = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".part", dir=target.parent)
    partial = Path(partial_name)
    try:
        with (
            os.fdopen(fd, "wb") as handle,
            api_get_stream(
                f"{_BASE}/{artifact_id}/archive", timeout=_EXPORT_TIMEOUT_S, params={"scope": scope}
            ) as resp,
        ):
            if resp.status_code != 200:
                resp.read()
                _fail(resp, ref=artifact_id)
            received = 0
            for chunk in resp.iter_bytes(1 << 20):
                received += len(chunk)
                if received > _EXPORT_READ_LIMIT:
                    typer.echo("Error: the archive is larger than the 4 GiB limit; aborting the download", err=True)
                    raise typer.Exit(1)
                handle.write(chunk)
        try:
            manifest = transfer.validate_archive(
                partial,
                transfer.TransferLimits(
                    max_transfer_bytes=_EXPORT_READ_LIMIT,
                    max_file_bytes=_EXPORT_READ_LIMIT,
                    max_asset_bytes=_EXPORT_READ_LIMIT,
                ),
            )
        except transfer.ArchiveInvalid as exc:
            typer.echo(f"Error: the downloaded archive is not valid: {exc.message}", err=True)
            raise typer.Exit(1) from exc
        _publish(partial, target, force)
    finally:
        partial.unlink(missing_ok=True)
    summary = {
        "path": str(target),
        "bytes": target.stat().st_size,
        "export_id": manifest.export_id,
        "scope": manifest.scope,
        **manifest.counts(),
    }
    if as_json:
        typer.echo(json.dumps(summary, indent=2))
        return
    typer.echo(f"Wrote {summary['path']} ({summary['bytes']} bytes)")
    typer.echo(
        f"{summary['versions']} versions, {summary['pages']} pages, {summary['comments']} comments "
        f"({summary['replies']} replies), {summary['decisions']} decisions"
    )
    typer.echo("source: server")


_IMPORT_UPLOAD_TIMEOUT_S = 1800.0
_IMPORT_POLL_S = 2.0
_IMPORT_WAIT_S = 6 * 3600.0
_IMPORT_CHUNK = 1 << 20


class _FileChunks:
    def __init__(self, path: Path) -> None:
        self.path = path

    def __iter__(self):
        with self.path.open("rb") as handle:
            while chunk := handle.read(_IMPORT_CHUNK):
                yield chunk


def _safe(value: Any) -> str:
    return "".join(f"\\x{ord(ch):02x}" if ord(ch) < 32 or 127 <= ord(ch) < 160 else ch for ch in str(value))


def _span_place(item: dict) -> str:
    place = f"in {_safe(item.get('path') or 'the page')}"
    if item.get("heading"):
        place += f' under "{_safe(item["heading"])}"'
    if item.get("section_id"):
        place += f"; section {item['section_id']}"
    duplicates = item.get("duplicates") or 1
    if duplicates > 1:
        place += f"; text {item.get('occurrence')} of {duplicates} with these words"
        if item.get("before"):
            place += f'; after "{_safe(item["before"])}"'
        if item.get("after"):
            place += f'; before "{_safe(item["after"])}"'
    return place


def _print_import_report(status: dict) -> None:
    report = status.get("report") or {}
    counts = report.get("counts") or {}
    typer.echo(
        f"Imported {counts.get('versions', 0)} versions, {counts.get('pages', 0)} pages, "
        f"{counts.get('comments', 0)} comments ({counts.get('replies', 0)} replies), "
        f"{counts.get('decisions', 0)} decisions"
    )
    for item in report.get("unresolved_queries") or []:
        names = ", ".join(item.get("queries") or []) or "queries"
        typer.echo(_safe(f"  queries kept inactive: v{item.get('version')} (was v{item.get('original')}) {names}"))
    for item in report.get("detached_systems") or []:
        typer.echo(
            _safe(f"  detached {item.get('kind')}: {item.get('ref')} on {len(item.get('versions') or [])} version(s)")
        )
    for item in report.get("dropped_references") or []:
        typer.echo(_safe(f"  dropped reference: {item}"))
    for item in report.get("omissions") or []:
        typer.echo(_safe(f"  omitted by the source: {item}"))
    links = report.get("source_instance_links") or []
    if links:
        typer.echo(f"  {len(links)} link(s) in the content point at other instances and were not linked")
    for name in report.get("missing_static_assets") or []:
        typer.echo(_safe(f"  missing on this instance: /_static/{name}"))
    not_kept = report.get("parts_not_kept") or []
    if not_kept:
        total = report.get("parts_not_kept_total", len(not_kept))
        typer.echo(f"  {total} version(s) kept as a page without their composed parts:")
    for item in not_kept:
        typer.echo(_safe(f"    v{item.get('version')} (was v{item.get('original')})"))
    if report.get("parts_not_kept_more"):
        typer.echo(f"    and {report['parts_not_kept_more']} more not listed")
    for note in report.get("notes") or []:
        typer.echo(_safe(f"  note: {note}"))
    if report.get("provenance"):
        typer.echo(_safe(report["provenance"]))


def _wait_for_import(artifact_id: str) -> dict:
    deadline = time.monotonic() + _IMPORT_WAIT_S
    while True:
        resp = api_get(f"{_BASE}/imports/{artifact_id}")
        if resp.status_code != 200:
            _fail(resp, ref=artifact_id)
        status = resp.json()
        if status.get("import_state") != "importing":
            return status
        if time.monotonic() > deadline:
            typer.echo(f"Error: the import is still running; check it with the artifact id {artifact_id}", err=True)
            raise typer.Exit(1)
        time.sleep(_IMPORT_POLL_S)


@artifact_app.command("import", rich_help_panel=_SECTION_PUBLISH)
def import_cmd(
    file: Path = typer.Argument(
        ..., exists=True, dir_okay=False, readable=True, help="ZIP made by `agnes artifact export`"
    ),
    as_copy: bool = typer.Option(False, "--as-copy", help="Import again even if this export was imported before"),
    no_wait: bool = typer.Option(False, "--no-wait", help="Return as soon as the import is accepted"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Import an artifact ZIP as a new artifact you own, with its whole history.

    The file is checked on the server before anything is stored, then imported in
    the background; the new artifact stays hidden until it is complete. Importing the
    same file twice returns the artifact the first import made. Sharing, links and
    live-data settings are not imported, and queries are listed in the report as not
    runnable until you set them up again. Prints a report of what was not carried over.

    Server-only: the import runs on the server.
    """
    import uuid

    headers = {"Content-Type": "application/zip", "Content-Length": str(file.stat().st_size)}
    params = {}
    if as_copy:
        headers["Idempotency-Key"] = uuid.uuid4().hex
        params["as_copy"] = "true"
    resp = api_post(
        f"{_BASE}/imports", params=params, content=_FileChunks(file), headers=headers, timeout=_IMPORT_UPLOAD_TIMEOUT_S
    )
    if resp.status_code not in (200, 202):
        _fail(resp)
    accepted = resp.json()
    artifact_id = accepted["artifact_id"]
    if no_wait:
        if as_json:
            typer.echo(json.dumps(accepted, indent=2))
        else:
            typer.echo(f"Import {accepted['import_state']}: {artifact_id}")
            typer.echo(f"Follow it with: agnes artifact import-status {artifact_id}")
        return
    status = _wait_for_import(artifact_id)
    if status.get("import_state") == "failed":
        typer.echo(f"Error: the import failed: {_safe(status.get('error') or 'unknown error')}", err=True)
        raise typer.Exit(1)
    if as_json:
        typer.echo(json.dumps(status, indent=2))
        return
    typer.echo(f"Artifact {artifact_id}")
    _print_import_report(status)
    typer.echo("source: server")


@artifact_app.command("import-status", rich_help_panel=_SECTION_PUBLISH)
def import_status_cmd(artifact_id: str = _ARTIFACT_REF, as_json: bool = typer.Option(False, "--json")):
    """Show the state, progress and report of an import you started."""
    resp = api_get(f"{_BASE}/imports/{artifact_id}")
    if resp.status_code != 200:
        _fail(resp, ref=artifact_id)
    status = resp.json()
    if as_json:
        typer.echo(json.dumps(status, indent=2))
        return
    typer.echo(f"{artifact_id}: {status['import_state']} ({status.get('phase') or 'done'})")
    if status.get("error"):
        typer.echo(f"  error: {_safe(status['error'])}")
    if status["import_state"] == "complete":
        _print_import_report(status)
    typer.echo("source: server")


link_app = typer.Typer(help="Link artifacts to each other as related.", no_args_is_help=True)
artifact_app.add_typer(link_app, name="link", rich_help_panel=_SECTION_FIND)


@link_app.command("add")
def link_add(
    artifact_id: str = _ARTIFACT_REF, target: str = _TARGET_REF, as_json: bool = typer.Option(False, "--json")
):
    """Link another artifact to this one as related (Editors).

    Link TARGET to ARTIFACT as related (Editor of ARTIFACT; you must be able to read TARGET).
    """
    resp = api_post(f"{_BASE}/{artifact_id}/related", json={"target": target})
    if resp.status_code != 201:
        _fail(resp, ref=artifact_id)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2, default=str))
        return
    verb = "Linked" if body.get("created") else "Already linked:"
    typer.echo(f"{verb} {body.get('id')}  {body.get('title')}")


@link_app.command("remove")
def link_remove(artifact_id: str = _ARTIFACT_REF, target: str = _TARGET_REF):
    """Remove the related link between ARTIFACT and TARGET."""
    resp = api_delete(f"{_BASE}/{artifact_id}/related/{target}")
    if resp.status_code != 204:
        _fail(resp, ref=artifact_id)
    typer.echo(f"Unlinked {target}")


cover_app = typer.Typer(help="Set or clear an artifact's cover image.", no_args_is_help=True)
artifact_app.add_typer(cover_app, name="cover", rich_help_panel=_SECTION_PUBLISH)


@cover_app.command("set")
def cover_set(
    artifact_id: str = _ARTIFACT_REF,
    image: Path = typer.Argument(..., exists=True, dir_okay=False, help="PNG, JPEG, WebP or GIF file"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Set an artifact's cover image (Editors).

    It shows in link previews and library tiles.
    """
    resp = api_put(f"{_BASE}/{artifact_id}/cover", json={"image": _cover_data_url(image)})
    if resp.status_code != 200:
        _fail(resp, ref=artifact_id)
    _print_cover_result(resp.json(), as_json=as_json)


@cover_app.command("clear")
def cover_clear(artifact_id: str = _ARTIFACT_REF, as_json: bool = typer.Option(False, "--json")):
    """Remove an uploaded cover image.

    The document's own link-preview image, or else the generated card, takes over.
    """
    resp = api_delete(f"{_BASE}/{artifact_id}/cover")
    if resp.status_code != 204:
        _fail(resp, ref=artifact_id)
    if as_json:
        typer.echo(json.dumps({"cleared": True}))
        return
    typer.echo(f"{artifact_id} cover cleared")


@artifact_app.command("visibility", rich_help_panel=_SECTION_SHARING)
def visibility(
    artifact_id: str = _ARTIFACT_REF,
    value: str = typer.Argument(..., help="instance | public"),
    ends: str | None = typer.Option(
        None,
        "--ends",
        help="Last day the public link works, YYYY-MM-DD (through that day, ending at 00:00 the next day in --tz) "
        "or a full ISO 8601 time. Only with public. A later end, or none, needs the owner's approval.",
    ),
    no_end: bool = typer.Option(False, "--no-end", help="Remove the end date from the public link."),
    tz: str | None = typer.Option(None, "--tz", help=access_end.TZ_HELP),
    as_json: bool = typer.Option(False, "--json"),
):
    """Set an artifact's visibility.

    With public, --ends sets the day the public link stops working and --no-end removes it.
    """
    end_given, end_iso = access_end.end_value(ends, no_end, tz)
    if end_given and value != "public":
        typer.echo("--ends and --no-end only apply to public.", err=True)
        raise typer.Exit(2)
    body: dict[str, Any] = {"visibility": value}
    if end_given:
        body["ends_at"] = end_iso
    resp = api_put(f"{_BASE}/{artifact_id}/visibility", json=body)
    if resp.status_code != 200:
        _fail(resp, ref=artifact_id)
    row = resp.json()
    if as_json:
        typer.echo(json.dumps(row, indent=2, default=str))
        return
    typer.echo(f"visibility={value}")
    label = access_end.stamp_label(row.get("public_link_ends_at"), row.get("public_link_ended"))
    if label:
        typer.echo(f"public link {label}")


@artifact_app.command("password", rich_help_panel=_SECTION_SHARING)
def password(
    artifact_id: str = _ARTIFACT_REF,
    clear: bool = typer.Option(False, "--clear", help="Remove the password lock"),
):
    """Set (prompts, hidden) or clear (--clear) the password on a public link.

    A password protects a public link only: on a signed-in-only artifact the
    server refuses it (409 password_requires_public_link), because sharing
    already decides who may open it. A new password needs at least 8 characters.
    --clear works on any artifact.
    """
    if clear:
        resp = api_delete(f"{_BASE}/{artifact_id}/password")
        if resp.status_code != 204:
            _fail(resp, ref=artifact_id)
        typer.echo("password cleared")
        return
    value = typer.prompt("Password", hide_input=True)
    resp = api_put(f"{_BASE}/{artifact_id}/password", json={"password": value})
    if resp.status_code != 200:
        _fail(resp, ref=artifact_id)
    typer.echo("password set")


@artifact_app.command("rotate-link", rich_help_panel=_SECTION_SHARING)
def rotate_link(artifact_id: str = _ARTIFACT_REF):
    """Burn the current share link and mint a new one."""
    resp = api_post(f"{_BASE}/{artifact_id}/rotate-link")
    if resp.status_code != 200:
        _fail(resp, ref=artifact_id)
    row = resp.json()
    typer.echo(row.get("share_url") or row.get("url") or f"share_id={row.get('share_id')}")


@artifact_app.command("trash", rich_help_panel=_SECTION_PUBLISH)
def trash(artifact_id: str = _ARTIFACT_REF):
    """Move an artifact to trash; restore brings it back."""
    resp = api_delete(f"{_BASE}/{artifact_id}")
    if resp.status_code != 204:
        _fail(resp, ref=artifact_id)
    typer.echo(f"{artifact_id} trashed")


@artifact_app.command("restore", rich_help_panel=_SECTION_PUBLISH)
def restore(artifact_id: str = _ARTIFACT_REF):
    """Restore a trashed artifact."""
    resp = api_post(f"{_BASE}/{artifact_id}/restore")
    if resp.status_code != 200:
        _fail(resp, ref=artifact_id)
    typer.echo(f"{artifact_id} restored")


@artifact_app.command("purge", rich_help_panel=_SECTION_PUBLISH)
def purge(
    artifact_id: str = _ARTIFACT_REF,
    yes: bool = typer.Option(False, "--yes", help="Required — this is irreversible"),
):
    """Permanently delete an artifact and its blobs. Irreversible."""
    if not yes:
        typer.echo("Purging is irreversible. Pass --yes to confirm.", err=True)
        raise typer.Exit(2)
    resp = api_delete(f"{_BASE}/{artifact_id}/purge")
    if resp.status_code != 204:
        _fail(resp, ref=artifact_id)
    typer.echo(f"{artifact_id} purged")


# ---------------------------------------------------------------------------
# live data (wave 2 Task 7, spec §2/§6)
# ---------------------------------------------------------------------------


@artifact_app.command("data", rich_help_panel=_SECTION_LIVE_DATA)
def data(
    artifact_id: str = _ARTIFACT_REF,
    refresh: bool = typer.Option(False, "--refresh", help="Enqueue a refresh first, then show the manifest"),
    as_json: bool = typer.Option(False, "--json", help="Print the full body, every snapshot's rows included"),
):
    """Show an artifact's live data and its current snapshots.

    List each query's refresh time, row count and verification
    (`shared` mode only — `viewer` snapshots belong to one reader).
    Where each read computes your own numbers, the queries show
    "computed on read": read them with `agnes artifact query`.
    --json prints the manifest and the snapshots with their rows.
    Pass --refresh to enqueue a refresh (manager-only) first.
    """
    if refresh:
        resp = api_post(f"{_BASE}/{artifact_id}/data/refresh")
        if resp.status_code != 202:
            _fail(resp, ref=artifact_id)
        typer.echo(f"refresh queued: job_id={resp.json().get('job_id')}", err=True)
    resp = api_get(f"{_BASE}/{artifact_id}/data", params=None if as_json else {"rows": "false"})
    if resp.status_code != 200:
        _fail(resp, ref=artifact_id)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2, default=str))
        return
    # GET /data answers the manifest's ``mode``; ``data_mode`` is the
    # settings-route name for the same value.
    typer.echo(f"data_mode={body.get('mode')}")
    if body.get("computed_on_read"):
        for q in body.get("queries") or []:
            typer.echo(f"  {q.get('name')} — computed on read: agnes artifact query {artifact_id} {q.get('name')}")
        return
    for q in body.get("queries") or []:
        snap = (body.get("snapshots") or {}).get(q.get("name")) or {}
        refreshed_at = snap.get("refreshed_at") or "never"
        rows = snap.get("row_count")
        typer.echo(
            f"  {q.get('name')} — refreshed_at={refreshed_at} rows={rows}{_verification_suffix(snap.get('verification'))}"
            f"{_missing_columns_suffix(q.get('missing_columns'))}{_error_code_suffix(snap)}"
        )


@artifact_app.command("data-status", rich_help_panel=_SECTION_LIVE_DATA)
def data_status(
    artifact_id: str = _ARTIFACT_REF,
    version: int | None = typer.Option(None, "--version", help="Version number (default: the current one)"),
    as_json: bool = typer.Option(False, "--json", help="Print the full status as JSON"),
):
    """Show whether an artifact's live data loaded and how long each query took.

    Lists each query's state, row count, refresh time and duration: the run
    behind the numbers shown and the latest attempt, failed ones included.
    It never runs a query. Results each reader computes for themselves are
    shown only in that person's own browser, so a personal access token or
    an agent sees scope none. The status lives on the server and is never
    pulled locally; text output ends with source: server.
    """
    resp = api_get(f"{_BASE}/{artifact_id}/live-data-status", params={"version": version} if version else None)
    if resp.status_code != 200:
        _fail(resp, ref=artifact_id)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps({**body, "origin": "server"}, indent=2, default=str))
        return
    reason = f" reason={body['reason']}" if body.get("reason") else ""
    typer.echo(f"v{body.get('version')} data_mode={body.get('mode')} scope={body.get('scope')}{reason}")
    for q in body.get("queries") or []:
        error = q.get("error") or {}
        typer.echo(
            f"  {q.get('name')} — {q.get('state')} rows={_or_dash(q.get('row_count'))}"
            f" refreshed_at={q.get('refreshed_at') or 'never'}"
            f" took={_ms(q.get('result_duration_ms'))}"
            f" last_attempt={q.get('last_attempt_status') or '-'} ({_ms(q.get('last_attempt_duration_ms'))})"
            + (f" error={error.get('code')}: {error.get('message')}" if error else "")
            + (f" refused={q['refusal_kind']}" if q.get("refusal_kind") else "")
        )
    for label, key in (
        ("withheld", "withheld"),
        ("failed updates", "failed_updates"),
        ("not computed", "not_computed"),
    ):
        names = [str(name) for name in body.get(key) or []]
        if names:
            typer.echo(f"  {label}: {', '.join(names)}")
    last_error = body.get("last_error") or {}
    if last_error:
        typer.echo(f"  last error: {last_error.get('query') or '-'}: {last_error.get('message')}")
    refresh_state = (body.get("refresh") or {}).get("state")
    if refresh_state and refresh_state != "idle":
        typer.echo(f"  refresh: {refresh_state}")
    typer.echo("source: server")


def _or_dash(value: Any) -> str:
    return "-" if value is None else str(value)


def _ms(value: Any) -> str:
    return "-" if value is None else f"{value} ms"


def _error_code_suffix(snapshot: dict) -> str:
    code = snapshot.get("error_code")
    return f" error={code}: {snapshot.get('last_error') or ''}" if code else ""


def _verification_label(verification: dict | None) -> str:
    if not verification or not verification.get("status"):
        return ""
    reason = verification.get("reason")
    label = f"{verification['status']} ({reason})" if reason else str(verification["status"])
    return label + _missing_columns_suffix(verification.get("missing_columns"))


def _missing_columns_suffix(missing: dict[str, list[str]] | None) -> str:
    names = qualified(missing)
    return f", input columns missing in every row: {', '.join(names)}" if names else ""


def _verification_suffix(verification: dict | None) -> str:
    label = _verification_label(verification)
    return f" verification={label}" if label else ""


def _print_code_review(row: dict) -> None:
    author = row.get("author") or {}
    typer.echo(
        f"v{row.get('version')} data_mode={row.get('data_mode')} review={row.get('state') or 'none'} "
        f"data_released={row.get('data_released')} reviewer={row.get('reviewer') or '-'}"
    )
    typer.echo(
        f"  author={author.get('user_id') or '-'} approved_author={author.get('approved')}"
        + ("" if author.get("approved") else f' (an Admin adds them to "{author.get("group")}")')
    )
    if not row.get("automatic"):
        typer.echo("  no automatic check on this instance: an Admin approves each version")
    if row.get("readers_message"):
        typer.echo(f"  {row['readers_message']}")
    if row.get("note"):
        typer.echo(f"  note: {row['note']}")
    for finding in row.get("findings") or []:
        typer.echo(
            f"  [{finding.get('severity')}] {finding.get('where')}: {finding.get('why')}"
            + (f" (trace: {finding['trace']})" if finding.get("trace") else "")
        )


@artifact_app.command("code-review", rich_help_panel=_SECTION_LIVE_DATA)
def code_review(
    artifact_id: str = _ARTIFACT_REF,
    version: int | None = typer.Option(None, "--version", help="Version number (default: the head)"),
    rerun: bool = typer.Option(
        False, "--rerun", help="Ask for a fresh check (Editors: only a failed one; admins: any)"
    ),
    as_json: bool = typer.Option(False, "--json"),
):
    """Show the security check that live data for each reader waits for.

    Show the security check "Each reader sees their own" live data waits
    for — per version — and whether its author is an approved live-data
    author; `--rerun` asks for a fresh check.
    """
    if rerun:
        resp = api_post(f"{_BASE}/{artifact_id}/code-review/rerun", json={"version": version})
    else:
        resp = api_get(f"{_BASE}/{artifact_id}/code-review", params={"version": version} if version else None)
    if resp.status_code != 200:
        _fail(resp, ref=artifact_id)
    row = resp.json()
    if as_json:
        typer.echo(json.dumps(row, indent=2, default=str))
        return
    _print_code_review(row)


@artifact_app.command("data-settings", rich_help_panel=_SECTION_LIVE_DATA)
def data_settings(
    artifact_id: str = _ARTIFACT_REF,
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
    lock: list[str] = typer.Option(
        [], "--lock", help="Keep this certified query entry on its currently certified version (repeatable)"
    ),
    unlock: list[str] = typer.Option(
        [], "--unlock", help="Let this certified query entry follow the newest certified version again (repeatable)"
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
    both = sorted(set(lock) & set(unlock))
    if both:
        typer.echo(f"--lock and --unlock name the same query: {', '.join(both)}", err=True)
        raise typer.Exit(2)
    if lock or unlock:
        fields["certified_locks"] = {**dict.fromkeys(lock, True), **dict.fromkeys(unlock, False)}
    if fields:
        resp = api_put(f"{_BASE}/{artifact_id}/data-settings", json=fields)
    else:
        resp = api_get(f"{_BASE}/{artifact_id}/data-settings")
    if resp.status_code != 200:
        _fail(resp, ref=artifact_id)
    row = resp.json()
    if as_json:
        typer.echo(json.dumps(row, indent=2, default=str))
        return
    typer.echo(
        f"data_mode={row.get('data_mode')} identity={row.get('data_identity_user_id')} "
        f"cadence={row.get('refresh_min_interval_s')}s remote_allowed={row.get('remote_allowed')} "
        f"public_snapshot_allowed={row.get('public_snapshot_allowed')}"
    )
    for held in row.get("certified_locks") or []:
        notes = [
            text for key, text in (("behind", "earlier version"), ("revoked", "certification revoked")) if held.get(key)
        ]
        if not held.get("in_use"):
            notes.append("not used by the current version")
        typer.echo(
            f"locked {held.get('query_name')} certified_query={held.get('certified_query_slug')} "
            f"certified_at={held.get('certified_at')}" + (f" ({', '.join(notes)})" if notes else "")
        )


@artifact_app.command("reads", rich_help_panel=_SECTION_SHARING)
def reads(artifact_id: str = _ARTIFACT_REF, as_json: bool = typer.Option(False, "--json")):
    """Show who has read an artifact and when (managers only).

    Readership summary and recent reads. Manage-level only.
    """
    resp = api_get(f"{_BASE}/{artifact_id}/reads")
    if resp.status_code != 200:
        _fail(resp, ref=artifact_id)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2, default=str))
        return
    summary = body.get("summary") or {}
    typer.echo(f"total={summary.get('total', 0)} unique_readers={summary.get('unique_readers', 0)}")
    names: dict[str, str] = {}
    for reader in body.get("readers") or []:
        key = reader.get("guest_id") or reader.get("user_id")
        if not key:
            continue
        names[key] = reader.get("name") or reader.get("email") or key
    for r in body.get("recent") or []:
        key = r.get("guest_id") or r.get("user_id")
        who = names.get(key, key) if key else "anonymous"
        typer.echo(f"  {r.get('read_at')} v{r.get('version_number')} {who} ({r.get('source')})")


@artifact_app.command("visits", rich_help_panel=_SECTION_SHARING)
def visits(
    artifact_id: str = _ARTIFACT_REF,
    include_uninteracted: bool = typer.Option(
        False, "--include-uninteracted", help="Also list visits with no trusted input, such as a link scanner."
    ),
    limit: int = typer.Option(50, "--limit", min=1, max=200, help="Rows to return."),
    offset: int = typer.Option(0, "--offset", min=0, help="Rows to skip."),
    as_json: bool = typer.Option(False, "--json"),
):
    """Show measured visits with the reader, time and scroll (managers only)."""
    resp = api_get(
        f"{_BASE}/{artifact_id}/visits",
        params={"include_uninteracted": include_uninteracted, "limit": limit, "offset": offset},
    )
    if resp.status_code != 200:
        _fail(resp, ref=artifact_id)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2, default=str))
        return
    typer.echo(f"total={body.get('total', 0)}")
    for row in body.get("visits") or []:
        label = ",".join(f"{key}={value}" for key, value in (row.get("utm") or {}).items()) or "-"
        scroll = row.get("scroll_max_pct")
        depth = "not measurable" if scroll is None else f"{scroll}%"
        where = row.get("page_title") or "home"
        reader = (row.get("reader") or {}).get("name") or "Anonymous"
        typer.echo(f"  {row.get('started_at')} {reader} {label} {where} {row.get('active_seconds')}s {depth}")


@artifact_app.command("utm-link", rich_help_panel=_SECTION_SHARING)
def utm_link(
    artifact_id: str = _ARTIFACT_REF,
    source: str | None = typer.Option(None, "--source", help="utm_source."),
    medium: str | None = typer.Option(None, "--medium", help="utm_medium."),
    campaign: str | None = typer.Option(None, "--campaign", help="utm_campaign."),
    term: str | None = typer.Option(None, "--term", help="utm_term."),
    content: str | None = typer.Option(None, "--content", help="utm_content."),
    as_json: bool = typer.Option(False, "--json"),
):
    """Print a labelled public link. Stores nothing on the server.

    A label names a channel, not a person; a forwarded link carries it too.
    """
    from src.artifacts.utm import build_utm_link

    resp = api_get(f"{_BASE}/{artifact_id}")
    if resp.status_code != 200:
        _fail(resp, ref=artifact_id)
    artifact = resp.json()
    if artifact.get("visibility") != "public" or not artifact.get("url"):
        typer.echo("This artifact has no public link; set its visibility to public first.", err=True)
        raise typer.Exit(1)
    try:
        link = build_utm_link(
            artifact["url"],
            {
                "utm_source": source,
                "utm_medium": medium,
                "utm_campaign": campaign,
                "utm_term": term,
                "utm_content": content,
            },
        )
    except ValueError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1) from exc
    if as_json:
        typer.echo(json.dumps({"artifact_id": artifact.get("id"), "url": link}, indent=2))
        return
    typer.echo(link)


# ---------------------------------------------------------------------------
# change webhooks (wave 2 Task 7, spec §3)
# ---------------------------------------------------------------------------

webhook_app = typer.Typer(help="Manage an artifact's change webhooks.", no_args_is_help=True)
artifact_app.add_typer(webhook_app, name="webhook", rich_help_panel=_SECTION_FOLLOW)


@webhook_app.command("list")
def webhook_list(artifact_id: str = _ARTIFACT_REF, as_json: bool = typer.Option(False, "--json")):
    """List an artifact's registered webhooks."""
    resp = api_get(f"{_BASE}/{artifact_id}/webhooks")
    if resp.status_code != 200:
        _fail(resp, ref=artifact_id)
    body = resp.json()
    rows = body.get("data", [])
    if as_json:
        typer.echo(json.dumps(body, indent=2, default=str))
        return
    if not rows:
        typer.echo("No webhooks.")
        return
    for w in rows:
        header = f" — auth header: {w.get('auth_header_name')} (set)" if w.get("auth_header_set") else ""
        typer.echo(f"[{w.get('id')}] {w.get('url')} — events={w.get('events')}{header}")


@webhook_app.command("add")
def webhook_add(
    artifact_id: str = _ARTIFACT_REF,
    url: str = typer.Option(..., "--url"),
    events: str = typer.Option(
        "read,version,comment",
        "--events",
        help="Comma-separated subset of read,version,comment,expiry,final,engagement,certification (final: opt-in creation-phase completion, when enabled; engagement: opt-in, a measured visit closed; certification: opt-in, a certified query it uses was certified again)",
    ),
    header: str | None = typer.Option(None, "--header", help=auth_header_lib.HEADER_HELP),
    header_stdin: bool = typer.Option(False, "--header-stdin", help=auth_header_lib.HEADER_STDIN_HELP),
    as_json: bool = typer.Option(False, "--json"),
):
    """Register one change webhook. The signing secret is shown ONCE."""
    event_list = [e.strip() for e in events.split(",") if e.strip()]
    body: dict = {"url": url, "events": event_list}
    auth_header = auth_header_lib.header_from_options(header, header_stdin)
    if auth_header is not None:
        body["auth_header"] = auth_header
    resp = api_post(f"{_BASE}/{artifact_id}/webhooks", json=body)
    if resp.status_code != 201:
        _fail(resp, ref=artifact_id)
    row = resp.json()
    if as_json:
        typer.echo(json.dumps(row, indent=2, default=str))
        return
    typer.echo(f"webhook {row.get('id')} — {url}")
    if row.get("auth_header_set"):
        typer.echo(f"auth header: {row.get('auth_header_name')} (set)")
    secret = row.get("secret")
    if secret:
        typer.echo(f"secret: {secret}")
        typer.echo("(shown once — save it now)")


@webhook_app.command("remove")
def webhook_remove(artifact_id: str = _ARTIFACT_REF, webhook_id: str = typer.Argument(...)):
    """Delete a webhook."""
    resp = api_delete(f"{_BASE}/{artifact_id}/webhooks/{webhook_id}")
    if resp.status_code != 204:
        _fail(resp, ref=artifact_id)
    typer.echo(f"webhook {webhook_id} removed")


@webhook_app.command("test")
def webhook_test(
    artifact_id: str = _ARTIFACT_REF,
    webhook_id: str = typer.Argument(...),
    as_json: bool = typer.Option(False, "--json"),
):
    """Send one test delivery now and show how the receiver answered."""
    resp = api_post(f"{_BASE}/{artifact_id}/webhooks/{webhook_id}/test", json={})
    if resp.status_code != 200:
        _fail(resp, ref=artifact_id)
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


# Readers' watches — their own module (cli/commands/artifact_watch.py).
from cli.commands.artifact_access import access_requests_app as _access_requests_app
from cli.commands.artifact_decision import decision_app as _decision_app
from cli.commands.artifact_follow import events as _events_command
from cli.commands.artifact_follow import follow_app as _follow_app
from cli.commands.artifact_recent import recent_app as _recent_app
from cli.commands.artifact_transfer import transfer_app as _transfer_app
from cli.commands.artifact_watch import channel_app as _watch_channel_app
from cli.commands.artifact_watch import watch_app as _watch_app
from cli.commands.artifact_watch import webhook_test_url as _webhook_test_url
from cli.commands.personal_agent import updates_app as _updates_app

artifact_app.add_typer(_watch_channel_app, name="channel", rich_help_panel=_SECTION_FOLLOW)
artifact_app.add_typer(_watch_app, name="watch", rich_help_panel=_SECTION_FOLLOW)
artifact_app.add_typer(_follow_app, name="follow", rich_help_panel=_SECTION_FOLLOW)
artifact_app.add_typer(_recent_app, name="recent", rich_help_panel=_SECTION_FIND)
artifact_app.add_typer(_updates_app, name="updates", rich_help_panel=_SECTION_FOLLOW)
artifact_app.command("events", rich_help_panel=_SECTION_FOLLOW)(_events_command)
artifact_app.add_typer(_decision_app, name="decision", rich_help_panel=_SECTION_REVIEW)
artifact_app.add_typer(_access_requests_app, name="access-requests", rich_help_panel=_SECTION_SHARING)
artifact_app.add_typer(_transfer_app, name="transfer", rich_help_panel=_SECTION_SHARING)
webhook_app.command("test-url")(_webhook_test_url)


__all__ = ["artifact_app"]

from cli.commands.artifact_space import pinned_head_notice
from cli.commands.artifact_space import space_app as _space_app

artifact_app.add_typer(_space_app, name="space", rich_help_panel=_SECTION_FIND)

from cli.commands.artifact_page import page_app as _page_app

artifact_app.add_typer(_page_app, name="page", rich_help_panel=_SECTION_FIND)

from cli.commands.artifact_sheet import sheet_app as _sheet_app

artifact_app.add_typer(_sheet_app, name="sheet", rich_help_panel=_SECTION_PUBLISH)

from cli.commands.artifact_brain import brain_app as _brain_app
from cli.commands.artifact_asset import asset_app as _asset_app

artifact_app.add_typer(_brain_app, name="brain", rich_help_panel=_SECTION_SHARING)

artifact_app.add_typer(_asset_app, name="asset", rich_help_panel=_SECTION_FIND)

from cli.commands.artifact_agent_access import agent_access_app as _agent_access_app

artifact_app.add_typer(_agent_access_app, name="agent-access", rich_help_panel=_SECTION_SHARING)

from cli.commands.artifact_guest import guests_app as _guests_app

artifact_app.add_typer(_guests_app, name="guests", rich_help_panel=_SECTION_SHARING)
