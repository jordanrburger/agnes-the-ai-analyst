from __future__ import annotations

import json

import typer

from cli.client import api_delete, api_get, api_post, api_put

BASE = "/api/admin/group-sources/okta"

admin_group_source_app = typer.Typer(help="Manage group sources that mirror a directory's groups.")
okta_app = typer.Typer(help="Okta group source: reads each user's groups from the Okta API.")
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
        _print_admin_group(body)
        return
    typer.echo(f"OK: {body['login']} is Okta user {body['okta_user_id']}")
    for group in body["groups"]:
        marker = "mirrored" if group["mirrored"] else "skipped"
        typer.echo(f"  {group['name']}  [{group['type']}, {marker}]")
    _print_admin_group(body)


def _print_admin_group(body: dict) -> None:
    report = body.get("admin_group")
    if not report:
        return
    member = "is" if report["login_is_member"] else "is not"
    if report["readable"] is None:
        typer.echo(f"Admin group: {report['id']}  ({body['login']} {member} a member)")
        return
    if not report["readable"]:
        reason = report["hint"] or report["error_code"]
        typer.echo(f"WARNING: Admin group {report['id']} cannot be read, so nobody gets Admin from it. {reason}")
        return
    count = "" if report["member_count"] is None else f", {report['member_count']} members"
    typer.echo(f"Admin group: {report['name']}  [{report['id']}]{count}; {body['login']} {member} a member")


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
    typer.echo(f"Admin group:    {body['admin_group'] or '(none)'}")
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
    admin_group: str | None = typer.Option(
        None, "--admin-group", help="Okta group ID whose members get the Admin role; '' clears"
    ),
) -> None:
    """Save the Okta domain, client ID, group prefix and other settings.

    Covers the Okta domain, client ID, group prefix, membership mode, fallback group IDs and admin group. Values not passed stay as they are."""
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
    if admin_group is not None:
        body["admin_group"] = admin_group
    resp = api_put(f"{BASE}/config", json=body)
    if resp.status_code != 200:
        _fail(resp)
    typer.echo("Saved." + ("" if resp.json()["enabled"] else " The source is off; run `enable` after testing."))


@okta_app.command("new-key")
def new_key(yes: bool = typer.Option(False, "--yes", help="Skip the confirmation")) -> None:
    """Generate a new signing key and print the request for the Okta admin.

    Turns the source off."""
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
    """Turn the source off and remove every membership it wrote.

    Groups and their grants stay."""
    if not yes:
        typer.confirm("Turn the source off and remove all memberships that came from Okta?", abort=True)
    resp = api_put(f"{BASE}/state", json={"enabled": False})
    if resp.status_code != 200:
        _fail(resp)
    removed = resp.json()["removed_memberships"]
    typer.echo(f"Removed {removed} membership{'' if removed == 1 else 's'}. The source is off.")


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
    """Forget an account's Okta binding and remove its Okta memberships.

    The next refresh matches by login."""
    if not yes:
        typer.confirm(f"Remove the Okta binding of {user_id}?", abort=True)
    resp = api_delete(f"{BASE}/bindings/{user_id}")
    if resp.status_code != 204:
        _fail(resp)
    typer.echo("Unlinked.")


ENTRA_BASE = "/api/admin/group-sources/entra"
entra_app = typer.Typer(help="Microsoft Entra ID group source: reads each user's groups from Microsoft Graph.")
admin_group_source_app.add_typer(entra_app, name="entra")


def _entra_status() -> dict:
    resp = api_get(ENTRA_BASE)
    if resp.status_code != 200:
        _fail(resp)
    return resp.json()


def _print_entra_test(body: dict) -> None:
    if not body["ok"]:
        typer.echo(f"FAILED ({body['error_code']}): {body['hint']}", err=True)
        raise typer.Exit(1)
    typer.echo(f"OK: {body['login']} is Entra user {body['entra_user_id']}")
    for group in body["groups"]:
        marker = "mirrored" if group["mirrored"] else "skipped"
        typer.echo(f"  {group['name']}  [{group['id']}, {marker}]")
    _print_admin_group(body)


