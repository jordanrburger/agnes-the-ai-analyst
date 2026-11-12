"""`agnes agent trigger` — inbound webhook triggers on an agent.

Thin wrapper over ``app/api/agent_triggers.py`` (spec §C of
``docs/superpowers/specs/2026-09-23-autonomous-coding-agents-design.md``):

  - ``list <slug>``                 -> ``GET    /api/v1/agents/{slug}/triggers``
  - ``create <slug> …``             -> ``POST   /api/v1/agents/{slug}/triggers``
  - ``delete <slug> <trigger>``     -> ``DELETE /api/v1/agents/{slug}/triggers/{id}``
  - ``rotate <slug> <trigger>``     -> ``POST   /api/v1/agents/{slug}/triggers/{id}/rotate-secret``
  - ``deliveries <slug> <trigger>`` -> ``GET    /api/v1/agents/{slug}/triggers/{id}/deliveries``

``<trigger>`` is a trigger id or name. Writes need an interactive session
token (the server refuses every PAT). A provider-generated secret (GitHub,
Linear) is read from stdin with ``--secret-stdin`` — never from argv, where
it would land in shell history and the process table.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Optional

import typer

from cli.client import api_delete, api_get, api_patch, api_post
from cli.error_render import render_error
from cli.lib.user_input import read_user_text

trigger_app = typer.Typer(help="Manage the webhooks that start an agent run.")

_VERIFIERS = ("agnes", "github", "linear")


def _fail(resp) -> None:
    try:
        body = resp.json()
    except Exception:
        body = resp.text
    typer.echo(render_error(resp.status_code, body), err=True)
    raise typer.Exit(1)


def _base(slug: str) -> str:
    return f"/api/v1/agents/{slug}/triggers"


def _resolve(slug: str, ref: str) -> dict:
    resp = api_get(_base(slug))
    if resp.status_code != 200:
        _fail(resp)
    rows = resp.json().get("data", [])
    for row in rows:
        if row.get("id") == ref or row.get("name") == ref:
            return row
    typer.echo(f"Trigger not found: {ref}. List this agent's triggers with: agnes agent trigger list {slug}", err=True)
    raise typer.Exit(1)


def _read_secret_stdin() -> str:
    value = sys.stdin.read().strip()
    if not value:
        typer.echo("--secret-stdin was given but stdin was empty", err=True)
        raise typer.Exit(1)
    return value


def _condition_text(condition: dict) -> str:
    path, op = condition.get("path", ""), condition.get("op", "")
    if "value" not in condition:
        return f"{path} {op}"
    return f"{path} {op} {json.dumps(condition['value'], ensure_ascii=False)}"


def _print_trigger(row: dict) -> None:
    typer.echo(f"id:                  {row.get('id')}")
    typer.echo(f"name:                {row.get('name')}")
    typer.echo(f"verifier:            {row.get('verifier')}")
    typer.echo(f"enabled:             {row.get('enabled')}")
    typer.echo(f"event_filter:        {', '.join(row.get('event_filter') or []) or '(all events)'}")
    conditions = row.get("payload_filter") or []
    if conditions:
        typer.echo("payload_filter:      " + _condition_text(conditions[0]))
        for condition in conditions[1:]:
            typer.echo("                     " + _condition_text(condition))
    else:
        typer.echo("payload_filter:      (no payload condition)")
    typer.echo(f"rate_limit_per_hour: {row.get('rate_limit_per_hour')}")
    typer.echo(f"fire_url:            {row.get('fire_url')}")
    typer.echo(f"last_fired_at:       {row.get('last_fired_at') or '(never)'}")
    typer.echo(f"last_status:         {row.get('last_status') or '-'}")


def _print_secret_once(secret: str) -> None:
    typer.echo("Signing secret — shown ONCE and cannot be retrieved again:", err=True)
    typer.echo("")
    typer.echo(f"    {secret}")
    typer.echo("")


_WHEN_HELP = (
    "Run only when the payload satisfies '<path> <op> \\[value]' (repeatable, all must hold). "
    "Ops: eq, ne, in, contains, not_contains, exists, missing. "
    "Example: --when 'data.labels[].name contains bot'"
)


@trigger_app.command("list")
def trigger_list(
    slug: str = typer.Argument(..., help="Agent slug"),
    as_json: bool = typer.Option(False, "--json"),
):
    """List an agent's inbound triggers. Never includes the signing secret."""
    resp = api_get(_base(slug))
    if resp.status_code != 200:
        _fail(resp)
    rows = resp.json().get("data", [])
    if as_json:
        typer.echo(json.dumps(rows, indent=2))
        return
    typer.echo(f"Triggers: {len(rows)}")
    if not rows:
        typer.echo(
            f"No triggers yet. Create one with: agnes agent trigger create {slug} "
            "--name <name> --verifier agnes --prompt-template '<template>'"
        )
        return
    for i, row in enumerate(rows):
        if i:
            typer.echo("")
        _print_trigger(row)


