from __future__ import annotations

import json
import sys
from typing import Any

import typer

from cli.client import api_delete, api_get, api_post, api_put
from cli.commands.workflow import _fail, _resolve, workflow_app

consent_app = typer.Typer(
    help="Lend a connection to a workflow, list consents, withdraw one, ask lenders.", no_args_is_help=True
)
deputy_app = typer.Typer(help="Name, list and remove a workflow's deputies.", no_args_is_help=True)
workflow_app.add_typer(consent_app, name="consent", rich_help_panel="People")
workflow_app.add_typer(deputy_app, name="deputy", rich_help_panel="People")
event_webhook_app = typer.Typer(
    help="Send a workflow's run events (started, waiting, finished) to an HTTPS address.", no_args_is_help=True
)
workflow_app.add_typer(event_webhook_app, name="event-webhook", rich_help_panel="Run and own")
webhook_trigger_app = typer.Typer(help="Start a workflow from another system with a signed call.", no_args_is_help=True)
workflow_app.add_typer(webhook_trigger_app, name="webhook-trigger", rich_help_panel="Run and own")
reply_mailbox_app = typer.Typer(
    help="Set, check and clear the mailbox that receives replies to workflow emails.", no_args_is_help=True
)
workflow_app.add_typer(reply_mailbox_app, name="reply-mailbox", rich_help_panel="Admin")
_MAILBOX_URL = "/api/admin/workflows/reply-mailbox"

_WORKFLOW = typer.Argument(
    ..., metavar="WORKFLOW", callback=_resolve, help="The workflow's artifact id, share id, or link."
)
_STATUS_MARK = {"ok": "ok", "warning": "WARNING", "red": "RED", "unknown": "UNKNOWN"}
_NOTED_OK = frozenset({"disclosure_acknowledged", "tool_changed_since_activation"})


def _print(body: Any, as_json: bool) -> bool:
    if as_json:
        typer.echo(json.dumps(body, indent=2, default=str))
    return as_json


@workflow_app.command("readiness", rich_help_panel="Read")
def workflow_readiness(
    artifact_id: str = _WORKFLOW,
    version: int | None = typer.Option(
        None, "--version", min=1, help="The version to check; the active one, else the latest."
    ),
    no_probe: bool = typer.Option(False, "--no-probe", help="Skip the live check of the connections."),
    acknowledge: list[str] = typer.Option(
        [],
        "--acknowledge",
        help="Id of a destination to acknowledge (ack_..., one per destination; a pair_... id covers one pair); "
        "repeatable.",
    ),
    as_json: bool = typer.Option(False, "--json"),
):
    """Check whether a workflow can be activated. Costs no model tokens."""
    params: list[tuple[str, Any]] = [("probe", "false" if no_probe else "true")]
    if version is not None:
        params.append(("version", version))
    params.extend(("acknowledged", item) for item in acknowledge)
    resp = api_get(f"/api/workflows/{artifact_id}/readiness", params=params)
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if _print(body, as_json):
        if not body["ready"]:
            raise typer.Exit(1)
        return
    _echo_readiness(body)
    if not body["ready"]:
        raise typer.Exit(1)


_HEADLINES = {
    "active_ok": "ACTIVE, all performed checks pass",
    "ready_to_activate": "READY to activate",
    "needs_attention": "NEEDS ATTENTION",
}