@entra_app.command("status")
def entra_status(as_json: bool = typer.Option(False, "--json", help="Machine-readable output")) -> None:
    """Show settings, secret presence and health of the Entra group source."""
    body = _entra_status()
    if as_json:
        typer.echo(json.dumps(body, indent=2, default=str))
        return
    typer.echo(f"Enabled:        {'yes' if body['enabled'] else 'no'}")
    typer.echo(f"Tenant ID:      {body['tenant_id'] or '(not set)'}")
    typer.echo(f"Client ID:      {body['client_id'] or '(not set)'}")
    typer.echo(f"Group prefix:   {body['group_prefix'] or '(all groups)'}")
    typer.echo(f"Admin group:    {body['admin_group'] or '(none)'}")
    typer.echo(f"Client secret:  {'stored' if body['secret_present'] else 'missing'}")
    typer.echo(f"Bound accounts: {body['bound_users']}  (conflicts: {body['conflicts']})")
    typer.echo(f"Memberships:    {body['entra_memberships']}")
    typer.echo(f"Last success:   {body['last_success_at'] or 'never'}")
    if body["last_failure_outcome"]:
        typer.echo(f"Last failure:   {body['last_failure_outcome']} at {body['last_failure_at']}")
    if body["per_user_problems"]:
        typer.echo(
            f"{body['per_user_problems']} accounts could not be matched to one Entra user; "
            "list them with `bindings --conflicts`."
        )
    if not body["enabled"] and body["entra_memberships"]:
        typer.echo(
            f"The source is off but {body['entra_memberships']} memberships from Entra remain; "
            "run `disable` to remove them."
        )
    if body["not_eligible_users"]:
        typer.echo(
            f"{body['not_eligible_users']} accounts get no Entra groups because no Microsoft, Google or "
            "SSO sign-in has been recorded for them."
        )


@entra_app.command("set")
def entra_set_config(
    tenant_id: str | None = typer.Option(None, "--tenant-id", help="Directory (tenant) ID of the Entra tenant"),
    client_id: str | None = typer.Option(None, "--client-id", help="Application (client) ID of the app registration"),
    group_prefix: str | None = typer.Option(None, "--group-prefix", help="Mirror only groups starting with this"),
    admin_group: str | None = typer.Option(
        None, "--admin-group", help="Entra group object ID whose members get the Admin role; '' clears"
    ),
) -> None:
    """Save the tenant ID, client ID, group prefix and admin group.

    Values not passed stay as they are."""
    current = _entra_status()
    body = {
        "tenant_id": current["tenant_id"] if tenant_id is None else tenant_id,
        "client_id": current["client_id"] if client_id is None else client_id,
        "group_prefix": current["group_prefix"] if group_prefix is None else group_prefix,
    }
    if admin_group is not None:
        body["admin_group"] = admin_group
    resp = api_put(f"{ENTRA_BASE}/config", json=body)
    if resp.status_code != 200:
        _fail(resp)
    typer.echo("Saved." + ("" if resp.json()["enabled"] else " The source is off; run `enable` after testing."))


@entra_app.command("set-secret")
def entra_set_secret() -> None:
    """Store or rotate the client secret (hidden prompt, never on the command line)."""
    value = typer.prompt("Client secret", hide_input=True)
    resp = api_put(f"{ENTRA_BASE}/client-secret", json={"value": value})
    if resp.status_code != 204:
        _fail(resp)
    typer.echo("Client secret stored (encrypted in the server vault).")


@entra_app.command("clear-secret")
def entra_clear_secret(yes: bool = typer.Option(False, "--yes", help="Skip the confirmation")) -> None:
    """Remove the stored client secret and turn the source off.

    Memberships stay until `disable`."""
    if not yes:
        typer.confirm("Remove the client secret? The source is turned off until a new one is stored.", abort=True)
    resp = api_delete(f"{ENTRA_BASE}/client-secret")
    if resp.status_code != 204:
        _fail(resp)
    typer.echo("Client secret removed. The source is off.")


@entra_app.command("request")
def entra_request() -> None:
    """Print the request to send to the Entra admin.

    Covers the app registration, permissions and admin consent."""
    typer.echo(_entra_status()["it_request"])


@entra_app.command("test")
def entra_test(
    login: str | None = typer.Option(None, "--login", help="Address to look up; defaults to your own email"),
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output"),
) -> None:
    """Look an address up in Entra and list its groups. Writes nothing."""
    resp = api_post(f"{ENTRA_BASE}/test", json={"login": login})
    if resp.status_code != 200:
        _fail(resp)
    if as_json:
        typer.echo(json.dumps(resp.json(), indent=2))
        return
    _print_entra_test(resp.json())


