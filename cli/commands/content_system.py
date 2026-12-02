from __future__ import annotations

import json
from pathlib import Path

import typer

from cli.client import api_get, api_post, api_put
from cli.fixed_width import column_width, fixed_width_row
from cli.lib.user_input import read_user_text

content_system_app = typer.Typer(
    help="Content systems: ways of composing and writing an artifact (outline, method, voice, checklist)",
    no_args_is_help=True,
)

_BASE = "/api/content-systems"
_STORE = "/api/store/entities"


def _fail(resp) -> None:
    try:
        body = resp.json()
    except ValueError:
        body = None
    detail = body.get("detail") if isinstance(body, dict) else None
    disabled = isinstance(detail, dict) and detail.get("error") == "artifacts_disabled"
    if isinstance(detail, dict):
        message = detail.get("message") or detail.get("code") or detail.get("error") or f"HTTP {resp.status_code}"
        typer.echo(f"Error: {message} (HTTP {resp.status_code})", err=True)
        if detail.get("hint"):
            typer.echo(f"  hint: {detail['hint']}", err=True)
        for finding in detail.get("findings") or []:
            typer.echo(f"  - {finding.get('path') or '(payload)'}: {finding.get('message')}", err=True)
        for issue in detail.get("issues") or []:
            typer.echo(f"  - {issue.get('file')}: {issue.get('hint')}", err=True)
    elif isinstance(detail, str) and detail:
        typer.echo(f"Error: {detail} (HTTP {resp.status_code})", err=True)
    else:
        typer.echo(f"Error (HTTP {resp.status_code}): {resp.text or ''}", err=True)
    if resp.status_code == 404 and not disabled:
        typer.echo("No such content system. List them with: agnes content-system list", err=True)
    raise typer.Exit(1)


def _read(path: Path) -> str:
    try:
        return read_user_text(path)
    except OSError as exc:
        typer.echo(f"Could not read {path}: {exc}", err=True)
        raise typer.Exit(2) from exc


def _payload(path: Path) -> dict:
    try:
        return json.loads(_read(path))
    except json.JSONDecodeError as exc:
        typer.echo(f"{path} is not JSON: {exc}", err=True)
        raise typer.Exit(2) from exc


@content_system_app.command("list")
def list_content_systems(
    kind: str | None = typer.Option(None, "--kind", help="structure (document types) or style (writing styles)"),
    limit: int = typer.Option(50, "--limit"),
    as_json: bool = typer.Option(False, "--json"),
):
    """The content systems you can write in: built-in starters and approved Store ones."""
    params: dict = {"limit": limit}
    if kind is not None:
        params["kind"] = kind
    resp = api_get(_BASE, params=params)
    if resp.status_code != 200:
        _fail(resp)
    rows = resp.json().get("content_systems", [])
    if as_json:
        typer.echo(json.dumps(rows, indent=2, default=str))
        return
    if not rows:
        typer.echo("No content systems available.")
        return
    widths = (min(56, column_width(44, (row.get("ref") for row in rows))), 9)
    typer.echo(fixed_width_row(widths, "REF", "ORIGIN", "TITLE"))
    for row in rows:
        typer.echo(fixed_width_row(widths, row.get("ref"), row.get("kind"), row.get("title")))


@content_system_app.command("show")
def show(
    ref: str = typer.Argument(..., help="agnes/<slug>@<n> or <store item id>@<version>"),
    raw: bool = typer.Option(False, "--raw", help="Print the brief without the untrusted-content fence"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Print one content system's brief (fenced as untrusted content by default)."""
    resp = api_get(f"{_BASE}/{ref.strip()}", params={"raw": "true"} if raw else None)
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2, default=str))
        return
    typer.echo(f"{body.get('title')} — {body.get('ref')} ({body.get('provenance')})")
    typer.echo(body.get("brief", ""))