def _echo_readiness(body: dict[str, Any]) -> None:
    verdict = _HEADLINES.get(body.get("readiness_state"), "READY" if body["ready"] else "NOT READY")
    typer.echo(f"{verdict}: v{body['version_number']} {body['digest']} ({body['duration_ms']} ms)")
    if "blocking_count" in body:
        scope = {
            "live": "connections checked live",
            "recent": "connections judged from recent answers",
        }.get(body.get("probe_scope"), "local checks only; connections not checked live")
        typer.echo(
            f"  {body['blocking_count']} checks need attention, {body['to_confirm_count']} disclosures not yet "
            f"confirmed for this version ({scope}). Activating again asks to confirm every disclosure."
        )
    changes = body.get("changes")
    if changes is not None:
        if changes["against_version"] is None:
            typer.echo("  First activation: nothing is active yet.")
        elif not changes["steps"] and not changes["other"]:
            typer.echo(f"  No step changes against the active v{changes['against_version']}.")
        else:
            typer.echo(f"  Changes against the active v{changes['against_version']}:")
        for item in changes["steps"]:
            typer.echo(f"    {item['change']}: {item['name']}")
        if changes["other"]:
            typer.echo(f"    other settings changed: {', '.join(changes['other'])}")
    for check in body["checks"]:
        if check["status"] != "ok" or check["code"] in _NOTED_OK:
            where = f" {check['path']}" if check["path"] else ""
            typer.echo(f"  {_STATUS_MARK[check['status']]}{where}: {check['message']} [{check['code']}]")
            _echo_fix(check)
    disclosure = body.get("disclosure") or {}
    for item in disclosure.get("acknowledgements") or disclosure.get("acknowledgements_required") or []:
        ack = item.get("acknowledgement_id") or item.get("pair_id")
        typer.echo(f"  acknowledge with --acknowledge {ack}: {item['text']}")


def _not_activated_reason(readiness: dict[str, Any]) -> str:
    pending = (readiness.get("disclosure") or {}).get("acknowledgements_required") or []
    if pending and not readiness.get("blocking_count"):
        return "confirm each destination listed below with --acknowledge <ack_id>, then activate again."
    return "fix the checks listed below, then activate again."


def _echo_fix(check: dict[str, Any]) -> None:
    if check.get("steps"):
        typer.echo(f"      steps: {', '.join(step['label'] for step in check['steps'])}")
    if check.get("fix_text"):
        who = f" ({check['fix_actor']})" if check.get("fix_actor") and check["fix_actor"] != "none" else ""
        typer.echo(f"      fix{who}: {check['fix_text']}")
    if check.get("fix_link"):
        typer.echo(f"      where: {check.get('fix_url') or check['fix_link']}")
    if check.get("fix_in_definition"):
        typer.echo("      or in a terminal: agnes workflow edit-preview, then agnes workflow update --ops")


@workflow_app.command("activate", rich_help_panel="Run and own")
def workflow_activate(
    artifact_id: str = _WORKFLOW,
    version: int | None = typer.Option(
        None, "--version", min=1, help="The version to activate; the latest by default."
    ),
    acknowledge: list[str] = typer.Option(
        [],
        "--acknowledge",
        help="Id of a destination to acknowledge (ack_..., one per destination; a pair_... id covers one pair); "
        "repeatable.",
    ),
    note: str | None = typer.Option(
        None, "--note", help="Why this version is activated (at most 500 characters; visible to readers)."
    ),
    expected_active: str | None = typer.Option(
        None,
        "--expected-active",
        help="The current_activation_id readiness showed, or 'none' if nothing was active; refused if it moved.",
    ),
    grant_job: str | None = typer.Option(
        None,
        "--grant-job",
        metavar="APP/JOB",
        help="Service workflows (admins): grant this job of this app in the same step, so the version that was "
        "active never runs with a grant it does not start.",
    ),
    as_json: bool = typer.Option(False, "--json"),
):
    """Activate a version, or return to an earlier one (owner only).

    The readiness check has to be green.
    """
    payload: dict[str, Any] = {"acknowledged": list(acknowledge)}
    if version is not None:
        payload["version"] = version
    if grant_job is not None:
        app, _, job = grant_job.partition("/")
        if not app or not job:
            typer.echo("--grant-job takes APP/JOB, for example wf-demo-sync/sync.", err=True)
            raise typer.Exit(2)
        payload["job_grant"] = {"app": app, "job": job}
    if note is not None:
        payload["note"] = note
    if expected_active is not None:
        payload["expected_active_activation_id"] = None if expected_active.lower() == "none" else expected_active
    resp = api_post(f"/api/workflows/{artifact_id}/activation", json=payload)
    if (
        resp.status_code == 422
        and isinstance(resp.json().get("detail"), dict)
        and resp.json()["detail"].get("readiness")
    ):
        readiness = resp.json()["detail"]["readiness"]
        if _print(readiness, as_json):
            raise typer.Exit(1)
        typer.echo(f"Not activated: {_not_activated_reason(readiness)}")
        _echo_readiness(readiness)
        raise typer.Exit(1)
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if _print(body, as_json):
        return
    if grant_job is not None:
        typer.echo(f"Granted job {grant_job.partition('/')[2]} of app {grant_job.partition('/')[0]}.")
    typer.echo(
        f"Activated v{body['version_number']} ({body['definition_digest']}), authority epoch {body['authority_epoch']}"
    )