@trigger_app.command("create")
def trigger_create(
    slug: str = typer.Argument(..., help="Agent slug"),
    name: str = typer.Option(..., "--name", help="Trigger name, unique per agent (e.g. linear-tickets)"),
    verifier: str = typer.Option(
        "agnes", "--verifier", help=f"Signature scheme the sender uses: {', '.join(_VERIFIERS)}"
    ),
    prompt_template: Optional[str] = typer.Option(
        None,
        "--prompt-template",
        help="Jinja2 template; variables: payload, event, delivery_id, trigger",
    ),
    prompt_file: Optional[Path] = typer.Option(
        None,
        "--prompt-file",
        exists=True,
        dir_okay=False,
        help="Read the prompt template from a file (mutually exclusive with --prompt-template)",
    ),
    event: list[str] = typer.Option(
        [], "--event", help="Accepted event type (repeatable; e.g. Comment.create or Comment). Default: all"
    ),
    when: list[str] = typer.Option(
        [],
        "--when",
        help=_WHEN_HELP,
    ),
    rate_limit: Optional[int] = typer.Option(
        None, "--rate-limit", help="Max accepted deliveries per hour (default 60)"
    ),
    secret_stdin: bool = typer.Option(
        False, "--secret-stdin", help="Read the provider-generated secret from stdin (github/linear only)"
    ),
    disabled: bool = typer.Option(False, "--disabled", help="Create the trigger disabled"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Create an inbound trigger and print its URL and signing secret.

    Create an inbound trigger. Prints the fire URL and — for a secret
    Agnes generated — the signing secret, exactly once.

    Needs an interactive (web) sign-in; the server refuses personal access tokens.
    """
    if (prompt_template is None) == (prompt_file is None):
        typer.echo("Provide exactly one of --prompt-template or --prompt-file.", err=True)
        raise typer.Exit(1)
    template = prompt_template if prompt_template is not None else read_user_text(prompt_file)  # type: ignore[arg-type]
    payload: dict = {"name": name, "verifier": verifier, "prompt_template": template, "enabled": not disabled}
    if event:
        payload["event_filter"] = event
    if when:
        payload["payload_filter"] = when
    if rate_limit is not None:
        payload["rate_limit_per_hour"] = rate_limit
    if secret_stdin:
        payload["secret"] = _read_secret_stdin()
    resp = api_post(_base(slug), json=payload)
    if resp.status_code != 201:
        _fail(resp)
    data = resp.json()
    if as_json:
        typer.echo(json.dumps(data, indent=2))
        return
    if not secret_stdin:
        _print_secret_once(data["secret"])
    _print_trigger(data)


@trigger_app.command("update")
def trigger_update(
    slug: str = typer.Argument(..., help="Agent slug"),
    trigger: str = typer.Argument(..., help="Trigger id or name"),
    when: list[str] = typer.Option([], "--when", help="Replace the payload conditions with these (repeatable)"),
    clear_when: bool = typer.Option(False, "--clear-when", help="Remove every payload condition"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Change an inbound trigger's payload conditions.

    Needs an interactive (web) sign-in; the server refuses personal access tokens.
    """
    if when and clear_when:
        typer.echo("Use either --when or --clear-when, not both.", err=True)
        raise typer.Exit(1)
    if not when and not clear_when:
        typer.echo("Nothing to change: pass --when '<path> <op> [value]' or --clear-when.", err=True)
        raise typer.Exit(1)
    row = _resolve(slug, trigger)
    resp = api_patch(f"{_base(slug)}/{row['id']}", json={"payload_filter": [] if clear_when else when})
    if resp.status_code != 200:
        _fail(resp)
    data = resp.json()
    if as_json:
        typer.echo(json.dumps(data, indent=2))
        return
    _print_trigger(data)


@trigger_app.command("delete")
def trigger_delete(
    slug: str = typer.Argument(..., help="Agent slug"),
    trigger: str = typer.Argument(..., help="Trigger id or name"),
    yes: bool = typer.Option(False, "--yes", "-y", help="Skip confirmation"),
):
    """Delete an inbound trigger; its fire URL stops working at once.

    Needs an interactive (web) sign-in; the server refuses personal access tokens.
    """
    row = _resolve(slug, trigger)
    if not yes and not typer.confirm(f"Delete trigger '{row['name']}' from agent '{slug}'?"):
        raise typer.Abort()
    resp = api_delete(f"{_base(slug)}/{row['id']}")
    if resp.status_code != 204:
        _fail(resp)
    typer.echo(f"Deleted trigger {row['name']}")


@trigger_app.command("rotate")
def trigger_rotate(
    slug: str = typer.Argument(..., help="Agent slug"),
    trigger: str = typer.Argument(..., help="Trigger id or name"),
    secret_stdin: bool = typer.Option(
        False, "--secret-stdin", help="Read the provider's new secret from stdin (github/linear only)"
    ),
    as_json: bool = typer.Option(False, "--json"),
):
    """Replace a trigger's signing secret. The old secret stops verifying at once.

    Needs an interactive (web) sign-in; the server refuses personal access tokens.
    """
    row = _resolve(slug, trigger)
    body = {"secret": _read_secret_stdin()} if secret_stdin else {}
    resp = api_post(f"{_base(slug)}/{row['id']}/rotate-secret", json=body)
    if resp.status_code != 200:
        _fail(resp)
    data = resp.json()
    if as_json:
        typer.echo(json.dumps(data, indent=2))
        return
    if not secret_stdin:
        _print_secret_once(data["secret"])
    typer.echo(f"Rotated the secret of trigger {row['name']}")


@trigger_app.command("deliveries")
def trigger_deliveries(
    slug: str = typer.Argument(..., help="Agent slug"),
    trigger: str = typer.Argument(..., help="Trigger id or name"),
    limit: int = typer.Option(50, "--limit", help="Max rows (1-200)"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Recent deliveries of a trigger: id, time, status, and the run it started."""
    row = _resolve(slug, trigger)
    resp = api_get(f"{_base(slug)}/{row['id']}/deliveries", params={"limit": limit})
    if resp.status_code != 200:
        _fail(resp)
    rows = resp.json().get("data", [])
    if as_json:
        typer.echo(json.dumps(rows, indent=2))
        return
    if not rows:
        typer.echo(f"No deliveries yet for trigger {row['name']}.")
        return
    for d in rows:
        typer.echo(
            f"{d.get('received_at')}  {d.get('status'):<13} {d.get('delivery_id')}  run={d.get('run_id') or '-'}"
        )
