"""`agnes design-system …` — CLI over `/api/design-systems` (plan Task 9).

Design systems are catalogue-readable by every signed-in user; mutations are
owner-or-Admin (see `app/api/design_systems.py`'s module docstring). The
starter bundles under `docs/examples/design-systems/*.json` (shape
`{slug, name, description?, note?, bundle}`) are the intended input to
`register`; a bare bundle document (no wrapper) is also accepted by
`version` and `register --bundle-only`.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import typer

from cli.client import AgnesTransportError, api_delete, api_get, api_post, api_put
from cli.lib.user_input import read_user_text

design_system_app = typer.Typer(help="Manage design systems (DTCG token bundles)", no_args_is_help=True)

_BASE = "/api/design-systems"


def _fail(resp) -> None:
    try:
        body = resp.json()
    except Exception:  # noqa: BLE001 — error rendering must never itself crash
        body = None
    detail = body.get("detail") if isinstance(body, dict) else None
    if isinstance(detail, dict):
        message = detail.get("message") or detail.get("error") or f"HTTP {resp.status_code}"
        typer.echo(f"Error: {message} (HTTP {resp.status_code})", err=True)
        for finding in detail.get("findings") or []:
            typer.echo(f"  - {finding}", err=True)
        hint = detail.get("hint")
        if hint:
            typer.echo(f"  hint: {hint}", err=True)
    elif isinstance(detail, str) and detail:
        typer.echo(f"Error: {detail} (HTTP {resp.status_code})", err=True)
    elif isinstance(body, dict) and body.get("error"):
        typer.echo(f"Error: {body['error']} (HTTP {resp.status_code})", err=True)
    else:
        typer.echo(f"Error (HTTP {resp.status_code}): {resp.text or ''}", err=True)
    if resp.status_code == 404 and not (isinstance(detail, dict) and detail.get("error") == "artifacts_disabled"):
        typer.echo("No such design system. List them with: agnes design-system list", err=True)
    raise typer.Exit(1)


def _load_json(path: Path) -> dict:
    try:
        return json.loads(read_user_text(path))
    except (OSError, json.JSONDecodeError) as exc:
        typer.echo(f"Could not read {path}: {exc}", err=True)
        raise typer.Exit(2) from exc


_PAGE = 200


def _updated_at(row: dict) -> datetime:
    try:
        stamp = datetime.fromisoformat(str(row.get("updated_at")))
    except ValueError:
        return datetime.min.replace(tzinfo=UTC)
    return stamp if stamp.tzinfo else stamp.replace(tzinfo=UTC)


def _list_all(params: dict) -> list[dict]:
    by_id: dict[str, dict] = {}
    query = {**params, "order": "id", "limit": _PAGE}
    while True:
        resp = api_get(_BASE, params=query)
        if resp.status_code != 200:
            _fail(resp)
        page = resp.json().get("data", [])
        before = len(by_id)
        by_id.update((row.get("id", ""), row) for row in page)
        if len(page) < _PAGE:
            break
        if len(by_id) == before:
            typer.echo(
                f"Warning: the server ignored paging and returned only its newest {len(by_id)} design systems; "
                "upgrade the server to list them all.",
                err=True,
            )
            break
        query["after"] = page[-1]["id"]
    rows = sorted(by_id.values(), key=lambda r: r.get("id", ""))
    rows.sort(key=_updated_at, reverse=True)
    return rows


@design_system_app.command("list")
def list_design_systems(
    mine: bool = typer.Option(False, "--mine", help="Only design systems you own"),
    as_json: bool = typer.Option(False, "--json"),
):
    """The design system catalogue — readable by any signed-in user."""
    rows = _list_all({"owner": "me"} if mine else {})
    if as_json:
        typer.echo(json.dumps(rows, indent=2, default=str))
        return
    if not rows:
        typer.echo("No design systems yet.")
        return
    typer.echo(f"{'ID':<27} {'SLUG':<40} {'HEAD':<6}NAME")
    for r in rows:
        head = r.get("head_version")
        typer.echo(
            f"{r.get('id', ''):<27} {r.get('slug', ''):<40} {'-' if head is None else str(head):<6}{r.get('name', '')}"
        )


@design_system_app.command("show")
def show(
    ref: str = typer.Argument(..., help="Design system id or slug"), as_json: bool = typer.Option(False, "--json")
):
    """One design system's metadata and version history."""
    resp = api_get(f"{_BASE}/{ref}")
    if resp.status_code != 200:
        _fail(resp)
    row = resp.json()
    if as_json:
        typer.echo(json.dumps(row, indent=2, default=str))
        return
    typer.echo(f"id={row.get('id')} slug={row.get('slug')} head_version={row.get('head_version')}")
    typer.echo(f"name={row.get('name')!r}")
    if row.get("description"):
        typer.echo(row["description"])
    for v in row.get("versions", []):
        typer.echo(
            f"  v{v.get('number')} — {v.get('bundle_bytes')} bytes — {v.get('author_user_id')} — {v.get('created_at')}"
        )