@workflow_app.command("deactivate", rich_help_panel="Run and own")
def workflow_deactivate(artifact_id: str = _WORKFLOW):
    """Retire the active activation (owner only)."""
    resp = api_delete(f"/api/workflows/{artifact_id}/activation")
    if resp.status_code != 204:
        _fail(resp)
    typer.echo("Deactivated.")


@workflow_app.command("grant-job", rich_help_panel="Admin")
def workflow_grant_job(
    artifact_id: str = _WORKFLOW,
    app: str = typer.Argument(..., metavar="APP", help="The service app's slug."),
    job: str = typer.Argument(..., metavar="JOB", help="The job's name in the app's jobs.json."),
    as_json: bool = typer.Option(False, "--json"),
):
    """Grant a service workflow the one service app job it may start (admins)."""
    resp = api_put(f"/api/workflows/{artifact_id}/job-grant", json={"app": app, "job": job})
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if not _print(body, as_json):
        typer.echo(f"Granted job {body['job_name']} of app {body['app_slug']}.")


@workflow_app.command("revoke-job", rich_help_panel="Admin")
def workflow_revoke_job(artifact_id: str = _WORKFLOW):
    """Revoke a service workflow's job grant (admins).

    New runs can no longer start the job.
    """
    resp = api_delete(f"/api/workflows/{artifact_id}/job-grant")
    if resp.status_code != 204:
        _fail(resp)
    typer.echo("Revoked.")


@workflow_app.command("pause", rich_help_panel="Run and own")
def workflow_pause(artifact_id: str = _WORKFLOW, as_json: bool = typer.Option(False, "--json")):
    """Pause a workflow (the owner or an active deputy)."""
    resp = api_post(f"/api/workflows/{artifact_id}/pause", json={})
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if not _print(body, as_json):
        typer.echo("Paused." if body["changed"] else "It was already paused.")


@workflow_app.command("resume", rich_help_panel="Run and own")
def workflow_resume(artifact_id: str = _WORKFLOW, as_json: bool = typer.Option(False, "--json")):
    """Resume a paused workflow."""
    resp = api_post(f"/api/workflows/{artifact_id}/resume", json={})
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if not _print(body, as_json):
        typer.echo("Resumed." if body["changed"] else "It was not paused.")


@workflow_app.command("handover", rich_help_panel="Run and own")
def workflow_handover(
    artifact_id: str = _WORKFLOW,
    new_owner: str = typer.Option(..., "--to", help="The new owner's email or user id."),
    as_json: bool = typer.Option(False, "--json"),
):
    """Hand a workflow to another person (owner only)."""
    resp = api_post(f"/api/workflows/{artifact_id}/handover", json={"new_owner_user_id": new_owner})
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if _print(body, as_json):
        return
    typer.echo(f"Handed to {new_owner}; the workflow is paused.")
    typer.echo(
        f"  approvals voided: {body.get('approvals_voided')}, consents lapsed: {body.get('consents_lapsed')}, "
        f"deputies removed: {body.get('deputies_removed')}"
    )


@consent_app.command("list")
def consent_list(artifact_id: str = _WORKFLOW, as_json: bool = typer.Option(False, "--json")):
    """List who lends which connection to a workflow."""
    resp = api_get(f"/api/workflows/{artifact_id}/consents")
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if _print(body, as_json):
        return
    for row in body["data"]:
        state = "live" if row.get("live") else "ended"
        typer.echo(
            f"[{row['id']}] {row['person_user_id']} lends {row['connection_ref']} for "
            f"{', '.join(row['scope'].get('operations') or [])} ({state})"
        )
    if not body["data"]:
        typer.echo("No consents.")


