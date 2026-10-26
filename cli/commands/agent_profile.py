"""`agnes agent profile show|set` — an agent's execution profile.

Thin client over ``GET|PUT /api/v1/agents/{agent_id}/execution-profile``
(``app/api/agent_execution_profile.py``; §E of
``docs/superpowers/specs/2026-09-23-autonomous-coding-agents-design.md``):
sandbox template, extra egress hosts (kai engine only), max turns, per-tool
timeout and a per-run USD budget, each bounded by the operator's
``agents.execution`` policy.

``set`` MERGES the flags it is given onto the current profile before the PUT
(the route replaces the whole profile), so changing one limit never wipes the
others; ``--clear`` starts from an empty profile instead, and alone it
removes the profile (back to instance defaults). ``--egress-host`` is
repeatable and, when given, replaces the host list.

``show`` works with a session token or a user PAT; ``set`` needs an
interactive session (``agnes auth login``) — the server refuses every PAT,
because raising an agent's own ceilings must stay human-witnessed.
"""

from __future__ import annotations

import json
from typing import Any

import typer

from cli.client import api_get, api_put
from cli.error_render import render_error

profile_app = typer.Typer(help="Show or set an agent's execution profile: sandbox, egress and limits.")

_FIELDS = ("sandbox_template", "egress_allow", "max_turns", "tool_timeout_s", "run_budget_usd", "max_run_minutes")
_CEILING = {
    "max_turns": "max_turns_ceiling",
    "tool_timeout_s": "tool_timeout_s_ceiling",
    "run_budget_usd": "run_budget_usd_ceiling",
    "max_run_minutes": "max_run_minutes_ceiling",
}


def _fail(resp) -> None:
    try:
        body = resp.json()
    except Exception:
        body = resp.text
    typer.echo(render_error(resp.status_code, body), err=True)
    raise typer.Exit(1)


def _agent_id(slug: str) -> str:
    """Slug -> id via the list route (the management API has no by-slug GET);
    a miss points at the next step, per the command-UX standard."""
    resp = api_get("/api/v1/agents")
    if resp.status_code != 200:
        _fail(resp)
    for row in resp.json().get("data", []):
        if row.get("slug") == slug:
            return row["id"]
    typer.echo(f"Agent not found: {slug}. List your agents with: agnes agent list", err=True)
    raise typer.Exit(1)


def _get(agent_id: str) -> dict[str, Any]:
    resp = api_get(f"/api/v1/agents/{agent_id}/execution-profile")
    if resp.status_code != 200:
        _fail(resp)
    return resp.json()


def _print(body: dict[str, Any]) -> None:
    profile = body.get("profile")
    effective = body.get("effective") or {}
    policy = body.get("policy") or {}
    if not profile:
        typer.echo("No execution profile — this agent runs with the instance defaults.")
    else:
        for field in _FIELDS:
            value = profile.get(field)
            shown = ", ".join(value) if isinstance(value, list) else value
            line = f"{field + ':':<18}{shown if shown not in (None, '') else '-'}"
            ceiling_key = _CEILING.get(field)
            if ceiling_key and policy.get(ceiling_key) is not None:
                line += f"   (ceiling {policy[ceiling_key]})"
            eff = effective.get(field)
            if value is not None and eff != value and not (value == [] and eff in (None, [])):
                line += f"   [in effect: {eff if eff not in (None, []) else '-'}]"
            typer.echo(line)
        typer.echo(f"{'updated:':<18}{profile.get('updated_at') or '-'} by {profile.get('updated_by') or '-'}")
    templates = ", ".join(policy.get("allowed_templates") or []) or "(none)"
    allowed_hosts = policy.get("allowed_egress_hosts") or []
    typer.echo(f"allowed templates: {templates}")
    if allowed_hosts:
        typer.echo(f"allowed egress:    {', '.join(allowed_hosts)}")
        typer.echo(
            "                   (instance ceiling agents.execution.allowed_egress_hosts, set by the operator in "
            "instance.yaml; an agent may only request hosts it admits)"
        )
    else:
        typer.echo("allowed egress:    (none)")
        typer.echo(
            "                   (the instance ceiling agents.execution.allowed_egress_hosts is empty; the operator "
            "sets it in instance.yaml, not editable in /admin/server-config today)"
        )
    for warning in policy.get("egress_warnings") or []:
        typer.echo(f"warning: {warning}")


@profile_app.command("show")
def profile_show(
    slug: str = typer.Argument(..., help="Agent slug"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Show an agent's execution profile, what is in effect, and the ceilings."""
    body = _get(_agent_id(slug))
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    _print(body)


@profile_app.command("set")
def profile_set(
    slug: str = typer.Argument(..., help="Agent slug"),
    template: str | None = typer.Option(
        None, "--template", help="Sandbox template (agents.execution.allowed_templates)"
    ),
    egress_host: list[str] | None = typer.Option(
        None, "--egress-host", help="Extra egress host (repeatable; replaces the list; kai engine only)"
    ),
    max_turns: int | None = typer.Option(None, "--max-turns", help="Agent-loop turn cap per message"),
    tool_timeout: int | None = typer.Option(None, "--tool-timeout", help="Per-tool-call timeout, seconds"),
    run_budget_usd: float | None = typer.Option(None, "--run-budget-usd", help="Per-run (chat session) USD cap"),
    max_run_minutes: int | None = typer.Option(
        None, "--max-run-minutes", help="How long one agent API or schedule run may take, minutes"
    ),
    clear: bool = typer.Option(False, "--clear", help="Start from an empty profile (alone: remove the profile)"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Set (merge) an agent's execution profile.

    Set (merge) an agent's execution profile. Values above the instance's
    ceilings are refused by the server with a named error.

    Needs an interactive (web) sign-in; the server refuses personal access tokens.
    """
    given = {
        "sandbox_template": template,
        "egress_allow": list(egress_host) if egress_host else None,
        "max_turns": max_turns,
        "tool_timeout_s": tool_timeout,
        "run_budget_usd": run_budget_usd,
        "max_run_minutes": max_run_minutes,
    }
    if not clear and all(v is None for v in given.values()):
        typer.echo("Nothing to set. Pass at least one flag, or --clear. See: agnes agent profile set --help", err=True)
        raise typer.Exit(2)

    agent_id = _agent_id(slug)
    if clear:
        body: dict[str, Any] = {"sandbox_template": None, "egress_allow": [], "max_turns": None,
                                "tool_timeout_s": None, "run_budget_usd": None, "max_run_minutes": None}  # fmt: skip
    else:
        current = _get(agent_id).get("profile") or {}
        body = {k: current.get(k) for k in _FIELDS}
        body["egress_allow"] = list(body.get("egress_allow") or [])
    for key, value in given.items():
        if value is not None:
            body[key] = value

    resp = api_put(f"/api/v1/agents/{agent_id}/execution-profile", json=body)
    if resp.status_code != 200:
        _fail(resp)
    out = resp.json()
    if as_json:
        typer.echo(json.dumps(out, indent=2))
        return
    _print(out)