@content_system_app.command("check")
def check(
    ref: str = typer.Argument(..., help="agnes/<slug>@<n> or <store item id>@<version>"),
    markdown: Path = typer.Option(..., "--markdown", exists=True, dir_okay=False, help="The draft's Markdown"),
    variant: str | None = typer.Option(None, "--variant", help="The variant the author chose"),
    has_earlier_version: bool | None = typer.Option(
        None, "--earlier-version/--no-earlier-version", help="Whether an earlier version of the document exists"
    ),
    language: str | None = typer.Option(
        None, "--language", help="ISO 639-1 language of the draft, for writing-style checks (e.g. en, cs)"
    ),
    as_json: bool = typer.Option(False, "--json"),
):
    """Check a Markdown draft against a content system: a document type's structure or a writing style's limits (Markdown source checked, not the artifact)."""
    body: dict = {"content_system": ref.strip(), "markdown": _read(markdown)}
    if language is not None:
        body["language"] = language
    if variant is not None:
        body["variant"] = variant
    if has_earlier_version is not None:
        body["has_earlier_version"] = has_earlier_version
    resp = api_post(f"{_BASE}/check", json=body)
    if resp.status_code != 200:
        _fail(resp)
    result = resp.json()
    if as_json:
        typer.echo(json.dumps(result, indent=2, default=str))
        return
    typer.echo(f"{result.get('status')}: {len(result.get('findings') or [])} finding(s). {result.get('note', '')}")
    for finding in result.get("findings") or []:
        line = f" (line {finding['line']})" if finding.get("line") else ""
        typer.echo(f"  [{finding.get('severity')}] {finding.get('code')}{line}: {finding.get('message')}")
    typer.echo("Checklist to confirm:")
    typer.echo(result.get("checklist", ""))


@content_system_app.command("import-examples")
def import_examples(as_json: bool = typer.Option(False, "--json")):
    """Admin: publish the worked examples Agnes ships for its document types and writing styles.

    Idempotent: an artifact still at its imported version gets the current shipped text as a new
    version; one that gained any later version is reported as a conflict and never touched.
    """
    resp = api_post("/api/admin/content-systems/import-examples", json={})
    if resp.status_code != 200:
        _fail(resp)
    row = resp.json()
    if as_json:
        typer.echo(json.dumps(row, indent=2, default=str))
        return
    typer.echo(f"imported: {', '.join(row.get('imported') or []) or '(none)'}")
    typer.echo(f"updated (new version added): {', '.join(row.get('updated') or []) or '(none)'}")
    typer.echo(f"skipped (already current): {', '.join(row.get('skipped') or []) or '(none)'}")
    typer.echo(f"conflicts (changed since imported, untouched): {', '.join(row.get('conflicts') or []) or '(none)'}")


@content_system_app.command("publish")
def publish(
    payload: Path = typer.Option(..., "--payload", exists=True, dir_okay=False, help="content-system.json"),
    category: str | None = typer.Option(None, "--category"),
    private: bool = typer.Option(False, "--private", help="Keep it to yourself instead of submitting for review"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Publish a content system to the Store. The server renders its SKILL.md from the payload."""
    body: dict = {"payload": _payload(payload), "access": "private" if private else "everyone"}
    if category is not None:
        body["category"] = category
    resp = api_post(f"{_STORE}/content-system", json=body)
    if resp.status_code != 201:
        _fail(resp)
    entity = resp.json()
    if as_json:
        typer.echo(json.dumps(entity, indent=2, default=str))
        return
    typer.echo(f"Published {entity.get('name')} ({entity.get('id')}) — review status: {entity.get('status', 'n/a')}")


@content_system_app.command("update")
def update(
    entity_id: str = typer.Argument(..., help="The Store item id"),
    payload: Path = typer.Option(..., "--payload", exists=True, dir_okay=False, help="content-system.json"),
    category: str | None = typer.Option(None, "--category"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Publish a new version of your content system from its payload."""
    body: dict = {"payload": _payload(payload)}
    if category is not None:
        body["category"] = category
    resp = api_put(f"{_STORE}/{entity_id}/content-system", json=body)
    if resp.status_code != 200:
        _fail(resp)
    entity = resp.json()
    if as_json:
        typer.echo(json.dumps(entity, indent=2, default=str))
        return
    typer.echo(f"Updated {entity.get('name')} ({entity.get('id')})")