@consent_app.command("asked")
def consent_asked(artifact_id: str = _WORKFLOW, as_json: bool = typer.Option(False, "--json")):
    """Show what a workflow asks you to lend; works without access to the workflow."""
    resp = api_get(f"/api/workflows/{artifact_id}/consent-request")
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if _print(body, as_json):
        return
    owner = body.get("owner_name") or body.get("owner_email") or "its owner"
    typer.echo(f"{body.get('workflow_title') or artifact_id}, owned by {owner}")
    for ask in body["asks"]:
        what = f"your agent {ask['name']}" if ask["kind"] == "agent" else f"your connection {ask['name']}"
        steps = ", ".join(step["label"] for step in ask["steps"]) or "-"
        consent = ask.get("consent")
        state = f"lent ([{consent['id']}])" if consent else "not lent"
        typer.echo(f"- {what}: {state}; steps {steps}")
        typer.echo(
            f"  lend: --connection {ask['connection']} " + " ".join(f"--operation {op}" for op in ask["operations"])
        )
        typer.echo(f"  {ask['disclosure']}")
    for row in body.get("other_consents") or []:
        typer.echo(f"- [{row['id']}] you still lend {row['connection_ref']}, which it no longer asks for")


@consent_app.command("ask")
def consent_ask(
    artifact_id: str = _WORKFLOW,
    version: int | None = typer.Option(
        None, "--version", min=1, help="The version to check; the active one, else the latest."
    ),
    as_json: bool = typer.Option(False, "--json"),
):
    """Ask the people a workflow still waits for to lend it (owner only)."""
    resp = api_post(f"/api/workflows/{artifact_id}/consent-asks", json={} if version is None else {"version": version})
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if _print(body, as_json):
        return
    if body["asked"]:
        typer.echo(
            f"Asked {body['asked']} for version {body['version_number']}; someone already asked is not notified twice."
        )
    else:
        typer.echo(f"Version {body['version_number']} waits for no consent or lent agent.")


@consent_app.command("grant")
def consent_grant(
    artifact_id: str = _WORKFLOW,
    connection: str = typer.Option(..., "--connection", help="The connection's name, as the workflow lists it."),
    operation: list[str] = typer.Option(..., "--operation", help="An operation you allow; repeatable."),
    resource: list[str] = typer.Option(
        [],
        "--resource",
        help="Only this destination; repeatable. Omitted: the workflow's own. For agnes-mail: every recipient.",
    ),
    output: list[str] = typer.Option(
        [], "--output", help="FIELD=VALUE: the only value that may be sent in that field; repeatable."
    ),
    expires_at: str | None = typer.Option(None, "--expires-at", help="ISO timestamp when the consent ends."),
    succession: bool = typer.Option(False, "--succession", help="Keep the consent when the workflow is handed over."),
    disclosure_digest: str | None = typer.Option(
        None,
        "--disclosure-digest",
        help="Connection agnes-mail only: the digest of the data sources that can reach the email, as readiness shows it.",
    ),
    contract_fingerprint: str | None = typer.Option(
        None, "--contract-fingerprint", help="Connection agnes-mail only: the email action version you reviewed."
    ),
    definition_version: int | None = typer.Option(
        None, "--definition-version", help="Connection agnes-mail only: the workflow version you reviewed."
    ),
    as_json: bool = typer.Option(False, "--json"),
):
    """Lend your own connection to a workflow that asks for it.

    With --connection agnes-mail you agree instead to let the workflow send email in your name.
    """
    payload: dict[str, Any] = {
        "connection": connection,
        "operations": list(operation),
        "succession_allowed": succession,
    }
    if resource:
        payload["resources"] = list(resource)
    if output:
        outputs: dict[str, list[str]] = {}
        for item in output:
            field_name, _, value = item.partition("=")
            if not field_name or not value:
                typer.echo(f"--output wants FIELD=VALUE, got {item!r}", err=True)
                raise typer.Exit(2)
            outputs.setdefault(field_name, []).append(value)
        payload["outputs"] = outputs
    if expires_at:
        payload["expires_at"] = expires_at
    if disclosure_digest:
        payload["disclosure_digest"] = disclosure_digest
    if contract_fingerprint:
        payload["contract_fingerprint"] = contract_fingerprint
    if definition_version is not None:
        payload["definition_version"] = definition_version
    resp = api_post(f"/api/workflows/{artifact_id}/consents", json=payload)
    if resp.status_code != 201:
        _fail(resp)
    body = resp.json()
    if _print(body, as_json):
        return
    typer.echo(f"Consent {body['id']} given.")
    if body.get("reactivation_required"):
        typer.echo("The workflow's owner has to activate it again before it runs.")


