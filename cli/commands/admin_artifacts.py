"""`agnes admin artifacts …` — usage, ownership transfer, GC trigger, the
service-account live-data audience (wave 2 Task 7) and the viewer-data
security review override (`code-review`).

Thin wrappers over `app/api/artifacts_admin.py` (usage, transfer-ownership),
`app/api/artifacts_handover.py` (deactivated-owners, owned-by, reassign),
`app/api/artifacts_gc.py` (gc), and
`app/api/admin_service_accounts.py::set_service_account_artifact_audience`
(audience) — `require_admin` on every route.
"""

from __future__ import annotations

import json
import re
import shlex
import sys

import typer

from cli.client import (
    AdminChangeWaiting,
    AgnesTransportError,
    api_delete,
    api_get,
    api_get_stream,
    api_post,
    api_put,
)
from cli.fixed_width import fixed_width_row

admin_artifacts_app = typer.Typer(help="Admin: Artifacts usage, ownership, GC, store credentials", no_args_is_help=True)

_BASE = "/api/admin/artifacts"
_PANEL_OWNERSHIP = "Ownership"
_PANEL_OPERATIONS = "Usage, review and storage"
REASSIGN_TIMEOUT_S = 120.0


def _fail(resp) -> None:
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
    raise typer.Exit(1)


@admin_artifacts_app.command("usage", rich_help_panel=_PANEL_OPERATIONS)
def usage(as_json: bool = typer.Option(False, "--json")):
    """Stored bytes and version counts per owner and for the instance."""
    resp = api_get(f"{_BASE}/usage")
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2, default=str))
        return
    typer.echo(f"bucket={body.get('bucket')}")
    instance = body.get("instance") or {}
    typer.echo(
        f"instance: {instance.get('artifacts', 0)} artifacts, "
        f"{instance.get('versions', 0)} versions, {instance.get('bytes', 0)} bytes"
    )
    widths = (36, 13, 9)
    typer.echo(fixed_width_row(widths, "OWNER", "ARTIFACTS", "VERSIONS", "BYTES"))
    for owner in body.get("owners") or []:
        typer.echo(
            fixed_width_row(
                widths,
                owner.get("owner_user_id"),
                owner.get("artifacts", 0),
                owner.get("versions", 0),
                owner.get("bytes", 0),
            )
        )


@admin_artifacts_app.command("transfer", rich_help_panel=_PANEL_OWNERSHIP)
def transfer(
    artifact_id: str = typer.Argument(...),
    to: str = typer.Option(..., "--to", help="New owner user id"),
):
    """Transfer ownership of an artifact to another user."""
    resp = api_post(f"{_BASE}/{artifact_id}/transfer-ownership", json={"new_owner_user_id": to})
    if resp.status_code != 200:
        _fail(resp)
    typer.echo(f"{artifact_id} now owned by {to}")


def resolve_user_id(ref: str) -> str:
    if "@" not in ref:
        return ref
    resp = api_get("/api/users", params={"search": ref})
    if resp.status_code != 200:
        typer.echo(f"Could not list users: {resp.text}", err=True)
        raise typer.Exit(1)
    for u in resp.json():
        if (u.get("email") or "").lower() == ref.lower():
            return u["id"]
    typer.echo(f"User not found: {ref}", err=True)
    raise typer.Exit(1)


def _owner_label(owner: dict) -> str:
    return owner.get("email") or owner.get("name") or owner.get("id") or ""


def _get_page(path: str, limit: int, cursor: str | None) -> dict:
    params: dict = {"limit": limit}
    if cursor:
        params["cursor"] = cursor
    resp = api_get(path, params=params)
    if resp.status_code != 200:
        _fail(resp)
    return resp.json()


def _more_hint(body: dict) -> None:
    if body.get("has_more"):
        typer.echo(f"More results: repeat with --cursor {shlex.quote(str(body.get('next_cursor')))}")


