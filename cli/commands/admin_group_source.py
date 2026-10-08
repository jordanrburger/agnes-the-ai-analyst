from __future__ import annotations

import json

import typer

from cli.client import api_delete, api_get, api_post, api_put

BASE = "/api/admin/group-sources/okta"

admin_group_source_app = typer.Typer(help="Admin: group sources that mirror a directory's groups")
okta_app = typer.Typer(help="Okta group source: reads each user's groups from the Okta API")
admin_group_source_app.add_typer(okta_app, name="okta")


def _fail(resp) -> None:
    try:
        body = resp.json()
        msg = body.get("detail") or body.get("error") or resp.text
    except (ValueError, AttributeError):
        msg = resp.text
    typer.echo(f"Error ({resp.status_code}): {msg}", err=True)
    raise typer.Exit(1)


def _status() -> dict:
    resp = api_get(BASE)
    if resp.status_code != 200:
        _fail(resp)
    return resp.json()


def _print_test(body: dict) -> None:
    if not body["ok"]:
        typer.echo(f"FAILED ({body['error_code']}): {body['hint']}", err=True)
        raise typer.Exit(1)
    if body.get("group_reports"):
        typer.echo(f"OK: groups found by {body['discovery_path']}")
        if body["listing_error_code"]:
            typer.echo(f"  group listing refused ({body['listing_error_code']}): {body['listing_hint']}")
        for report in body["group_reports"]:
            outcome = (
                f"{report['member_count']} members" if not report["error_code"] else f"ERROR {report['error_code']}"
            )
            typer.echo(f"  {report['name']}  [{report['id']}]  {outcome}")
        typer.echo(f"{body['login']} is in {len(body['groups'])} of them")
        return
    typer.echo(f"OK: {body['login']} is Okta user {body['okta_user_id']}")
    for group in body["groups"]:
        marker = "mirrored" if group["mirrored"] else "skipped"
        typer.echo(f"  {group['name']}  [{group['type']}, {marker}]")


@okta_app.command("status")
def status(as_json: bool = typer.Option(False, "--json", help="Machine-readable output")) -> None:
    """Show settings, key presence and health of the Okta group source."""
    body = _status()
    if as_json:
        typer.echo(json.dumps(body, indent=2, default=str))
        return
    typer.echo(f"Enabled:        {'yes' if body['enabled'] else 'no'}")
    typer.echo(f"Okta domain:    {body['domain'] or '(not set)'}")
    typer.echo(f"Client ID:      {body['client_id'] or '(not set)'}")
    typer.echo(f"Group prefix:   {body['group_prefix'] or '(all groups)'}")
    typer.echo(f"Membership:     {body['membership_mode']}")
    if body["groups"]:
        typer.echo(f"Group IDs:      {', '.join(body['groups'])}")
    typer.echo(f"Signing key:    {'present' if body['key_present'] else 'missing'}")
    typer.echo(f"Bound accounts: {body['bound_users']}  (conflicts: {body['conflicts']})")
    typer.echo(f"Memberships:    {body['okta_memberships']}")
    typer.echo(f"Last success:   {body['last_success_at'] or 'never'}")
    if body["last_failure_outcome"]:
        typer.echo(f"Last failure:   {body['last_failure_outcome']} at {body['last_failure_at']}")
    if body["per_user_problems"]:
        typer.echo(
            f"{body['per_user_problems']} accounts could not be matched to one Okta user; "
            "list them with `bindings --conflicts`."
        )
    if not body["enabled"] and body["okta_memberships"]:
        typer.echo(
            f"The source is off but {body['okta_memberships']} memberships from Okta remain; "
            "run `disable` to remove them."
        )
    if body["not_eligible_users"]:
        typer.echo(
            f"{body['not_eligible_users']} accounts get no Okta groups because they have not signed in "
            "with Google or SSO since this feature shipped."
        )