@consent_app.command("revoke")
def consent_revoke(
    artifact_id: str = _WORKFLOW,
    consent_id: str = typer.Argument(..., metavar="CONSENT", help="The consent's id."),
):
    """Withdraw a consent."""
    resp = api_delete(f"/api/workflows/{artifact_id}/consents/{consent_id}")
    if resp.status_code != 204:
        _fail(resp)
    typer.echo(f"Consent {consent_id} withdrawn.")


@deputy_app.command("list")
def deputy_list(artifact_id: str = _WORKFLOW, as_json: bool = typer.Option(False, "--json")):
    """List a workflow's deputies and what they did."""
    resp = api_get(f"/api/workflows/{artifact_id}/deputies")
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if _print(body, as_json):
        return
    for row in body["deputies"]:
        typer.echo(f"{row.get('deputy_email') or row['deputy_user_id']} until {row['ends_at']}")
    if not body["deputies"]:
        typer.echo("No active deputies.")
    for event in body["events"]:
        typer.echo(f"  {event['at']} {event['deputy_user_id']}: {event['action']}")


@deputy_app.command("add")
def deputy_add(
    artifact_id: str = _WORKFLOW,
    deputy: str = typer.Argument(..., metavar="USER", help="The deputy's email or user id."),
    until: str = typer.Option(..., "--until", help="ISO timestamp when the grant ends (at most 366 days ahead)."),
    as_json: bool = typer.Option(False, "--json"),
):
    """Name a deputy until an end date (owner only)."""
    resp = api_put(f"/api/workflows/{artifact_id}/deputies/{deputy}", json={"ends_at": until})
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if not _print(body, as_json):
        typer.echo(f"{deputy} is a deputy until {body['ends_at']}.")


@deputy_app.command("remove")
def deputy_remove(
    artifact_id: str = _WORKFLOW,
    deputy: str = typer.Argument(..., metavar="USER", help="The deputy's email or user id."),
):
    """End a deputy grant (owner only)."""
    resp = api_delete(f"/api/workflows/{artifact_id}/deputies/{deputy}")
    if resp.status_code != 204:
        _fail(resp)
    typer.echo("Removed.")


def _read_mailbox_password() -> str:
    import sys

    if sys.stdin.isatty():
        return typer.prompt("Mailbox password", hide_input=True)
    return sys.stdin.readline().rstrip("\n")


@reply_mailbox_app.command("set")
def reply_mailbox_set(
    host: str = typer.Option(..., "--host", help="The IMAP server's host name."),
    username: str = typer.Option(..., "--username", help="The mailbox login name."),
    port: int = typer.Option(993, "--port", min=1, max=65535, help="The IMAP port, over TLS."),
    folder: str = typer.Option("INBOX", "--folder", help="The folder replies arrive in."),
):
    """Store the reply mailbox settings (admin).

    The password is read from a hidden prompt, or one line of stdin when piped, never from an argument.
    """
    password = _read_mailbox_password()
    if not password:
        typer.echo("Error: no password provided", err=True)
        raise typer.Exit(2)
    resp = api_put(
        _MAILBOX_URL,
        json={"host": host, "port": port, "username": username, "password": password, "folder": folder},
    )
    if resp.status_code != 204:
        _fail(resp)
    typer.echo("Reply mailbox settings stored.")


