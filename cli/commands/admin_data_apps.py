from __future__ import annotations

import json

import typer

from urllib.parse import quote

from cli.client import AdminChangeWaiting, api_get, api_post, error_detail

admin_data_apps_app = typer.Typer(
    help="See every app, hand one to another owner, remove unused ones.",
    no_args_is_help=True,
)

_API = "/api/admin/data-apps"


def _fail(resp) -> None:
    typer.echo(f"Error ({resp.status_code}): {error_detail(resp)}", err=True)
    raise typer.Exit(1)


def _transfer_failure(resp, slug: str, to: str) -> str | None:
    try:
        detail = resp.json().get("detail")
    except (ValueError, AttributeError):
        return None
    code = detail.get("error") if isinstance(detail, dict) else detail
    sentences = {
        "already_owner": f"{to} already owns {slug}, so there is nothing to transfer.",
        "operation_in_progress": f"{slug} is being deployed, stopped or restored right now. Try again in a minute.",
        "unknown_user": f"{to} is not an active person on this instance. Check the address and try again.",
        "linked_app_has_no_owner_to_transfer": f"{slug} is a linked app and has no owner to transfer.",
        "use_parent_app_slug": f"{slug} is a draft. Transfer its parent app instead; its drafts move with it.",
    }
    return sentences.get(code) if isinstance(code, str) else None


@admin_data_apps_app.command("usage")
def usage(
    limit: int = typer.Option(50, "--limit", min=1, help="Max apps to show"),
    days: int | None = typer.Option(
        None, "--days", min=1, max=365, help="Count opens in the last N days (default: all time)"
    ),
    service: bool = typer.Option(
        False, "--service", help="Only service apps: hosted apps bound to a service account, with the account"
    ),
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output"),
):
    """List every app with its owner, state, how long it has gone unused and its opens.

    Service apps are listed here and in Admin > Apps; a person's own app list shows one only when it is shared
    with them. Server-only: apps and their usage are server app-state, never pulled locally, so there is no
    --scope; text output ends with `source: server`.
    """
    params = {**({"days": days} if days else {}), **({"service": "true"} if service else {})}
    resp = api_get(_API + "/usage", params=params or None)
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    apps = body["apps"][:limit]
    if as_json:
        typer.echo(json.dumps({**body, "apps": apps}, indent=2, default=str))
        return
    if not apps:
        typer.echo("No service apps on this instance." if service else "No apps on this instance.")
        typer.echo("source: server")
        return
    typer.echo(f"{'SLUG':24s} {'OWNER':28s} {'STATE':10s} {'UNUSED':>7s} {'OPENS':>6s} {'PEOPLE':>6s}  RUNS AS")
    for a in apps:
        opens = "-" if a.get("opens_total") is None else str(a["opens_total"])
        people = "-" if a.get("opens_unique") is None else str(a["opens_unique"])
        idle = "-" if a.get("idle_days") is None else f"{a['idle_days']}d"
        state = "in trash" if a.get("trashed_at") else a["state"]
        account = a.get("service_account") or {}
        runs_as = account.get("name") or account.get("id") or ""
        typer.echo(f"{a['slug']:24s} {a['owner_email']:28s} {state:10s} {idle:>7s} {opens:>6s} {people:>6s}  {runs_as}")
    typer.echo(f"{len(apps)} of {body['total']} {'service apps' if service else 'apps'}.")
    typer.echo("source: server")


@admin_data_apps_app.command("transfer")
def transfer(
    slug: str = typer.Argument(..., help="App slug"),
    to: str = typer.Argument(..., help="Email address of the new owner"),
    confirm_owner_data_access: bool = typer.Option(
        False,
        "--confirm-owner-data-access",
        help="Required when the app reads data as its owner: afterwards it reads what the new owner can reach",
    ),
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output"),
):
    """Move an app and its drafts to another owner.

    The app is stopped and its credentials revoked, so it needs a redeploy afterwards. An app
    that runs as a service account keeps running; only its drafts are stopped.
    """
    resp = api_post(
        f"{_API}/{slug}/transfer-ownership",
        json={"to": to, "confirm_owner_data_access": confirm_owner_data_access},
    )
    if resp.status_code == 409:
        try:
            detail = resp.json().get("detail")
        except ValueError:
            detail = None
        if isinstance(detail, dict) and detail.get("error") == "transfer_needs_confirmation":
            typer.echo(f"Failed: {detail.get('message')}", err=True)
            typer.echo("Resend with --confirm-owner-data-access to transfer anyway.", err=True)
            raise typer.Exit(1)
    if resp.status_code == 503:
        typer.echo(
            "Failed: an app credential could not be revoked. The owner is unchanged and the app may already be "
            "stopped; run the same command again to finish.",
            err=True,
        )
        raise typer.Exit(1)
    if resp.status_code != 200:
        sentence = _transfer_failure(resp, slug, to)
        if sentence:
            typer.echo(f"Failed: {sentence}", err=True)
            raise typer.Exit(1)
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    typer.echo(f"Transferred {slug}: {body['previous_owner_email']} -> {body['new_owner_email']}")
    if body["drafts_moved"]:
        typer.echo(f"Drafts moved: {body['drafts_moved']}")
    typer.echo(body["notice"])
    if body["redeploy_required"]:
        typer.echo("The app was stopped and its credentials revoked: redeploy it to continue.")
    else:
        typer.echo("The app runs as a service account and keeps running; its drafts were stopped.")
    if not body["new_owner_can_deploy"]:
        typer.echo(f"{body['new_owner_email']} cannot deploy apps yet: grant 'Build apps' in Access.")


