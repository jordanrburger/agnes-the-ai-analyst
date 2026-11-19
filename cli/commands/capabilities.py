from __future__ import annotations

import json
from enum import Enum
from urllib.parse import quote

import typer

from cli.client import api_delete, api_get, api_post, api_put

capabilities_app = typer.Typer(
    help="Your Capabilities: what you or your agents can be asked for.\n\nThey are confirmed by the people who received the work."
)


class State(str, Enum):
    proposed = "proposed"
    declared = "declared"
    confirmed = "confirmed"
    stale = "stale"
    retired = "retired"
    dismissed = "dismissed"


def fail(resp) -> None:
    try:
        detail = resp.json().get("detail") or resp.text
    except (ValueError, AttributeError):
        detail = resp.text
    if isinstance(detail, dict):
        code = detail.get("error") or detail.get("code")
        message = detail.get("message")
        reason = detail.get("reason")
        line = f"Error ({resp.status_code}): {code}" + (f" ({reason})" if reason else "")
        typer.echo(line + (f": {message}" if message else ""), err=True)
    else:
        typer.echo(f"Error ({resp.status_code}): {detail}", err=True)
    raise typer.Exit(1)


def _source() -> None:
    typer.echo("source: server")


def _who(ref: dict | None) -> str:
    ref = ref or {}
    return ref.get("name") or ref.get("email") or ref.get("user_id") or "?"


def _standing(item: dict) -> str:
    state = item.get("state")
    if state == "confirmed":
        count = int(item.get("confirmations") or 0)
        return f"Confirmed by {count} {'person' if count == 1 else 'people'}"
    return str(state or "").capitalize()


def capability_line(item: dict) -> str:
    holder = item.get("holder") or {}
    if holder.get("kind") == "agent":
        who = f"agent {(holder.get('agent') or {}).get('name') or '?'} · answers: {_who(holder.get('accountable'))}"
    else:
        who = _who(holder.get("person"))
    return f"{item['name']} · {_standing(item)} · {who}"


def _print(body: dict, *, with_id: bool) -> None:
    items = body.get("data") or []
    if not items:
        typer.echo("No Capabilities.")
        _source()
        return
    for item in items:
        typer.echo(f"{item['id']}  {capability_line(item)}" if with_id else capability_line(item))
    if body.get("has_more"):
        typer.echo(f"({len(items)} of {body['total']}; more: add --cursor {body['next_cursor']})")
    _source()


@capabilities_app.command("list")
def list_capabilities(
    agent: str | None = typer.Option(None, "--agent", help="Only this agent of yours, by id"),
    state: State | None = typer.Option(None, "--state", help="Only Capabilities in this state"),
    cursor: str | None = typer.Option(None, "--cursor", help="next_cursor of the previous page"),
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output"),
) -> None:
    """List your own Capabilities and your agents', proposals included, newest first.

    Capabilities live only on the server, so there is no local copy to choose; the output ends with
    `source: server`.
    """
    params: dict = {}
    if agent:
        params["agent_id"] = agent
    if state is not None:
        params["state"] = state.value
    if cursor:
        params["cursor"] = cursor
    resp = api_get("/api/directory/me/capabilities", params=params)
    if resp.status_code != 200:
        fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    _print(body, with_id=True)


@capabilities_app.command("declare")
def declare(
    name: str = typer.Argument(..., help="One kind of work you can be asked for, up to 80 characters"),
    description: str | None = typer.Option(None, "--description", help="Up to 500 characters"),
    topic: str | None = typer.Option(None, "--topic", help="A Conversation Topic id"),
    agent: str | None = typer.Option(None, "--agent", help="Declare it for one of your agents, by id"),
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output"),
) -> None:
    """Declare a Capability for yourself or one of your agents.

    It shows as declared, not yet confirmed by anyone, until people who received the work confirm it.
    """
    payload: dict = {"name": name}
    if description is not None:
        payload["description"] = description
    if topic:
        payload["topic_id"] = topic
    if agent:
        payload["agent_id"] = agent
    resp = api_post("/api/directory/me/capabilities", json=payload)
    if resp.status_code != 201:
        fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    typer.echo(f"Declared {body['name']} ({body['id']}); it shows as declared until someone confirms the work.")


@capabilities_app.command("update")
def update(
    capability_id: str = typer.Argument(..., help="The Capability id"),
    name: str | None = typer.Option(None, "--name", help="A new name"),
    description: str | None = typer.Option(None, "--description", help="A new description"),
    topic: str | None = typer.Option(None, "--topic", help="A Conversation Topic id; an empty string clears it"),
    accept: bool = typer.Option(False, "--accept", help="Accept a proposed Capability as your own"),
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output"),
) -> None:
    """Edit one of your Capabilities, or accept a proposed one."""
    payload: dict = {"accept": accept}
    if name is not None:
        payload["name"] = name
    if description is not None:
        payload["description"] = description
    if topic is not None:
        payload["topic_id"] = topic
    resp = api_put(f"/api/directory/me/capabilities/{quote(capability_id, safe='')}", json=payload)
    if resp.status_code != 200:
        fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    typer.echo(f"{'Accepted' if accept else 'Saved'} {capability_line(body)}")


@capabilities_app.command("retire")
def retire(
    capability_id: str = typer.Argument(..., help="The Capability id"),
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output"),
) -> None:
    """Retire one of your Capabilities, or dismiss a proposed one."""
    resp = api_delete(f"/api/directory/me/capabilities/{quote(capability_id, safe='')}")
    if resp.status_code != 200:
        fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    verb = "Dismissed" if body.get("state") == "dismissed" else "Retired"
    typer.echo(f"{verb} {body['name']}.")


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


def _evidence_path(key: str, action: str = "") -> str:
    suffix = f"/{action}" if action else ""
    return f"/api/v1/capability-evidence/{quote(key, safe='')}{suffix}"


def _print_ask(body: dict) -> None:
    typer.echo(f"{body['evidence_key']}  {body['state']:<9}  {body['summary']}")
    suggested = body.get("suggested_capability_id")
    for choice in body.get("choices") or []:
        mark = "*" if choice["id"] == suggested else " "
        typer.echo(f"  {mark} {choice['id']}  {choice['name']}  ({choice['state']})")


@capabilities_app.command("evidence")
def evidence(
    key: str = typer.Argument(..., help="The evidence key from your Inbox item"),
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output"),
) -> None:
    """Show a piece of work someone did for you that Agnes asks you about.

    Lists the holder's Capabilities it may belong to, the suggested one marked with a star. The work and
    its answers live only on the server, so there is no local copy to choose; the output ends with
    `source: server`.
    """
    resp = api_get(_evidence_path(key))
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    _print_ask(body)
    _source()


@capabilities_app.command("confirm")
def confirm(
    key: str = typer.Argument(..., help="The evidence key from your Inbox item"),
    capability: str | None = typer.Option(None, "--capability", help="The id of the Capability it belongs to"),
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output"),
) -> None:
    """Say that a piece of work someone did for you helped."""
    payload: dict[str, str] = {}
    if capability:
        payload["capability_id"] = capability
    resp = api_post(_evidence_path(key, "confirm"), json=payload)
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    typer.echo(f"Confirmed: {body['summary']}")


@capabilities_app.command("decline")
def decline(
    key: str = typer.Argument(..., help="The evidence key from your Inbox item"),
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output"),
) -> None:
    """Say that a piece of work someone did for you did not really help.

    It counts nothing, and Agnes does not ask about it again.
    """
    resp = api_post(_evidence_path(key, "decline"))
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    typer.echo(f"Declined: {body['summary']}")
