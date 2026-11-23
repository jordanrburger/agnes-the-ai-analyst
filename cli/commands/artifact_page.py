from __future__ import annotations

import json
from pathlib import Path

import typer

from cli.client import api_delete, api_get, api_post, api_put
from cli.commands.artifact_space import _ARTIFACT, _check, pinned_head_notice
from cli.lib.properties_file import read_properties_file
from cli.lib.user_input import read_user_text

page_app = typer.Typer(help="Read and publish Markdown or HTML pages within an artifact.", no_args_is_help=True)


def _content(markdown: Path | None, html: Path | None, markdown_source: Path | None) -> dict:
    if (
        (markdown is None) == (html is None)
        or (html is not None and markdown_source is None)
        or (markdown is not None and markdown_source is not None)
    ):
        raise typer.BadParameter("Supply --markdown or --html with --markdown-source")
    return {
        name: read_user_text(path)
        for name, path in (("markdown", markdown), ("html", html), ("markdown_source", markdown_source))
        if path is not None
    }


def _metadata(summary: str | None, keywords: str | None) -> dict:
    body: dict = {}
    if summary is not None:
        body["summary"] = summary
    if keywords is not None:
        body["keywords"] = [word.strip() for word in keywords.split(",") if word.strip()]
    return body


def _print_properties(properties: dict | None) -> None:
    from src.artifacts.agent_access import fence_untrusted

    lines = [
        f"property {key}: {json.dumps(value, ensure_ascii=False) if not isinstance(value, str) else value}"
        for key, value in sorted((properties or {}).items())
    ]
    if lines:
        typer.echo(fence_untrusted("\n".join(lines)))


def _output(response, artifact_id: str, as_json: bool, *, published: bool = False) -> None:
    _check(response, artifact_id)
    if response.status_code == 204:
        typer.echo("Done.")
        return
    from src.artifacts.agent_access import fence_properties

    body = fence_properties(response.json())
    if as_json:
        typer.echo(json.dumps({**body, "source": "server"}, indent=2, default=str))
        return
    for row in body.get("data", [body]):
        typer.echo(f"{row.get('id', row.get('number', ''))}  {row.get('title', '')}")
    typer.echo("source: server")
    for notice in body.get("notices") or []:
        typer.echo(f"note: {notice.get('message')}", err=True)
    if published:
        pinned_head_notice(body, artifact_id, body.get("published_version"))


@page_app.command("list", rich_help_panel="Read")
def list_pages(
    artifact_id: str = _ARTIFACT,
    include_trashed: bool = typer.Option(False, "--include-trashed"),
    as_json: bool = typer.Option(False, "--json"),
):
    """List pages within an artifact.

    Server-only: pages and their history are server app-state, never pulled locally.
    """
    _output(
        api_get(f"/api/artifacts/{artifact_id}/pages", params={"include_trashed": include_trashed}),
        artifact_id,
        as_json,
    )


@page_app.command("show", rich_help_panel="Read")
def show(
    artifact_id: str = _ARTIFACT, page_id: str = typer.Argument(...), as_json: bool = typer.Option(False, "--json")
):
    """Show page metadata.

    Server-only: pages and their history are server app-state, never pulled locally.
    """
    response = api_get(f"/api/artifacts/{artifact_id}/pages/{page_id}")
    _output(response, artifact_id, as_json)
    if not as_json and response.status_code == 200:
        _print_properties(response.json().get("properties"))


