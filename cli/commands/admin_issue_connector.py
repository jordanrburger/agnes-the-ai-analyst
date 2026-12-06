from __future__ import annotations

import json

import typer

from cli.api_paths import encode_segment
from cli.client import api_get, api_patch, api_post
from cli.error_render import render_response_error

admin_issue_connector_app = typer.Typer(
    help="Issue Connectors: carry issue reports to and from a chat or ticketing tool.", no_args_is_help=True
)

_PATH = "/api/admin/issue-connectors"
_WEB_PATH = "/admin/issues/connectors"
_SHARES_PEOPLE_HELP = (
    "Tell the connector the names and email addresses of each group responder's people, and the reporter's email"
)


def _fail(resp) -> None:
    typer.echo(render_response_error(resp, web_path=_WEB_PATH), err=True)
    raise typer.Exit(1)


def _resolve(ref: str) -> str:
    ref = ref.strip()
    resp = api_get(_PATH)
    if resp.status_code != 200:
        _fail(resp)
    rows = resp.json()["data"]
    match = next((row for row in rows if row.get("id") == ref), None) or next(
        (row for row in rows if str(row.get("name", "")).lower() == ref.lower()), None
    )
    if match is None:
        typer.echo(
            f"No Issue Connector has the id or name {ref!r}; `agnes admin issue connector list` shows them.", err=True
        )
        raise typer.Exit(1)
    return encode_segment(str(match["id"]))


def _print(row: dict) -> None:
    state = "enabled" if row.get("enabled") else "disabled"
    if not row.get("service_account_active"):
        state += ", service account deactivated (its token does not work)"
    if row.get("filing_paused_at"):
        state += f", filing paused since {row['filing_paused_at']}"
        if row.get("filing_paused_reason"):
            state += f" ({row['filing_paused_reason']})"
    typer.echo(f"{row.get('name')} ({row.get('id')}): {state}")
    typer.echo(f"  service account: {row.get('service_account_email')}")
    typer.echo(f"  opens threads:   {'yes' if row.get('opens_threads') else 'no'}")
    domains = ", ".join(row.get("match_email_domains") or []) or "none (every poster is an external reporter)"
    typer.echo(f"  email domains:   {domains}")
    typer.echo(f"  caps per minute: {row.get('filing_cap_per_min')} reports, {row.get('comment_cap_per_min')} comments")
    typer.echo(f"  shares people:   {'yes' if row.get('shares_people') else 'no'}")
    if row.get("answers_first"):
        typer.echo(f"  answers first:   yes, reports wait up to {row.get('answer_timeout_minutes')} min for it")
    typer.echo(f"  last feed read:  {row.get('last_feed_read_at') or 'never'}")
    if row.get("unacked_events") is not None:
        typer.echo(f"  unacked events:  {row['unacked_events']}")


def _emit(resp, expected: int, as_json: bool) -> dict:
    if resp.status_code != expected:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2, default=str))
    return body


def _print_token(body: dict) -> None:
    token = body["token"]
    _print(body["connector"])
    typer.echo("")
    typer.echo("Token for whoever runs the connector, shown ONCE:")
    typer.echo("")
    typer.echo(f"    {token['token']}")
    typer.echo("")
    typer.echo(f"expires: {token.get('expires_at') or 'never'}")
    if body.get("revoked_tokens"):
        typer.echo(f"revoked: {body['revoked_tokens']} earlier token(s)")


@admin_issue_connector_app.command("create")
def create(
    name: str = typer.Option(..., "--name", help="The connector's name, unique ignoring case"),
    domain: list[str] = typer.Option(
        [], "--domain", help="Email domain whose posters are matched to users, repeatable; none: nobody is matched"
    ),
    opens_threads: bool = typer.Option(False, "--opens-threads", help="Open a thread for each report filed here"),
    shares_people: bool = typer.Option(False, "--shares-people/--no-shares-people", help=_SHARES_PEOPLE_HELP),
    expires_in_days: int | None = typer.Option(None, "--expires-in-days", help="Token lifetime, at most 365"),
    as_json: bool = typer.Option(False, "--json", help="Emit raw JSON"),
):
    """Register an Issue Connector and print its token once.

    Needs an interactive admin session; create it on the Issue Connectors admin page instead.
    """
    payload: dict = {
        "name": name,
        "match_email_domains": domain,
        "opens_threads": opens_threads,
        "shares_people": shares_people,
    }
    if expires_in_days is not None:
        payload["token_expires_in_days"] = expires_in_days
    body = _emit(api_post(_PATH, json=payload), 201, as_json)
    if not as_json:
        _print_token(body)


