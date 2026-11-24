from __future__ import annotations

import json
from enum import Enum
from urllib.parse import quote

import typer

from cli.client import api_get, api_post

help_records_app = typer.Typer(help="Records of an agent helping someone, which the helped person confirms.")


class Role(str, Enum):
    all = "all"
    helper = "helper"
    helped = "helped"


class State(str, Enum):
    recorded = "recorded"
    confirmed = "confirmed"
    declined = "declined"
    hidden = "hidden"


class Decision(str, Enum):
    confirm = "confirm"
    decline = "decline"
    hide = "hide"


def _fail(resp) -> None:
    try:
        detail = resp.json().get("detail") or resp.text
    except (ValueError, AttributeError):
        detail = resp.text
    if isinstance(detail, dict):
        code = detail.get("error") or detail.get("code")
        message = detail.get("message")
        typer.echo(f"Error ({resp.status_code}): {code}" + (f": {message}" if message else ""), err=True)
    else:
        typer.echo(f"Error ({resp.status_code}): {detail}", err=True)
    raise typer.Exit(1)


def _source() -> None:
    typer.echo("source: server")


def _who(ref: dict) -> str:
    return ref.get("name") or ref.get("email") or ref.get("user_id") or "?"


def _line(item: dict) -> str:
    if item["you_are"] == "helper":
        party = f"{item['agent']['name']} helped {_who(item['helped'])}"
    else:
        party = f"{item['agent']['name']} ({_who(item['helper'])}'s agent) helped you"
    return f"{item['id']}  {item['state']:<9}  {party}: {item['what']}"


@help_records_app.command("list")
def list_records(
    role: Role = typer.Option(Role.all, "--as", help="Records your agents made (helper), about you (helped), or both"),
    state: State | None = typer.Option(None, "--state", help="Only records in this state"),
    cursor: str | None = typer.Option(None, "--cursor", help="next_cursor of the previous page"),
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output"),
) -> None:
    """List the Help Records you are a party to, newest first.

    Help Records live only on the server, so there is no local copy to choose; the output ends with
    `source: server`.
    """
    params = {"as": role.value}
    if cursor:
        params["cursor"] = cursor
    if state is not None:
        params["state"] = state.value
    resp = api_get("/api/v1/help-records", params=params)
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    if not body["data"]:
        typer.echo("No Help Records.")
        _source()
        return
    for item in body["data"]:
        typer.echo(_line(item))
    if body["has_more"]:
        typer.echo(f"{len(body['data'])} of {body['total']} shown; more: add --cursor {body['next_cursor']}")
    _source()


@help_records_app.command("decide")
def decide(
    record_id: str = typer.Argument(..., help="The Help Record id"),
    decision: Decision = typer.Argument(..., help="confirm, decline or hide"),
    capability: str | None = typer.Option(None, "--capability", help="With confirm: the Capability id it was about"),
    new_capability: str | None = typer.Option(
        None, "--new-capability", help="With confirm: something else, as a new Capability name for the owner"
    ),
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output"),
) -> None:
    """Confirm or decline a Help Record about you, or hide one you are a party to."""
    if capability and new_capability:
        typer.echo("Use --capability or --new-capability, not both.", err=True)
        raise typer.Exit(2)
    payload: dict[str, str] = {"decision": decision.value}
    if capability:
        payload["capability_id"] = capability
    if new_capability:
        payload["new_capability"] = new_capability
    resp = api_post(f"/api/v1/help-records/{quote(record_id, safe='')}/decide", json=payload)
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    typer.echo(_line(body))


@help_records_app.command("record")
def record(
    what: str = typer.Argument(..., help="One line, up to 120 characters, of what the agent did"),
    ref: str | None = typer.Option(None, "--ref", help="A pointer to the result, up to 500 characters"),
    run_id: str | None = typer.Option(None, "--run-id", help="The scheduled run this happened in"),
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output"),
) -> None:
    """Record, from an agent's session, that it helped the person it runs for."""
    payload: dict[str, str] = {"what": what}
    if ref:
        payload["ref"] = ref
    if run_id:
        payload["run_id"] = run_id
    resp = api_post("/api/v1/help-records", json=payload)
    if resp.status_code != 201:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    typer.echo(f"Recorded {body['id']}; {_who(body['helped'])} confirms it from their Inbox.")
