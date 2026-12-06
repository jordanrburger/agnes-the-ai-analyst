"""`agnes admin service-account` — headless identity CRUD + PAT issuance
(issue #1534).

CLI counterpart to the ``/api/admin/service-accounts`` surface. Each
subcommand maps 1:1 to one HTTP endpoint:

  - ``create``       → ``POST /api/admin/service-accounts``
  - ``list``         → ``GET  /api/admin/service-accounts``
  - ``token``        → ``POST /api/admin/service-accounts/{id}/tokens``
  - ``deactivate``   → ``PATCH /api/admin/service-accounts/{id}`` (``active: false``)
  - ``activate``     → ``PATCH /api/admin/service-accounts/{id}`` (``active: true``)
  - ``revoke-token`` → ``DELETE /auth/admin/tokens/{token_id}`` (the
    existing admin-on-behalf token surface — service accounts mint no
    second revocation pipeline of their own)

Requires the Postgres app-state backend — a DuckDB-backed instance answers
a typed 501, surfaced verbatim (see ``_fail``).
"""

from __future__ import annotations

import json as _json
import re

import typer

from cli.client import api_delete, api_get, api_patch, api_post, api_put
from urllib.parse import quote

service_account_app = typer.Typer(help="Admin: service-account identities (headless, own grants, own PATs)")


def _fail(resp) -> None:
    try:
        body = resp.json()
    except Exception:
        body = {}
    detail = body.get("detail") if isinstance(body, dict) else None
    if detail is None and isinstance(body, dict):
        detail = body.get("error")
    msg = (
        detail
        if isinstance(detail, str)
        else (_json.dumps(detail) if detail is not None else (resp.text or f"HTTP {resp.status_code}"))
    )
    typer.echo(f"Error ({resp.status_code}): {msg}", err=True)
    raise typer.Exit(1)


def _resolve_service_account_id(ref: str) -> str:
    """Accept either an id or a slug (the part before ``@service.local``)."""
    resp = api_get("/api/admin/service-accounts")
    if resp.status_code != 200:
        _fail(resp)
    for row in resp.json():
        if row["id"] == ref or row["email"] == ref or row["email"].split("@")[0] == ref:
            return row["id"]
    typer.echo(f"Service account not found: {ref}", err=True)
    raise typer.Exit(1)


def _resolve_group_id(ref: str) -> str:
    resp = api_get("/api/admin/groups")
    if resp.status_code != 200:
        _fail(resp)
    for group in resp.json():
        if ref in (group["id"], group["name"]):
            return str(group["id"])
    typer.echo(f"Group not found: {ref}", err=True)
    raise typer.Exit(1)


def _section(title: str, lines: list[str]) -> None:
    typer.echo("")
    typer.echo(title)
    for line in lines or ["none"]:
        typer.echo(f"  {line}")


def _parse_ttl(ttl: str) -> dict[str, int]:
    m = re.fullmatch(r"(\d+)([dh])", ttl.lower().strip())
    if not m:
        raise typer.BadParameter(f"Invalid TTL: {ttl!r}. Use e.g. 30d, 90d, 365d or 12h; tokens expire within 365d.")
    amount = int(m.group(1))
    return {"expires_in_days": amount} if m.group(2) == "d" else {"ttl_seconds": amount * 3600}


_JOB_RIGHT_HELP = (
    "What the jobs of apps bound to the account may do beyond reading data, repeatable: "
    "write:own-groups (manage its own groups), read:user-lookup (find users), "
    "write:service-problems (report service problems to admins), "
    "write:access-policies (write the access policy of tables an admin allowed)"
)


def _job_rights_words(data: dict) -> str:
    return ", ".join(data.get("job_scopes") or []) or "-"