@entra_app.command("enable")
def entra_enable() -> None:
    """Test the connection with your own address and turn the source on if it passes."""
    resp = api_put(f"{ENTRA_BASE}/state", json={"enabled": True})
    if resp.status_code != 200:
        _fail(resp)
    _print_entra_test(resp.json()["test"])
    typer.echo("The Entra group source is on.")


@entra_app.command("disable")
def entra_disable(yes: bool = typer.Option(False, "--yes", help="Skip the confirmation")) -> None:
    """Turn the source off and remove every Entra membership.

    This includes memberships written at Microsoft sign-in."""
    if not yes:
        typer.confirm("Turn the source off and remove all memberships that came from Entra?", abort=True)
    resp = api_put(f"{ENTRA_BASE}/state", json={"enabled": False})
    if resp.status_code != 200:
        _fail(resp)
    removed = resp.json()["removed_memberships"]
    typer.echo(f"Removed {removed} membership{'' if removed == 1 else 's'}. The source is off.")


@entra_app.command("bindings")
def entra_bindings(
    conflicts: bool = typer.Option(False, "--conflicts", help="Only accounts in conflict"),
    limit: int = typer.Option(50, "--limit", help="Maximum rows"),
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output"),
) -> None:
    """List accounts bound to an Entra user."""
    resp = api_get(f"{ENTRA_BASE}/bindings", params={"only_conflicts": str(conflicts).lower(), "limit": limit})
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


@entra_app.command("unlink")
def entra_unlink(user_id: str, yes: bool = typer.Option(False, "--yes", help="Skip the confirmation")) -> None:
    """Forget an account's Entra binding and remove its Entra memberships.

    The next refresh binds it again."""
    if not yes:
        typer.confirm(f"Remove the Entra binding of {user_id}?", abort=True)
    resp = api_delete(f"{ENTRA_BASE}/bindings/{user_id}")
    if resp.status_code != 204:
        _fail(resp)
    typer.echo("Unlinked.")


GOOGLE_BASE = "/api/admin/group-sources/google"
google_app = typer.Typer(help="Google Workspace group source: reads each user's groups from the Admin SDK.")
admin_group_source_app.add_typer(google_app, name="google")


def _google_status() -> dict:
    resp = api_get(GOOGLE_BASE)
    if resp.status_code != 200:
        _fail(resp)
    return resp.json()


def _print_google_test(body: dict) -> None:
    if not body["ok"]:
        typer.echo(f"FAILED ({body['error_code']}): {body['hint']}", err=True)
        raise typer.Exit(1)
    count = len(body["groups"])
    typer.echo(f"OK: {body['login']} is in {count} group{'' if count == 1 else 's'}")
    for group in body["groups"]:
        typer.echo(f"  {group['email']}  [{'mirrored' if group['matches_prefix'] else 'skipped'}]")
    if body["would_deny_sign_in"]:
        typer.echo("WARNING: none of these groups matches the prefix, so this person could not sign in with Google.")
    report = body.get("admin_group")
    if report:
        member = "is" if report["in_groups"] else "is not"
        typer.echo(f"Admin group: {report['email']}; {body['login']} {member} a member")
        if report["error_code"]:
            typer.echo(f"WARNING: {report['hint'] or report['error_code']}")


@google_app.command("show")
def google_show(as_json: bool = typer.Option(False, "--json", help="Machine-readable output")) -> None:
    """Show settings, key presence and health of the Google group source."""
    body = _google_status()
    if as_json:
        typer.echo(json.dumps(body, indent=2, default=str))
        return
    env = body["environment"]
    active = env if env["active"] else body
    typer.echo(f"Settings from:  {'instance.yaml' if body['managed'] else 'environment variables'}")
    typer.echo(f"Enabled:        {'yes' if body['enabled'] else 'no'}")
    typer.echo(f"Admin address:  {active['subject'] or '(not set)'}")
    typer.echo(f"Service acct:   {active['sa_email'] or '(VM service account)'}")
    typer.echo(f"Group prefix:   {active['group_prefix'] or '(all groups)'}")
    typer.echo(f"Admin group:    {active['admin_group'] or '(none)'}")
    if body["key_client_email"]:
        key = f"stored ({body['key_client_email']})"
    elif body["key_present"]:
        key = "stored but not usable"
    else:
        key = "none (keyless on GCP)"
    typer.echo(f"Key:            {key}")
    typer.echo(f"Synced users:   {body['synced_users']}")
    typer.echo(f"Memberships:    {body['google_memberships']}")
    typer.echo(f"Last success:   {body['last_success_at'] or 'never'}")
    if body["last_failure_outcome"]:
        typer.echo(f"Last failure:   {body['last_failure_outcome']} at {body['last_failure_at']}")
    if env["active"]:
        typer.echo(
            f"Saved for takeover: admin address {body['subject'] or 'not set'}, prefix "
            f"{body['group_prefix'] or 'none'}, admin group {body['admin_group'] or 'none'}; "
            "`enable` switches to these, filling blank ones from the environment."
        )


