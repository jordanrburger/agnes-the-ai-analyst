from __future__ import annotations

import json

import typer

from cli.client import api_delete, api_get, api_patch, api_post

decision_app = typer.Typer(help="Record the decisions made on an artifact.", no_args_is_help=True)


def _artifact_mod():
    from cli.commands import artifact

    return artifact


def _resolve(ctx: typer.Context, value: str) -> str:
    return _artifact_mod()._resolve_ref(ctx, value)


def _fail(resp, *, ref: str | None = None) -> None:
    _artifact_mod()._fail(resp, ref=ref)


_ARTIFACT = typer.Argument(
    ...,
    metavar="ARTIFACT",
    callback=_resolve,
    help="Artifact id, share id, or link (https://<reader host>/p/<share_id>)",
)
_DECISION = typer.Argument(..., help="The decision's id (from `artifact decision list`)")


def _base(artifact_id: str) -> str:
    return f"/api/artifacts/{artifact_id}/decisions"


def _line(row: dict) -> str:
    flags = " [superseded]" if row.get("superseded") else ""
    version = f" v{row['version_number']}" if row.get("version_number") else ""
    if row.get("page_id") and row["page_id"] != "home":
        version = f" page {row['page_id']}{version}"
    who = row.get("decided_by_name") or row.get("recorded_by_name") or "unknown"
    when = str(row.get("decided_at") or "")[:10]
    return f"[{row.get('id')}] {row.get('outcome')}{flags} — {row.get('title')} ({who}, {when}{version})"


def _print(row: dict, as_json: bool) -> None:
    if as_json:
        typer.echo(json.dumps(row, indent=2, default=str))
        return
    typer.echo(_line(row))


def _body(**fields) -> dict:
    return {k: v for k, v in fields.items() if v is not None and v != []}


@decision_app.command("list")
def decision_list(artifact_id: str = _ARTIFACT, as_json: bool = typer.Option(False, "--json")):
    """List the decisions recorded on an artifact, newest first."""
    resp = api_get(_base(artifact_id))
    if resp.status_code != 200:
        _fail(resp, ref=artifact_id)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2, default=str))
        return
    rows = body.get("data") or []
    if not rows:
        typer.echo("No decisions recorded. Add one: agnes artifact decision add ARTIFACT TITLE --outcome accepted")
    for row in rows:
        typer.echo(_line(row))
        if row.get("statement"):
            typer.echo(f"    {row['statement']}")
        for source in row.get("source_threads") or []:
            typer.echo(
                f"    source: {source.get('label') or source.get('id')}"
                if source.get("available")
                else "    source: unavailable"
            )