@admin_artifacts_app.command("deactivated-owners", rich_help_panel=_PANEL_OWNERSHIP)
def deactivated_owners(
    limit: int = typer.Option(100, "--limit", min=1, max=500, help="Most people to list"),
    cursor: str | None = typer.Option(None, "--cursor", help="Continue from the cursor a previous page printed"),
    as_json: bool = typer.Option(False, "--json"),
):
    """List deactivated people who still own artifacts.

    Shows how many each owns and whether you may hand them over. This is
    server-only: owners and artifacts live on the server, there is no local
    copy to search. Output ends with `source: server`.

    Calls `GET /api/admin/artifacts/deactivated-owners`."""
    body = _get_page(f"{_BASE}/deactivated-owners", limit, cursor)
    if as_json:
        typer.echo(json.dumps(body, indent=2, default=str))
        return
    owners = body.get("data") or []
    if not owners:
        typer.echo("No deactivated person owns an artifact.")
    else:
        typer.echo(f"{'PERSON':<40} {'ID':<38} {'ARTIFACTS':<10}HAND OVER")
        for row in owners:
            owner = row["owner"]
            typer.echo(
                f"{_owner_label(owner):<40} {owner['id']:<38} {row['artifact_count']:<10}"
                f"{'yes' if row.get('can_reassign') else 'super admin only'}"
            )
        typer.echo(f"{body.get('total_artifacts', 0)} artifact(s) in total.")
    _more_hint(body)
    typer.echo("source: server")


@admin_artifacts_app.command("owned-by", rich_help_panel=_PANEL_OWNERSHIP)
def owned_by(
    user: str = typer.Argument(..., help="User id or email"),
    limit: int = typer.Option(200, "--limit", min=1, max=500, help="Most artifacts to list"),
    cursor: str | None = typer.Option(None, "--cursor", help="Continue from the cursor a previous page printed"),
    as_json: bool = typer.Option(False, "--json"),
):
    """List the artifacts one person owns.

    Shows what an artifact handover would change for each. This is
    server-only: ownership lives on the server, there is no local copy to
    search. Output ends with `source: server`. Artifacts you cannot read are
    listed by id only.

    Calls `GET /api/admin/artifacts/owned-by/{user_id}`."""
    body = _get_page(f"{_BASE}/owned-by/{resolve_user_id(user)}", limit, cursor)
    if as_json:
        typer.echo(json.dumps(body, indent=2, default=str))
        return
    typer.echo(f"{_owner_label(body.get('owner') or {})}: {body.get('artifact_count', 0)} artifact(s)")
    typer.echo(f"{'ID':<40} {'STATUS':<8} {'DATA':<8} TITLE / WARNINGS")
    for row in body.get("data") or []:
        if row.get("details_hidden"):
            typer.echo(f"{row['id']:<40} {'-':<8} {'-':<8} (details hidden)")
            continue
        codes = ", ".join(w["code"] for w in row.get("warnings") or [])
        typer.echo(
            f"{row['id']:<40} {row['status']:<8} {row['data_mode']:<8} {row.get('title') or ''}"
            + (f"  [{codes}]" if codes else "")
        )
    for code, count in sorted((body.get("warning_counts") or {}).items()):
        typer.echo(f"warning {code}: {count} artifact(s)")
    if body.get("hidden_count"):
        typer.echo(f"{body['hidden_count']} artifact(s) you cannot read are not counted in the warnings.")
    _more_hint(body)
    typer.echo("source: server")


def reassign_artifacts(from_id: str, to_id: str, artifact_ids: list[str] | None) -> dict:
    results: list[dict] = []
    totals = {"moved": 0, "already_owned": 0, "skipped": 0, "failed": 0}
    remaining = 0
    pending = list(dict.fromkeys(artifact_ids)) if artifact_ids else None
    after: str | None = None
    waiting_on: str | None = None
    while True:
        body: dict = {"from_user_id": from_id, "new_owner_user_id": to_id}
        if pending is not None:
            body["artifact_ids"] = pending[:100]
        elif after:
            body["after"] = after
        try:
            resp = api_post(f"{_BASE}/reassign", json=body, timeout=REASSIGN_TIMEOUT_S)
        except AdminChangeWaiting as waiting:
            waiting_on = waiting.request_id
            break
        except AgnesTransportError as exc:
            typer.echo(
                f"Error: {exc}\nThe server may still be moving artifacts; run the same command again, "
                "it is safe to retry.",
                err=True,
            )
            raise typer.Exit(1) from exc
        if resp.status_code != 200:
            _fail(resp)
        data = resp.json()
        remaining = data.get("remaining_owned", 0)
        batch = data.get("results") or []
        retry = [r["artifact_id"] for r in batch if r["outcome"] == "not_attempted"]
        results.extend(r for r in batch if r["outcome"] != "not_attempted")
        for key in totals:
            totals[key] += data.get(key, 0)
        totals["skipped"] -= len(retry)
        if pending is not None:
            sent = pending[:100]
            pending = retry + pending[100:]
            if not pending or len(retry) == len(sent):
                break
            continue
        after = data.get("next_after")
        if not after:
            break
    unattempted = len(pending or [])
    return {
        "results": results,
        **totals,
        "remaining_owned": remaining,
        "not_attempted": unattempted,
        "waiting_on_card": waiting_on,
    }