@admin_issue_connector_app.command("list")
def list_connectors(as_json: bool = typer.Option(False, "--json", help="Emit raw JSON")):
    """Every Issue Connector, with its settings and health.

    Server-only: connectors are server app-state, never pulled locally, so there is no --scope.
    """
    body = _emit(api_get(_PATH), 200, as_json)
    if as_json:
        return
    rows = body["data"]
    if not rows:
        typer.echo("No Issue Connectors.")
    for row in rows:
        _print(row)
    typer.echo("source: server")


@admin_issue_connector_app.command("show")
def show(
    ref: str = typer.Argument(..., help="Connector id (icn_…) or name"),
    as_json: bool = typer.Option(False, "--json", help="Emit raw JSON"),
):
    """One Issue Connector.

    Server-only: connectors are server app-state, never pulled locally, so there is no --scope.
    """
    row = _emit(api_get(f"{_PATH}/{_resolve(ref)}"), 200, as_json)
    if not as_json:
        _print(row)
        typer.echo("source: server")


@admin_issue_connector_app.command("update")
def update(
    ref: str = typer.Argument(..., help="Connector id (icn_…) or name"),
    name: str | None = typer.Option(None, "--name", help="New name"),
    enabled: bool | None = typer.Option(None, "--enabled/--disabled", help="Turn the connector on or off"),
    opens_threads: bool | None = typer.Option(
        None, "--opens-threads/--no-opens-threads", help="Open a thread for each report filed here"
    ),
    shares_people: bool | None = typer.Option(None, "--shares-people/--no-shares-people", help=_SHARES_PEOPLE_HELP),
    domain: list[str] | None = typer.Option(None, "--domain", help="Replace the email domains, repeatable"),
    clear_domains: bool = typer.Option(
        False, "--clear-domains", help="Match nobody: every poster is an external reporter"
    ),
    filing_cap: int | None = typer.Option(None, "--filing-cap", help="Reports per minute"),
    comment_cap: int | None = typer.Option(None, "--comment-cap", help="Comments per minute"),
    resume_filing: bool = typer.Option(False, "--resume-filing", help="Clear a filing pause"),
    answers_first: bool | None = typer.Option(
        None,
        "--answers-first/--no-answers-first",
        help="Answer each report before it reaches its responder; one connector per instance",
    ),
    answer_timeout: int | None = typer.Option(
        None, "--answer-timeout", help="Minutes a report waits for the answer before it is routed, 1 to 120"
    ),
    as_json: bool = typer.Option(False, "--json", help="Emit raw JSON"),
):
    """Change an Issue Connector's settings; an option left out stays as it is."""
    payload: dict = {}
    for key, value in (
        ("name", name),
        ("enabled", enabled),
        ("opens_threads", opens_threads),
        ("shares_people", shares_people),
        ("filing_cap_per_min", filing_cap),
        ("comment_cap_per_min", comment_cap),
        ("answers_first", answers_first),
        ("answer_timeout_minutes", answer_timeout),
    ):
        if value is not None:
            payload[key] = value
    if clear_domains:
        payload["match_email_domains"] = []
    elif domain:
        payload["match_email_domains"] = domain
    if resume_filing:
        payload["resume_filing"] = True
    row = _emit(api_patch(f"{_PATH}/{_resolve(ref)}", json=payload), 200, as_json)
    if not as_json:
        _print(row)


@admin_issue_connector_app.command("rotate-token")
def rotate_token(
    ref: str = typer.Argument(..., help="Connector id (icn_…) or name"),
    expires_in_days: int | None = typer.Option(None, "--expires-in-days", help="Token lifetime, at most 365"),
    as_json: bool = typer.Option(False, "--json", help="Emit raw JSON"),
):
    """Mint a new token, print it once, and revoke the connector's earlier tokens.

    Needs an interactive admin session; rotate it on the Issue Connectors admin page instead.
    """
    payload = {} if expires_in_days is None else {"expires_in_days": expires_in_days}
    body = _emit(api_post(f"{_PATH}/{_resolve(ref)}/token", json=payload), 200, as_json)
    if not as_json:
        _print_token(body)


@admin_issue_connector_app.command("resync")
def resync(
    ref: str = typer.Argument(..., help="Connector id (icn_…) or name"),
    as_json: bool = typer.Option(False, "--json", help="Emit raw JSON"),
):
    """Expire the connector's feed cursor so it catches up from its links."""
    row = _emit(api_post(f"{_PATH}/{_resolve(ref)}/resync"), 200, as_json)
    if not as_json:
        typer.echo(f"Resync requested: {row.get('name')} reads its feed from a fresh cursor.")