@okta_app.command("set")
def set_config(
    domain: str | None = typer.Option(None, "--domain", help="Okta host name, e.g. acme.okta.com"),
    client_id: str | None = typer.Option(None, "--client-id", help="Client ID of the Okta API Services app"),
    group_prefix: str | None = typer.Option(None, "--group-prefix", help="Mirror only groups starting with this"),
    membership_mode: str | None = typer.Option(
        None, "--membership-mode", help="user: read each user's groups; group: discover groups by prefix, read members"
    ),
    groups: str | None = typer.Option(
        None, "--groups", help="Comma-separated Okta group IDs, used only when listing groups is refused; '' clears"
    ),
) -> None:
    """Save the Okta domain, client ID, group prefix, membership mode and fallback group IDs. Values not passed stay as they are."""
    current = _status()
    body = {
        "domain": current["domain"] if domain is None else domain,
        "client_id": current["client_id"] if client_id is None else client_id,
        "group_prefix": current["group_prefix"] if group_prefix is None else group_prefix,
    }
    if membership_mode is not None:
        body["membership_mode"] = membership_mode
    if groups is not None:
        body["groups"] = [g.strip() for g in groups.split(",") if g.strip()]
    resp = api_put(f"{BASE}/config", json=body)
    if resp.status_code != 200:
        _fail(resp)
    typer.echo("Saved." + ("" if resp.json()["enabled"] else " The source is off; run `enable` after testing."))


@okta_app.command("new-key")
def new_key(yes: bool = typer.Option(False, "--yes", help="Skip the confirmation")) -> None:
    """Generate a new signing key and print the request to send to the Okta admin. Turns the source off."""
    if not yes:
        typer.confirm("Generate a new key? The source is turned off until the new public key is in Okta.", abort=True)
    resp = api_post(f"{BASE}/key")
    if resp.status_code != 200:
        _fail(resp)
    typer.echo(resp.json()["it_request"])


@okta_app.command("test")
def test(
    login: str | None = typer.Option(None, "--login", help="Okta login to look up; defaults to your own email"),
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output"),
) -> None:
    """Look a login up in Okta and list its groups. Writes nothing."""
    resp = api_post(f"{BASE}/test", json={"login": login})
    if resp.status_code != 200:
        _fail(resp)
    if as_json:
        typer.echo(json.dumps(resp.json(), indent=2))
        return
    _print_test(resp.json())


@okta_app.command("enable")
def enable() -> None:
    """Test the connection with your own login and turn the source on if it passes."""
    resp = api_put(f"{BASE}/state", json={"enabled": True})
    if resp.status_code != 200:
        _fail(resp)
    _print_test(resp.json()["test"])
    typer.echo("The Okta group source is on.")


@okta_app.command("disable")
def disable(yes: bool = typer.Option(False, "--yes", help="Skip the confirmation")) -> None:
    """Turn the source off and remove every membership it wrote. Groups and their grants stay."""
    if not yes:
        typer.confirm("Turn the source off and remove all memberships that came from Okta?", abort=True)
    resp = api_put(f"{BASE}/state", json={"enabled": False})
    if resp.status_code != 200:
        _fail(resp)
    typer.echo(f"Removed {resp.json()['removed_memberships']} memberships. The source is off.")


@okta_app.command("bindings")
def bindings(
    conflicts: bool = typer.Option(False, "--conflicts", help="Only accounts in conflict"),
    limit: int = typer.Option(50, "--limit", help="Maximum rows"),
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output"),
) -> None:
    """List accounts bound to an Okta user."""
    resp = api_get(f"{BASE}/bindings", params={"only_conflicts": str(conflicts).lower(), "limit": limit})
    if resp.status_code != 200:
        _fail(resp)
    rows = resp.json()["bindings"]
    if as_json:
        typer.echo(json.dumps(rows, indent=2))
        return
    if not rows:
        typer.echo("No bindings.")
        return
    for row in rows:
        typer.echo(f"{row['email']}  {row['external_id']}  {row['last_outcome'] or '-'}  ({row['user_id']})")


@okta_app.command("unlink")
def unlink(user_id: str, yes: bool = typer.Option(False, "--yes", help="Skip the confirmation")) -> None:
    """Forget an account's Okta binding; its Okta memberships are removed and the next refresh matches by login."""
    if not yes:
        typer.confirm(f"Remove the Okta binding of {user_id}?", abort=True)
    resp = api_delete(f"{BASE}/bindings/{user_id}")
    if resp.status_code != 204:
        _fail(resp)
    typer.echo("Unlinked.")