def reassign_succeeded(summary: dict, explicit: bool) -> bool:
    if summary["failed"] or summary["skipped"] or summary["not_attempted"] or summary.get("waiting_on_card"):
        return False
    return explicit or not summary["remaining_owned"]


def print_reassign_summary(summary: dict, explicit: bool = False) -> bool:
    typer.echo(f"{'ARTIFACT':<40} {'OUTCOME':<18} DETAIL")
    for row in summary["results"]:
        error = row.get("error") or {}
        detail = error.get("message") or error.get("error") or ""
        codes = ", ".join(w["code"] for w in row.get("warnings") or [])
        typer.echo(f"{row['artifact_id']:<40} {row['outcome']:<18} {detail or codes}")
    typer.echo(
        f"moved {summary['moved']}, already owned {summary['already_owned']}, skipped {summary['skipped']}, "
        f"failed {summary['failed']}, still owned by the source {summary['remaining_owned']}"
    )
    if summary.get("waiting_on_card"):
        typer.echo(
            f"The next batch waits for the person on a card in the chat (admin change {summary['waiting_on_card']}) "
            "and has not run. After it is run, run the same command again: it moves what the source still owns, "
            "and artifacts already moved are not moved twice."
        )
    return reassign_succeeded(summary, explicit)


@admin_artifacts_app.command("reassign", rich_help_panel=_PANEL_OWNERSHIP)
def reassign(
    from_user: str = typer.Option(..., "--from", help="User id or email the artifacts come from"),
    to: str = typer.Option(..., "--to", help="User id or email of the new owner (must be active)"),
    artifact: list[str] = typer.Option(None, "--artifact", help="Move only this artifact (repeatable); default: all"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Move one person's artifacts to another owner.

    This is an artifact handover: sharing stays, live data is not switched, and
    some automation needs setting up again. Without --artifact it moves
    everything the person still owns and exits 1 when anything failed or
    remains; with --artifact it exits 1 only when a named artifact was not moved.

    Calls `POST /api/admin/artifacts/reassign` in batches of up to 100."""
    explicit = bool(artifact)
    summary = reassign_artifacts(resolve_user_id(from_user), resolve_user_id(to), list(artifact) if artifact else None)
    if as_json:
        typer.echo(json.dumps(summary, indent=2, default=str))
        ok = reassign_succeeded(summary, explicit)
    else:
        ok = print_reassign_summary(summary, explicit)
    if not ok:
        raise typer.Exit(1)


@admin_artifacts_app.command("code-review", rich_help_panel=_PANEL_OPERATIONS)
def code_review_decide(
    artifact_id: str = typer.Argument(...),
    approve: bool = typer.Option(False, "--approve", help="Release the version's viewer data despite the check"),
    revoke: bool = typer.Option(False, "--revoke", help="Hold the version's viewer data again"),
    reason: str = typer.Option(..., "--reason", help="Why (required; stored on the version)"),
    version: int | None = typer.Option(None, "--version", help="Version number (default: the head)"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Approve anyway, or revoke, one version's per-reader live data.

    Calls `POST /api/admin/artifacts/{id}/code-review`."""
    if approve == revoke:
        typer.echo("Error: pass exactly one of --approve / --revoke", err=True)
        raise typer.Exit(2)
    payload = {"decision": "approve" if approve else "revoke", "reason": reason, "version": version}
    resp = api_post(f"{_BASE}/{artifact_id}/code-review", json=payload)
    if resp.status_code != 200:
        _fail(resp)
    row = resp.json()
    if as_json:
        typer.echo(json.dumps(row, indent=2, default=str))
        return
    typer.echo(
        f"{artifact_id} v{row.get('version')}: {row.get('previous_state') or 'none'} -> {row.get('state')} "
        f"(data_released={row.get('data_released')})"
    )
    if row.get("readers_message"):
        typer.echo(f"  {row['readers_message']}")


@admin_artifacts_app.command("audience", rich_help_panel=_PANEL_OPERATIONS)
def audience(
    service_account_id: str = typer.Argument(...),
    groups: str | None = typer.Option(None, "--groups", help="Comma-separated group ids this account may serve"),
    clear: bool = typer.Option(False, "--clear", help="Clear the audience — the account backs no shared artifact"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Show or set the groups a service account may serve artifact live data to.

    Calls `GET`/`PUT /api/admin/service-accounts/{id}/artifact-audience`.

    With neither --groups nor --clear it shows the current audience."""
    path = f"/api/admin/service-accounts/{service_account_id}/artifact-audience"
    if groups is None and not clear:
        resp = api_get(path)
    else:
        if groups is not None and clear:
            typer.echo("Pass only one of --groups or --clear.", err=True)
            raise typer.Exit(2)
        group_ids = None if clear else [g.strip() for g in (groups or "").split(",") if g.strip()]
        resp = api_put(path, json={"group_ids": group_ids})
    if resp.status_code != 200:
        _fail(resp)
    row = resp.json()
    if as_json:
        typer.echo(json.dumps(row, indent=2, default=str))
        return
    typer.echo(f"service_account_id={row.get('service_account_id')} group_ids={row.get('group_ids')}")


@admin_artifacts_app.command("gc", rich_help_panel=_PANEL_OPERATIONS)
def gc():
    """Run the artifacts garbage-collection sweep now.

    It deletes blobs, expires reservations and reconciles.
    """
    resp = api_post(f"{_BASE}/gc")
    if resp.status_code != 202:
        _fail(resp)
    body = resp.json()
    if body.get("status") == "skipped":
        typer.echo(f"skipped: {body.get('reason')}")
        return
    typer.echo(f"queued: {body.get('jobs')}")


_SECTIONS = ("attention", "usage", "exposure", "live_data", "reading", "services")


def _not_measured(value) -> str:
    return "not measured" if value is None else str(value)


def _echo_overview(body: dict) -> None:
    section = body.get("section")
    typer.echo(f"{section} · last {body.get('window_days')} days · as of {body.get('as_of')}")
    if section == "attention":
        for row in body.get("conditions") or []:
            count = "could not be checked" if row.get("status") != "ok" else row.get("count")
            typer.echo(f"  {row.get('label')}: {count}")
        return
    if section == "usage":
        for key, value in (body.get("tiles") or {}).items():
            typer.echo(f"  {key}: {value}")
        typer.echo(f"  surface coverage: {_not_measured(body.get('surface_coverage_pct'))}%")
        typer.echo(f"{'OWNER':<36} {'KIND':<16}{'STATE':<12}{'ARTIFACTS':<10}{'BYTES':<14}SHARE")
        for owner in body.get("owners") or []:
            label = owner.get("email") or owner.get("name") or owner.get("user_id") or ""
            share = owner.get("share")
            typer.echo(
                f"{label:<36} {owner.get('kind', ''):<16}{owner.get('state', ''):<12}"
                f"{owner.get('artifacts', 0):<10}{owner.get('bytes', 0):<14}"
                f"{'' if share is None else f'{share:.0%}'}{' *' if owner.get('concentrated') else ''}"
            )
        return
    typer.echo(json.dumps({k: v for k, v in body.items() if k not in ("definitions",)}, indent=2, default=str))


@admin_artifacts_app.command("overview", rich_help_panel=_PANEL_OPERATIONS)
def overview(
    section: str = typer.Option(
        "attention", "--section", help="attention, usage, exposure, live_data, reading or services"
    ),
    window: int = typer.Option(30, "--window", help="Window in days: 7, 30 or 90"),
    page: int = typer.Option(1, "--page", min=1, help="Page of the exposure list, 20 a page"),
    query: str = typer.Option("", "--query", help="Search the exposure list by owner, id or title"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Instance-wide artifacts overview, one section at a time.

    The same numbers as Admin > Activity > Artifacts and the MCP tool
    `admin_artifacts_overview`. Calls `GET /api/admin/artifacts/overview`."""
    if section not in _SECTIONS:
        typer.echo(f"Error: --section must be one of {', '.join(_SECTIONS)}", err=True)
        raise typer.Exit(2)
    if window not in (7, 30, 90):
        typer.echo("Error: --window must be 7, 30 or 90", err=True)
        raise typer.Exit(2)
    resp = api_get(f"{_BASE}/overview", params={"section": section, "window": window, "page": page, "q": query})
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2, default=str))
        return
    _echo_overview(body)


_INVENTORY_CHOICES = {
    "--sharing": ("private", "people", "groups", "everyone", "public_link"),
    "--owner-state": ("active", "deactivated", "unknown"),
    "--status": ("draft", "final", "trashed"),
    "--kind": ("document", "sheet", "space"),
    "--sort": (
        "title",
        "owner",
        "sharing",
        "status",
        "created",
        "last_version",
        "opens",
        "last_opened",
        "last_activity",
    ),
}
_SHARING_WORDS = {
    "private": "Private",
    "people": "Named people",
    "groups": "Groups",
    "everyone": "Everyone",
    "public_link": "Public link",
}
_UNSAFE_TEXT = re.compile(r"[\x00-\x1f\x7f-\x9f]+")


def _safe(text: object) -> str:
    return _UNSAFE_TEXT.sub(" ", "" if text is None else str(text)).strip()


def _choices(option: str, values: list[str] | None) -> list[str] | None:
    if values is None:
        return None
    allowed = _INVENTORY_CHOICES[option]
    for value in values:
        if value not in allowed:
            raise typer.BadParameter(f"{value!r} is not one of {', '.join(allowed)}", param_hint=option)
    return values


def _inventory_page(params: dict, cursor: str | None) -> tuple[int, dict]:
    resp = api_get(f"{_BASE}/inventory", params={**params, **({"cursor": cursor} if cursor else {})}, timeout=60.0)
    if resp.status_code == 409:
        return 409, {}
    if resp.status_code != 200:
        _fail(resp)
    return 200, resp.json()


def _inventory_all(params: dict) -> dict:
    for _attempt in range(2):
        rows: list[dict] = []
        first: dict | None = None
        cursor = None
        while True:
            status, body = _inventory_page(params, cursor)
            if status == 409:
                break
            first = first or body
            rows.extend(body.get("data") or [])
            cursor = body.get("next_cursor")
            if not body.get("has_more") or not cursor:
                return {**(first or {}), "data": rows, "has_more": False, "next_cursor": None}
        typer.echo("The inventory was recomputed while paging; starting again from the first page.", err=True)
    typer.echo("Error: the inventory kept changing while it was read; try again.", err=True)
    raise typer.Exit(1)


def _echo_inventory(body: dict) -> None:
    rows = body.get("data") or []
    if not rows:
        typer.echo("No artifact matches.")
    else:
        widths = (40, 30, 14, 10, 7, 26)
        typer.echo(fixed_width_row(widths, "TITLE", "OWNER", "SHARING", "STATUS", "OPENS", "LAST ACTIVITY", "ID"))
        for row in rows:
            owner = row.get("owner") or {}
            sharing = _SHARING_WORDS.get(row.get("sharing"), row.get("sharing"))
            if row.get("guests"):
                sharing = f"{sharing}, guests"
            opens = str(row.get("opens", 0)) if row.get("opens") or row.get("opens_recorded") else "-"
            typer.echo(
                fixed_width_row(
                    widths,
                    _safe(row.get("title")),
                    _safe(owner.get("email") or owner.get("name") or owner.get("user_id")),
                    sharing,
                    row.get("status"),
                    opens,
                    row.get("last_activity_at") or "",
                    row.get("artifact_id"),
                )
            )
    typer.echo(
        f"{len(rows)} of {body.get('total', 0)} artifact(s) · opens in the last {body.get('window_days')} days"
        f" · as of {body.get('as_of')}"
    )
    if not body.get("titles_shown", True):
        typer.echo("Titles are hidden where Artifact handover would hide them: this credential is narrowed.", err=True)
    recorded_from = body.get("opens_recorded_from")
    typer.echo(
        f"Opens recorded from {recorded_from or 'no read kept'}; open counts are "
        f"{'on' if body.get('open_counts_on') else 'off'} for the instance ('-' means no recorded opens)."
    )
    _more_hint(body)
    typer.echo("source: server")


@admin_artifacts_app.command("inventory", rich_help_panel=_PANEL_OPERATIONS)
def inventory(
    query: str = typer.Argument("", help="Search titles, owner names and emails, and artifact ids"),
    sharing: list[str] | None = typer.Option(
        None, "--sharing", help="private, people, groups, everyone or public_link; repeatable"
    ),
    guests: bool | None = typer.Option(None, "--guests/--no-guests", help="Only with, or only without, guests"),
    owner_state: list[str] | None = typer.Option(
        None, "--owner-state", help="active, deactivated or unknown; repeatable"
    ),
    owner: str | None = typer.Option(None, "--owner", help="Only artifacts this person owns (user id or email)"),
    status: list[str] | None = typer.Option(None, "--status", help="draft, final or trashed; repeatable"),
    kind: list[str] | None = typer.Option(None, "--kind", help="document, sheet or space; repeatable"),
    live_data: bool | None = typer.Option(
        None, "--live-data/--no-live-data", help="Only with, or only without, live data"
    ),
    max_opens: int | None = typer.Option(None, "--max-opens", min=0, help="At most this many opens in the window"),
    inactive_days: int | None = typer.Option(
        None, "--inactive-days", min=0, max=36500, help="Last activity older than this many days"
    ),
    min_age_days: int | None = typer.Option(
        None, "--min-age-days", min=0, max=36500, help="Created here at least this many days ago"
    ),
    window: int = typer.Option(30, "--window", help="Days counted for opens: 7, 30 or 90"),
    sort: str = typer.Option(
        "last_activity",
        "--sort",
        help="title, owner, sharing, status, created, last_version, opens, last_opened or last_activity",
    ),
    descending: bool = typer.Option(True, "--desc/--asc", help="Order of --sort; empty values come last"),
    limit: int | None = typer.Option(None, "--limit", min=1, max=200, help="Rows a page (default 50)"),
    cursor: str | None = typer.Option(None, "--cursor", help="Continue from the cursor a previous page printed"),
    every: bool = typer.Option(False, "--all", help="Follow the cursors and print every matching artifact"),
    as_json: bool = typer.Option(False, "--json"),
    as_csv: bool = typer.Option(False, "--csv", help="Write every matching artifact as CSV to stdout"),
):
    """List every artifact with its owner, sharing, opens and last activity.

    The artifact inventory: titles, owners, sharing, status, versions, opens
    and last activity, never content. Admins see every title; a narrowed
    credential sees a title only where Artifact handover shows it. This is
    server-only: artifacts and their reads live on the server, there is no
    local copy to search. Output ends with `source: server`.

    The same list as Admin > Activity > Artifacts > Inventory and the MCP
    tool `admin_artifacts_inventory`. Calls `GET /api/admin/artifacts/inventory`."""
    if window not in (7, 30, 90):
        raise typer.BadParameter("must be 7, 30 or 90", param_hint="--window")
    _choices("--sort", [sort])
    if as_csv:
        given = [name for name, value in (("--cursor", cursor), ("--limit", limit), ("--all", every)) if value]
        if given:
            typer.echo(f"Error: --csv holds every matching artifact and takes no {', '.join(given)}.", err=True)
            raise typer.Exit(2)
        if as_json:
            typer.echo("Error: choose one of --csv and --json.", err=True)
            raise typer.Exit(2)
    if every and cursor:
        typer.echo("Error: --all starts from the first page and takes no --cursor.", err=True)
        raise typer.Exit(2)
    params: dict = {"q": query, "window": window, "sort": sort, "direction": "desc" if descending else "asc"}
    for name, option, values in (
        ("sharing", "--sharing", sharing),
        ("owner_state", "--owner-state", owner_state),
        ("status", "--status", status),
        ("kind", "--kind", kind),
    ):
        picked = _choices(option, values)
        if picked:
            params[name] = picked
    for name, value in (
        ("guests", guests),
        ("live_data", live_data),
        ("max_opens", max_opens),
        ("inactive_days", inactive_days),
        ("min_age_days", min_age_days),
    ):
        if value is not None:
            params[name] = value
    if owner:
        params["owner"] = resolve_user_id(owner)
    if as_csv:
        with api_get_stream(f"{_BASE}/inventory", params={**params, "format": "csv"}, timeout=300.0) as resp:
            if resp.status_code != 200:
                resp.read()
                _fail(resp)
            sink = sys.stdout.buffer
            for chunk in resp.iter_bytes():
                sink.write(chunk)
            sink.flush()
            as_of = resp.headers.get("X-Export-As-Of") or "not reported"
        typer.echo(f"as of: {as_of}", err=True)
        typer.echo("source: server", err=True)
        return
    if limit is not None:
        params["limit"] = limit
    if every:
        body = _inventory_all(params)
    else:
        status_code, body = _inventory_page(params, cursor)
        if status_code == 409:
            typer.echo(
                "Error: the inventory was recomputed since this cursor was issued; run it again without --cursor.",
                err=True,
            )
            raise typer.Exit(1)
    if as_json:
        typer.echo(json.dumps(body, indent=2, default=str))
        return
    _echo_inventory(body)


@admin_artifacts_app.command("data-approvals", rich_help_panel=_PANEL_OPERATIONS)
def data_approvals(
    artifact: str | None = typer.Option(None, "--artifact", help="Only this artifact"),
    user: str | None = typer.Option(None, "--user", help="Only this person (user id or email)"),
    state: str | None = typer.Option(None, "--state", help="valid or not_valid"),
    limit: int = typer.Option(50, "--limit", min=1, max=50, help="Most approvals to list"),
    cursor: str | None = typer.Option(None, "--cursor", help="Continue from the cursor a previous page printed"),
    as_json: bool = typer.Option(False, "--json"),
):
    """List who was allowed which artifact's live data.

    Allowing and revoking happen in the web app only. This is server-only:
    approvals live on the server, there is no local copy to search. Output
    ends with `source: server`.

    Calls `GET /api/admin/artifact-data-approvals`."""
    if state not in (None, "valid", "not_valid"):
        typer.echo("Error: --state must be valid or not_valid", err=True)
        raise typer.Exit(2)
    given = {"artifact_id": artifact, "user_id": resolve_user_id(user) if user else None, "state": state}
    params: dict = {"limit": limit, **{k: v for k, v in given.items() if v}}
    if cursor:
        params["cursor"] = cursor
    resp = api_get("/api/admin/artifact-data-approvals", params=params)
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2, default=str))
        return
    rows = body.get("data") or []
    if not rows:
        typer.echo("No data approvals.")
    for row in rows:
        held = "valid" if row["state"] == "valid" else f"not valid ({row.get('reason')})"
        person = row["person"].get("email") or row["person"]["user_id"]
        ends = f", until {row['ends_at']}" if row.get("ends_at") else ""
        title = row.get("artifact_title") or row["artifact_id"]
        typer.echo(f"{row['id']}  {person}  {title}  {held}{ends}  by {row.get('decided_by') or '-'}")
    _more_hint(body)
    typer.echo("source: server")