@service_account_app.command("create")
def create(
    name: str = typer.Argument(..., help="Display name (e.g. 'CI Bot')"),
    slug: str = typer.Option(..., "--slug", help="Lowercase id for the synthetic address (e.g. 'ci-bot')"),
    purpose: str | None = typer.Option(None, "--purpose", help="What the account is for, at most 500 characters"),
    owner_group: str | None = typer.Option(
        None, "--owner-group", help="Group answerable for the account, by name or id (default: Admin)"
    ),
    no_group: bool = typer.Option(False, "--no-group", help="Do not create the account's own group svc:<slug>"),
    job_right: list[str] | None = typer.Option(None, "--job-right", help=_JOB_RIGHT_HELP),
    as_json: bool = typer.Option(False, "--json"),
):
    """Create a service account.

    It gets a synthetic `<slug>@service.local`
    address, is active immediately, and is never added to the Admin group.
    With service accounts v2 on it also gets its own group svc:<slug>, with
    itself as the only member, unless --no-group is given."""
    body: dict = {"name": name, "slug": slug}
    if purpose is not None:
        body["purpose"] = purpose
    if owner_group is not None:
        body["owner_group_id"] = _resolve_group_id(owner_group)
    if no_group:
        body["create_group"] = False
    if job_right:
        body["job_scopes"] = list(job_right)
    resp = api_post("/api/admin/service-accounts", json=body)
    if resp.status_code != 201:
        _fail(resp)
    data = resp.json()
    if as_json:
        typer.echo(_json.dumps(data, indent=2))
        return
    typer.echo(f"Created service account {data['id']}")
    typer.echo(f"  name:  {data['name']}")
    typer.echo(f"  email: {data['email']}")
    if data.get("owner_group_name"):
        typer.echo(f"  owner: {data['owner_group_name']}")
    own_group = "svc:" + data["email"].split("@", 1)[0]
    if data.get("group_id"):
        typer.echo(f"  group: {own_group}")
    typer.echo("")
    target = f"{own_group} what it needs" if data.get("group_id") else "it a group"
    typer.echo(f"Grant {target}, then mint a token:  agnes admin service-account token {data['id']} --name ci")


@service_account_app.command("list")
def list_accounts(as_json: bool = typer.Option(False, "--json")):
    """List service accounts with a per-account token summary."""
    resp = api_get("/api/admin/service-accounts")
    if resp.status_code != 200:
        _fail(resp)
    rows = resp.json()
    if as_json:
        typer.echo(_json.dumps(rows, indent=2))
        return
    if not rows:
        typer.echo("No service accounts yet. Create one with: agnes admin service-account create <name> --slug <slug>")
        return
    typer.echo(f"{'ID':36s} {'EMAIL':30s} {'ACTIVE':7s} {'TOKENS':7s} {'LAST USED':20s} SOONEST EXPIRY")
    for r in rows:
        typer.echo(
            f"{r['id']:36s} {r['email']:30s} {str(r['active']):7s} {r['token_count']:<7} "
            f"{(r.get('last_used_at') or '-'):20s} {r.get('soonest_expiry') or '-'}"
        )