@decision_app.command("add")
def decision_add(
    artifact_id: str = _ARTIFACT,
    title: str = typer.Argument(..., help="One line: what was decided"),
    statement: str = typer.Option("", "--statement", help="Markdown: the decision itself"),
    rationale: str = typer.Option("", "--rationale", help="Markdown: why"),
    outcome: str = typer.Option("accepted", "--outcome", help="accepted | rejected | deferred"),
    decided_by: str | None = typer.Option(None, "--decided-by", help='Who decided, as text, e.g. "CEO"'),
    decided_by_user: str | None = typer.Option(None, "--decided-by-user", help="The deciding account's user id"),
    decided_at: str | None = typer.Option(None, "--decided-at", help="ISO 8601 date or timestamp (default: now)"),
    version: int | None = typer.Option(None, "--version", help="The version it belongs to"),
    page: str | None = typer.Option(
        None, "--page", help="The page it is about: home or a page id (the home page when --version is given alone)"
    ),
    source_thread: list[str] = typer.Option([], "--source-thread", help="A comment thread it came from (repeatable)"),
    supersedes: str | None = typer.Option(None, "--supersedes", help="The accepted decision this one replaces"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Record a decision (Editors). Allowed while the artifact is final."""
    payload = _body(
        title=title,
        statement=statement,
        rationale=rationale,
        outcome=outcome,
        decided_by_name=decided_by,
        decided_by_user_id=decided_by_user,
        decided_at=decided_at,
        version_number=version,
        page_id=page,
        source_thread_ids=list(source_thread),
        supersedes_id=supersedes,
    )
    resp = api_post(_base(artifact_id), json=payload)
    if resp.status_code != 201:
        _fail(resp, ref=artifact_id)
    _print(resp.json(), as_json)


@decision_app.command("update")
def decision_update(
    artifact_id: str = _ARTIFACT,
    decision_id: str = _DECISION,
    title: str | None = typer.Option(None, "--title"),
    statement: str | None = typer.Option(None, "--statement"),
    rationale: str | None = typer.Option(None, "--rationale"),
    outcome: str | None = typer.Option(None, "--outcome", help="accepted | rejected | deferred"),
    decided_by: str | None = typer.Option(None, "--decided-by"),
    decided_by_user: str | None = typer.Option(None, "--decided-by-user"),
    decided_at: str | None = typer.Option(None, "--decided-at"),
    version: int | None = typer.Option(None, "--version"),
    page: str | None = typer.Option(None, "--page", help="The page it is about: home or a page id"),
    clear_page: bool = typer.Option(False, "--clear-page", help="Make it about the whole artifact again"),
    clear_version: bool = typer.Option(False, "--clear-version", help="Remove the revision, keep the page"),
    source_thread: list[str] = typer.Option([], "--source-thread", help="Replaces the source threads (repeatable)"),
    supersedes: str | None = typer.Option(None, "--supersedes", help="Make this decision replace an accepted one"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Edit a decision, or supersede an older one with --supersedes (Editors)."""
    payload = _body(
        title=title,
        statement=statement,
        rationale=rationale,
        outcome=outcome,
        decided_by_name=decided_by,
        decided_by_user_id=decided_by_user,
        decided_at=decided_at,
        version_number=version,
        page_id=page,
        source_thread_ids=list(source_thread),
        supersedes_id=supersedes,
    )
    if clear_page:
        payload["page_id"] = None
    if clear_version:
        payload["version_number"] = None
    if not payload:
        typer.echo("Nothing to change: pass at least one option.", err=True)
        raise typer.Exit(2)
    resp = api_patch(f"{_base(artifact_id)}/{decision_id}", json=payload)
    if resp.status_code != 200:
        _fail(resp, ref=artifact_id)
    _print(resp.json(), as_json)


@decision_app.command("delete")
def decision_delete(artifact_id: str = _ARTIFACT, decision_id: str = _DECISION):
    """Delete a decision (Editors). A decision it superseded becomes current again."""
    resp = api_delete(f"{_base(artifact_id)}/{decision_id}")
    if resp.status_code != 204:
        _fail(resp, ref=artifact_id)
    typer.echo(f"decision {decision_id} deleted")


@decision_app.command("suggest")
def decision_suggest(
    artifact_id: str = _ARTIFACT,
    version: int | None = typer.Option(None, "--version", help="The version to read (default: the head)"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Draft decisions for a version with the model (Editors); saves nothing.

    Draft decisions for a version with the server-side model (Editors). Saves nothing.
    """
    number = version
    if number is None:
        head = api_get(f"/api/artifacts/{artifact_id}")
        if head.status_code != 200:
            _fail(head, ref=artifact_id)
        number = head.json().get("head_version")
        if number is None:
            typer.echo("This artifact has no live version yet.", err=True)
            raise typer.Exit(1)
    resp = api_post(f"/api/artifacts/{artifact_id}/versions/{number}/decision-suggestions", json={})
    if resp.status_code != 200:
        _fail(resp, ref=artifact_id)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2, default=str))
        return
    drafts = body.get("drafts") or []
    if not drafts:
        typer.echo(f"The model found no decision to propose for v{number}.")
        return
    for draft in drafts:
        typer.echo(f"{draft.get('outcome')} — {draft.get('title')}")
        if draft.get("statement"):
            typer.echo(f"    {draft['statement']}")
        if draft.get("source_thread_ids"):
            typer.echo(f"    sources: {', '.join(draft['source_thread_ids'])}")
    typer.echo("Nothing was saved. Record the ones you accept: agnes artifact decision add ARTIFACT TITLE ...")


__all__ = ["decision_app"]