@admin_artifacts_app.command("public-link-off", rich_help_panel=_PANEL_OPERATIONS)
def public_link_off(
    artifact_id: str = typer.Argument(...),
    reason: str = typer.Option(..., "--reason", help="Why (required; the owner sees it)"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Turn off one artifact's public link.

    Sharing with groups, people and guests stays.
    The owner is notified with the reason and can turn the link back on (a new
    link). Calls `POST /api/admin/artifacts/{id}/public-link/off`."""
    resp = api_post(f"{_BASE}/{artifact_id}/public-link/off", json={"reason": reason})
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2, default=str))
        return
    notified = "owner notified" if body.get("owner_notified") else "owner NOT notified"
    typer.echo(f"{artifact_id}: public link turned off ({notified})")


@admin_artifacts_app.command("previews-retry", rich_help_panel=_PANEL_OPERATIONS)
def previews_retry(
    reason: str = typer.Option(..., "--reason", help="Why (required; kept as a reference in the audit log)"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Queue failed previews of current versions again, at most 500 per call.

    Safe to repeat. Calls `POST /api/admin/artifacts/previews/retry-failed`."""
    resp = api_post(f"{_BASE}/previews/retry-failed", json={"reason": reason})
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2, default=str))
        return
    typer.echo(f"requeued: {body.get('requeued')} · failed still waiting: {body.get('remaining')}")