@service_account_app.command("show")
def show(
    ref: str = typer.Argument(..., help="Service account id, slug, or email"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Show a service account: owner, purpose, groups, grants, tokens and apps.

    Server-only: service accounts, their groups, grants and tokens are server
    app-state and are never pulled locally, so there is no --scope; text
    output ends with `source: server`."""
    account_id = _resolve_service_account_id(ref)
    resp = api_get(f"/api/admin/service-accounts/{account_id}")
    if resp.status_code != 200:
        _fail(resp)
    data = resp.json()
    if as_json:
        typer.echo(_json.dumps(data, indent=2))
        return
    typer.echo(f"{data['email']}  {data.get('name') or ''}".rstrip())
    typer.echo(f"  id:      {data['id']}")
    typer.echo(f"  active:  {data['active']}")
    typer.echo(f"  owner:   {data.get('owner_group_name') or '-'}")
    typer.echo(f"  purpose: {data.get('purpose') or '-'}")
    typer.echo(f"  job rights: {_job_rights_words(data)}")
    _section(
        "Groups",
        [f"{g['name']}{'  (its own group)' if g['is_own_group'] else ''}" for g in data.get("groups") or []],
    )
    _section(
        "Grants",
        [
            f"{r['resource_type']:20s} {r.get('display_name') or r['resource_id']}"
            f"  via {r.get('group_name') or r['group_id']}"
            for r in data.get("rights") or []
        ],
    )
    _section(
        "Tokens",
        [
            f"{t['name']:20s} {t['id']}  scope {t.get('scope') or '-'}"
            f"  scopes {', '.join(t.get('scopes') or []) or '-'}  expires {t.get('expires_at') or 'never'}"
            f"  last used {t.get('last_used_at') or 'never'}"
            f"{' from ' + t['last_used_ip'] if t.get('last_used_ip') else ''}"
            f"{'  revoked ' + t['revoked_at'] if t.get('revoked_at') else ''}"
            for t in data.get("tokens") or []
        ],
    )
    _section(
        "Apps",
        [
            line
            for a in data.get("bound_apps") or []
            for line in [f"{a['slug']:20s} {a['name']}  {a['state_label']}"]
            + [
                f"  job {j['name']:18s} {j.get('last_run_status') or 'not run yet':10s} {j.get('last_run_at') or '-'}"
                f"  {j.get('last_run_summary') or ''}".rstrip()
                for j in a.get("jobs") or []
            ]
        ],
    )
    typer.echo("")
    typer.echo("source: server")


@service_account_app.command("update")
def update(
    ref: str = typer.Argument(..., help="Service account id, slug, or email"),
    purpose: str | None = typer.Option(None, "--purpose", help="What the account is for; an empty value clears it"),
    owner_group: str | None = typer.Option(
        None, "--owner-group", help="Group answerable for the account, by name or id; an empty value gives it to Admin"
    ),
    job_right: list[str] | None = typer.Option(None, "--job-right", help=_JOB_RIGHT_HELP + "; replaces the list"),
    no_job_rights: bool = typer.Option(False, "--no-job-rights", help="Take every job right away"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Change a service account's purpose, owner group or job rights."""
    body: dict = {}
    if job_right and no_job_rights:
        raise typer.BadParameter("Pass --job-right or --no-job-rights, not both.")
    if job_right:
        body["job_scopes"] = list(job_right)
    if no_job_rights:
        body["job_scopes"] = []
    if purpose is not None:
        body["purpose"] = purpose
    if owner_group is not None:
        body["owner_group_id"] = _resolve_group_id(owner_group) if owner_group.strip() else None
    if not body:
        raise typer.BadParameter("Pass --purpose, --owner-group, --job-right or --no-job-rights.")
    account_id = _resolve_service_account_id(ref)
    resp = api_patch(f"/api/admin/service-accounts/{account_id}", json=body)
    if resp.status_code != 200:
        _fail(resp)
    data = resp.json()
    if as_json:
        typer.echo(_json.dumps(data, indent=2))
        return
    typer.echo(f"Updated {ref}")
    typer.echo(f"  owner:   {data.get('owner_group_name') or '-'}")
    typer.echo(f"  purpose: {data.get('purpose') or '-'}")
    typer.echo(f"  job rights: {_job_rights_words(data)}")


@service_account_app.command("token")
def mint_token(
    ref: str = typer.Argument(..., help="Service account id, slug, or email"),
    name: str = typer.Option(..., "--name", help="Human label for the token"),
    ttl: str | None = typer.Option(
        None,
        "--ttl",
        help="Lifetime, at most 365d (e.g. 30d, 90d, 12h); default: the instance's service account token lifetime",
    ),
    scope: list[str] = typer.Option(
        [],
        "--scope",
        help="Token scope the token is limited to, repeatable: read:data, read:instance-mirror or directory-import:<source>",
    ),
    raw: bool = typer.Option(False, "--raw", help="Print only the raw token (for CI)"),
):
    """Create a personal access token for a service account.

    Requires an interactive admin
    session — a PAT-authenticated admin gets a typed 403 here too (#1292).
    With --scope the token reaches only the routes its token scopes admit,
    and never more than the account's own grants."""
    account_id = _resolve_service_account_id(ref)
    body: dict = {"name": name}
    if ttl is not None:
        body.update(_parse_ttl(ttl))
    if scope:
        body["scopes"] = scope
    resp = api_post(f"/api/admin/service-accounts/{account_id}/tokens", json=body)
    if resp.status_code != 201:
        _fail(resp)
    data = resp.json()
    if raw:
        typer.echo(data["token"])
        return
    typer.echo("Service-account personal access token created — this is shown ONCE:")
    typer.echo("")
    typer.echo(f"    {data['token']}")
    typer.echo("")
    typer.echo(f"id:      {data['id']}")
    typer.echo(f"name:    {data['name']}")
    typer.echo(f"scopes:  {', '.join(data.get('scopes') or []) or '-'}")
    typer.echo(f"expires: {data.get('expires_at') or 'never'}")


@service_account_app.command("deactivate")
def deactivate(ref: str = typer.Argument(..., help="Service account id, slug, or email")):
    """Deactivate a service account.

    The same `users.active` flip a human account gets;
    every one of its PATs stops authenticating immediately."""
    account_id = _resolve_service_account_id(ref)
    resp = api_patch(f"/api/admin/service-accounts/{account_id}", json={"active": False})
    if resp.status_code != 200:
        _fail(resp)
    typer.echo(f"Deactivated {ref}")


@service_account_app.command("activate")
def activate(ref: str = typer.Argument(..., help="Service account id, slug, or email")):
    """Re-activate a deactivated service account."""
    account_id = _resolve_service_account_id(ref)
    resp = api_patch(f"/api/admin/service-accounts/{account_id}", json={"active": True})
    if resp.status_code != 200:
        _fail(resp)
    typer.echo(f"Activated {ref}")


@service_account_app.command("revoke-token")
def revoke_token(token_id: str = typer.Argument(..., help="Token id (see `agnes admin service-account list`/API)")):
    """Revoke one of a service account's tokens.

    Reuses the existing
    admin-on-behalf token surface (`DELETE /auth/admin/tokens/{id}`); a
    service account mints no second revocation pipeline of its own."""
    resp = api_delete(f"/auth/admin/tokens/{token_id}")
    if resp.status_code != 204:
        _fail(resp)
    typer.echo(f"Revoked token {token_id}")


policy_tables_app = typer.Typer(help="Tables whose access policy the service account's jobs may write.")
service_account_app.add_typer(policy_tables_app, name="policy-tables")


@policy_tables_app.command("list")
def list_policy_tables(
    ref: str = typer.Argument(..., help="Service account id, slug, or email"),
    as_json: bool = typer.Option(False, "--json"),
):
    """List tables allowed for policy writes.

    Server-only: these allowances live in server app-state and are never pulled locally.
    """
    account_id = _resolve_service_account_id(ref)
    resp = api_get(f"/api/admin/service-accounts/{quote(account_id, safe='')}/policy-tables")
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(_json.dumps(body, indent=2))
        return
    for row in body["data"]:
        typer.echo(f"{row['table_id']}  {row['table_name']}  allowed {row['granted_at']}")
    if not body["data"]:
        typer.echo("No policy tables allowed. Use policy-tables add <account> <table-id>.")
    typer.echo("source: server")


@policy_tables_app.command("add")
def add_policy_table(
    ref: str = typer.Argument(..., help="Service account id, slug, or email"),
    table_id: str = typer.Argument(..., help="Registered table id"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Allow this table's policy writes from the next job run; adds no data access."""
    account_id = _resolve_service_account_id(ref)
    resp = api_put(f"/api/admin/service-accounts/{quote(account_id, safe='')}/policy-tables/{quote(table_id, safe='')}")
    if resp.status_code != 200:
        _fail(resp)
    typer.echo(
        _json.dumps(resp.json(), indent=2) if as_json else f"Allowed policy writes for {table_id} from the next run"
    )


@policy_tables_app.command("remove")
def remove_policy_table(
    ref: str = typer.Argument(..., help="Service account id, slug, or email"),
    table_id: str = typer.Argument(..., help="Registered table id"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Revoke this table's policy writes immediately."""
    account_id = _resolve_service_account_id(ref)
    resp = api_delete(
        f"/api/admin/service-accounts/{quote(account_id, safe='')}/policy-tables/{quote(table_id, safe='')}"
    )
    if resp.status_code != 204:
        _fail(resp)
    typer.echo(_json.dumps({"table_id": table_id}, indent=2) if as_json else f"Removed policy writes for {table_id}")