@admin_data_apps_app.command("autoscaling")
def autoscaling(
    app: str | None = typer.Option(None, "--app", help="Only this app's slug"),
    limit: int = typer.Option(50, "--limit", min=1, max=500, help="How many decisions to show"),
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output"),
):
    """Show what the autoscaling agent decided for hosted apps, newest first."""
    params: dict = {"limit": limit}
    if app:
        params["app"] = app
    resp = api_get(f"{_API}/autoscaling/decisions", params=params)
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    if not body["decisions"]:
        typer.echo("No autoscaling decisions yet.")
        return
    typer.echo(f"{'WHEN':20s} {'APP':22s} {'MODE':12s} {'ACTION':12s} {'SIZE':16s} REASON")
    for d in body["decisions"]:
        size = d["from_size"] + (f" -> {d['to_size']}" if d["to_size"] else "")
        applied = " (applied)" if d["applied"] else ""
        typer.echo(
            f"{d['created_at'][:19]:20s} {d['slug']:22s} {d['mode']:12s} {d['action']:12s} {size:16s} "
            f"{d['reason'].replace('_', ' ')}{applied}"
        )


@admin_data_apps_app.command("gc")
def gc(
    unused_days: int = typer.Option(90, "--unused-days", min=7, help="Apps not used for at least this many days"),
    delete: bool = typer.Option(False, "--delete", help="Delete the matching apps (default is a preview)"),
    yes: bool = typer.Option(False, "--yes", help="Skip the confirmation prompt"),
    delete_tables: bool = typer.Option(
        False, "--delete-tables", help="Also delete the tables the apps collected (kept by default)"
    ),
    trash: bool = typer.Option(
        False, "--trash", help="Work on apps that stayed in trash longer than data_apps.trash_retention_days"
    ),
    trash_days: int = typer.Option(0, "--trash-days", min=0, help="With --trash: days in trash instead of the setting"),
    from_preview: str = typer.Option(
        "",
        "--from-preview",
        help="Id of a preview that waited on a card in the chat and was run; delete what it found without a new preview",
    ),
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output"),
):
    """Preview or remove unused apps, or apps left in trash.

    Without --delete it only previews. With --trash it works on apps that stayed in trash too long.
    In a chat the preview can wait on a card: after it is run, repeat with --delete --from-preview <id>.
    """
    scope = (
        {"trash": True, **({"trash_days": trash_days} if trash_days else {})} if trash else {"idle_days": unused_days}
    )
    if from_preview:
        preview = api_get(f"/api/chat/admin-changes/{quote(from_preview, safe='')}")
        if preview.status_code == 202:
            typer.echo(
                f"The preview still waits on its card. Run `agnes chat admin-change wait {from_preview}` "
                "and repeat this command once it has run.",
                err=True,
            )
            raise typer.Exit(2)
    else:
        try:
            preview = api_post(f"{_API}/gc", json={**scope, "dry_run": True})
        except AdminChangeWaiting as waiting:
            if not delete:
                raise
            tables_flag = " --delete-tables" if delete_tables else ""
            typer.echo(
                "The preview waits for the person on a card in the chat and has not run. After it is run, delete "
                f"what it found with: agnes admin apps gc --delete --from-preview {waiting.request_id}{tables_flag}",
                err=True,
            )
            raise typer.Exit(2) from waiting
    if preview.status_code != 200:
        _fail(preview)
    found = preview.json()
    if from_preview:
        trash = bool(found.get("trash"))
        scope = {"trash": True, "trash_days": found["idle_days"]} if trash else {"idle_days": found["idle_days"]}
    candidates = found["candidates"]
    if not delete:
        if as_json:
            typer.echo(json.dumps(found, indent=2))
            return
        if not candidates:
            typer.echo(
                "No app has stayed in trash that long."
                if trash
                else f"No app has gone unused for {unused_days} days or more."
            )
            return
        typer.echo(f"{'SLUG':24s} {'OWNER':28s} {'STATE':10s} {'UNUSED':>7s}")
        for c in candidates:
            typer.echo(f"{c['slug']:24s} {c['owner_email']:28s} {c['state']:10s} {c['idle_days']:>6d}d")
        more = found.get("remaining") or 0
        typer.echo(
            f"{len(candidates)} apps match"
            + (f" (and {more} more)" if more else "")
            + ". Re-run with --delete to remove them."
        )
        return
    if not candidates:
        typer.echo(
            "No app has stayed in trash that long."
            if trash
            else f"No app has gone unused for {unused_days} days or more."
        )
        return
    if not yes:
        kept = sum(c.get("tables", 0) for c in candidates)
        tables_note = (
            "and delete their tables"
            if delete_tables
            else f"and keep their {kept} collected tables"
            if kept
            else "and files"
        )
        typer.confirm(f"Delete {len(candidates)} apps {tables_note}? This cannot be undone.", abort=True)
    slugs = [c["slug"] for c in candidates]
    resp = api_post(
        f"{_API}/gc",
        json={
            **scope,
            "dry_run": False,
            "confirm": True,
            "slugs": slugs,
            "delete_tables": delete_tables,
        },
    )
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    typer.echo(f"Deleted {len(body['deleted'])} apps.")
    if body.get("tables_deleted"):
        typer.echo(f"Also deleted {body['tables_deleted']} collected tables.")
    if body.get("tables_kept"):
        typer.echo(f"Kept {body['tables_kept']} collected tables in the catalog.")
    if body.get("remaining"):
        typer.echo(f"{body['remaining']} more match; run the command again to continue.")
    if body.get("skipped"):
        typer.echo(f"Skipped (used again): {', '.join(body['skipped'])}")
    for f in body["failed"]:
        typer.echo(f"Failed {f['slug']}: {f['error']}", err=True)
    if body["failed"]:
        raise typer.Exit(1)