_TELEMETRY_BASE = f"{_BASE}/usage-telemetry"


def _read_headers_value() -> str:
    """The auth-headers value for `telemetry-headers set` — NEVER a command
    argument (argv is visible to every other process on the box, `ps`, and
    the shell history). Hidden prompt on a terminal, same as `agnes admin
    sso set-secret`; one line from stdin when piped
    (`printf '%s' 'k=v' | agnes admin artifacts telemetry-headers set`),
    where hiding input is neither possible nor meaningful.

    A standalone function (rather than inlined) so a test can monkeypatch
    it directly instead of fighting Click's own stdin/tty handling under
    `CliRunner`.
    """
    import sys

    if sys.stdin.isatty():
        return typer.prompt("Auth headers (k1=v1,k2=v2)", hide_input=True)
    return sys.stdin.readline().rstrip("\n")


@admin_artifacts_app.command("telemetry-headers", rich_help_panel=_PANEL_OPERATIONS)
def telemetry_headers(
    action: str = typer.Argument(..., help="set | clear | status"),
):
    """Manage the OTLP auth headers for workspace usage telemetry.

    The headers are a write-only vault secret —
    `PUT`/`DELETE`/`GET /api/admin/artifacts/usage-telemetry/headers`.

    `set` never takes the value on the command line — see
    `_read_headers_value`'s docstring."""
    if action == "set":
        value = _read_headers_value()
        if not value:
            typer.echo("Error: no headers value provided", err=True)
            raise typer.Exit(2)
        resp = api_put(f"{_TELEMETRY_BASE}/headers", json={"value": value})
        if resp.status_code != 204:
            _fail(resp)
        typer.echo("usage-telemetry headers set")
    elif action == "clear":
        resp = api_delete(f"{_TELEMETRY_BASE}/headers")
        if resp.status_code != 204:
            _fail(resp)
        typer.echo("usage-telemetry headers cleared")
    elif action == "status":
        resp = api_get(f"{_TELEMETRY_BASE}/headers")
        if resp.status_code != 200:
            _fail(resp)
        typer.echo(f"has_value={resp.json().get('has_value')}")
    else:
        typer.echo("Error: action must be one of set|clear|status", err=True)
        raise typer.Exit(2)