@page_app.command("read", rich_help_panel="Read")
def read(
    artifact_id: str = _ARTIFACT,
    page_id: str = typer.Argument(...),
    version: int | None = typer.Option(None, min=1),
    offset: int = typer.Option(0, min=0),
    limit: int = typer.Option(40000, min=1, max=200000),
    representation: str = typer.Option("source_markdown"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Read one page, using the returned next_offset to continue.

    Server-only: page content is stored on the server, never pulled locally.
    """
    from src.artifacts.agent_access import fence_untrusted

    params = {"offset": offset, "limit": limit, "representation": representation}
    if version is not None:
        params["version"] = version
    response = api_get(f"/api/artifacts/{artifact_id}/pages/{page_id}/content", params=params)
    _check(response, artifact_id)
    from src.artifacts.agent_access import fence_properties

    raw_properties = response.json().get("properties")
    body = fence_properties(response.json())
    body.update(source="server", untrusted=True)
    body["content"] = fence_untrusted(body["content"])
    if as_json:
        typer.echo(json.dumps(body, indent=2, default=str))
    else:
        typer.echo(body["content"])
        _print_properties(raw_properties)
        if body.get("truncated"):
            typer.echo(f"Continue with --offset {body['next_offset']}")
        typer.echo("source: server")


@page_app.command("create", rich_help_panel="Write")
def create(
    artifact_id: str = _ARTIFACT,
    title: str = typer.Option(...),
    markdown: Path | None = typer.Option(None, exists=True, dir_okay=False),
    html: Path | None = typer.Option(None, exists=True, dir_okay=False),
    markdown_source: Path | None = typer.Option(None, exists=True, dir_okay=False),
    summary: str | None = typer.Option(None, help="One or two sentences shown in lists and search."),
    keywords: str | None = typer.Option(None, help="Comma-separated keywords; an empty value means none."),
    properties_file: Path | None = typer.Option(
        None, "--properties-file", exists=True, dir_okay=False, help="JSON object of properties for the first revision."
    ),
    parent: str | None = typer.Option(
        None, "--parent", help="Page to create this page under; leaving it out or `home` puts it at the top level."
    ),
    page_id: str | None = typer.Option(
        None, "--page-id", help="An id from `agnes artifact page reserve-ids`; leave it out to let the server pick one."
    ),
    as_json: bool = typer.Option(False, "--json"),
):
    """Create a Markdown or HTML subpage using its parent artifact's permissions."""
    properties = read_properties_file(properties_file)
    _output(
        api_post(
            f"/api/artifacts/{artifact_id}/pages",
            json={
                "title": title,
                **_content(markdown, html, markdown_source),
                **_metadata(summary, keywords),
                **({"properties": properties} if properties is not None else {}),
                **({"parent_page_id": parent} if parent is not None else {}),
                **({"page_id": page_id} if page_id is not None else {}),
            },
        ),
        artifact_id,
        as_json,
    )


@page_app.command("reserve-ids", rich_help_panel="Write")
def reserve_ids(
    artifact_id: str = _ARTIFACT,
    count: int = typer.Option(1, "--count", min=1, max=100, help="How many page ids to reserve, 1 to 100."),
    as_json: bool = typer.Option(False, "--json"),
):
    """Reserve page ids so pages that link to each other are each published once.

    Write agnes-page:<id> links with the reserved ids, then create each page with --page-id.
    Nothing is stored; an unused id costs nothing and works only for this artifact.
    """
    response = api_post(f"/api/artifacts/{artifact_id}/pages/reserved-ids", json={"count": count})
    _check(response, artifact_id)
    body = response.json()
    if as_json:
        typer.echo(json.dumps({**body, "source": "server"}, indent=2))
        return
    for page_id in body["page_ids"]:
        typer.echo(page_id)


@page_app.command("move", rich_help_panel="Write")
def move(
    artifact_id: str = _ARTIFACT,
    page_id: str = typer.Argument(...),
    parent: str = typer.Option(..., "--parent", help="Page to move this page under, or `home` for the top level."),
    position: int | None = typer.Option(None, "--position", min=0, help="Place among its siblings; default is last."),
    as_json: bool = typer.Option(False, "--json"),
):
    """Move a page under another page of the same artifact, or to the top level.

    A page cannot go under itself or one of its descendants, and the tree is limited to 11 levels.
    """
    _output(
        api_post(
            f"/api/artifacts/{artifact_id}/pages/{page_id}/move",
            json={"parent_page_id": None if parent == "home" else parent, "position": position},
        ),
        artifact_id,
        as_json,
    )


@page_app.command("update", rich_help_panel="Write")
def update(
    artifact_id: str = _ARTIFACT,
    page_id: str = typer.Argument(...),
    markdown: Path | None = typer.Option(None, exists=True, dir_okay=False),
    html: Path | None = typer.Option(None, exists=True, dir_okay=False),
    markdown_source: Path | None = typer.Option(None, exists=True, dir_okay=False),
    base_version: int = typer.Option(..., min=1),
    title: str | None = typer.Option(None),
    note: str | None = typer.Option(None),
    summary: str | None = typer.Option(None, help="One or two sentences shown in lists and search."),
    keywords: str | None = typer.Option(
        None, help="Comma-separated keywords; an empty value clears them, leaving it out keeps the current ones."
    ),
    properties_file: Path | None = typer.Option(
        None,
        "--properties-file",
        exists=True,
        dir_okay=False,
        help="JSON object of properties for this revision. Left out keeps the base revision's; {} clears them.",
    ),
    as_json: bool = typer.Option(False, "--json"),
):
    """Publish against this page's latest version; refuse a stale base."""
    properties = read_properties_file(properties_file)
    _output(
        api_post(
            f"/api/artifacts/{artifact_id}/pages/{page_id}/versions",
            json={
                **_content(markdown, html, markdown_source),
                "base_version": base_version,
                "title": title,
                "note": note,
                **_metadata(summary, keywords),
                **({"properties": properties} if properties is not None else {}),
            },
        ),
        artifact_id,
        as_json,
        published=True,
    )


@page_app.command("versions", rich_help_panel="Read")
def versions(
    artifact_id: str = _ARTIFACT, page_id: str = typer.Argument(...), as_json: bool = typer.Option(False, "--json")
):
    """List page history.

    Server-only: pages and their history are server app-state, never pulled locally.
    """
    _output(api_get(f"/api/artifacts/{artifact_id}/pages/{page_id}/versions"), artifact_id, as_json)


@page_app.command("links", rich_help_panel="Read")
def links(
    artifact_id: str = _ARTIFACT, page_id: str = typer.Argument(...), as_json: bool = typer.Option(False, "--json")
):
    """Show the pages one page links to and the pages that link to it.

    Server-only: stored page links are server app-state, never pulled locally.
    """
    response = api_get(f"/api/artifacts/{artifact_id}/pages/{page_id}/links")
    _check(response, artifact_id)
    body = response.json()
    if as_json:
        typer.echo(json.dumps({**body, "source": "server"}, indent=2, default=str))
        return
    typer.echo("Links from this page:")
    for row in body["outgoing"]:
        typer.echo(f"  {row.get('page_id') or row['target']}  {row.get('title') or ''}  [{row['state']}]")
    typer.echo("Pages that link here:")
    for row in body["backlinks"]:
        typer.echo(f"  {row['page_id']}  {row['title']}")
    if body["indexing"]:
        typer.echo("Some stored links are still being indexed; run again shortly.")
    elif body["truncation"] == "links":
        typer.echo("This page has more links than the cap (artifacts.limits.max_links_per_revision); the list is cut.")
    elif body["truncation"] == "budget":
        typer.echo("This page is too large to scan completely; links past its first 512,000 characters are not listed.")
    elif not body["complete"]:
        typer.echo("Other pages have more links than are tracked, so the backlinks may be incomplete.")
    typer.echo("source: server")


_SOURCE_LABELS = {
    "markdown": "Markdown",
    "html_companion": "Markdown companion of the HTML",
    "composed_reading": "reading text of the composed artifact",
}


def _source_label(kind: str | None) -> str:
    return _SOURCE_LABELS.get(kind or "", "no Markdown source")


@page_app.command("outline", rich_help_panel="Read")
def outline(
    artifact_id: str = _ARTIFACT,
    page_id: str = typer.Argument(...),
    version: int | None = typer.Option(None, min=1),
    as_json: bool = typer.Option(False, "--json"),
):
    """List the sections of a page with their ids and hashes.

    A Markdown page, an HTML page or home with a Markdown companion, and a composed artifact
    list sections; the text-from line says which. Only Markdown sections can be replaced.

    Server-only: stored outlines are server app-state, never pulled locally.
    """
    params = {"version": version} if version is not None else None
    response = api_get(f"/api/artifacts/{artifact_id}/pages/{page_id}/outline", params=params)
    _check(response, artifact_id)
    body = response.json()
    body.update(source="server", untrusted=True)
    if as_json:
        typer.echo(json.dumps(body, indent=2, default=str))
        return
    typer.echo(f"revision {body['version']}  status {body['status']}  sha256 {body['source_sha256']}")
    typer.echo(f"text from: {_source_label(body.get('source_kind'))}")
    for row in body["sections"]:
        typer.echo(
            f"{'  ' * max(row['level'] - 1, 0)}{row['id']}  h{row['level']}  {row['sha256'][:12]}  {row['heading']}"
        )
    typer.echo("source: server")


@page_app.command("section", rich_help_panel="Read")
def section(
    artifact_id: str = _ARTIFACT,
    page_id: str = typer.Argument(...),
    section_id: str = typer.Argument(...),
    version: int | None = typer.Option(None, min=1),
    offset: int = typer.Option(0, min=0),
    limit: int = typer.Option(40000, min=1, max=200000),
    as_json: bool = typer.Option(False, "--json"),
):
    """Read one section of a page, using the returned next_offset to continue.

    Server-only: page content is stored on the server, never pulled locally.
    """
    from src.artifacts.agent_access import fence_untrusted

    params: dict = {"offset": offset, "limit": limit}
    if version is not None:
        params["version"] = version
    response = api_get(f"/api/artifacts/{artifact_id}/pages/{page_id}/sections/{section_id}", params=params)
    _check(response, artifact_id)
    body = response.json()
    body.update(source="server", untrusted=True)
    body["content"] = fence_untrusted(body["content"])
    if as_json:
        typer.echo(json.dumps(body, indent=2, default=str))
        return
    typer.echo(f"sha256 {body['section']['sha256']}  revision {body['version']}")
    typer.echo(f"text from: {_source_label(body.get('source_kind'))}")
    typer.echo(body["content"])
    if body.get("truncated"):
        typer.echo(f"Continue with --offset {body['next_offset']}")
    typer.echo("source: server")


@page_app.command("section-update", rich_help_panel="Write")
def section_update(
    artifact_id: str = _ARTIFACT,
    page_id: str = typer.Argument(...),
    section_id: str = typer.Argument(...),
    markdown: Path = typer.Option(..., exists=True, dir_okay=False, help="The whole new section, heading included."),
    expected_sha256: str = typer.Option(..., help="The sha256 of the section as you read it."),
    base_version: int = typer.Option(..., min=1, help="The revision you read the section from."),
    idempotency_key: str | None = typer.Option(
        None, help="Reuse the same key to retry safely; a fresh one is generated and printed when left out."
    ),
    note: str | None = typer.Option(None),
    title: str | None = typer.Option(None),
    summary: str | None = typer.Option(None, help="Leaving it out keeps the current summary."),
    keywords: str | None = typer.Option(
        None, help="Comma-separated keywords; an empty value clears them, leaving it out keeps the current ones."
    ),
    as_json: bool = typer.Option(False, "--json"),
):
    """Replace one section of a Markdown page and publish a new full revision."""
    import uuid

    key = idempotency_key or uuid.uuid4().hex
    if idempotency_key is None:
        typer.echo(f"idempotency key: {key}", err=True)
    try:
        text = markdown.read_bytes().decode("utf-8")
    except UnicodeDecodeError as exc:
        raise typer.BadParameter("The section file is not valid UTF-8") from exc
    body = {
        "expected_sha256": expected_sha256,
        "markdown": text,
        "base_version": base_version,
        "idempotency_key": key,
        **({"note": note} if note is not None else {}),
        **({"title": title} if title is not None else {}),
        **_metadata(summary, keywords),
    }
    response = api_put(f"/api/artifacts/{artifact_id}/pages/{page_id}/sections/{section_id}", json=body)
    _check(response, artifact_id)
    result = response.json()
    if as_json:
        typer.echo(json.dumps({**result, "source": "server"}, indent=2, default=str))
        return
    typer.echo(f"Published revision {result['revision']}{' (replayed)' if result['replayed'] else ''}.")
    typer.echo("source: server")
    pinned_head_notice(result, artifact_id, result.get("published_version"))


@page_app.command("convert-media", rich_help_panel="Write")
def convert_media(
    artifact_id: str = _ARTIFACT,
    page_id: str = typer.Argument(...),
    base_version: int = typer.Option(
        ..., min=1, help="The newest revision of the page, which the conversion is based on."
    ),
    idempotency_key: str | None = typer.Option(
        None, help="Reuse the same key to retry safely; a fresh one is generated and printed when left out."
    ),
    note: str | None = typer.Option(None),
    as_json: bool = typer.Option(False, "--json"),
):
    """Turn the inline base64 media of a page into stored assets."""
    import uuid

    key = idempotency_key or uuid.uuid4().hex
    if idempotency_key is None:
        typer.echo(f"idempotency key: {key}", err=True)
    body = {"base_version": base_version, "idempotency_key": key, **({"note": note} if note is not None else {})}
    response = api_post(f"/api/artifacts/{artifact_id}/pages/{page_id}/convert-media", json=body)
    _check(response, artifact_id)
    result = response.json()
    if as_json:
        typer.echo(json.dumps({**result, "source": "server"}, indent=2, default=str))
        return
    if result["published_version"] is None:
        typer.echo("Nothing to convert; no revision was published.")
    else:
        replayed = " (replayed)" if result["replayed"] else ""
        typer.echo(
            f"Published revision {result['published_version']}{replayed}: converted {result['converted']}, "
            f"uploaded {result['uploaded']}, removed {result['inline_bytes_removed']} bytes of inline media."
        )
    for reason, count in sorted(result["skipped"].items()):
        typer.echo(f"skipped {reason}: {count}")
    typer.echo("source: server")
    pinned_head_notice(result, artifact_id, result.get("published_version"))


@page_app.command("trash", rich_help_panel="Bin")
def trash(artifact_id: str = _ARTIFACT, page_id: str = typer.Argument(...)):
    """Move a subpage to the bin without deleting its history."""
    _output(api_delete(f"/api/artifacts/{artifact_id}/pages/{page_id}"), artifact_id, False)


@page_app.command("restore", rich_help_panel="Bin")
def restore(artifact_id: str = _ARTIFACT, page_id: str = typer.Argument(...)):
    """Restore a subpage from the bin."""
    _output(api_post(f"/api/artifacts/{artifact_id}/pages/{page_id}/restore"), artifact_id, False)
