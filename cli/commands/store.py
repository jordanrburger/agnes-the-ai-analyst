"""`agnes store {upload,update,delete,mine}` — Flea Market creator-side ops.

For browsing and installing marketplace items use ``agnes marketplace``.
These commands cover the creator workflow: publish, update, remove, and
download your own entries. All commands authenticate via the configured PAT
(see ``cli auth``); endpoints are gated by ``get_current_user`` server-side.
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import httpx
import typer

from cli.lib.user_input import read_user_text
from cli.v2_client import (
    V2ClientError,
    api_delete,
    api_get_json,
    api_get_stream,
    api_post_json,
    api_post_multipart,
    api_put_json,
    api_put_multipart,
)
from src.store_categories import STORE_CATEGORIES

store_app = typer.Typer(help="Flea Market — upload and manage your own skills/agents/plugins")


@store_app.command("upload")
def upload_entity(
    type: str = typer.Argument(..., help="skill | agent | plugin"),
    zip_path: Path = typer.Argument(..., exists=True, dir_okay=False, readable=True),
    name: str | None = typer.Option(None, "--name"),
    description: str | None = typer.Option(None, "--description"),
    category: str | None = typer.Option(
        None,
        "--category",
        help="Category (case-insensitive). One of: " + ", ".join(STORE_CATEGORIES),
    ),
    video_url: str | None = typer.Option(None, "--video-url"),
):
    """Upload a Flea Market entity from a local ZIP file."""
    files = {
        "file": (zip_path.name, zip_path.read_bytes(), "application/zip"),
    }
    data: dict = {"type": type}
    if name:
        data["name"] = name
    if description:
        data["description"] = description
    if category:
        data["category"] = category
    if video_url:
        data["video_url"] = video_url
    try:
        body = api_post_multipart("/api/store/entities", files=files, data=data)
    except V2ClientError as e:
        typer.echo(str(e), err=True)
        raise typer.Exit(1) from e
    typer.echo(
        f"Uploaded: id={body['id']} name={body['name']} invocation={body['invocation_name']} version={body['version']}"
    )
    if body.get("visibility_status") == "pending":
        typer.echo(f"Held for automated review — check progress with: agnes store status {body['id']} --wait")


@store_app.command("publish-md")
def publish_markdown(
    name: str = typer.Argument(..., help="Skill/agent name (lowercase, digits, dashes)"),
    skill_md: Path = typer.Argument(..., exists=True, dir_okay=False, readable=True, help="Path to the Markdown file"),
    type: str = typer.Option("skill", "--type", help="skill | agent"),
    description: str | None = typer.Option(None, "--description"),
    category: str | None = typer.Option(
        None,
        "--category",
        help="Category (case-insensitive). One of: " + ", ".join(STORE_CATEGORIES),
    ),
    what_it_does: str | None = typer.Option(
        None, "--what-it-does", help="Skills: one sentence about the outcome, for the people who'll use it"
    ),
    try_asking: str | None = typer.Option(
        None, "--try-asking", help="Skills: an example question someone could ask an agent"
    ),
):
    """Publish a skill or agent from a single Markdown file — no ZIP needed.

    The server wraps the file into the same guardrail + review pipeline as
    ``agnes store upload``.
    """
    payload: dict = {
        "type": type,
        "name": name,
        "skill_md": read_user_text(skill_md),
    }
    if description:
        payload["description"] = description
    if category:
        payload["category"] = category
    if what_it_does is not None:
        payload["what_it_does"] = what_it_does
    if try_asking is not None:
        payload["try_asking"] = try_asking
    try:
        body = api_post_json("/api/store/entities/from-markdown", payload)
    except V2ClientError as e:
        typer.echo(str(e), err=True)
        raise typer.Exit(1) from e
    typer.echo(f"Published: id={body['id']} name={body['name']} version={body['version']}")
    if body.get("visibility_status") == "pending":
        typer.echo(f"Held for automated review — check progress with: agnes store status {body['id']} --wait")


@store_app.command("show-md")
def show_markdown(
    entity_id: str = typer.Argument(..., help="Entity id (from `agnes store mine`)"),
    out: Path | None = typer.Option(None, "--out", help="Write to this file instead of stdout"),
):
    """Print the Markdown behind a skill or agent template you own.

    The read half of `agnes store edit-md`: revising something starts with
    what it currently says.
    """
    try:
        body = api_get_json(f"/api/store/entities/{entity_id}/markdown")
    except V2ClientError as e:
        typer.echo(str(e), err=True)
        raise typer.Exit(1) from e
    text = body.get("skill_md") or ""
    if out:
        out.write_text(text, encoding="utf-8")
        typer.echo(f"Wrote {len(text)} bytes to {out}")
    else:
        typer.echo(text)
    if body.get("blocked_reason"):
        typer.echo(f"Note: {body['blocked_reason']}", err=True)


@store_app.command("edit-md")
def edit_markdown(
    entity_id: str = typer.Argument(..., help="Entity id (from `agnes store mine`)"),
    skill_md: Path = typer.Argument(..., exists=True, dir_okay=False, readable=True, help="Path to the Markdown file"),
    name: str | None = typer.Option(None, "--name", help="Rename it (default: keep the current name)"),
    description: str | None = typer.Option(None, "--description"),
    category: str | None = typer.Option(
        None,
        "--category",
        help="Category (case-insensitive). One of: " + ", ".join(STORE_CATEGORIES),
    ),
    what_it_does: str | None = typer.Option(
        None, "--what-it-does", help="Skills: one sentence about the outcome, for the people who'll use it"
    ),
    try_asking: str | None = typer.Option(
        None, "--try-asking", help="Skills: an example question someone could ask an agent"
    ),
):
    """Replace what a published skill or agent SAYS, from a Markdown file.

    `agnes store update` edits the metadata around an entity; this edits its
    content. The server rebuilds the bundle and runs the same guardrail +
    review pipeline as publishing, so the new version may be held for review.

        agnes store show-md <id> --out skill.md   # read it
        agnes store edit-md <id> skill.md         # write it back
    """
    try:
        current = api_get_json(f"/api/store/entities/{entity_id}/markdown")
    except V2ClientError as e:
        typer.echo(str(e), err=True)
        raise typer.Exit(1) from e
    payload: dict = {
        "name": name or current.get("name") or "",
        "skill_md": read_user_text(skill_md),
    }
    if description:
        payload["description"] = description
    if category:
        payload["category"] = category
    if what_it_does is not None:
        payload["what_it_does"] = what_it_does
    if try_asking is not None:
        payload["try_asking"] = try_asking
    try:
        body = api_put_json(f"/api/store/entities/{entity_id}/from-markdown", payload)
    except V2ClientError as e:
        typer.echo(str(e), err=True)
        raise typer.Exit(1) from e
    typer.echo(f"Updated: id={body['id']} name={body['name']} version={body['version']}")
    if body.get("visibility_status") == "pending" or _review_in_flight(body["id"]):
        typer.echo(f"Held for automated review — check progress with: agnes store status {body['id']} --wait")


@store_app.command("compose")
def compose_plugin(
    name: str = typer.Argument(..., help="Plugin name (lowercase, digits, dashes)"),
    add: list[str] = typer.Option(
        ...,
        "--add",
        help="Entity id to bundle in. Repeat for each one (skills and agent templates only).",
    ),
    description: str | None = typer.Option(None, "--description"),
    category: str | None = typer.Option(
        None,
        "--category",
        help="Category (case-insensitive). One of: " + ", ".join(STORE_CATEGORIES),
    ),
):
    """Bundle items you already published into one plugin — no ZIP needed.

    Every Library item already installs on its own, so this is not how a single
    skill is shipped: it is how several are handed over in ONE install. The
    server merges each item's bundle and runs the result through the same
    guardrail + review pipeline as `agnes store upload`.

        agnes store compose team-toolkit --add <id> --add <id>

    Find the ids with `agnes store mine` or `agnes marketplace search`.
    """
    payload: dict = {"name": name, "components": list(add)}
    if description:
        payload["description"] = description
    if category:
        payload["category"] = category
    try:
        body = api_post_json("/api/store/entities/from-components", payload)
    except V2ClientError as e:
        typer.echo(str(e), err=True)
        raise typer.Exit(1) from e
    typer.echo(f"Composed: id={body['id']} name={body['name']} version={body['version']}")
    if body.get("visibility_status") == "pending":
        typer.echo(f"Held for automated review — check progress with: agnes store status {body['id']} --wait")


@store_app.command("delete")
def delete_entity(
    entity_id: str = typer.Argument(...),
    yes: bool = typer.Option(False, "--yes", "-y", help="Skip confirmation"),
):
    """Delete a Flea Market entity (owner or admin only)."""
    if not yes:
        # A piped answer (`echo y | agnes store delete <id>`) must still work —
        # `typer.confirm` reads it like a terminal would. Only genuine EOF (no
        # input at all) is the shape a chat sandbox, a CI step, or any other
        # non-interactive agent context hits; `typer.confirm` surfaces that as
        # `typer.Abort`, with a bare "Aborted." that names no remedy. Catch
        # only that case and say what to do instead.
        try:
            confirm = typer.confirm(f"Delete entity {entity_id}?")
        except typer.Abort as exc:
            # `click.confirm` raises `Abort` for BOTH EOFError and
            # KeyboardInterrupt, so the exception alone cannot tell "nothing
            # was ever going to answer" from "a person pressed Ctrl-C". On a
            # tty it is the latter: re-raise, so the user gets the plain
            # "Aborted." they asked for rather than being told their terminal
            # does not exist and nudged toward --yes — which would skip the
            # very confirmation they just declined.
            if sys.stdin.isatty():
                raise
            typer.echo(
                f"Refusing to delete {entity_id} without confirmation: no interactive terminal. Re-run with --yes.",
                err=True,
            )
            raise typer.Exit(1) from exc
        if not confirm:
            raise typer.Abort()
    try:
        api_delete(f"/api/store/entities/{entity_id}")
    except V2ClientError as e:
        typer.echo(str(e), err=True)
        raise typer.Exit(1) from e
    typer.echo(f"Deleted: {entity_id}")


@store_app.command("update")
def update_entity(
    entity_id: str = typer.Argument(...),
    description: str | None = typer.Option(None, "--description"),
    category: str | None = typer.Option(
        None,
        "--category",
        help="Category (case-insensitive). One of: " + ", ".join(STORE_CATEGORIES),
    ),
    video_url: str | None = typer.Option(None, "--video-url"),
    photo: Path | None = typer.Option(
        None,
        "--photo",
        exists=True,
        dir_okay=False,
        readable=True,
        help="Replace the entity's photo with this image file",
    ),
    zip_path: Path | None = typer.Option(
        None,
        "--zip",
        exists=True,
        dir_okay=False,
        readable=True,
        help="Replace the plugin tree with this new ZIP",
    ),
    access: str | None = typer.Option(
        None,
        "--access",
        help="private | everyone. private→everyone re-enters guardrail review and "
        "lands on 'pending', never straight to 'approved'; everyone→private is a "
        "plain, review-free visibility flip. Must be the ONLY field changed in the "
        "call — see the docstring.",
    ),
):
    """In-place edit a Flea Market entity. Owner or admin only.

    Server-side authorization (PUT /api/store/entities/{id}) admits the
    owner OR any member of the Admin group; CLI doesn't enforce, the
    server does. Pass any combination of --description / --category /
    --video-url / --photo / --zip / --access (--access excepted — see
    below, it must be passed alone); omitted fields are left untouched
    (note: an empty string clears nothing — there's no API affordance to
    clear a field back to NULL via PUT today).

    --access must be a STANDALONE call: it cannot be combined with ANY other
    field in this list (--description / --category / --video-url / --photo
    / --zip) in the same call — an access-tier change re-reviews the
    on-disk bundle, which any other field's new value is not written into
    until after that review would have already run (400
    ``access_change_must_be_standalone``). Run them as two separate calls.
    An access-tier change is also refused on an archived entity (400
    ``entity_archived``) and when privatizing an organization-published
    entity (409 ``private_entity_cannot_be_org_published`` — change
    publisher attribution back to the owner first).
    """
    files: dict = {}
    data: dict = {}
    if zip_path:
        files["file"] = (zip_path.name, zip_path.read_bytes(), "application/zip")
    if photo:
        files["photo"] = (photo.name, photo.read_bytes(), f"image/{photo.suffix.lstrip('.')}")
    if description is not None:
        data["description"] = description
    if category is not None:
        data["category"] = category
    if video_url is not None:
        data["video_url"] = video_url
    if access is not None:
        data["access"] = access
    if not files and not data:
        typer.echo(
            "Nothing to update — pass at least one of --description / --category / "
            "--video-url / --photo / --zip / --access.",
            err=True,
        )
        raise typer.Exit(2)
    try:
        body = api_put_multipart(
            f"/api/store/entities/{entity_id}",
            files=files or None,
            data=data,
        )
    except V2ClientError as e:
        typer.echo(str(e), err=True)
        raise typer.Exit(1) from e
    typer.echo(f"Updated: id={body['id']} version={body['version']}")


_TERMINAL_SUBMISSION_STATUSES = {
    "approved",
    "blocked_inline",
    "blocked_llm",
    "review_error",
    "overridden",
}


def _print_review_findings(sub: dict) -> None:
    findings = sub.get("findings") or []
    if findings:
        typer.echo("  findings:")
    for f in findings:
        where = f" {f['file']}:" if f.get("file") else ""
        typer.echo(f"    [{f.get('severity') or '?'}]{where} {f.get('message') or f.get('category') or ''}")
        if f.get("fix_hint"):
            typer.echo(f"      fix: {f['fix_hint']}")
    quality = sub.get("content_quality") or {}
    if quality.get("verdict") in ("fail", "unknown"):
        typer.echo(f"  content quality: {quality['verdict']}")
        for issue in quality.get("issues") or []:
            field = f" [{issue['field']}]" if issue.get("field") else ""
            typer.echo(f"    {issue.get('file') or '<bundle>'}{field}: {issue.get('issue') or ''}")
            if issue.get("hint"):
                typer.echo(f"      fix: {issue['hint']}")


def _review_in_flight(entity_id: str) -> bool:
    try:
        status = api_get_json(f"/api/store/entities/{entity_id}/status")
    except (V2ClientError, httpx.TransportError):
        return False
    return (status.get("submission") or {}).get("status") in ("pending_inline", "pending_llm")


def _print_status(body: dict) -> str:
    sub = body.get("submission") or {}
    status = sub.get("status") or body.get("visibility_status") or "unknown"
    typer.echo(f"{body.get('name')} ({body.get('type')}, id={body.get('entity_id')})")
    typer.echo(f"  visibility: {body.get('visibility_status')}  version_no: {body.get('version_no')}")
    typer.echo(f"  submission: {status}" + (f"  error: {sub['error']}" if sub.get("error") else ""))
    if sub.get("summary"):
        typer.echo(f"  summary: {sub['summary']}")
    _print_review_findings(sub)
    if body.get("hint"):
        typer.echo(f"  hint: {body['hint']}")
    return status


@store_app.command("status")
def entity_status(
    entity_id: str = typer.Argument(..., help="Store entity id (from `agnes store upload` output)"),
    wait: bool = typer.Option(False, "--wait", help="Poll until the review reaches a terminal state"),
    timeout: int = typer.Option(600, "--timeout", help="Max seconds to wait with --wait"),
    as_json: bool = typer.Option(False, "--json", help="Output as JSON"),
):
    """Show the review-pipeline status of your uploaded entity.

    After `agnes store upload` the guardrail review runs asynchronously
    server-side; an item shared with everyone stays hidden
    (`visibility: pending`) until it passes. A Private item
    (`visibility: hidden`) stays Private after it passes: only you and groups
    it is shared with can install it; `agnes store update <id> --access
    everyone` publishes it. Use `--wait` to block until the verdict lands. Exit codes:
    0 = live (approved/overridden), 1 = blocked or review error,
    2 = still pending (timeout with --wait, or non-terminal without).

    With --json, exactly one JSON document (the final state) is emitted on
    stdout — even under --wait, where the human-readable path reprints per
    poll — so the output is always parseable with a single json.loads().
    """
    deadline = time.monotonic() + timeout
    while True:
        try:
            body = api_get_json(f"/api/store/entities/{entity_id}/status")
        except V2ClientError as e:
            typer.echo(str(e), err=True)
            raise typer.Exit(1) from e
        if as_json:
            # Per-poll output is suppressed in JSON mode; the single final
            # document is emitted below once the loop terminates.
            sub = body.get("submission") or {}
            status = sub.get("status") or body.get("visibility_status") or "unknown"
        else:
            status = _print_status(body)
        if status in ("approved", "overridden"):
            exit_code = 0
        elif status in _TERMINAL_SUBMISSION_STATUSES:
            exit_code = 1
        elif not wait:
            exit_code = 2
        elif time.monotonic() >= deadline:
            typer.echo(f"Review still {status} after {timeout}s — giving up.", err=True)
            exit_code = 2
        else:
            time.sleep(5)
            continue
        if as_json:
            typer.echo(json.dumps(body, indent=2))
        raise typer.Exit(exit_code)


# ---------------------------------------------------------------------------
# `agnes store mine` — bundle of the caller's OWN entities (creator scope).
#
# Whole-Store bulk reads (`pull` / `info`) live under `agnes admin store`
# because operationally they're backup tooling for operators. This stays
# in user namespace because every authenticated user is allowed to grab
# a backup of their own creations (offline archive, leaving the org,
# moving to another instance).
# ---------------------------------------------------------------------------


@store_app.command("mine")
def pull_my_entities(
    out: Path = typer.Option(
        Path("my-store-entities.zip"),
        "-o",
        "--out",
        help="Where to save the ZIP (default: ./my-store-entities.zip)",
    ),
    unpack: Path | None = typer.Option(
        None,
        "--unpack",
        help="Instead of saving the ZIP, unpack it into this directory.",
    ),
    as_json: bool = typer.Option(False, "--json", help="Output as JSON"),
):
    """Download a bundle of every Flea Market entity you own (created).

    Server-side this is the same ``GET /api/store/bundle.zip`` endpoint
    that `agnes admin store pull` uses, scoped to the caller via
    ``?owner=me`` (the server resolves the magic value to your user_id).
    """
    import shutil as _shutil
    import tempfile as _tempfile
    import zipfile as _zipfile

    if unpack:
        scratch = Path(_tempfile.mkdtemp(prefix="agnes_store_mine_"))
        zip_path = scratch / "bundle.zip"
        try:
            try:
                api_get_stream("/api/store/bundle.zip", str(zip_path), owner="me")
            except V2ClientError as e:
                typer.echo(str(e), err=True)
                raise typer.Exit(1) from e
            if unpack.exists():
                _shutil.rmtree(unpack)
            unpack.mkdir(parents=True, exist_ok=True)
            with _zipfile.ZipFile(zip_path, "r") as zf:
                zf.extractall(unpack)
        finally:
            _shutil.rmtree(scratch, ignore_errors=True)
        if as_json:
            typer.echo(json.dumps({"unpacked_to": str(unpack)}))
        else:
            typer.echo(f"Unpacked your Store entities → {unpack}")
        return

    out.parent.mkdir(parents=True, exist_ok=True)
    try:
        size = api_get_stream("/api/store/bundle.zip", str(out), owner="me")
    except V2ClientError as e:
        typer.echo(str(e), err=True)
        raise typer.Exit(1) from e
    if as_json:
        typer.echo(json.dumps({"bytes": size, "path": str(out)}))
    else:
        typer.echo(f"Wrote {size:,} bytes → {out}")


@store_app.command("rate")
def rate_entity(
    entity_id: str = typer.Argument(...),
    vote: int = typer.Option(
        ...,
        "--vote",
        "-v",
        help="1 = thumbs up, -1 = thumbs down, 0 = clear your vote",
    ),
):
    """Rate a Flea Market entity thumbs up/down (#398).

    Casts, changes, or clears your single vote on an entity. Prints the
    updated ``{up, down, my_vote}`` tally. Server-side gated by
    ``get_current_user``.

    Example: ``agnes store rate <entity_id> --vote -1`` (thumbs down).
    """
    if vote not in (1, -1, 0):
        typer.echo("vote must be 1, -1, or 0", err=True)
        raise typer.Exit(1)
    try:
        body = api_post_json(f"/api/store/entities/{entity_id}/rate", {"vote": vote})
    except V2ClientError as e:
        typer.echo(str(e), err=True)
        raise typer.Exit(1) from e
    typer.echo(f"up={body['up']} down={body['down']} my_vote={body['my_vote']}")