@reply_mailbox_app.command("check")
def reply_mailbox_check():
    """Show whether the reply mailbox settings are set (admin).

    Server-only: the settings are a vault secret and are never returned, only their presence.
    """
    resp = api_get(_MAILBOX_URL)
    if resp.status_code != 200:
        _fail(resp)
    present = resp.json().get("has_value")
    typer.echo(
        "The reply mailbox is set."
        if present
        else "No reply mailbox is set; set one with agnes workflow reply-mailbox set."
    )
    typer.echo(f"has_value={present}")
    typer.echo("source: server")


@reply_mailbox_app.command("clear")
def reply_mailbox_clear():
    """Remove the reply mailbox settings (admin)."""
    resp = api_delete(_MAILBOX_URL)
    if resp.status_code != 204:
        _fail(resp)
    typer.echo("Reply mailbox settings removed.")


def _echo_event_webhook(body: dict[str, Any]) -> None:
    if not body["configured"]:
        typer.echo("No event address is set.")
        return
    typer.echo(f"Address: {body['url']}")
    typer.echo("Deliveries: " + ("on" if body["enabled"] else "STOPPED after repeated failures"))
    typer.echo(f"Queued: {body['queued']}  delivered: {body['delivered']}  given up: {body['dead']}")
    if body.get("last_attempt_at"):
        outcome = body.get("last_error") or "ok"
        typer.echo(f"Last attempt: {body['last_attempt_at']} ({outcome})")
    if body["consecutive_failures"]:
        typer.echo(f"Failed in a row: {body['consecutive_failures']}")


def _echo_new_secret(body: dict[str, Any]) -> None:
    typer.echo(f"Signing secret (shown once, save it now): {body['secret']}")


@event_webhook_app.command("show")
def event_webhook_show(artifact_id: str = _WORKFLOW, as_json: bool = typer.Option(False, "--json")):
    """Show where run events go and how delivery is going.

    Only the workflow owner can see it.
    """
    resp = api_get(f"/api/workflows/{artifact_id}/event-webhook")
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if not _print(body, as_json):
        _echo_event_webhook(body)


@event_webhook_app.command("set")
def event_webhook_set(
    artifact_id: str = _WORKFLOW,
    url: str = typer.Argument(..., metavar="URL", help="An HTTPS address that resolves to a public host."),
    as_json: bool = typer.Option(False, "--json"),
):
    """Set the address that receives run events.

    Only the workflow owner can set it. You get a new signing secret, shown once;
    events queued for the old address are dropped.
    """
    resp = api_put(f"/api/workflows/{artifact_id}/event-webhook", json={"url": url})
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if not _print(body, as_json):
        _echo_event_webhook(body)
        _echo_new_secret(body)


@event_webhook_app.command("rotate")
def event_webhook_rotate(artifact_id: str = _WORKFLOW, as_json: bool = typer.Option(False, "--json")):
    """Replace the signing secret (owner only); the new one is shown once."""
    resp = api_post(f"/api/workflows/{artifact_id}/event-webhook/rotate-secret", json={})
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if not _print(body, as_json):
        _echo_new_secret(body)


@event_webhook_app.command("reenable")
def event_webhook_reenable(artifact_id: str = _WORKFLOW, as_json: bool = typer.Option(False, "--json")):
    """Turn deliveries back on after repeated failures stopped them (owner only)."""
    resp = api_post(f"/api/workflows/{artifact_id}/event-webhook/reenable", json={})
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if not _print(body, as_json):
        _echo_event_webhook(body)


@event_webhook_app.command("remove")
def event_webhook_remove(artifact_id: str = _WORKFLOW):
    """Stop sending run events (owner only). Events still queued are dropped."""
    resp = api_delete(f"/api/workflows/{artifact_id}/event-webhook")
    if resp.status_code != 204:
        _fail(resp)
    typer.echo("Event address removed.")