_STORE_CREDENTIALS_PATH = f"{_BASE}/store-credentials"


def _read_store_key_pair() -> tuple[str, str]:
    import sys

    if sys.stdin.isatty():
        access_key = typer.prompt("Access key", hide_input=True)
        secret_key = typer.prompt("Secret key", hide_input=True)
        return access_key.strip(), secret_key.strip()
    access_key = sys.stdin.readline().strip()
    secret_key = sys.stdin.readline().strip()
    return access_key, secret_key


def _echo_store_credentials(body: dict, as_json: bool) -> None:
    if as_json:
        typer.echo(json.dumps(body, indent=2, default=str))
        return
    typer.echo(
        f"source={body.get('source')} access_key_set={body.get('access_key_set')} "
        f"secret_key_set={body.get('secret_key_set')}"
    )


@admin_artifacts_app.command("store-credentials", rich_help_panel=_PANEL_OPERATIONS)
def store_credentials(
    action: str = typer.Argument(..., help="set | clear | status"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Manage the artifact object store's access key and secret key.

    The keys are a write-only vault secret —
    `PUT`/`DELETE`/`GET /api/admin/artifacts/store-credentials`.

    `set` never takes a key on the command line: it prompts with hidden
    input on a terminal, or reads two lines (access key, then secret key)
    from stdin when piped. `status` shows which source the store uses:
    vault, legacy_env, default_chain or invalid."""
    if action == "set":
        access_key, secret_key = _read_store_key_pair()
        if not access_key or not secret_key:
            typer.echo("Error: both an access key and a secret key are required", err=True)
            raise typer.Exit(2)
        resp = api_put(_STORE_CREDENTIALS_PATH, json={"access_key": access_key, "secret_key": secret_key})
        if resp.status_code != 200:
            _fail(resp)
        _echo_store_credentials(resp.json(), as_json)
    elif action == "clear":
        resp = api_delete(_STORE_CREDENTIALS_PATH)
        if resp.status_code != 204:
            _fail(resp)
        typer.echo("artifact store credentials cleared")
    elif action == "status":
        resp = api_get(_STORE_CREDENTIALS_PATH)
        if resp.status_code != 200:
            _fail(resp)
        _echo_store_credentials(resp.json(), as_json)
    else:
        typer.echo("Error: action must be one of set|clear|status", err=True)
        raise typer.Exit(2)


@admin_artifacts_app.command("store-probe", rich_help_panel=_PANEL_OPERATIONS)
def store_probe(as_json: bool = typer.Option(False, "--json")):
    """Test the artifact object store now, write access included.

    It lists, then puts, reads back and deletes one probe object —
    `POST /api/admin/artifacts/store-probe`. Exits 1 when the store fails."""
    resp = api_post(f"{_BASE}/store-probe")
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2, default=str))
    else:
        typer.echo(
            f"ok={body.get('ok')} backend={body.get('backend')} bucket={body.get('bucket')} "
            f"credential_source={body.get('credential_source')} error={body.get('error')} "
            f"latency_ms={body.get('latency_ms')}"
        )
    if not body.get("ok"):
        raise typer.Exit(1)


@admin_artifacts_app.command("telemetry-test", rich_help_panel=_PANEL_OPERATIONS)
def telemetry_test(as_json: bool = typer.Option(False, "--json")):
    """Send one synthetic OTLP record to the configured endpoint now.

    Calls `POST /api/admin/artifacts/usage-telemetry/test`."""
    resp = api_post(f"{_TELEMETRY_BASE}/test")
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2, default=str))
        return
    typer.echo(
        f"ok={body.get('ok')} status_code={body.get('status_code')} "
        f"duration_ms={body.get('duration_ms')} error={body.get('error')}"
    )


@admin_artifacts_app.command("telemetry-status", rich_help_panel=_PANEL_OPERATIONS)
def telemetry_status(as_json: bool = typer.Option(False, "--json")):
    """Show the delivery health of workspace usage telemetry.

    Calls `GET /api/admin/artifacts/usage-telemetry/status`."""
    resp = api_get(f"{_TELEMETRY_BASE}/status")
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2, default=str))
        return
    typer.echo(
        f"enabled={body.get('enabled')} endpoint_host={body.get('endpoint_host')} "
        f"headers_set={body.get('headers_set')} backlog={body.get('backlog')} "
        f"paused={body.get('paused')} last_success_at={body.get('last_success_at')} "
        f"last_error={body.get('last_error')}"
    )


__all__ = ["admin_artifacts_app"]