@design_system_app.command("create")
def create(
    slug: str = typer.Option(..., "--slug", help="Lower-case letters, digits and hyphens"),
    name: str = typer.Option(..., "--name"),
    description: str | None = typer.Option(None, "--description"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Create an empty design system (the page's "New design system" dialog).

    Nothing renders against it until it has a version: push one with
    `agnes design-system version <slug> <bundle.json>`, or use `register`
    to create and push a starter file in one go.
    """
    body = {"slug": slug, "name": name}
    if description is not None:
        body["description"] = description
    resp = api_post(_BASE, json=body)
    if resp.status_code != 201:
        _fail(resp)
    row = resp.json()
    if as_json:
        typer.echo(json.dumps(row, indent=2, default=str))
        return
    typer.echo(
        f"created {row.get('id')} (slug={row.get('slug')}). Add a bundle with: agnes design-system version {slug} <bundle.json>"
    )


@design_system_app.command("import-examples")
def import_examples(as_json: bool = typer.Option(False, "--json")):
    """Admin: install the starter design systems Agnes ships with.

    Idempotent by slug: an unchanged earlier starter gets the current one as a new version;
    one that was edited since is reported as a conflict and never overwritten.
    """
    resp = api_post("/api/admin/design-systems/import-examples", json={})
    if resp.status_code != 200:
        _fail(resp)
    row = resp.json()
    if as_json:
        typer.echo(json.dumps(row, indent=2, default=str))
        return
    typer.echo(f"imported: {', '.join(row.get('imported') or []) or '(none)'}")
    typer.echo(f"skipped (already current): {', '.join(row.get('skipped') or []) or '(none)'}")
    typer.echo(f"upgraded (new version added): {', '.join(row.get('upgraded') or []) or '(none)'}")
    typer.echo(f"conflicts (changed since shipped, untouched): {', '.join(row.get('conflicts') or []) or '(none)'}")


def _report_unsettled(ds: dict) -> None:
    typer.echo(
        f"The bundle upload for {ds['id']} (slug={ds['slug']}) did not finish cleanly, so it may still be stored; "
        f"check it with: agnes design-system show {ds['slug']}",
        err=True,
    )


def _discard_unversioned(ds: dict) -> None:
    try:
        removed = api_delete(f"{_BASE}/{ds['id']}").status_code == 204
    except AgnesTransportError:
        removed = False
    if removed:
        typer.echo(f"Nothing registered: removed {ds['id']} (slug={ds['slug']}) again.", err=True)
    else:
        typer.echo(
            f"Could not remove {ds['id']} (slug={ds['slug']}), which has no version; "
            f"delete it with: agnes design-system delete {ds['slug']}",
            err=True,
        )


@design_system_app.command("register")
def register(file: Path = typer.Argument(..., exists=True, dir_okay=False, help="starter bundle JSON")):
    """Register a new design system from a starter file (`{slug, name, description?, bundle}`).

    A refused bundle registers nothing: the design system created for it is deleted again.
    """
    doc = _load_json(file)
    bundle = doc.get("bundle")
    if bundle is None:
        typer.echo(f'{file} has no top-level "bundle" key — nothing to register.', err=True)
        raise typer.Exit(2)
    meta = {"slug": doc.get("slug"), "name": doc.get("name")}
    if doc.get("description") is not None:
        meta["description"] = doc["description"]
    resp = api_post(_BASE, json=meta)
    if resp.status_code != 201:
        _fail(resp)
    ds = resp.json()
    try:
        resp = api_post(f"{_BASE}/{ds['id']}/versions", json={"bundle": bundle})
    except AgnesTransportError:
        _report_unsettled(ds)
        raise
    if resp.status_code != 201:
        if resp.status_code < 500:
            _discard_unversioned(ds)
        else:
            _report_unsettled(ds)
        _fail(resp)
    version = resp.json()
    typer.echo(f"registered {ds['id']} (slug={ds['slug']}) — v{version.get('number')}")
    for warning in version.get("warnings") or []:
        typer.echo(f"  warning: {warning}")


@design_system_app.command("version")
def version(
    ref: str = typer.Argument(..., help="Design system id or slug"),
    file: Path = typer.Argument(
        ..., exists=True, dir_okay=False, help="bundle JSON (or a starter file with a bundle key)"
    ),
):
    """Submit a new bundle version."""
    doc = _load_json(file)
    bundle = doc.get("bundle") if isinstance(doc, dict) and "bundle" in doc else doc
    resp = api_post(f"{_BASE}/{ref}/versions", json={"bundle": bundle})
    if resp.status_code != 201:
        _fail(resp)
    row = resp.json()
    typer.echo(f"v{row.get('number')} — {row.get('bundle_bytes')} bytes")
    for warning in row.get("warnings") or []:
        typer.echo(f"  warning: {warning}")


@design_system_app.command("fork")
def fork(
    ref: str = typer.Argument(..., help="Design system id or slug to fork"),
    slug: str = typer.Option(..., "--slug"),
    name: str = typer.Option(..., "--name"),
    description: str | None = typer.Option(None, "--description"),
):
    """Fork the head bundle of an existing design system into a new one."""
    body = {"slug": slug, "name": name}
    if description is not None:
        body["description"] = description
    resp = api_post(f"{_BASE}/{ref}/fork", json=body)
    if resp.status_code != 201:
        _fail(resp)
    row = resp.json()
    typer.echo(f"forked {row.get('id')} (slug={row.get('slug')})")


@design_system_app.command("delete")
def delete(
    ref: str = typer.Argument(..., help="Design system id or slug"),
    version_number: int | None = typer.Option(None, "--version", help="Delete only this version"),
    yes: bool = typer.Option(False, "--yes", help="Skip confirmation"),
):
    """Delete one bundle version (--version N), or the whole design system."""
    if not yes:
        target = f"v{version_number} of {ref}" if version_number is not None else ref
        if not typer.confirm(f"Delete {target}?"):
            raise typer.Abort()
    if version_number is not None:
        resp = api_delete(f"{_BASE}/{ref}/versions/{version_number}")
    else:
        resp = api_delete(f"{_BASE}/{ref}")
    if resp.status_code != 204:
        _fail(resp)
    typer.echo(f"deleted {'v' + str(version_number) + ' of ' if version_number is not None else ''}{ref}")


@design_system_app.command("update")
def update(
    ref: str = typer.Argument(..., help="Design system id or slug"),
    name: str | None = typer.Option(None, "--name"),
    description: str | None = typer.Option(None, "--description"),
):
    """Patch a design system's name/description."""
    body = {}
    if name is not None:
        body["name"] = name
    if description is not None:
        body["description"] = description
    if not body:
        typer.echo("Nothing to update. Pass --name and/or --description.", err=True)
        raise typer.Exit(2)
    resp = api_put(f"{_BASE}/{ref}", json=body)
    if resp.status_code != 200:
        _fail(resp)
    typer.echo(f"updated {ref}")


__all__ = ["design_system_app"]