def _echo_webhook_trigger(body: dict[str, Any]) -> None:
    if not body["armed"]:
        typer.echo("The webhook trigger is off.")
        if not body.get("declared"):
            typer.echo(
                "The latest version declares neither `trigger: {webhook: true}` nor `trigger: {event: {jira: ...}}`."
            )
        return
    typer.echo(f"URL: {body['fire_url']}")
    event = body.get("declared_event")
    if event:
        typer.echo(f"Jira: issues created in {event['project']} on {event['site']}")
    typer.echo(f"Signed as: {body['provider']}")
    typer.echo(f"Limits: {body['rate_limit_per_hour']} an hour, {body['max_concurrent_runs']} open at once")
    typer.echo(
        f"Last 24 hours: accepted {body['accepted_24h']}, ignored {body['ignored_24h']}, "
        f"over the hourly limit {body['rate_limited_24h']}, "
        f"turned away (too many open runs or an old address) {body['rejected_24h']}"
    )
    typer.echo("Calls with a wrong signature or an old timestamp are not counted; the audit log has them.")
    if body.get("last_delivery_at"):
        typer.echo(f"Last delivery: {body['last_delivery_at']}")


def _read_secret_stdin() -> str:
    value = sys.stdin.read().strip()
    if not value:
        typer.echo("--secret-stdin was given but stdin was empty", err=True)
        raise typer.Exit(1)
    return value


def _echo_trigger_secret(body: dict[str, Any]) -> None:
    if body.get("secret"):
        typer.echo(f"Signing secret (shown once, save it now): {body['secret']}")


@webhook_trigger_app.command("show")
def webhook_trigger_show(artifact_id: str = _WORKFLOW, as_json: bool = typer.Option(False, "--json")):
    """Show the webhook URL and how deliveries went.

    Only the workflow owner can see it. The signing secret is never shown again.
    """
    resp = api_get(f"/api/workflows/{artifact_id}/webhook-trigger")
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if not _print(body, as_json):
        _echo_webhook_trigger(body)


@webhook_trigger_app.command("arm")
def webhook_trigger_arm(
    artifact_id: str = _WORKFLOW,
    provider: str = typer.Option(
        "agnes", "--provider", help="How deliveries are signed: agnes, github or linear; jira for an event trigger."
    ),
    rate_limit: int = typer.Option(60, "--rate-limit", help="Most accepted deliveries an hour."),
    max_open: int = typer.Option(3, "--max-open", help="Most runs from this webhook open at once."),
    secret_stdin: bool = typer.Option(
        False, "--secret-stdin", help="Read the sender's own secret from stdin (github, linear or jira)."
    ),
    as_json: bool = typer.Option(False, "--json"),
):
    """Turn the webhook trigger on and get its signing secret.

    Only the workflow owner can arm it, from a signed-in session. The latest version
    must declare `trigger: {webhook: true}`, or for `--provider jira` a Jira event
    trigger (`trigger: {event: {jira: issue_created, site: ..., project: ...}}`).
    The secret is shown once; arming again replaces it.
    """
    payload: dict[str, Any] = {"provider": provider, "rate_limit_per_hour": rate_limit, "max_concurrent_runs": max_open}
    if secret_stdin:
        payload["secret"] = _read_secret_stdin()
    resp = api_put(f"/api/workflows/{artifact_id}/webhook-trigger", json=payload)
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if not _print(body, as_json):
        _echo_webhook_trigger(body)
        _echo_trigger_secret(body)


@webhook_trigger_app.command("rotate")
def webhook_trigger_rotate(
    artifact_id: str = _WORKFLOW,
    secret_stdin: bool = typer.Option(
        False, "--secret-stdin", help="Read the sender's own secret from stdin (github, linear or jira)."
    ),
    as_json: bool = typer.Option(False, "--json"),
):
    """Replace the signing secret (owner only); the new one is shown once."""
    payload: dict[str, str | None] = {"secret": _read_secret_stdin() if secret_stdin else None}
    resp = api_post(f"/api/workflows/{artifact_id}/webhook-trigger/rotate-secret", json=payload)
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if not _print(body, as_json):
        _echo_trigger_secret(body)


@webhook_trigger_app.command("disarm")
def webhook_trigger_disarm(artifact_id: str = _WORKFLOW):
    """Turn the webhook trigger off (owner only). Runs already started continue."""
    resp = api_delete(f"/api/workflows/{artifact_id}/webhook-trigger")
    if resp.status_code != 204:
        _fail(resp)
    typer.echo("Webhook trigger turned off.")
