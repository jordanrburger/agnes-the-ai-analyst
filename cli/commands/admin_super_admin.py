"""`agnes admin super-admin` — who holds the super admin role.

CLI counterpart to ``/api/admin/super-admins``:

  - ``list``   → ``GET    /api/admin/super-admins``
  - ``add``    → ``POST   /api/admin/super-admins``
  - ``remove`` → ``DELETE /api/admin/super-admins/{user_id}``

Only a super admin may add or remove one, and only while super admin mode is
on. An address listed in ``access.super_admins`` in ``instance.yaml`` is
removed there, never here.
"""

from __future__ import annotations

import json

import typer

from cli.client import api_delete, api_get, api_post, error_detail, error_detail_object

super_admin_app = typer.Typer(help="Super admins: who decides who is an admin and who reads internal data.")

_REFUSED = (
    "Only a super admin can do this, and only while super admin mode is on "
    "(access.super_admin_enabled with at least one address in access.super_admins)."
)


def _fail(resp) -> None:
    detail = error_detail_object(resp)
    if resp.status_code == 403 and detail == "super_admin_required":
        message = f"Refused: {_REFUSED}"
    elif isinstance(detail, dict) and detail.get("message"):
        message = f"Failed: {detail['message']}"
    else:
        message = f"Failed: {error_detail(resp)}"
    typer.echo(message, err=True)
    raise typer.Exit(1)


def _rows() -> dict:
    resp = api_get("/api/admin/super-admins")
    if resp.status_code != 200:
        _fail(resp)
    return resp.json()


@super_admin_app.command("list")
def super_admin_list(as_json: bool = typer.Option(False, "--json", help="Print the raw response")) -> None:
    """List the super admins: listed in instance.yaml, or added by a super admin."""
    body = _rows()
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    typer.echo(f"Super admin mode: {body['mode']}")
    rows = body["super_admins"]
    typer.echo(f"Super admins: {len(rows)}")
    for row in rows:
        how = "listed in instance.yaml" if row["listed"] else f"added ({row.get('source') or 'member'})"
        account = "" if row.get("user_id") else "  (no account yet)"
        typer.echo(f"  {row['email']:<36s} {how}{account}")


@super_admin_app.command("add")
def super_admin_add(email: str = typer.Argument(..., help="Email of an existing account")) -> None:
    """Make an existing account a super admin."""
    resp = api_post("/api/admin/super-admins", json={"email": email})
    if resp.status_code != 201:
        _fail(resp)
    typer.echo(f"{resp.json()['email']} is now a super admin")


@super_admin_app.command("remove")
def super_admin_remove(email: str = typer.Argument(..., help="Email of the super admin")) -> None:
    """Take the super admin role away from an account added by a super admin."""
    wanted = email.strip().lower()
    row = next((r for r in _rows()["super_admins"] if r["email"].strip().lower() == wanted), None)
    if row is None or not row.get("user_id"):
        typer.echo(f"Not a super admin: {email}", err=True)
        raise typer.Exit(1)
    resp = api_delete(f"/api/admin/super-admins/{row['user_id']}")
    if resp.status_code not in (200, 204):
        _fail(resp)
    typer.echo(f"{row['email']} is no longer a super admin")