@google_app.command("configure")
def google_configure(
    subject: str | None = typer.Option(None, "--subject", help="Workspace admin address to impersonate"),
    sa_email: str | None = typer.Option(None, "--sa-email", help="Service account for the keyless path on GCP"),
    prefix: str | None = typer.Option(None, "--prefix", help="Mirror only groups whose email starts with this"),
    admin_group: str | None = typer.Option(
        None, "--admin-group", help="Workspace group email whose members get the Admin role; '' clears"
    ),
) -> None:
    """Save the Workspace admin address, service account, group prefix and admin group.

    Values not passed stay as they are. Does not turn the source on."""
    current = _google_status()
    body = {
        "subject": current["subject"] if subject is None else subject,
        "sa_email": current["sa_email"] if sa_email is None else sa_email,
        "group_prefix": current["group_prefix"] if prefix is None else prefix,
    }
    if admin_group is not None:
        body["admin_group"] = admin_group
    resp = api_put(f"{GOOGLE_BASE}/config", json=body)
    if resp.status_code != 200:
        _fail(resp)
    typer.echo("Saved." + ("" if resp.json()["enabled"] else " The source is off; run `enable` after testing."))


@google_app.command("set-key")
def google_set_key(
    file: str = typer.Option("-", "--file", help="Service-account JSON key file; '-' reads standard input"),
) -> None:
    """Store or rotate the service-account key, read from a file or stdin."""
    if file == "-":
        import sys

        value = sys.stdin.read()
    else:
        with open(file, encoding="utf-8") as handle:
            value = handle.read()
    resp = api_put(f"{GOOGLE_BASE}/service-account-key", json={"value": value})
    if resp.status_code != 204:
        _fail(resp)
    typer.echo("Service-account key stored (encrypted in the server vault).")


@google_app.command("clear-key")
def google_clear_key(yes: bool = typer.Option(False, "--yes", help="Skip the confirmation")) -> None:
    """Remove the stored key; the source falls back to keyless GCP auth."""
    if not yes:
        typer.confirm("Remove the service-account key? Without one the source needs a GCP service account.", abort=True)
    resp = api_delete(f"{GOOGLE_BASE}/service-account-key")
    if resp.status_code != 204:
        _fail(resp)
    typer.echo("Service-account key removed.")


@google_app.command("request")
def google_request() -> None:
    """Print the request to send to the Workspace admin.

    Covers the service account, domain-wide delegation and the admin address."""
    typer.echo(_google_status()["it_request"])


@google_app.command("test")
def google_test(
    login: str | None = typer.Option(None, "--login", help="Address to look up; defaults to your own email"),
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output"),
) -> None:
    """List an address's Google groups with the saved settings. Writes nothing."""
    resp = api_post(f"{GOOGLE_BASE}/test", json={"login": login})
    if resp.status_code != 200:
        _fail(resp)
    if as_json:
        typer.echo(json.dumps(resp.json(), indent=2))
        return
    _print_google_test(resp.json())


@google_app.command("enable")
def google_enable() -> None:
    """Test with your own address and turn the source on if it passes.

    From then on the instance.yaml settings replace the environment variables."""
    resp = api_put(f"{GOOGLE_BASE}/state", json={"enabled": True})
    if resp.status_code != 200:
        _fail(resp)
    _print_google_test(resp.json()["test"])
    typer.echo("The Google group source is on.")


@google_app.command("disable")
def google_disable(yes: bool = typer.Option(False, "--yes", help="Skip the confirmation")) -> None:
    """Turn the source off and remove every Google membership.

    The group-prefix sign-in gate no longer applies while it is off."""
    if not yes:
        typer.confirm(
            "Turn the source off and remove all memberships that came from Google? "
            "The group prefix no longer limits who can sign in.",
            abort=True,
        )
    resp = api_put(f"{GOOGLE_BASE}/state", json={"enabled": False})
    if resp.status_code != 200:
        _fail(resp)
    removed = resp.json()["removed_memberships"]
    typer.echo(f"Removed {removed} membership{'' if removed == 1 else 's'}. The source is off.")
