"""`agnes agent` — analyst-side CLI over the agent-profile API (Task 11,
`docs/superpowers/plans/2026-07-22-agent-api-v1a.md`).

Thin wrapper around the management surface (`app/api/agents_admin.py` +
`app/api/agent_schedules.py`, `/api/v1/agents` CRUD + scope + PAT issuance)
and the runtime surface (`app/api/agent_runtime.py`,
`POST /api/v1/agents/{slug}/responses` + `GET /api/v1/jobs/{id}` — callable
with either a session token or an agent PAT scoped to that agent). READ-only
management routes (`list`, `show`, `schedule list`, `memory list`) accept a
user PAT as well as a session token (`require_session_or_user_pat`) so a
normally-logged-in analyst can discover their own agents without a fresh
interactive session. ``update`` also accepts a full-surface user PAT.

Each subcommand maps 1:1 to one HTTP endpoint:

  - ``list``      -> ``GET  /api/v1/agents``
  - ``create``     -> ``POST /api/v1/agents``
  - ``update``     -> ``PUT  /api/v1/agents/{id}``
  - ``show``       -> ``GET  /api/v1/agents`` (list + filter by slug — the
                       management API only supports lookup by id, and an
                       extra id-lookup round trip buys nothing the list
                       response doesn't already carry)
  - ``scope set``  -> ``PUT  /api/v1/agents/{id}/scope``
  - ``token``      -> ``POST /api/v1/agents/{id}/tokens``
  - ``delete``     -> ``DELETE /api/v1/agents/{id}``
  - ``duplicate``  -> ``POST /api/v1/agents/{id}/duplicate``
  - ``run show``   -> ``GET  /api/v1/agents/{slug}/runs/{run_id}`` (the bare
                       ``run <slug> <run_id>`` spelling routes here too)
  - ``run outcome`` -> ``POST /api/v1/agents/{slug}/runs/{run_id}/outcome``
  - ``ask``        -> ``POST /api/v1/agents/{slug}/responses`` (runtime
                       surface takes the slug directly, not the id), then
                       polls ``GET /api/v1/jobs/{id}`` on a `202` until the
                       job reaches a terminal status or ``--timeout`` runs out.

``list``, ``show`` and ``schedule list`` work with an interactive session
token, a full-surface PAT, or `agnes auth login`'s / `agnes init`'s
``surface='stack'`` PAT (the default `agnes auth login` token) — that surface
narrows *data reads* only (`src/rbac.py`), not the caller's own agent
metadata, so it's accepted here. ``memory list`` is more conservative: it
needs an interactive session token or a full-surface PAT — a
``surface='stack'`` PAT does NOT qualify there, because a memory notebook
can hold free-text content, the most sensitive of the four read surfaces.
Every other management subcommand (``create``, ``scope set``, ``token``,
``delete``, ``memory approve/archive/suggest``, schedule create/update/delete) still
needs an interactive session token — the server 403s any PAT outright
(`require_session_token`). ``ask`` works with either credential too; the CLI
doesn't distinguish, it just sends whatever `agnes auth` currently holds and
renders a 401/403 the same way as any other error.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import sys
import time
import uuid
from enum import StrEnum
from pathlib import Path
from typing import Optional
from urllib.parse import quote

import typer
from typer.core import TyperGroup

from cli.chat_cost_format import format_chat_cost
from cli.client import AgnesTransportError, api_delete, api_get, api_patch, api_post, api_put, error_detail
from cli.config import conversation_link
from cli.error_render import agent_not_found_access_hint, render_error
from cli.lib.user_input import read_user_text
from cli.session_handoff import announce_session, session_files
from cli.toolset_render import render_toolset
from cli.v2_client import V2ClientError, api_get_stream


class AgentStatusChoice(StrEnum):
    draft = "draft"
    ready = "ready"


class GraphModeChoice(StrEnum):
    all = "all"
    none = "none"


class RuntimeChoice(StrEnum):
    sandbox = "sandbox"
    tools = "tools"


class RunReviewChoice(StrEnum):
    off = "off"
    background = "background"
    always = "always"


class MemoryWriteModeChoice(StrEnum):
    off = "off"
    propose = "propose"
    auto = "auto"


class ScopeModeChoice(StrEnum):
    all = "all"
    selected = "selected"


class VoiceLanguageChoice(StrEnum):
    auto = "auto"
    cs = "cs"
    en = "en"


agent_app = typer.Typer(help="Create and run agents, and manage their access, schedules and memory.")
_SECTION_AGENTS = "Agents"
_SECTION_TEMPLATES = "Templates"
_SECTION_ACCESS = "Access & safety"
_SECTION_RUNS = "Runs & results"
_SECTION_MEMORY = "Instructions & memory"
_SECTION_AUTOMATION = "Schedules & triggers"
scope_app = typer.Typer(help="Manage which resources an agent may use.")
agent_app.add_typer(scope_app, name="scope", rich_help_panel=_SECTION_ACCESS)
webhooks_app = typer.Typer(help="Manage the webhooks that report an agent's finished jobs.")
agent_app.add_typer(webhooks_app, name="webhooks", rich_help_panel=_SECTION_AUTOMATION)
memory_app = typer.Typer(help="Manage an agent's private memory notebook.")
agent_app.add_typer(memory_app, name="memory", rich_help_panel=_SECTION_MEMORY)
schedule_app = typer.Typer(help="Manage an agent's scheduled runs.")
agent_app.add_typer(schedule_app, name="schedule", rich_help_panel=_SECTION_AUTOMATION)
# Inbound webhook triggers live in their own module (one sub-typer per
# concern keeps this file from growing a section per feature).
from cli.commands.agent_trigger import trigger_app  # noqa: E402

agent_app.add_typer(trigger_app, name="trigger", rich_help_panel=_SECTION_AUTOMATION)

# Execution profile (sandbox template, egress, turn/tool-timeout/USD limits) --
# its own module (no import back into this one, so no cycle).
from cli.commands.agent_profile import profile_app  # noqa: E402

agent_app.add_typer(profile_app, name="profile", rich_help_panel=_SECTION_ACCESS)

from cli.commands.agent_instructions import instructions_app  # noqa: E402

agent_app.add_typer(instructions_app, name="instructions", rich_help_panel=_SECTION_MEMORY)

from cli.commands.agent_revisions import revisions_app  # noqa: E402

agent_app.add_typer(revisions_app, name="revisions", rich_help_panel=_SECTION_MEMORY)

from cli.commands.agent_task import task_app  # noqa: E402

agent_app.add_typer(task_app, name="task", rich_help_panel=_SECTION_RUNS)

from cli.commands.agent_contact import contact_app, question_app  # noqa: E402

agent_app.add_typer(contact_app, name="contact", rich_help_panel=_SECTION_ACCESS)
agent_app.add_typer(question_app, name="question", rich_help_panel=_SECTION_RUNS)

from cli.commands.agent_flag import flag_app  # noqa: E402

agent_app.add_typer(flag_app, name="flag", rich_help_panel=_SECTION_RUNS)

from cli.commands.agent_sharing_rules import exchange_app

agent_app.add_typer(exchange_app, name="exchange", rich_help_panel=_SECTION_RUNS)

from cli.commands.agent_approval_level import approval_level_app  # noqa: E402

agent_app.add_typer(approval_level_app, name="approval-level", rich_help_panel=_SECTION_ACCESS)

from cli.commands.agent_settings_change import settings_change_app  # noqa: E402

agent_app.add_typer(settings_change_app, name="settings-change", rich_help_panel=_SECTION_AGENTS)

from cli.commands.agent_connection import connection_app  # noqa: E402

agent_app.add_typer(connection_app, name="connection", rich_help_panel=_SECTION_ACCESS)

credential_app = typer.Typer(help="Manage the credentials an agent holds in its own right.")
agent_app.add_typer(credential_app, name="credential", rich_help_panel=_SECTION_ACCESS)

# Valid `?status=` filter values for `GET /api/v1/agents/{id}/memories` —
# mirrors `app/api/agents_admin.py`'s memory-row `status` column (the server
# doesn't validate the value, it just filters; kept here for `--help` text
# only).
_MEMORY_STATUS_VALUES = ("pending", "active", "archived")

# Mirrors `app/api/agent_webhooks.py`'s `_DEFAULT_EVENTS` — the CLI's own
# help text only (the server applies this default when `--event` is
# omitted; not re-implemented here).
_DEFAULT_WEBHOOK_EVENTS = ("job.completed", "job.failed")
_DEFAULT_WEBHOOK_EVENTS_LIST = ", ".join(_DEFAULT_WEBHOOK_EVENTS)

# Server default (`CreateAgentTokenRequest.expires_in_days = 90`) mirrored
# here so the CLI's own default matches what omitting the flag would give
# you on the API directly.
_DEFAULT_TOKEN_EXPIRES_DAYS = 90

# Runtime `/responses` defaults (mirrors `app/api/agent_runtime.py`'s
# `_DEFAULT_TIMEOUT_S` / `_MAX_TIMEOUT_S`) — kept in sync manually since the
# CLI has no import-time dependency on the FastAPI router module.
_DEFAULT_ASK_TIMEOUT_S = 120
_MAX_ASK_TIMEOUT_S = 600
# Extra headroom on the HTTP client timeout over the server's own bounded
# wait, so the CLI's socket doesn't time out a hair before the server
# would have replied with its own 200/202.
_HTTP_TIMEOUT_MARGIN_S = 10.0
# Poll cadence for the background-job path. Deliberately short — job
# results for `agent_response` are typically ready within a few seconds
# once degraded to background.
_POLL_INTERVAL_S = 2.0

_TERMINAL_JOB_STATUSES = ("completed", "failed")


def _fail(resp, *, agent_not_found_hint: bool = False) -> None:
    """Render an HTTP error response and exit non-zero.

    Uses the shared ``cli.error_render`` formatter so ``{"detail": {"code":
    ..., "message": ...}}`` bodies (every `_err()` raise in
    `agents_admin.py` / `agent_runtime.py`) render as a readable
    ``Error: <code> (HTTP <status>)`` block instead of a flattened dict dump.
    """
    try:
        body = resp.json()
    except Exception:
        body = resp.text
    typer.echo(render_error(resp.status_code, body, web_path="/agents"), err=True)
    hint = agent_not_found_access_hint(resp.status_code, body) if agent_not_found_hint else None
    if hint is not None:
        typer.echo(hint, err=True)
    raise typer.Exit(1)


def _resolve_agent(slug: str) -> dict:
    if _is_uuid(slug):
        direct = api_get(f"/api/v1/agents/{slug}")
        if direct.status_code == 200:
            return direct.json()
    resp = api_get("/api/v1/agents")
    if resp.status_code != 200:
        _fail(resp)
    rows = resp.json().get("data", [])
    for row in rows:
        if row.get("slug") == slug:
            return row
    typer.echo(f"Agent not found: {slug}. List your agents with: agnes agent list", err=True)
    raise typer.Exit(1)


def _is_uuid(value: str) -> bool:
    try:
        uuid.UUID(value)
    except ValueError:
        return False
    return True


def _list_accessible_agents() -> list[dict] | None:
    rows: list[dict] = []
    params: dict = {}
    for _ in range(50):
        resp = api_get("/api/v1/agents", params=params or None)
        if resp.status_code != 200:
            return None
        body = resp.json()
        rows.extend(body.get("data") or [])
        cursor = body.get("next_cursor")
        if not (body.get("has_more") and cursor):
            break
        params = {"cursor": cursor}
    return rows


def _segment(value: str, what: str) -> str:
    value = value.strip()
    if not value or value in (".", "..") or "/" in value or "\\" in value:
        typer.echo(f"Invalid {what}: {value!r}. It must be a single name or id, not a path.", err=True)
        raise typer.Exit(2)
    return quote(value, safe="")


def resolve_agent_ref(ref: str) -> str:
    ref = ref.strip()
    _segment(ref, "agent reference")
    if _is_uuid(ref):
        return ref
    rows = _list_accessible_agents()
    if rows is None:
        return ref
    matches = [r for r in rows if ref in (r.get("id"), r.get("slug"), r.get("owner_slug"))]
    if not matches:
        return ref
    owned = [r for r in matches if r.get("mine")]
    others = [r for r in matches if not r.get("mine")]
    if len(owned) == 1:
        if others:
            ids = ", ".join(str(r.get("id")) for r in others)
            typer.echo(
                f"Note: using your own agent '{ref}'. An agent shared with you has the same slug (id: {ids}); "
                "pass that id to use it instead.",
                err=True,
            )
        return ref
    if len(matches) > 1:
        typer.echo(f"'{ref}' matches {len(matches)} agents you can use. Pass the id of the one you mean:", err=True)
        for r in matches:
            owner = "you" if r.get("mine") else (r.get("owner_name") or "another owner")
            typer.echo(f"  {r.get('id')}  {r.get('name')}  (owner: {owner})", err=True)
        raise typer.Exit(2)
    match = matches[0]
    if not match.get("id"):
        return ref
    return str(match["id"])


def _resolve_runtime_ref(ref: str) -> str:
    return quote(resolve_agent_ref(ref), safe="")


def _print_agent(row: dict) -> None:
    typer.echo(f"id:                {row.get('id')}")
    typer.echo(f"slug:              {row.get('slug')}")
    typer.echo(f"name:              {row.get('name')}")
    if row.get("description"):
        typer.echo(f"description:       {row['description']}")
    for field in ("status", "role", "tone", "greeting"):
        if row.get(field):
            typer.echo(f"{field + ':':<19}{row[field]}")
    binding = row.get("prompt_binding")
    typer.echo("system_prompt:")
    if binding:
        git_path = binding.get("git_path") if isinstance(binding, dict) else None
        typer.echo(f"  bound to the template repo file {git_path or '(unknown path)'}; the agent runs that file")
        typer.echo("  Edit it in the template repo; agnes agent update --prompt-file cannot change it.")
    else:
        prompt = row.get("system_prompt") or row.get("instructions") or "(none)"
        for line in prompt.splitlines():
            typer.echo(f"  {line}")
    typer.echo(f"model:             {row.get('model') or 'server default (no model policy)'}")
    typer.echo(
        f"token_budget:      {row.get('token_budget_monthly') if row.get('token_budget_monthly') is not None else '(unbounded)'}"
    )
    typer.echo(f"plugins_mode:      {row.get('plugins_mode')}")
    typer.echo(f"connections_mode:  {row.get('connections_mode')}")
    typer.echo(f"tables_mode:       {row.get('tables_mode')}")
    typer.echo(f"memory_mode:       {row.get('memory_mode')}")
    typer.echo(f"memory_write_mode: {row.get('memory_write_mode')}")
    typer.echo(f"graph_mode:        {row.get('graph_mode') or 'all'}")
    runtime = row.get("runtime") or "sandbox"
    effective = row.get("effective_runtime") or runtime
    typer.echo(
        f"runtime:           {runtime}"
        + ("" if effective == runtime else f" (runs use {effective}: the tools runtime is off on this instance)")
    )
    run_review = row.get("run_review") or "off"
    reviewed = row.get("effective_run_review") or run_review
    typer.echo(
        f"run_review:        {run_review}"
        + ("" if reviewed == run_review else " (not reviewed now: needs the tools runtime and Route AI calls by task)")
    )
    typer.echo(
        f"sign_in_modes:     {', '.join(f'{k}={v}' for k, v in sorted((row.get('sign_in_modes') or {}).items())) or '(each person)'}"
    )
    typer.echo(f"is_default:        {row.get('is_default', False)}")
    typer.echo(f"created_at:        {row.get('created_at')}")
    _print_policy_disclosure(row)
    _print_toolset_warning(row)


def _print_toolset_warning(row: dict, *, err: bool = False) -> None:
    from cli.tool_preflight_text import toolset_lines

    lines = toolset_lines(row)
    if not lines:
        return
    typer.echo("", err=err)
    typer.echo(f"Warning: {lines[0]}", err=err)
    for line in lines[1:]:
        typer.echo(line, err=err)


def _print_policy_disclosure(row: dict) -> None:
    tables = row.get("policied_tables") or []
    collections = row.get("sharepoint_collections_in_scope") or []
    if not tables and not row.get("policied_tables_in_scope") and not collections:
        return
    typer.echo("")
    typer.echo('Warning: a schedule, "run now" or an inbound trigger runs this agent with your access.')
    typer.echo("For this data that means:")
    for t in tables:
        rows_visible = (t.get("policy") or {}).get("rows_visible")
        if rows_visible is not None:
            slice_desc = f"only the {rows_visible} row{'' if rows_visible == 1 else 's'} you can see"
        else:
            slice_desc = "filtered by an access policy"
        typer.echo(f"  - {t.get('name') or t.get('table_id')} (table) — {slice_desc}")
    for c in collections:
        reach = (
            "all documents in the collection"
            if c.get("documents") == "all"
            else "only the documents you can open in SharePoint"
        )
        typer.echo(f"  - {c.get('name') or c.get('id')} (SharePoint collection) — {reach}")


@agent_app.command("list", rich_help_panel=_SECTION_AGENTS)
def list_agents(as_json: bool = typer.Option(False, "--json")):
    """List your agents."""
    resp = api_get("/api/v1/agents")
    if resp.status_code != 200:
        _fail(resp)
    rows = resp.json().get("data", [])
    if as_json:
        typer.echo(json.dumps(rows, indent=2))
        return
    typer.echo(f"Agents: {len(rows)}")
    if not rows:
        from cli.config import get_server_url

        typer.echo(f"No agents yet. Create one in the web UI: {get_server_url().rstrip('/')}/agents")
        return
    slug_w = max(len("SLUG"), max((len(r.get("slug", "")) for r in rows), default=4))
    name_w = max(len("NAME"), max((len(r.get("name", "")) for r in rows), default=4))
    typer.echo(f"{'ID':<36}  {'SLUG':<{slug_w}}  {'NAME':<{name_w}}  MODEL")
    for r in rows:
        typer.echo(
            f"{r.get('id', ''):<36}  {r.get('slug', ''):<{slug_w}}  {r.get('name', ''):<{name_w}}  "
            f"{r.get('model') or 'server default (no model policy)'}"
            + ("  [personal agent]" if r.get("personal_agent") else "")
        )


@agent_app.command("templates", rich_help_panel=_SECTION_TEMPLATES)
def list_agent_templates(as_json: bool = typer.Option(False, "--json")):
    """List agent templates: your team's, your own, and the built-in ones."""
    resp = api_get("/api/v1/agent-templates")
    if resp.status_code != 200:
        _fail(resp)
    sections = resp.json().get("sections", [])
    if as_json:
        typer.echo(json.dumps(sections, indent=2))
        return
    for section in sections:
        typer.echo(f"{section['key']}: {len(section['templates'])}")
        for t in section["templates"]:
            typer.echo(f"  {t['id']}  {t['name']}  [{t['access']}]")


@agent_app.command("template", rich_help_panel=_SECTION_TEMPLATES)
def show_agent_template(
    template_id: str = typer.Argument(..., help="Template id (see `agnes agent templates`)"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Show one agent template with its instructions, tone and schedule.

    It also shows the greeting and the data the template suggests.
    """
    resp = api_get(f"/api/v1/agent-templates/{_segment(template_id, 'template')}")
    if resp.status_code != 200:
        _fail(resp)
    t = resp.json()
    if as_json:
        typer.echo(json.dumps(t, indent=2))
        return
    typer.echo(f"{t['name']}  ({t['id']})")
    if t.get("description"):
        typer.echo(t["description"])
    for label, value in (
        ("Category", t.get("category")),
        ("From", t.get("owner_name")),
        ("Used by", t.get("used_count") or None),
        ("Tone", t.get("tone")),
        ("Greeting", t.get("greeting")),
        ("Suggested schedule", (t.get("suggested_schedule") or {}).get("text")),
        ("Works best with", ", ".join(d["name"] for d in t.get("suggested_data") or []) or None),
        ("Shared with", ", ".join(t.get("shared_with") or []) or None),
        ("Waiting for approval", ", ".join(t.get("waiting_for") or []) or None),
    ):
        if value:
            typer.echo(f"{label}: {value}")
    typer.echo("")
    typer.echo(t.get("instructions") or "")


@agent_app.command("save-template", rich_help_panel=_SECTION_TEMPLATES)
def save_agent_template(
    slug: str = typer.Argument(..., help="Agent slug or id"),
    name: Optional[str] = typer.Option(None, "--name", help="Template display name (default: the agent's name)"),
    description: Optional[str] = typer.Option(
        None, "--description", help="What the template does (default: the agent's description)"
    ),
    access: str = typer.Option("private", "--access", help="private or everyone"),
    group: list[str] = typer.Option([], "--group", help="Group id to share the template with (repeatable)"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Save an agent as a reusable template.

    Only its instructions, role, tone and greeting are saved.

    Data, connections, memory, schedules and sharing are never copied. Needs an
    interactive (web) sign-in; the server refuses personal access tokens.
    """
    agent_id = slug if _is_uuid(slug) else _resolve_agent(slug)["id"]
    body: dict = {"access": access}
    if name:
        body["name"] = name
    if description:
        body["description"] = description
    if group:
        body["group_ids"] = list(group)
    resp = api_post(f"/api/v1/agents/{_segment(agent_id, 'agent')}/template", json=body)
    if resp.status_code != 201:
        _fail(resp)
    item = resp.json()
    if as_json:
        typer.echo(json.dumps(item, indent=2))
        return
    typer.echo(f"Saved template {item['name']} ({item['id']}) as {item['access']}")


@agent_app.command("apply-template", rich_help_panel=_SECTION_TEMPLATES)
def apply_agent_template(
    slug: str = typer.Argument(..., help="Agent slug or id"),
    template_id: str = typer.Argument(..., help="Template id or exact name (see `agnes agent templates`)"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Give an agent you own a template's role, instructions, tone and greeting.

    The template's suggested data and schedule are never applied: they become one
    settings change waiting for you (`agnes agent settings-change list --status pending`).
    """
    agent_id = slug if _is_uuid(slug) else _resolve_agent(slug)["id"]
    resp = api_post(f"/api/v1/agents/{_segment(agent_id, 'agent')}/apply-template", json={"template_id": template_id})
    if resp.status_code != 200:
        _fail(resp)
    item = resp.json()
    if as_json:
        typer.echo(json.dumps(item, indent=2))
        return
    typer.echo(f"Set: {', '.join(item['applied']) or 'nothing new'}")
    for proposal in item["proposals"]:
        typer.echo(f"Waiting for you: {', '.join(proposal['fields'])} (settings change {proposal['id']})")


_LEFT_OUT_NOUN = {
    "data_package": ("data package", "data packages"),
    "memory_domain": ("memory domain", "memory domains"),
    "collection": ("collection", "collections"),
    "table": ("table", "tables"),
    "connection": ("connection", "connections"),
    "skill": ("skill", "skills"),
}


def _left_out_words(kind: str, count: int) -> str:
    if kind == "missing":
        return f"{count} attached {'item that no longer exists' if count == 1 else 'items that no longer exist'}"
    one, many = _LEFT_OUT_NOUN.get(kind, ("item", "items"))
    return f"{count} {one if count == 1 else many} you can't access"


@agent_app.command("duplicate", rich_help_panel=_SECTION_AGENTS)
def duplicate_agent(
    slug: str = typer.Argument(..., help="Agent slug or id"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Make your own copy of an agent you can use, including one shared with you.

    Keeps the role, instructions, tone, greeting, the data you have access to and
    the plugins, connections, tables and memory scope modes (`all` reaches what you can).
    Schedules and sharing are never copied. Works with your own personal token
    when the instance has chat agent setup on; otherwise it needs an
    interactive (web) sign-in. An agent with an `all` mode needs a full-surface
    personal token or the web UI.
    """
    agent_ref = _resolve_runtime_ref(slug)
    rows = _list_accessible_agents() or []
    owned = [r for r in rows if r.get("mine") and r.get("slug") == slug and r.get("id")]
    if owned and not _is_uuid(slug):
        agent_ref = quote(str(owned[0]["id"]), safe="")
    resp = api_post(f"/api/v1/agents/{agent_ref}/duplicate")
    if resp.status_code != 201:
        _fail(resp)
    item = resp.json()
    if as_json:
        typer.echo(json.dumps(item, indent=2))
        return
    typer.echo(f"Duplicated as {item['name']} ({item['slug']})")
    kinds = [d for d in item.get("dropped") or [] if d.get("count")]
    dropped = item.get("dropped_items") or 0
    if kinds:
        typer.echo(f"Left out: {', '.join(_left_out_words(d['type'], d['count']) for d in kinds)}.")
    elif dropped:
        typer.echo(f"{dropped} attached item(s) you don't have access to were left out of the copy.")


def _pause_target(ref: str) -> str:
    ref = ref.strip()
    rows = _list_accessible_agents()
    if rows is None:
        typer.echo("Could not list your agents. Try again, or pass the agent's id.", err=True)
        raise typer.Exit(1)
    matches = [r for r in rows if ref in (r.get("id"), r.get("slug"), r.get("owner_slug")) and r.get("id")]
    owned = [r for r in matches if r.get("mine")]
    pool = owned or matches
    if not pool and _is_uuid(ref):
        return _segment(ref, "agent reference")
    if not pool:
        typer.echo(f"Agent not found: {ref}. List your agents with: agnes agent list", err=True)
        raise typer.Exit(1)
    if len(pool) > 1:
        typer.echo(f"'{ref}' matches {len(pool)} agents. Pass the id of the one you mean:", err=True)
        for r in pool:
            typer.echo(f"  {r.get('id')}  {r.get('name')}", err=True)
        raise typer.Exit(2)
    return quote(str(pool[0]["id"]), safe="")


@agent_app.command("pause", rich_help_panel=_SECTION_AGENTS)
def pause_agent(
    agent: str = typer.Argument(..., help="Agent slug or id"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Pause an agent you own.

    A paused agent starts no schedule, run or chat turn; its queued runs never start and its
    running runs are stopped. Lift it with `agnes agent resume`. Needs an interactive (web)
    sign-in or your own personal access token; an agent's own token is refused.
    """
    agent_ref = _pause_target(agent)
    resp = api_post(f"/api/v1/agents/{agent_ref}/pause")
    if resp.status_code != 200:
        _fail(resp, agent_not_found_hint=True)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    typer.echo(
        f"Paused {agent}. Stopped {body['stopped_runs']} running run(s) and {body['stopped_turns']} chat turn(s)."
    )
    typer.echo(f"Resume with: agnes agent resume {agent}")


@agent_app.command("resume", rich_help_panel=_SECTION_AGENTS)
def resume_agent(
    agent: str = typer.Argument(..., help="Agent slug or id"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Resume a paused agent: schedules that came due while it was paused fire once."""
    agent_ref = _pause_target(agent)
    resp = api_post(f"/api/v1/agents/{agent_ref}/resume")
    if resp.status_code != 200:
        _fail(resp, agent_not_found_hint=True)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    typer.echo(f"Resumed {agent}." if body["was_paused"] else f"{agent} was not paused.")


@agent_app.command("edit-template", rich_help_panel=_SECTION_TEMPLATES)
def edit_agent_template(
    template_id: str = typer.Argument(..., help="Template id (see `agnes agent templates`)"),
    name: str | None = typer.Option(None, "--name", help="New template name"),
    description: str | None = typer.Option(None, "--description", help="New description"),
    instructions_file: Optional[Path] = typer.Option(
        None, "--instructions-file", help="File with the new instructions", exists=True, dir_okay=False
    ),
    role: str | None = typer.Option(None, "--role", help="New role"),
    tone: str | None = typer.Option(None, "--tone", help="New tone, e.g. concise or friendly"),
    greeting: str | None = typer.Option(None, "--greeting", help="New greeting"),
    category: str | None = typer.Option(None, "--category", help="Template category; empty clears it"),
    schedule: str | None = typer.Option(
        None, "--schedule", help='Suggested schedule, e.g. "cron 0 7 * * 1"; empty clears it'
    ),
    schedule_prompt: str | None = typer.Option(None, "--schedule-prompt", help="What each scheduled run is asked"),
    data: list[str] = typer.Option([], "--data", help="Data package it works best with (repeatable)"),
    clear_data: bool = typer.Option(False, "--clear-data", help="Remove every suggested data package"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Edit one of your agent templates.

    You can change its name, description, instructions, greeting, tone, category, schedule or data.

    Agents already made from it do not change. Needs an interactive (web)
    sign-in; the server refuses personal access tokens.
    """
    body: dict = {}
    for key, value in (
        ("name", name),
        ("description", description),
        ("role", role),
        ("tone", tone),
        ("greeting", greeting),
        ("category", category),
        ("suggested_schedule", schedule),
        ("suggested_schedule_prompt", schedule_prompt),
    ):
        if value is not None:
            body[key] = value
    if instructions_file is not None:
        body["instructions"] = read_user_text(instructions_file)
    if data or clear_data:
        body["suggested_data"] = [] if clear_data else list(data)
    if not body:
        typer.echo("Error: pass at least one field to change", err=True)
        raise typer.Exit(2)
    resp = api_patch(f"/api/v1/agent-templates/{_segment(template_id, 'template')}", json=body)
    if resp.status_code != 200:
        _fail(resp)
    item = resp.json()
    if as_json:
        typer.echo(json.dumps(item, indent=2))
        return
    typer.echo(f"Updated template {item['name']} ({item['id']})")


@agent_app.command("update-template", rich_help_panel=_SECTION_TEMPLATES)
def update_agent_template(
    template_id: str = typer.Argument(..., help="Template id (see `agnes agent templates`)"),
    agent: str | None = typer.Option(
        None, "--agent", help="Copy from this agent of yours instead; the template remembers it as its agent."
    ),
    as_json: bool = typer.Option(False, "--json"),
):
    """Refresh a template from the agent it was saved from.

    Copy the role, instructions, tone and greeting again from the agent the template was saved from.

    Pass --agent to copy from another of your agents, which also links a
    template saved before templates remembered their agent. Agents already
    made from the template do not change. Needs an interactive (web) sign-in;
    the server refuses personal access tokens.
    """
    resp = api_post(
        f"/api/v1/agent-templates/{_segment(template_id, 'template')}/update-from-agent",
        json={"agent_id": agent} if agent else None,
    )
    if resp.status_code != 200:
        _fail(resp)
    item = resp.json()
    if as_json:
        typer.echo(json.dumps(item, indent=2))
        return
    suffix = " (waiting for review)" if item.get("pending_review") else ""
    typer.echo(f"Updated template {item['name']} from {item.get('source_agent_name') or 'its agent'}{suffix}")


@agent_app.command("delete-template", rich_help_panel=_SECTION_TEMPLATES)
def delete_agent_template(
    template_id: str = typer.Argument(..., help="Template id (see `agnes agent templates`)"),
    yes: bool = typer.Option(False, "--yes", "-y", help="Skip the confirmation prompt"),
):
    """Delete one of your agent templates. Agents already made from it keep working.

    Needs an interactive (web) sign-in; the server refuses personal access tokens.
    """
    if not yes:
        typer.confirm(f"Delete template {template_id}?", abort=True)
    resp = api_delete(f"/api/v1/agent-templates/{_segment(template_id, 'template')}")
    if resp.status_code != 204:
        _fail(resp)
    typer.echo(f"Deleted template {template_id}")


def _parsed_surfaces(entries: list[str]) -> dict[str, bool]:
    surfaces: dict[str, bool] = {}
    for entry in entries:
        key, _, value = entry.partition("=")
        if not key.strip() or value.strip().lower() not in {"on", "off"}:
            typer.echo(f"Error: --surface takes NAME=on or NAME=off, got '{entry}'.", err=True)
            raise typer.Exit(2)
        surfaces[key.strip()] = value.strip().lower() == "on"
    return surfaces


def _scope_lists(knowledge: list[str], plugins: list[str], connections: list[str], surfaces: list[str]) -> dict:
    lists = {"knowledge": knowledge, "plugins": plugins, "connections": connections}
    out: dict = {key: value for key, value in lists.items() if value}
    if surfaces:
        out["surfaces"] = _parsed_surfaces(surfaces)
    return out


def _place_changes(
    parent_agent: str | None,
    clear_parent_agent: bool,
    unit: str | None,
    clear_unit: bool,
    backup: str | None,
    clear_backup: bool,
    leads_unit: str | None,
    clear_leads_unit: bool,
) -> dict:
    changes: dict = {}
    if parent_agent is not None:
        if not parent_agent.strip():
            typer.echo("Error: --parent-agent needs an agent id or name; --clear-parent-agent clears it.", err=True)
            raise typer.Exit(2)
        changes["parent_agent_id"] = parent_agent.strip()
    if unit is not None:
        path = [part.strip() for part in unit.split("/") if part.strip()]
        if not path:
            typer.echo("Error: --unit needs a unit path; --clear-unit clears it.", err=True)
            raise typer.Exit(2)
        changes["unit_path"] = path
    if backup is not None:
        if not backup.strip():
            typer.echo("Error: --backup needs an account id; --clear-backup clears it.", err=True)
            raise typer.Exit(2)
        changes["backup_user_id"] = backup.strip()
    if leads_unit is not None:
        if not leads_unit.strip():
            typer.echo("Error: --leads-unit needs a unit name; --clear-leads-unit removes the unit.", err=True)
            raise typer.Exit(2)
        changes["leads_unit"] = leads_unit.strip()
    for clear, key in (
        (clear_parent_agent, "parent_agent_id"),
        (clear_unit, "unit_path"),
        (clear_backup, "backup_user_id"),
        (clear_leads_unit, "leads_unit"),
    ):
        if clear:
            changes[key] = None
    return changes


def _read_prompt_file(prompt_file: str) -> str:
    if prompt_file == "-":
        return sys.stdin.read().strip()
    path = Path(prompt_file)
    if not path.exists():
        typer.echo(f"Error: prompt file not found: {path}", err=True)
        raise typer.Exit(2)
    return read_user_text(path).strip()


@agent_app.command("create", rich_help_panel=_SECTION_AGENTS)
def create_agent(
    name: str = typer.Argument("", help="Display name (a generated one when omitted)"),
    slug: str | None = typer.Option(None, "--slug", help="Lowercase kebab-case unique id (auto-derived when omitted)"),
    description: str | None = typer.Option(None, "--description", help="Agent description"),
    prompt_file: str | None = typer.Option(None, "--prompt-file", help="System prompt file (- reads stdin)"),
    model: str | None = typer.Option(
        None, "--model", help="Model override (omit for server default — no model policy)"
    ),
    budget: int | None = typer.Option(None, "--budget", min=0, max=2**63 - 1, help="Monthly token budget"),
    role: str | None = typer.Option(None, "--role", help="Agent role"),
    tone: str | None = typer.Option(None, "--tone", help="Response tone"),
    greeting: str | None = typer.Option(None, "--greeting", help="Agent greeting"),
    status: AgentStatusChoice | None = typer.Option(None, "--status"),
    template: str | None = typer.Option(None, "--template", help="Agent template id (see `agnes agent templates`)"),
    graph_mode: GraphModeChoice | None = typer.Option(
        None,
        "--graph-mode",
        help="Knowledge graph access: all (default) or none",
    ),
    runtime: RuntimeChoice | None = typer.Option(
        None,
        "--runtime",
        help="Where unattended runs execute: sandbox (default) or tools (Agnes tools only, no sandbox)",
    ),
    run_review: RunReviewChoice | None = typer.Option(
        None,
        "--run-review",
        help="Review answers before delivery: off (default), background (runs nobody waits for) or always",
    ),
    instructions: str | None = typer.Option(None, "--instructions", help="What the agent should keep doing"),
    knowledge: list[str] = typer.Option([], "--knowledge", help="Data package, collection or memory domain id"),
    plugin: list[str] = typer.Option([], "--plugin", help="Plugin id (repeatable)"),
    connection: list[str] = typer.Option([], "--connection", help="Connection id (repeatable)"),
    surface: list[str] = typer.Option([], "--surface", help="Surface switch as NAME=on|off (repeatable)"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Create a new agent.

    Only a name is needed, and even that is optional: without one the agent
    gets a generated name you can change. New agents default all four scope
    modes (plugins/connections/tables/memory) to `selected` server-side and
    never reach anything you cannot use yourself.

    Works with your own personal token when the instance has chat agent
    setup on; otherwise it needs an interactive (web) sign-in.
    """
    payload: dict = {"name": name}
    fields = {
        "slug": slug,
        "description": description,
        "model": model,
        "token_budget_monthly": budget,
        "role": role,
        "tone": tone,
        "greeting": greeting,
        "status": status,
        "template_entity_id": template,
        "graph_mode": graph_mode,
        "runtime": runtime,
        "run_review": run_review,
        "instructions": instructions,
    }
    payload.update({key: value for key, value in fields.items() if value is not None})
    payload.update(_scope_lists(knowledge, plugin, connection, surface))
    if prompt_file is not None:
        payload["system_prompt"] = _read_prompt_file(prompt_file)

    resp = api_post("/api/v1/agents", json=payload)
    if resp.status_code != 201:
        _fail(resp)
    row = resp.json()
    if as_json:
        typer.echo(json.dumps(row, indent=2))
        return
    typer.echo(f"Created agent id={row.get('id')} slug={row.get('slug')} name={row.get('name')}")


@agent_app.command("update", rich_help_panel=_SECTION_AGENTS)
def update_agent(
    slug: str = typer.Argument(..., help="Agent slug"),
    name: str | None = typer.Option(None, "--name", help="Display name"),
    description: str | None = typer.Option(None, "--description", help="Agent description (empty clears it)"),
    prompt_file: str | None = typer.Option(None, "--prompt-file", help="System prompt file (- reads stdin)"),
    model: str | None = typer.Option(None, "--model", help="Model override"),
    clear_model: bool = typer.Option(False, "--clear-model", help="Use the server default model"),
    budget: int | None = typer.Option(None, "--budget", min=0, max=2**63 - 1, help="Monthly token budget"),
    clear_budget: bool = typer.Option(False, "--clear-budget", help="Remove the monthly token budget"),
    role: str | None = typer.Option(None, "--role", help="Agent role"),
    tone: str | None = typer.Option(None, "--tone", help="Response tone"),
    greeting: str | None = typer.Option(None, "--greeting", help="Agent greeting"),
    status: AgentStatusChoice | None = typer.Option(None, "--status"),
    memory_write_mode: MemoryWriteModeChoice | None = typer.Option(None, "--memory-write-mode"),
    plugins_mode: ScopeModeChoice | None = typer.Option(None, "--plugins-mode"),
    connections_mode: ScopeModeChoice | None = typer.Option(None, "--connections-mode"),
    tables_mode: ScopeModeChoice | None = typer.Option(None, "--tables-mode"),
    memory_mode: ScopeModeChoice | None = typer.Option(None, "--memory-mode"),
    graph_mode: GraphModeChoice | None = typer.Option(
        None,
        "--graph-mode",
        help="Knowledge graph access: all (default) or none",
    ),
    runtime: RuntimeChoice | None = typer.Option(
        None,
        "--runtime",
        help="Where unattended runs execute: sandbox or tools (Agnes tools only, no sandbox)",
    ),
    run_review: RunReviewChoice | None = typer.Option(
        None,
        "--run-review",
        help="Review answers before delivery: off, background (runs nobody waits for) or always",
    ),
    instructions: str | None = typer.Option(None, "--instructions", help="What the agent should keep doing"),
    knowledge: list[str] = typer.Option(
        [], "--knowledge", help="Data package, collection or memory domain id; replaces the list"
    ),
    plugin: list[str] = typer.Option([], "--plugin", help="Plugin id; replaces the list"),
    connection: list[str] = typer.Option([], "--connection", help="Connection id; replaces the list"),
    surface: list[str] = typer.Option([], "--surface", help="Surface switch as NAME=on|off (repeatable)"),
    clear_knowledge: bool = typer.Option(False, "--clear-knowledge", help="Remove all knowledge"),
    clear_plugins: bool = typer.Option(False, "--clear-plugins", help="Remove all plugins"),
    clear_connections: bool = typer.Option(False, "--clear-connections", help="Remove all connections"),
    parent_agent: str | None = typer.Option(
        None, "--parent-agent", help="Put the agent under another agent of yours, by its id or exact name"
    ),
    clear_parent_agent: bool = typer.Option(
        False, "--clear-parent-agent", help="Take the agent out from under its parent agent"
    ),
    unit: str | None = typer.Option(
        None, "--unit", help='Place the agent in a directory unit, e.g. "Finance / Treasury"'
    ),
    clear_unit: bool = typer.Option(False, "--clear-unit", help="Clear the unit the agent is placed in"),
    backup: str | None = typer.Option(None, "--backup", help="Account id of the colleague who backs the agent up"),
    clear_backup: bool = typer.Option(False, "--clear-backup", help="Remove the agent's backup"),
    leads_unit: str | None = typer.Option(
        None, "--leads-unit", help="Make the agent lead an agent-led unit of this name"
    ),
    clear_leads_unit: bool = typer.Option(
        False, "--clear-leads-unit", help="Remove the agent-led unit the agent leads"
    ),
    as_json: bool = typer.Option(False, "--json"),
):
    """Update an agent's settings. Changes save at once.

    Works with an interactive session or your own personal token.
    Sign-in modes and the action policy have their own commands:
    `agnes agent sign-ins` and `agnes agent action-policy`.

    Where the agent sits (--parent-agent, --unit, --backup, --leads-unit and
    their --clear- forms) is changed only by its owner and only while the
    People section is on. An agent under another agent follows that agent's
    unit. `agnes directory person EMAIL --json` shows a colleague's account id.
    """
    for value, clear, option in (
        (model, clear_model, "model"),
        (budget, clear_budget, "budget"),
        (parent_agent, clear_parent_agent, "parent-agent"),
        (unit, clear_unit, "unit"),
        (backup, clear_backup, "backup"),
        (leads_unit, clear_leads_unit, "leads-unit"),
    ):
        if value is not None and clear:
            typer.echo(f"Error: --{option} and --clear-{option} cannot be used together.", err=True)
            raise typer.Exit(2)
    fields = {
        "name": name,
        "description": description,
        "model": model,
        "token_budget_monthly": budget,
        "role": role,
        "tone": tone,
        "greeting": greeting,
        "status": status,
        "memory_write_mode": memory_write_mode,
        "plugins_mode": plugins_mode,
        "connections_mode": connections_mode,
        "tables_mode": tables_mode,
        "memory_mode": memory_mode,
        "graph_mode": graph_mode,
        "runtime": runtime,
        "run_review": run_review,
        "instructions": instructions,
    }
    payload = {key: value for key, value in fields.items() if value is not None}
    payload.update(_scope_lists(knowledge, plugin, connection, []))
    for given, clear, key in (
        (knowledge, clear_knowledge, "knowledge"),
        (plugin, clear_plugins, "plugins"),
        (connection, clear_connections, "connections"),
    ):
        if given and clear:
            typer.echo(f"Error: a --{key} value and --clear-{key} cannot be used together.", err=True)
            raise typer.Exit(2)
        if clear:
            payload[key] = []
    if description == "":
        payload["description"] = None
    if clear_model:
        payload["model"] = None
    if clear_budget:
        payload["token_budget_monthly"] = None
    if prompt_file is not None:
        payload["system_prompt"] = _read_prompt_file(prompt_file)
    payload.update(
        _place_changes(
            parent_agent, clear_parent_agent, unit, clear_unit, backup, clear_backup, leads_unit, clear_leads_unit
        )
    )
    if not payload and not surface:
        typer.echo(
            "Error: supply at least one change: --name, --description, --prompt-file, --model, --clear-model, "
            "--budget, --clear-budget, --role, --tone, --greeting, --status, --memory-write-mode, "
            "--plugins-mode, --connections-mode, --tables-mode, --memory-mode, --graph-mode, --runtime, --run-review, "
            "--instructions, --knowledge, --plugin, --connection, --surface, --clear-knowledge, --clear-plugins, "
            "--clear-connections, --parent-agent, --clear-parent-agent, --unit, --clear-unit, --backup, "
            "--clear-backup, --leads-unit, --clear-leads-unit.",
            err=True,
        )
        raise typer.Exit(2)
    agent = _resolve_agent(slug)
    if surface:
        payload["surfaces"] = {**(agent.get("surfaces") or {}), **_parsed_surfaces(surface)}
    resp = api_put(f"/api/v1/agents/{agent['id']}", json=payload)
    if resp.status_code != 200:
        _fail(resp)
    row = resp.json()
    if as_json:
        typer.echo(json.dumps(row, indent=2))
        return
    _print_agent(row)


@agent_app.command("show", rich_help_panel=_SECTION_AGENTS)
def show_agent(
    slug: str = typer.Argument(..., help="Agent slug"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Show one agent's full detail."""
    row = _resolve_agent(slug)
    if as_json:
        typer.echo(json.dumps(row, indent=2))
        return
    _print_agent(row)


@agent_app.command("delete", rich_help_panel=_SECTION_AGENTS)
def delete_agent(
    slug: str = typer.Argument(..., help="Agent slug"),
    yes: bool = typer.Option(False, "--yes", "-y", help="Skip confirmation"),
):
    """Delete an agent and revoke its access tokens.

    The default agent cannot be deleted — the server rejects that with
    `default_agent_undeletable` — and neither can your personal agent
    (`chief_of_staff_undeletable` or `personal_agent_undeletable`).

    Needs an interactive (web) sign-in; the server refuses personal access tokens.
    """
    row = _resolve_agent(slug)
    if not yes:
        confirm = typer.confirm(f"Delete agent '{slug}' ({row['id']})?")
        if not confirm:
            raise typer.Abort()
    resp = api_delete(f"/api/v1/agents/{row['id']}")
    if resp.status_code != 204:
        _fail(resp)
    typer.echo(f"Deleted agent {slug}")


_SIGN_IN_MODE_TEXT = {
    "each_person": "each person signs in with their own login",
    "owner": "people you share it with act with your sign-in",
    "owner_only": "only you get its tools, unless you gave the agent a token of its own",
}


@agent_app.command("sign-ins", rich_help_panel=_SECTION_ACCESS)
def agent_sign_ins(
    slug: str = typer.Argument(..., help="Agent slug"),
    each_person: list[str] = typer.Option(
        [], "--each-person", help="Connection (MCP source id) where each person signs in with their own login"
    ),
    mine: list[str] = typer.Option(
        [], "--mine", help="Connection where people you share the agent with act with your sign-in"
    ),
    only_me: list[str] = typer.Option(
        [],
        "--only-me",
        help="Connection whose tools only you get in this agent (a token you gave the agent itself still works for everyone)",
    ),
):
    """Show or set how connections sign in when others chat with the agent.

    Show or set how each connection signs in when someone else chats with this agent.
    """
    row = _resolve_agent(slug)
    if each_person or mine or only_me:
        modes = dict(row.get("sign_in_modes") or {})
        for mode, ids in (("each_person", each_person), ("owner", mine), ("owner_only", only_me)):
            for source_id in ids:
                modes[source_id] = mode
        resp = api_put(f"/api/v1/agents/{row['id']}", json={"sign_in_modes": modes})
        if resp.status_code != 200:
            _fail(resp)
        row = resp.json()
    modes_now = row.get("sign_in_modes") or {}
    typer.echo(
        f"{slug}: on a connection that signs in per person, {_SIGN_IN_MODE_TEXT['each_person']} unless set below."
    )
    for source_id, mode in sorted(modes_now.items()):
        typer.echo(f"  {source_id}: {_SIGN_IN_MODE_TEXT.get(mode, mode)}")


def _scalar(raw: str):
    import json

    import math

    try:
        parsed = json.loads(raw)
    except ValueError:
        return raw
    if isinstance(parsed, float) and not math.isfinite(parsed):
        raise typer.BadParameter(f"{raw!r} is not a finite number")
    return parsed if isinstance(parsed, (str, int, float, bool)) else raw


@agent_app.command("action-policy", rich_help_panel=_SECTION_ACCESS)
def agent_action_policy(
    slug: str = typer.Argument(..., help="Agent slug"),
    tool: list[str] = typer.Option(
        [],
        "--tool",
        help="Connection tool id this agent may call; with a policy it can call only these connection tools, everywhere",
    ),
    fixed: list[str] = typer.Option(
        [], "--fixed", help="TOOL_ID:ARG=VALUE, the argument must always have exactly this value"
    ),
    allowed: list[str] = typer.Option(
        [], "--allowed", help="TOOL_ID:ARG=V1,V2, the argument must be one of these values"
    ),
    clear: bool = typer.Option(False, "--clear", help="Remove the action policy"),
    list_tools: bool = typer.Option(False, "--list-tools", help="List the MCP tools this agent can reach"),
    as_json: bool = typer.Option(False, "--json", help="With --list-tools, print JSON"),
):
    """Show or set which tools and argument values the agent may use.

    Show or set which MCP tools this agent may call, and which argument values it may use. A saved policy
    limits the agent's connection tools to these everywhere (chats, schedules and report actions), not only
    in actions. Built-in tools are not affected.
    """
    row = _resolve_agent(slug)
    if list_tools:
        if clear or tool or fixed or allowed:
            typer.echo("--list-tools cannot be combined with other options.", err=True)
            raise typer.Exit(2)
        resp = api_get(f"/api/v1/agents/{row['id']}/action-tools")
        if resp.status_code != 200:
            _fail(resp)
        tools = resp.json().get("tools", [])
        if as_json:
            typer.echo(json.dumps(tools, indent=2))
            return
        for entry in tools:
            flag = " (writes)" if entry.get("mutating") else ""
            typer.echo(f"{entry['tool_id']}{flag}")
            properties = (entry.get("input_schema") or {}).get("properties") or {}
            for arg, spec in sorted(properties.items()):
                kind = spec.get("type", "any") if isinstance(spec, dict) else "any"
                typer.echo(f"    {arg}: {kind if isinstance(kind, str) else '/'.join(kind)}")
        return
    if clear and (tool or fixed or allowed):
        typer.echo("--clear cannot be combined with --tool, --fixed or --allowed.", err=True)
        raise typer.Exit(2)
    if clear or tool or fixed or allowed:
        policy: dict = {} if clear else {t: {} for t in tool}
        for option, key, split in ((fixed, "fixed", False), (allowed, "allowed", True)):
            for item in option:
                target, _, value = item.partition("=")
                tool_id, _, arg = target.partition(":")
                if not tool_id or not arg or not value:
                    typer.echo(f"Expected TOOL_ID:ARG=VALUE, got {item!r}", err=True)
                    raise typer.Exit(2)
                policy.setdefault(tool_id, {})[arg] = {
                    key: [_scalar(v) for v in value.split(",")] if split else _scalar(value)
                }
        reach = None
        if policy:
            reach_resp = api_get(f"/api/v1/agents/{row['id']}/action-tools")
            if reach_resp.status_code == 200:
                reach = reach_resp.json().get("tools", [])
        before = row.get("action_policy") or {}
        resp = api_put(f"/api/v1/agents/{row['id']}", json={"action_policy": policy})
        if resp.status_code != 200:
            _fail(resp)
        row = resp.json()
        if reach is not None:
            now = [t for t in reach if not before or t["tool_id"] in before]
            lost = [
                "".join(ch for ch in str(t.get("name") or t["tool_id"]) if ch.isprintable())
                for t in now
                if t["tool_id"] not in policy and not t.get("mutating")
            ]
            if lost:
                shown = ", ".join(lost[:5]) + (f" and {len(lost) - 5} more" if len(lost) > 5 else "")
                typer.echo(
                    f"Saved. The agent's connection tools are now limited to {len(policy)} in chats, schedules "
                    f"and report actions. It no longer reaches {len(lost)} tool(s) that read data: {shown}."
                )
    current = row.get("action_policy") or {}
    if not current:
        typer.echo(f"{slug}: no action policy; the agent cannot run in action mode.")
        return
    for tool_id, constraints in sorted(current.items()):
        typer.echo(f"  {tool_id}")
        for arg, rule in sorted(constraints.items()):
            if "fixed" in rule:
                typer.echo(f"    {arg} = {rule['fixed']}")
            else:
                typer.echo(f"    {arg} in {', '.join(str(v) for v in rule['allowed'])}")


@scope_app.command("set")
def scope_set(
    slug: str = typer.Argument(..., help="Agent slug"),
    plugin: list[str] = typer.Option([], "--plugin", help="Plugin id to grant (repeatable)"),
    table: list[str] = typer.Option([], "--table", help="Table id to grant (repeatable)"),
    data_package: list[str] = typer.Option(
        [],
        "--data-package",
        help="Data package id to grant (repeatable); also grants the tables in it",
    ),
    collection: list[str] = typer.Option([], "--collection", help="File collection id to grant (repeatable)"),
    connection: list[str] = typer.Option([], "--connection", help="Connection id to grant (repeatable)"),
    memory_domain: list[str] = typer.Option([], "--memory-domain", help="Memory domain id to grant (repeatable)"),
    slack_channel: list[str] = typer.Option(
        [],
        "--slack-channel",
        help="Slack channel id whose @mentions route to this agent (repeatable; "
        "one agent per channel — the server 409s on a channel bound elsewhere)",
    ),
    as_json: bool = typer.Option(False, "--json"),
):
    """Replace an agent's resource scope grants.

    Every item passed here is a `(item_type, item_id)` pair PUT in a single
    call — the server replaces the full grant set, it does not merge. At
    least one of the repeatable options is required.

    Needs an interactive (web) sign-in; the server refuses personal access tokens.
    """
    items: list[dict] = []
    items += [{"item_type": "plugin", "item_id": v} for v in plugin]
    items += [{"item_type": "table", "item_id": v} for v in table]
    items += [{"item_type": "data_package", "item_id": v} for v in data_package]
    items += [{"item_type": "collection", "item_id": v} for v in collection]
    items += [{"item_type": "connection", "item_id": v} for v in connection]
    items += [{"item_type": "memory_domain", "item_id": v} for v in memory_domain]
    items += [{"item_type": "slack_channel", "item_id": v} for v in slack_channel]
    if not items:
        typer.echo(
            "Error: at least one of --plugin/--table/--data-package/--collection/--connection/"
            "--memory-domain/--slack-channel is required.",
            err=True,
        )
        raise typer.Exit(2)

    row = _resolve_agent(slug)
    # Replace-not-merge has a sharper edge for slack_channel items than for
    # plugins/tables: dropping one silently unbinds a live Slack integration
    # (mentions revert to the generic agent-less profile with no error). Warn
    # when this PUT would do that; still proceed — the contract is replace.
    kept = set(slack_channel)
    # Purely advisory — a proxy 502/HTML body or transient 500 here must not
    # abort the PUT the user actually asked for.
    try:
        detail = api_get(f"/api/v1/agents/{row['id']}").json()
    except Exception:
        detail = None
    if isinstance(detail, dict):
        dropped = [
            i["item_id"]
            for i in detail.get("scope", [])
            if i.get("item_type") == "slack_channel" and i["item_id"] not in kept
        ]
        if dropped:
            typer.echo(
                f"Warning: this replaces the FULL scope set and will UNBIND Slack channel(s) "
                f"{', '.join(dropped)} — mentions there revert to the generic profile. "
                f"Re-include --slack-channel <id> to keep a binding.",
                err=True,
            )
    resp = api_put(f"/api/v1/agents/{row['id']}/scope", json={"items": items})
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    typer.echo(f"Scope set for agent {slug}: {len(body.get('items', []))} item(s)")


@agent_app.command("token", rich_help_panel=_SECTION_ACCESS)
def create_token(
    slug: str = typer.Argument(..., help="Agent slug"),
    name: str = typer.Option(..., "--name", help="Human label for the token"),
    expires_days: int = typer.Option(
        _DEFAULT_TOKEN_EXPIRES_DAYS,
        "--expires-days",
        help=f"Lifetime in days (default {_DEFAULT_TOKEN_EXPIRES_DAYS}); 0 = never expires",
    ),
    raw: bool = typer.Option(
        False,
        "--raw",
        help="Print only the raw secret to stdout (for CI/scripts) — mirrors `agnes auth token create --raw`",
    ),
):
    """Create a personal access token for an agent.

    Requires all four scope modes (plugins/connections/tables/memory) to be
    `selected` — the server 403s with `agent_not_selected_mode` for an
    `all`-mode agent (including the default agent). Run `agnes agent scope
    set` first.

    Needs an interactive (web) sign-in; the server refuses personal access tokens.
    """
    row = _resolve_agent(slug)
    payload = {"name": name, "expires_in_days": None if expires_days == 0 else expires_days}
    resp = api_post(f"/api/v1/agents/{row['id']}/tokens", json=payload)
    if resp.status_code != 200:
        _fail(resp)
    data = resp.json()
    if raw:
        typer.echo(
            "Agent personal access token created — this is shown ONCE and cannot be retrieved again.",
            err=True,
        )
        typer.echo(data["token"])
        return
    typer.echo("Agent personal access token created — this is shown ONCE and cannot be retrieved again:")
    typer.echo("")
    typer.echo(f"    {data['token']}")
    typer.echo("")
    typer.echo(f"id:      {data['id']}")
    typer.echo(f"name:    {data['name']}")
    typer.echo(f"agent:   {slug}")
    typer.echo(f"expires: {data.get('expires_at') or 'never'}")


@agent_app.command("tools", rich_help_panel=_SECTION_ACCESS)
def agent_tools(
    slug: str = typer.Argument(..., help="Agent slug"),
    surface: str = typer.Option("interactive", "--surface", help="interactive or api"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Show which passthrough tools an agent has for you, and why any is missing.

    Maps to `GET /api/v1/agents/{slug}/tools`. Reasons are fixed codes; a tool
    you cannot be told about is counted, not named. `failed` means the check
    could not run, which is not the same as having no tools.
    """
    if surface not in ("interactive", "api"):
        typer.echo("--surface must be interactive or api", err=True)
        raise typer.Exit(2)
    resp = api_get(f"/api/v1/agents/{_segment(slug, 'agent reference')}/tools", params={"surface": surface})
    if resp.status_code != 200:
        _fail(resp)
    render_toolset(resp.json(), as_json=as_json)


@agent_app.command("usage", rich_help_panel=_SECTION_RUNS)
def agent_usage(
    slug: str = typer.Argument(..., help="Agent slug"),
    period: str | None = typer.Option(None, "--period", help="Month to report, YYYY-MM (default: current UTC month)"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Show one agent's monthly token usage against its budget.

    Maps to `GET /api/v1/agents/{slug}/usage` — callable with either an
    interactive session token or an agent PAT scoped to this agent (same
    auth as `agnes agent ask`).
    """
    params: dict = {}
    if period is not None:
        params["period"] = period
    resp = api_get(f"/api/v1/agents/{_segment(slug, 'agent reference')}/usage", params=params)
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    typer.echo(f"period:              {body.get('period')}")
    typer.echo(f"agent:               {body.get('agent_slug')}")
    typer.echo(f"input_tokens:        {body.get('input_tokens')}")
    typer.echo(f"output_tokens:       {body.get('output_tokens')}")
    typer.echo(f"cache_read_tokens:   {body.get('cache_read_tokens')}")
    typer.echo(f"cache_creation_tokens: {body.get('cache_creation_tokens')}")
    typer.echo(f"total_tokens:        {body.get('total_tokens')}")
    budget_limit = body.get("budget_limit")
    budget_remaining = body.get("budget_remaining")
    typer.echo(f"budget_limit:        {budget_limit if budget_limit is not None else '(unbounded)'}")
    typer.echo(f"budget_remaining:    {budget_remaining if budget_remaining is not None else '(unbounded)'}")

    # Per-caller breakdown (C2.4) — owner/admin only; a plain runnable
    # grantee gets `by_caller: null` and this section is simply omitted.
    by_caller = body.get("by_caller")
    if by_caller:
        typer.echo("")
        typer.echo("by_caller:")
        for row in by_caller:
            caller = row.get("caller_user_id") or "(unattributed)"
            typer.echo(f"  {caller}: {row.get('total_tokens')} tokens")


def _fmt_cost(value) -> str:
    return f"${float(value):.4f}" if value is not None else "-"


def _fmt_run_cost(row: dict) -> str:
    if row.get("cost_complete") is not None or row.get("cost_accounting") is not None:
        return format_chat_cost(row)
    return _fmt_cost(row.get("cost_usd"))


def _fmt_duration(ms) -> str:
    if ms is None:
        return "-"
    seconds = int(ms) / 1000
    return f"{seconds:.0f}s" if seconds < 60 else f"{int(seconds // 60)}m {int(seconds % 60):02d}s"


def _fmt_end_reason(body: dict) -> str:
    detail = body.get("end_detail") or {}
    parts = []
    if detail.get("stop_reason"):
        parts.append(f"stop {detail['stop_reason']}")
    if detail.get("num_turns") is not None:
        parts.append(f"{detail['num_turns']} turns")
    return f"{body['end_reason']} ({', '.join(parts)})" if parts else str(body["end_reason"])


def _fmt_compactions(body: dict) -> str:
    count = body.get("compactions")
    if count is None:
        return "unknown"
    if (body.get("end_detail") or {}).get("compactions_complete") is False and body.get("end_reason"):
        return f"at least {count}"
    return str(count)


def _review_tag(review: dict) -> str:
    status = str(review.get("status"))
    verdicts = review.get("verdicts") or []
    if review.get("revised"):
        if status != "reviewed":
            return f"revised, review {status}"
        return "revised, flagged again" if verdicts[1:2] == ["revise"] else "revised"
    if verdicts[:1] == ["revise"]:
        return "sent back"
    return "approved" if status == "reviewed" else status


def _fmt_review(review: dict) -> str:
    verdicts = " then ".join(review.get("verdicts") or []) or "no verdict"
    return (
        f"{_review_tag(review)} ({verdicts}) by {review.get('reviewer') or 'an unknown model'}, "
        f"{_fmt_cost(review.get('cost_usd'))}, {_fmt_duration(review.get('duration_ms'))}"
    )


def _print_run_row(row: dict) -> None:
    """One run as a single scannable line, attention first.

    The marker leads because it is the reason to look: `?` asked you
    something, `!` failed and nobody has acknowledged it, `~` succeeded but
    auto-denied a tool call nobody was there to approve.
    """
    marker = " "
    if row.get("needs_attention"):
        status = row.get("status")
        marker = "?" if status == "needs_input" else ("~" if status == "needs_attention" else "!")
    trigger = row.get("trigger_kind") or "-"
    ref = row.get("trigger_ref")
    trigger = f"{trigger}:{ref}" if ref else trigger
    started = (row.get("started_at") or "")[:19].replace("T", " ")
    typer.echo(
        f"{marker} {started:<19}  {row.get('status', ''):<12} {trigger:<28} "
        f"{_fmt_duration(row.get('duration_ms')):>8} {_fmt_run_cost(row):>10}  "
        f"{_run_row_text(row)}"
    )
    link = conversation_link(row.get("url"), row.get("session_id"))
    if link:
        typer.echo(f"  {link}")


def _run_row_text(row: dict) -> str:
    """The row's text column. A `needs_attention` run has an answer AND a
    reason it was flagged; the reason (which names the denied tool) leads,
    since it is why the `~` row is worth looking at."""
    if row.get("content_withheld"):
        return "(started by someone else — content withheld)"
    summary = row.get("summary") or ""
    reason = row.get("attention_reason") or ""
    review = f"[review: {_review_tag(row['review'])}] " if row.get("review") else ""
    if row.get("status") == "needs_attention" and reason:
        return review + (f"{reason} — {summary}" if summary else reason)
    return review + (summary or reason)


@agent_app.command("runs", rich_help_panel=_SECTION_RUNS)
def agent_runs(
    slug: str = typer.Argument("", help="Agent slug or id (omit with --attention to span every agent)"),
    attention: bool = typer.Option(False, "--attention", help="Only runs waiting on you, across every agent you own"),
    status: str | None = typer.Option(None, "--status", help="Filter by run status"),
    trigger: str | None = typer.Option(None, "--trigger", help="Filter by trigger kind"),
    limit: int = typer.Option(20, "--limit", help="Max runs to show"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Show what an agent has been doing — every run, newest first.

    `--attention` answers the different question "which of my agents need
    me", so it spans every agent you own and takes no slug.

    Maps to `GET /api/v1/agents/{slug}/runs`, or
    `GET /api/v1/agent-runs/attention` with `--attention`.
    """
    if attention:
        resp = api_get("/api/v1/agent-runs/attention", params={"limit": limit})
    else:
        if not slug:
            typer.echo("A slug is required unless you pass --attention.", err=True)
            typer.echo("Try: agnes agent runs <slug>   |   agnes agent runs --attention", err=True)
            raise typer.Exit(2)
        params: dict = {"limit": limit}
        if status:
            params["status"] = status
        if trigger:
            params["trigger_kind"] = trigger
        resp = api_get(f"/api/v1/agents/{_resolve_runtime_ref(slug)}/runs", params=params)
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    rows = body.get("data") or []
    # Origin label, per the command-UX standard: every read surface says
    # where its results came from. Runs only ever exist server-side (the
    # record is written by the server's own dispatch and worker paths and is
    # never synced to a laptop), so there is no local/server fork to choose
    # — but silence would leave the reader to assume, which is the thing the
    # standard exists to prevent. stderr, so `--json` stays pipeable.
    from cli.query_hints import scope_line

    typer.echo(scope_line("server — run history is server-side only"), err=True)
    if not rows:
        if attention:
            typer.echo("Nothing is waiting on you.")
        else:
            typer.echo("No runs yet.")
            typer.echo(f"Try: agnes agent ask {slug} '<prompt>'   |   agnes agent schedule list {slug}")
        return
    if attention:
        # `count` is SCHEDULES with something waiting (distinct causes), the
        # badge's number; the rows below are every run behind them.
        typer.echo(f"{body.get('count', len(rows))} schedule(s) need you — {len(rows)} run(s):")
    for row in rows:
        _print_run_row(row)
    if body.get("has_more"):
        typer.echo("")
        typer.echo("(more — raise --limit to see further back)")


class _RunGroup(TyperGroup):
    """Route a bare ``agnes agent run <slug> <run_id>`` to ``run show``.

    ``agnes agent run`` shipped as a single command (show one run) before it
    grew ``outcome``; Click cannot resolve a group that has both a positional
    callback and named subcommands, so — the same trick as
    ``cli/commands/chat.py::_FilesGroup`` — an unrecognized first token is
    treated as a slug for ``show``. An agent literally named ``show`` or
    ``outcome`` is still reachable as ``agnes agent run show <slug> …``.
    """

    def parse_args(self, ctx: typer.Context, args: list[str]) -> list[str]:
        if args and args[0] not in self.commands and not args[0].startswith("-"):
            args = ["show", *args]
        return super().parse_args(ctx, args)


run_app = typer.Typer(cls=_RunGroup, help="Show one agent run, or report what became of its work.")
agent_app.add_typer(run_app, name="run", rich_help_panel=_SECTION_RUNS)

# Mirrors `app/api/agent_runtime.py::RUN_OUTCOME_KINDS` (pinned by
# tests/test_cli_agent_run_outcome.py) — the CLI has no import-time
# dependency on the FastAPI router.
_RUN_OUTCOME_KINDS = ("pr_merged", "pr_closed", "reverted", "reopened", "custom")
_RUN_OUTCOME_RESULTS = ("success", "failure")


@run_app.command("show")
def agent_run_show(
    slug: str = typer.Argument(..., help="Agent slug or id"),
    run_id: str = typer.Argument(..., help="Run id (from `agnes agent runs`)"),
    as_json: bool = typer.Option(False, "--json"),
    transcript: bool = typer.Option(
        False, "--transcript", help="Show what the run said and did: messages, tool results and purchases"
    ),
):
    """Show one run in full, including the prompt it was given.

    Maps to `GET /api/v1/agents/{slug}/runs/{run_id}`; with `--transcript`,
    to `GET /api/v1/agents/{slug}/runs/{run_id}/transcript` only.
    """
    if transcript:
        _show_run_transcript(slug, run_id, as_json)
        return
    resp = api_get(f"/api/v1/agents/{_resolve_runtime_ref(slug)}/runs/{_segment(run_id, 'run id')}")
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    from cli.query_hints import scope_line

    typer.echo(scope_line("server — run history is server-side only"), err=True)
    typer.echo(f"id:          {body.get('id')}")
    typer.echo(f"status:      {body.get('status')}")
    typer.echo(
        f"trigger:     {body.get('trigger_kind')}{' ' + (body.get('trigger_ref') or '') if body.get('trigger_ref') else ''}"
    )
    typer.echo(f"started:     {body.get('started_at')}")
    typer.echo(f"finished:    {body.get('finished_at') or '(still running)'}")
    typer.echo(f"took:        {_fmt_duration(body.get('duration_ms'))}")
    if body.get("end_reason"):
        typer.echo(f"ended:       {_fmt_end_reason(body)}")
    typer.echo(f"compactions: {_fmt_compactions(body)}")
    if body.get("content_withheld"):
        typer.echo("cost:        withheld")
        typer.echo("tokens:      withheld")
        typer.echo("content:     withheld — someone else started this run")
    else:
        typer.echo(f"cost:        {_fmt_run_cost(body)}")
        usage = body.get("usage") or {}
        typer.echo(
            "tokens:      in "
            f"{usage.get('input') or 0}, out {usage.get('output') or 0}, "
            f"cache read {usage.get('cache_read') or 0}, cache write {usage.get('cache_creation') or 0}"
        )
    if body.get("review"):
        typer.echo(f"review:      {_fmt_review(body['review'])}")
    if body.get("session_id"):
        typer.echo(f"session:     {body.get('session_id')}")
    if body.get("attention_reason"):
        typer.echo("")
        label = "it asked" if body.get("status") == "needs_input" else "flagged"
        typer.echo(f"{label}:    {body.get('attention_reason')}")
    if body.get("error_code"):
        typer.echo("")
        typer.echo(f"error:       {body.get('error_code')}: {body.get('error_message') or ''}")
    if body.get("summary"):
        typer.echo("")
        typer.echo(f"summary:     {body.get('summary')}")
    if body.get("prompt"):
        typer.echo("")
        typer.echo("prompt:")
        typer.echo(f"  {body.get('prompt')}")


_TRANSCRIPT_FORBIDDEN_MESSAGE = (
    "Only the agent owner (for runs under the owner's own permissions), the person who started the run, "
    "or an Admin can read its transcript."
)
_TRANSCRIPT_PAGE_SIZE = 200


def _fetch_run_transcript(slug: str, run_id: str) -> dict:
    url = f"/api/v1/agents/{_resolve_runtime_ref(slug)}/runs/{_segment(run_id, 'run id')}/transcript"
    pages: list[dict] = []
    cursor: str | None = None
    while True:
        params: dict[str, str | int] = {"limit": _TRANSCRIPT_PAGE_SIZE}
        if cursor:
            params["cursor"] = cursor
        resp = api_get(url, params=params)
        if resp.status_code == 403 and _error_code(resp) == "run_transcript_forbidden":
            typer.echo(f"Error: {_TRANSCRIPT_FORBIDDEN_MESSAGE}", err=True)
            raise typer.Exit(1)
        if resp.status_code != 200:
            _fail(resp)
        page = resp.json()
        pages.append(page)
        cursor = page.get("next_cursor")
        if not cursor:
            break
    merged = {k: v for k, v in pages[0].items() if k != "next_cursor"}
    merged["messages"] = [m for page in pages for m in page.get("messages") or []]
    merged["messages_truncated"] = any(page.get("messages_truncated") for page in pages)
    return merged


def _error_code(resp) -> str | None:
    try:
        detail = resp.json().get("detail")
    except Exception:
        return None
    return detail.get("code") if isinstance(detail, dict) else None


def _truncation_note(part: dict, flag: str, chars: str) -> str:
    return f"… truncated ({part.get(chars)} chars)" if part.get(flag) else ""


def _render_tool_part(part: dict) -> list[str]:
    from cli.commands.chat import _tool_label

    tool = str(part.get("tool") or "tool")
    args = part.get("args")
    if "result" not in part:
        outcome = "no result"
    else:
        outcome = "error" if part.get("is_error") else "ok"
    lines = [f"tool: {_tool_label(tool, args if isinstance(args, dict) else {})} ({tool}) [{outcome}]"]
    lines.append("  args: " + (args if isinstance(args, str) else json.dumps(args, ensure_ascii=False)))
    note = _truncation_note(part, "args_truncated", "args_original_chars")
    if note:
        lines.append(f"  {note}")
    if "result" in part:
        result = part.get("result")
        lines.append("  result: " + (result if isinstance(result, str) else json.dumps(result, ensure_ascii=False)))
        note = _truncation_note(part, "result_truncated", "original_chars")
        if note:
            lines.append(f"  {note}")
    return lines


def _render_run_transcript(body: dict) -> None:
    typer.echo(f"run:      {body.get('run_id')}")
    typer.echo(f"status:   {body.get('status')}{'' if body.get('complete') else ' (still running)'}")
    if body.get("session_id"):
        typer.echo(f"session:  {body.get('session_id')}")
    if body.get("scope") != "turn" or body.get("history") != "exact":
        typer.echo(f"scope: {body.get('scope')}, history: {body.get('history')}")
    for message in body.get("messages") or []:
        who = "You" if message.get("role") == "user" else "Agent"
        typer.echo("")
        typer.echo(f"## {who} · {message.get('created_at') or ''}")
        for part in message.get("parts") or []:
            if part.get("type") == "tool":
                for line in _render_tool_part(part):
                    typer.echo(line)
            else:
                typer.echo(part.get("text") or "")
                note = _truncation_note(part, "truncated", "original_chars")
                if note:
                    typer.echo(note)
        if message.get("parts_omitted"):
            typer.echo(f"… {message['parts_omitted']} more parts not shown")
    if body.get("messages_truncated"):
        typer.echo("")
        typer.echo("… some messages were shortened to fit a page")
    purchases = body.get("purchases") or []
    if purchases:
        typer.echo("")
        typer.echo("purchases:")
        for p in purchases:
            typer.echo(
                f"  {p.get('id')}  {p.get('state')}  ${p.get('amount_usd')}  {p.get('merchant_origin') or '-'}  "
                f"{p.get('reserved_at') or '-'}  {p.get('resolved_at') or '-'}  {p.get('refusal') or ''}".rstrip()
            )
        if body.get("purchases_truncated"):
            typer.echo("  … more purchases not shown")
    if body.get("unattributed_purchases"):
        typer.echo(f"unattributed purchases: {body.get('unattributed_purchases')}")


def _show_run_transcript(slug: str, run_id: str, as_json: bool) -> None:
    body = _fetch_run_transcript(slug, run_id)
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    from cli.query_hints import scope_line

    typer.echo(scope_line("server — run history is server-side only"), err=True)
    _render_run_transcript(body)


@run_app.command("outcome")
def agent_run_outcome(
    slug: str = typer.Argument(..., help="Agent slug"),
    run_id: str = typer.Argument(..., help="Run id (from `agnes agent runs`)"),
    result: str = typer.Option(..., "--result", help="success | failure"),
    kind: str = typer.Option(..., "--kind", help=" | ".join(_RUN_OUTCOME_KINDS)),
    url: Optional[str] = typer.Option(None, "--url", help="http(s) reference, e.g. the pull request URL"),
    note: Optional[str] = typer.Option(None, "--note", help="Short explanation (at most 2000 characters)"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Report what became of a run's work — its PR merged, closed, reverted.

    Filed as feedback on the run's last turn (session analysis ranks it right
    after a person's own thumbs-up/down) and merged into the run's outcome.
    Owner only; reporting the same --kind again updates it.

    Maps to `POST /api/v1/agents/{slug}/runs/{run_id}/outcome`.
    """
    if result not in _RUN_OUTCOME_RESULTS:
        typer.echo(f"--result must be one of: {', '.join(_RUN_OUTCOME_RESULTS)}", err=True)
        raise typer.Exit(2)
    if kind not in _RUN_OUTCOME_KINDS:
        typer.echo(f"--kind must be one of: {', '.join(_RUN_OUTCOME_KINDS)}", err=True)
        raise typer.Exit(2)
    payload: dict = {"result": result, "kind": kind}
    if url:
        payload["url"] = url
    if note:
        payload["note"] = note
    resp = api_post(
        f"/api/v1/agents/{_segment(slug, 'agent reference')}/runs/{_segment(run_id, 'run id')}/outcome", json=payload
    )
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    ext = (body.get("outcome") or {}).get("external_outcome") or {}
    typer.echo(
        f"Recorded {ext.get('kind', kind)} ({ext.get('result', result)}) for run {body.get('id', run_id)}"
        + (f" on turn {body['turn_id']}" if body.get("turn_id") else "")
        + "."
    )


_CANCEL_STATE_LINES = {
    "stopped": "Stopped run {run_id}: it had not started, and nothing was sent to the agent.",
    "requested": (
        "Stop requested for run {run_id}. It was already running, so it counts as stopped only once the "
        "stop is confirmed; check with `agnes agent run show`."
    ),
    "already_cancelled": "Run {run_id} was already stopped.",
}


def _payment_line(name: str, bucket: dict) -> str:
    amount = f" (${bucket['amount_usd']})" if bucket.get("amount_usd") is not None else ""
    return f"  {name}: {bucket.get('count', 0)}{amount}"


@run_app.command("cancel")
def agent_run_cancel(
    run_id: str = typer.Argument(..., help="Run id (from `agnes agent runs`)"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Request a stop of an agent run.

    Allowed for the person who started the run, the agent's owner for runs
    under the owner's own permissions, and an Admin. A run that was already
    running is reported stopped only once the stop is confirmed; until then
    it stays requested, and further purchases by it are refused at once.

    Maps to `POST /api/v1/agent-runs/{run_id}/cancel`.
    """
    resp = api_post(f"/api/v1/agent-runs/{_segment(run_id, 'run id')}/cancel")
    if resp.status_code not in (200, 202):
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    typer.echo(
        _CANCEL_STATE_LINES.get(body.get("state", ""), "Run {run_id}: {state}").format(
            run_id=run_id, state=body.get("state")
        )
    )
    payments = body.get("payments") or {}
    if any((payments.get(k) or {}).get("count") for k in ("paid", "remaining_exposure", "reserved")) or payments.get(
        "refused"
    ):
        typer.echo("Purchases by this run:")
        typer.echo(_payment_line("paid", payments.get("paid") or {}))
        typer.echo(_payment_line("signed, not yet settled", payments.get("remaining_exposure") or {}))
        typer.echo(_payment_line("reserved", payments.get("reserved") or {}))
        typer.echo(f"  refused: {payments.get('refused', 0)}")


def _render_ask_answer(body: dict, as_json: bool) -> None:
    session_id = body.get("session_id")
    if as_json:
        files = session_files(session_id, api_get) if session_id else []
        typer.echo(json.dumps({**body, "files": files} if files else body, indent=2))
        return
    _print_toolset_warning(body, err=True)
    typer.echo(body.get("answer") or "(no answer)")
    announce_session(session_id, api_get)


def _render_job_result(job: dict, as_json: bool) -> None:
    result = job.get("result") if isinstance(job.get("result"), dict) else {}
    session_id = job.get("session_id") or result.get("session_id")
    if job.get("status") == "failed":
        if as_json:
            typer.echo(json.dumps(job, indent=2))
            raise typer.Exit(1)
        err = job.get("error")
        if isinstance(err, dict):
            typer.echo(f"Job failed: {err.get('code', 'error')}: {err.get('message', '')}", err=True)
        else:
            typer.echo(f"Job failed: {err}", err=True)
        announce_session(session_id, api_get)
        raise typer.Exit(1)
    if as_json:
        files = session_files(session_id, api_get) if session_id else []
        typer.echo(json.dumps({**job, "files": files} if files else job, indent=2))
        return
    _print_toolset_warning(result or {}, err=True)
    typer.echo(result.get("answer") or "(no answer)")
    announce_session(session_id, api_get)


def _announce_failed_ask(resp) -> None:
    try:
        body = resp.json()
    except Exception:
        return
    if not isinstance(body, dict) or not body.get("session_id"):
        return
    announce_session(body["session_id"], api_get)
    raw_answer = body.get("raw_answer")
    if isinstance(raw_answer, str) and raw_answer:
        typer.echo("raw answer (not validated):", err=True)
        typer.echo(raw_answer, err=True)


def _skip_maintenance_wait(_client) -> None:
    return None


def _poll_job(job_id: str, timeout_s: float, *, budget_s: int | None = None) -> dict:
    """Poll `GET /api/v1/jobs/{job_id}` until it reaches a terminal status or
    `timeout_s` elapses.

    Bounded two ways: primarily by a wall-clock deadline (`time.monotonic()
    at entry + timeout_s`) so the budget the caller passed in is what
    actually gets spent, and secondarily by attempt count (`timeout_s //
    _POLL_INTERVAL_S`, floor 1) so a mocked/no-op `time.sleep` in tests (or a
    genuinely instant server) can't turn this into an unbounded hot loop —
    attempts still happen within the deadline, they just can't out-count it.
    """
    deadline = time.monotonic() + timeout_s
    max_attempts = max(1, int(timeout_s // _POLL_INTERVAL_S) + 1)
    job: dict = {}
    last_error: str | None = None
    for attempt in range(max_attempts):
        get_timeout = max(1.0, min(30.0, deadline - time.monotonic()))
        try:
            resp = api_get(
                f"/api/v1/jobs/{_segment(job_id, 'job id')}", timeout=get_timeout, on_client=_skip_maintenance_wait
            )
        except AgnesTransportError as exc:
            resp = None
            last_error = str(exc)
        except KeyboardInterrupt as err:
            typer.echo(
                f"Stopped waiting for job {job_id}. The run keeps going server-side and is not cancelled. "
                f"Check it later with: agnes agent job {job_id} --wait",
                err=True,
            )
            raise typer.Exit(130) from err
        if resp is not None:
            if resp.status_code != 200:
                _fail(resp)
            job = resp.json()
            last_error = None
        if job.get("status") in _TERMINAL_JOB_STATUSES:
            return job
        if time.monotonic() >= deadline:
            break
        if attempt < max_attempts - 1:
            try:
                time.sleep(_POLL_INTERVAL_S)
            except KeyboardInterrupt as err:
                typer.echo(
                    f"Stopped waiting for job {job_id}. The run keeps going server-side and is not cancelled. "
                    f"Check it later with: agnes agent job {job_id} --wait",
                    err=True,
                )
                raise typer.Exit(130) from err
    if last_error:
        typer.echo(f"The last status check failed: {last_error}", err=True)
    waited = (
        f"Timed out after {timeout_s:.0f}s" if budget_s is None else f"Wait budget exhausted (--timeout={budget_s}s)"
    )
    typer.echo(
        f"{waited} waiting for job {job_id} "
        f"(status={job.get('status')}). The run keeps going server-side — "
        f"it is not cancelled by this timeout. Check it later with: agnes agent job {job_id} --wait",
        err=True,
    )
    raise typer.Exit(1)


_LONE_SLUG = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]*")


@agent_app.command("ask", rich_help_panel=_SECTION_RUNS)
def ask(
    ctx: typer.Context,
    slug: str = typer.Argument(
        ...,
        help="Agent slug, or the id of an agent shared with you; give only the prompt to ask your Chief of Staff",
        metavar="[SLUG]",
    ),
    prompt: str | None = typer.Argument(None, help="Prompt to send", show_default=False, metavar="PROMPT"),
    background: bool = typer.Option(
        False, "--background", help="Start the run, print its job and run ids and exit without waiting"
    ),
    idempotency_key: str | None = typer.Option(
        None,
        "--idempotency-key",
        help="Reuse the key a previous attempt printed to retry without starting another run "
        "(send the same prompt and timeout)",
    ),
    timeout: int | None = typer.Option(
        None,
        "--timeout",
        help=(
            f"Max seconds for the synchronous wait (default {_DEFAULT_ASK_TIMEOUT_S}, "
            f"capped at {_MAX_ASK_TIMEOUT_S} for the sync leg — background job polling "
            "continues for the full --timeout value)"
        ),
    ),
    as_json: bool = typer.Option(False, "--json"),
):
    """Ask an agent one question and print its answer.

    One-shot request/response over an agent (`POST /responses`). With only
    a prompt (`agnes ask "<question>"`) it asks your Chief of Staff, the
    personal agent bound to you, which answers with your own context,
    connections and memory.

    A `200` is the answer, ready now. A `202` means the sync wait outran
    the timeout (or the server degraded immediately) — this command polls
    `GET /api/v1/jobs/{id}` for the *remainder* of the `--timeout` budget
    (the sync POST above may itself have consumed a chunk of it), so the
    total wall-clock time this command can spend stays bounded by
    `--timeout` instead of doubling to (sync wait) + (full poll budget).
    The underlying run is never cancelled by a client-side timeout; only
    the CLI's own wait is bounded.
    """
    start = time.monotonic()
    total_timeout = _DEFAULT_ASK_TIMEOUT_S if timeout is None else max(1, timeout)
    server_timeout = min(total_timeout, _MAX_ASK_TIMEOUT_S)
    if prompt is None and ctx.parent is not None and ctx.parent.info_name == "agent" and _LONE_SLUG.fullmatch(slug):
        typer.echo(
            f'Error: give a prompt: agnes agent ask {shlex.quote(slug)} "<prompt>". '
            'To ask your Chief of Staff, use agnes ask "<question>".',
            err=True,
        )
        raise typer.Exit(2)
    if prompt is None:
        from cli.lib.chief_of_staff import chief_of_staff_slug

        prompt, slug, retry_cmd = slug, chief_of_staff_slug(), "agnes ask"
    else:
        retry_cmd = f"agnes agent ask {shlex.quote(slug)}"
    target = _resolve_runtime_ref(slug)
    key = idempotency_key or str(uuid.uuid4())
    payload: dict = {"input": prompt, "timeout_s": server_timeout}
    if background:
        payload["background"] = True
    retry = f"{retry_cmd} <the same message> --idempotency-key {key}"
    if timeout is not None:
        retry += f" --timeout {timeout}"
    if background:
        retry += " --background"
    typer.echo(f"idempotency key: {key}. If the connection drops, rerun with the same message: {retry}", err=True)
    resp = api_post(
        f"/api/v1/agents/{target}/responses",
        json=payload,
        headers={"Idempotency-Key": key},
        timeout=server_timeout + _HTTP_TIMEOUT_MARGIN_S,
    )
    if resp.status_code == 200:
        _render_ask_answer(resp.json(), as_json)
        return
    if resp.status_code == 202:
        accepted = resp.json()
        job_id = accepted["job_id"]
        run_id = accepted.get("run_id")
        typer.echo(f"job id: {job_id}" + (f"  run id: {run_id}" if run_id else ""), err=True)
        if background:
            if as_json:
                typer.echo(json.dumps({"job_id": job_id, "run_id": run_id, "idempotency_key": key}, indent=2))
            else:
                typer.echo(f"Started. Check it with: agnes agent job {job_id} --wait")
            return
        remaining = max(1, total_timeout - int(time.monotonic() - start))
        job = _poll_job(job_id, remaining, budget_s=total_timeout)
        _render_job_result(job, as_json)
        return
    _announce_failed_ask(resp)
    _fail(resp, agent_not_found_hint=True)


@agent_app.command("job", rich_help_panel=_SECTION_RUNS)
def agent_job(
    job_id: str = typer.Argument(..., help="Job id (printed by `agnes agent ask`)"),
    wait: bool = typer.Option(False, "--wait", help="Poll until the job finishes"),
    timeout: int = typer.Option(
        _DEFAULT_ASK_TIMEOUT_S, "--timeout", help="With --wait, seconds to wait; the run itself is never cancelled"
    ),
    as_json: bool = typer.Option(False, "--json"),
):
    """Show the status and answer of a background run.

    Fetch a background run's status and answer (`GET /api/v1/jobs/{id}`).

    Without `--wait` it reads the job once. A `--wait` timeout stops this
    command waiting; the run keeps going on the server.
    """
    if wait:
        job = _poll_job(job_id, max(1, timeout))
    else:
        resp = api_get(f"/api/v1/jobs/{_segment(job_id, 'job id')}")
        if resp.status_code != 200:
            _fail(resp)
        job = resp.json()
    if job.get("status") in _TERMINAL_JOB_STATUSES:
        _render_job_result(job, as_json)
        return
    if as_json:
        typer.echo(json.dumps(job, indent=2))
        return
    typer.echo(f"job {job_id}: {job.get('status')}. Wait for it with: agnes agent job {job_id} --wait")
    announce_session(job.get("session_id"), api_get)


def _files_session_id(ref: str, job: bool) -> str:
    if not job:
        return _segment(ref, "session id")
    resp = api_get(f"/api/v1/jobs/{_segment(ref, 'job id')}")
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    holder = body.get("result") if isinstance(body.get("result"), dict) else body.get("error")
    session_id = body.get("session_id") or (holder.get("session_id") if isinstance(holder, dict) else None)
    if not session_id:
        typer.echo(
            f"Job {ref} has not started its session yet, so it has no files. "
            f"Retry in a few seconds, or wait for it with: agnes agent job {ref} --wait",
            err=True,
        )
        raise typer.Exit(1)
    return str(session_id)


def _fail_stream(exc: V2ClientError) -> None:
    from cli.auth_errors import AuthError

    if isinstance(exc, AuthError):
        typer.echo(str(exc), err=True)
    else:
        typer.echo(render_error(exc.status_code, exc.body, web_path="/agents"), err=True)
    raise typer.Exit(1)


@agent_app.command("files", rich_help_panel=_SECTION_RUNS)
def agent_files(
    ref: str = typer.Argument(..., help="Session id from `agnes agent ask` (or a job id with --job)"),
    job: bool = typer.Option(False, "--job", help="Treat REF as a background job id"),
    as_json: bool = typer.Option(False, "--json"),
):
    """List the files an agent run produced.

    List the files an agent run produced (`GET /api/v1/sessions/{id}/files`).

    A synchronous answer prints a session id; a background run prints a job id
    (use `--job`). Files written by an agent this run delegated to are listed
    too, marked with their own session id: fetch those with that id.
    """
    session_id = _files_session_id(ref, job)
    resp = api_get(f"/api/v1/sessions/{session_id}/files")
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    files = body.get("files", [])
    if as_json:
        typer.echo(json.dumps(files, indent=2))
        return
    if not files:
        typer.echo("No files produced yet.")
        return
    for entry in files:
        owner = f"  (session {entry['session_id']})" if entry.get("session_id") else ""
        typer.echo(f"{entry.get('size_bytes', 0):>10}  {entry.get('path')}{owner}")
    typer.echo(f"Fetch one with: agnes agent file {ref}{' --job' if job else ''} <path>")
    if any(entry.get("session_id") for entry in files):
        typer.echo("A file marked with a session id is fetched with that id: agnes agent file <session> <path>")


@agent_app.command("file", rich_help_panel=_SECTION_RUNS)
def agent_file(
    ref: str = typer.Argument(..., help="Session id from `agnes agent ask` (or a job id with --job)"),
    path: str = typer.Argument(..., help="File path from `agnes agent files`"),
    out: Path | None = typer.Option(
        None, "--out", help="Where to write the file (default: its name, here); `-` streams it to stdout"
    ),
    force: bool = typer.Option(False, "--force", help="Overwrite the destination file if it already exists"),
    link: bool = typer.Option(False, "--link", help="Print a signed link a browser can open instead of downloading"),
    job: bool = typer.Option(False, "--job", help="Treat REF as a background job id"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Download one file an agent run produced, or mint a shareable signed link.

    `--link` prints a short-lived URL that opens in a browser with no token
    (`POST /api/v1/sessions/{id}/files/link`). The download streams to disk and
    refuses to replace an existing file unless `--force` is given. `--out -`
    streams the bytes to stdout and prints the status line to stderr.
    """
    session_id = _files_session_id(ref, job)
    if link:
        resp = api_post(f"/api/v1/sessions/{session_id}/files/link", json={"path": path})
        if resp.status_code != 200:
            _fail(resp)
        body = resp.json()
        if as_json:
            typer.echo(json.dumps(body, indent=2))
        else:
            typer.echo(body["url"])
            typer.echo(f"expires: {body['expires_at']}", err=True)
        return
    download_path = f"/api/v1/sessions/{session_id}/files/download"
    if out is not None and str(out) == "-":
        try:
            written = api_get_stream(download_path, sys.stdout.buffer, path=path)  # type: ignore[arg-type]
            sys.stdout.buffer.flush()
        except V2ClientError as exc:
            _fail_stream(exc)
            return
        if as_json:
            typer.echo(json.dumps({"path": "-", "size_bytes": written}, indent=2), err=True)
        else:
            typer.echo(f"Wrote {written} bytes to stdout", err=True)
        return
    name = Path(path).name or "download"
    target = Path(out) if out is not None else Path(name)
    if target.is_dir():
        target = target / name
    refusal = f"{target} already exists; pass --force to overwrite it."
    if os.path.lexists(target) and not force:
        typer.echo(refusal, err=True)
        raise typer.Exit(1)
    try:
        written = api_get_stream(download_path, str(target), overwrite=force, path=path)
    except FileExistsError as err:
        typer.echo(refusal, err=True)
        raise typer.Exit(1) from err
    except V2ClientError as exc:
        _fail_stream(exc)
        return
    if as_json:
        typer.echo(json.dumps({"path": str(target), "size_bytes": written}, indent=2))
    else:
        typer.echo(f"Saved {written} bytes to {target}")


# ---------------------------------------------------------------------------
# webhooks — outbound job-completion notifications (V1b Task 6/8)
# ---------------------------------------------------------------------------


def _print_webhook(row: dict) -> None:
    typer.echo(f"id:                  {row.get('id')}")
    typer.echo(f"url:                 {row.get('url')}")
    typer.echo(f"events:              {', '.join(row.get('events') or [])}")
    typer.echo(f"active:              {row.get('active')}")
    typer.echo(f"consecutive_failures: {row.get('consecutive_failures')}")
    typer.echo(f"created_at:          {row.get('created_at')}")


@webhooks_app.command("list")
def webhooks_list(
    slug: str = typer.Argument(..., help="Agent slug"),
    as_json: bool = typer.Option(False, "--json"),
):
    """List an agent's outbound webhooks.

    List an agent's outbound webhook registrations. Never includes the
    signing secret — that is shown once, at `webhooks add` time only.

    Needs an interactive (web) sign-in; the server refuses personal access tokens.
    """
    resp = api_get(f"/api/v1/agents/{slug}/webhooks")
    if resp.status_code != 200:
        _fail(resp)
    rows = resp.json().get("data", [])
    if as_json:
        typer.echo(json.dumps(rows, indent=2))
        return
    typer.echo(f"Webhooks: {len(rows)}")
    if not rows:
        typer.echo(f"No webhooks yet. Register one with: agnes agent webhooks add {slug} --url <https-url>")
        return
    for i, row in enumerate(rows):
        if i:
            typer.echo("")
        _print_webhook(row)


@webhooks_app.command("add")
def webhooks_add(
    slug: str = typer.Argument(..., help="Agent slug"),
    url: str = typer.Option(..., "--url", help="HTTPS callback URL (must resolve to a public address)"),
    event: list[str] = typer.Option(
        [],
        "--event",
        help=f"Event to subscribe (repeatable); default: {_DEFAULT_WEBHOOK_EVENTS_LIST}",
    ),
    as_json: bool = typer.Option(False, "--json"),
):
    """Register an outbound webhook for job-completion notifications.

    The delivery payload is a small notification (`{event, job_id,
    agent_slug, status, ts}`), never the agent's answer — fetch the actual
    result afterward via `GET /api/v1/jobs/{id}`. The HMAC signing secret
    is printed exactly ONCE below and cannot be retrieved again; store it
    to verify the `x-agnes-signature` header on each delivery.

    Needs an interactive (web) sign-in; the server refuses personal access tokens.
    """
    payload: dict = {"url": url}
    if event:
        payload["events"] = event
    resp = api_post(f"/api/v1/agents/{slug}/webhooks", json=payload)
    if resp.status_code != 201:
        _fail(resp)
    data = resp.json()
    if as_json:
        typer.echo(json.dumps(data, indent=2))
        return
    typer.echo(
        "Webhook signing secret created — this is shown ONCE and cannot be retrieved again:",
        err=True,
    )
    typer.echo("")
    typer.echo(f"    {data['secret']}")
    typer.echo("")
    _print_webhook(data)


@webhooks_app.command("delete")
def webhooks_delete(
    slug: str = typer.Argument(..., help="Agent slug"),
    webhook_id: str = typer.Argument(..., help="Webhook id (from `agnes agent webhooks list`)"),
    yes: bool = typer.Option(False, "--yes", "-y", help="Skip confirmation"),
):
    """Delete one of an agent's outbound webhook registrations.

    Needs an interactive (web) sign-in; the server refuses personal access tokens.
    """
    if not yes:
        confirm = typer.confirm(f"Delete webhook '{webhook_id}' from agent '{slug}'?")
        if not confirm:
            raise typer.Abort()
    resp = api_delete(f"/api/v1/agents/{slug}/webhooks/{webhook_id}")
    if resp.status_code != 204:
        _fail(resp)
    typer.echo(f"Deleted webhook {webhook_id}")


# ---------------------------------------------------------------------------
# memory — owner-facing inspect/approve/archive/delete over an agent's
# private memory notebook (V1c Task 5/7). REST: `/api/v1/agents/{id}/
# memories[/{memory_id}]`. No MCP analogue by design (see
# `tests/test_documentation_api_triple_surface.py`'s
# `_AGENT_MEMORY_ADMIN_REASON`) — this is the human-witnessed governance
# surface over what an agent is allowed to "remember" about itself, not
# something an agent tool call should ever reach.
# ---------------------------------------------------------------------------


def _memory_in_budget_marker(row: dict) -> str:
    """`in_budget` is only present on `active` rows (see `_serialize_memory`
    in `app/api/agents_admin.py`) — C4: an approved memory can still be
    shadowed behind newer active content past the agent's share of the
    session memory budget, so "active" alone doesn't mean "in effect"."""
    if row.get("status") != "active":
        return "-"
    return "in effect" if row.get("in_budget") else "shadowed"


def _print_memory(row: dict) -> None:
    typer.echo(f"id:         {row.get('id')}")
    typer.echo(f"status:     {row.get('status')}")
    if row.get("status") == "active":
        typer.echo(f"in_budget:  {_memory_in_budget_marker(row)}")
    if row.get("written_by_user_id"):
        typer.echo(f"written_by: {row.get('written_by_user_id')}")
    typer.echo(f"shared:     {'yes' if row.get('shared_at') else 'no'}")
    if row.get("added_automatically"):
        typer.echo("saved:      automatically")
    typer.echo(f"content:    {row.get('content')}")
    typer.echo(f"created_at: {row.get('created_at')}")


_MEMORY_NOTES = "Notes"
_MEMORY_SHARING = "Sharing"


@memory_app.command("list", rich_help_panel=_MEMORY_NOTES)
def memory_list(
    slug: str = typer.Argument(..., help="Agent slug"),
    status: str | None = typer.Option(
        None, "--status", help=f"Filter by status: {'|'.join(_MEMORY_STATUS_VALUES)} (default: all)"
    ),
    as_json: bool = typer.Option(False, "--json"),
):
    """List an agent's private memory notebook.

    Every `active` row is marked "in effect" or "shadowed" — newest first,
    within the notebook's guaranteed share of the session memory budget a
    fresh session receives, so an owner who just approved a memory can tell
    whether it will actually land in the agent's next run.
    """
    row = _resolve_agent(slug)
    params: dict = {}
    if status is not None:
        params["status"] = status
    resp = api_get(f"/api/v1/agents/{row['id']}/memories", params=params)
    if resp.status_code != 200:
        _fail(resp)
    rows = resp.json().get("data", [])
    if as_json:
        typer.echo(json.dumps(rows, indent=2))
        return
    typer.echo(f"Memories: {len(rows)}")
    if not rows:
        typer.echo("No memories yet — the agent hasn't written anything to remember.")
        return
    for i, r in enumerate(rows):
        if i:
            typer.echo("")
        _print_memory(r)


@memory_app.command("approve", rich_help_panel=_MEMORY_NOTES)
def memory_approve(
    slug: str = typer.Argument(..., help="Agent slug"),
    memory_id: str = typer.Argument(..., help="Memory id (from `agnes agent memory list`)"),
    content: str | None = typer.Option(None, "--content", help="Store this text instead of the proposed one"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Approve a pending memory, promoting it to active.

    A no-op (still `200`) if the memory isn't currently `pending` — mirrors
    the server's `memory_notes_repo().approve` semantics.

    Needs an interactive (web) sign-in; the server refuses personal access tokens.
    """
    row = _resolve_agent(slug)
    payload: dict[str, str] = {"action": "approve"}
    if content is not None:
        payload["content"] = content
    resp = api_patch(f"/api/v1/agents/{row['id']}/memories/{memory_id}", json=payload)
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    typer.echo(f"Memory {memory_id} approved (status={body.get('status')})")


@memory_app.command("revert", rich_help_panel=_MEMORY_NOTES)
def memory_revert(
    slug: str = typer.Argument(..., help="Agent slug"),
    memory_id: str = typer.Argument(..., help="Memory id (from `agnes agent memory list`)"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Return an approved (active) memory to a pending proposal.

    A note it replaced when it was approved becomes active again.

    Needs an interactive (web) sign-in; the server refuses personal access tokens.
    """
    row = _resolve_agent(slug)
    resp = api_patch(f"/api/v1/agents/{row['id']}/memories/{memory_id}", json={"action": "revert"})
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    typer.echo(f"Memory {memory_id} reverted (status={body.get('status')})")


@memory_app.command("archive", rich_help_panel=_MEMORY_NOTES)
def memory_archive(
    slug: str = typer.Argument(..., help="Agent slug"),
    memory_id: str = typer.Argument(..., help="Memory id (from `agnes agent memory list`)"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Archive a memory so future runs no longer use it.

    Archive a memory (pending or active), removing it from what
    materializes into future runs.

    Needs an interactive (web) sign-in; the server refuses personal access tokens.
    """
    row = _resolve_agent(slug)
    resp = api_patch(f"/api/v1/agents/{row['id']}/memories/{memory_id}", json={"action": "archive"})
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    typer.echo(f"Memory {memory_id} archived (status={body.get('status')})")


def _set_memory_shared(slug: str, memory_id: str, action: str, as_json: bool) -> None:
    row = _resolve_agent(slug)
    resp = api_patch(f"/api/v1/agents/{row['id']}/memories/{memory_id}", json={"action": action})
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    verdict = "now reaches everyone who runs the agent" if body.get("shared_at") else "reaches only you and its writer"
    typer.echo(f"Memory {memory_id} {verdict}")


@memory_app.command("share", rich_help_panel=_MEMORY_SHARING)
def memory_share(
    slug: str = typer.Argument(..., help="Agent slug"),
    memory_id: str = typer.Argument(..., help="Memory id (from `agnes agent memory list`)"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Share a note with everyone the agent is shared with.

    Without this, a colleague who runs a shared agent sees only the notes their
    own runs wrote. Needs an interactive (web) sign-in and a Postgres-backed instance.
    """
    _set_memory_shared(slug, memory_id, "share", as_json)


@memory_app.command("unshare", rich_help_panel=_MEMORY_SHARING)
def memory_unshare(
    slug: str = typer.Argument(..., help="Agent slug"),
    memory_id: str = typer.Argument(..., help="Memory id (from `agnes agent memory list`)"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Stop sharing a note: it reaches only you and the person whose run wrote it.

    Needs an interactive (web) sign-in and a Postgres-backed instance.
    """
    _set_memory_shared(slug, memory_id, "unshare", as_json)


@memory_app.command("suggest", rich_help_panel=_MEMORY_SHARING)
def memory_suggest(
    slug: str = typer.Argument(..., help="Agent slug"),
    memory_id: str = typer.Argument(..., help="Memory id (from `agnes agent memory list`)"),
    content: str | None = typer.Option(None, "--content", help="Suggest this text instead of the note's"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Suggest a pending note to everyone; it goes to a reviewer.

    Suggest a pending note to everyone: it is queued for a reviewer and leaves the owner's notebook.

    Needs an interactive (web) sign-in; the server refuses personal access tokens.
    """
    row = _resolve_agent(slug)
    payload: dict[str, str] = {"action": "suggest"}
    if content is not None:
        payload["content"] = content
    resp = api_patch(f"/api/v1/agents/{row['id']}/memories/{memory_id}", json=payload)
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    typer.echo(f"Memory {memory_id} suggested for everyone (queued for review)")


@memory_app.command("promote", rich_help_panel=_MEMORY_SHARING)
def memory_promote(
    slug: str = typer.Argument(..., help="Agent slug"),
    memory_id: str = typer.Argument(..., help="Memory id (from `agnes agent memory list`)"),
    statement: str | None = typer.Option(
        None, "--statement", help="The statement to suggest; without it Agnes drafts one for you to confirm"
    ),
    yes: bool = typer.Option(False, "--yes", "-y", help="Suggest the draft without asking"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Suggest an active note for everyone; the note stays in the notebook.

    Only the statement goes to the organisation's reviewers. Without --statement, Agnes drafts one from the note
    and asks you to confirm it. Needs an interactive (web) sign-in; the server refuses personal access tokens.
    """
    row = _resolve_agent(slug)
    path = f"/api/v1/agents/{row['id']}/memories/{memory_id}"
    if statement is None and as_json and not yes:
        typer.echo("With --json, pass --statement or confirm the draft with --yes.", err=True)
        raise typer.Exit(2)
    if statement is None:
        drafted = api_post(f"{path}/promotion-draft", json={})
        if drafted.status_code != 200:
            _fail(drafted)
        statement = drafted.json().get("statement")
        if not statement:
            typer.echo("Agnes could not draft this note for everyone; write it yourself with --statement.", err=True)
            raise typer.Exit(2)
        if not yes:
            typer.echo(f"Agnes drafted, for everyone: {statement}")
            if not typer.confirm("Send it to your organization's reviewers?"):
                raise typer.Abort()
    resp = api_patch(path, json={"action": "promote", "content": statement})
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    typer.echo(f"Memory {memory_id} suggested for everyone; it stays in the notebook while a reviewer decides")


@memory_app.command("withdraw", rich_help_panel=_MEMORY_SHARING)
def memory_withdraw(
    slug: str = typer.Argument(..., help="Agent slug"),
    memory_id: str = typer.Argument(..., help="Memory id (from `agnes agent memory list`)"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Take back a note suggested for everyone while it still waits for review.

    Needs an interactive (web) sign-in; the server refuses personal access tokens.
    """
    row = _resolve_agent(slug)
    resp = api_patch(f"/api/v1/agents/{row['id']}/memories/{memory_id}", json={"action": "withdraw"})
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    typer.echo(f"Memory {memory_id} is no longer waiting for review")


@memory_app.command("add", rich_help_panel=_MEMORY_NOTES)
def memory_add(
    slug: str = typer.Argument(..., help="Agent slug"),
    content: str = typer.Argument(..., help="The note text"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Add a note to the agent's notebook. It is active at once.

    Needs an interactive (web) sign-in; the server refuses personal access tokens.
    """
    row = _resolve_agent(slug)
    resp = api_post(f"/api/v1/agents/{row['id']}/memories", json={"content": content})
    if resp.status_code != 201:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    typer.echo(f"Memory {body.get('id')} added (status={body.get('status')})")


@memory_app.command("edit", rich_help_panel=_MEMORY_NOTES)
def memory_edit(
    slug: str = typer.Argument(..., help="Agent slug"),
    memory_id: str = typer.Argument(..., help="Memory id (from `agnes agent memory list`)"),
    content: str = typer.Argument(..., help="The new text"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Change the text of an active memory.

    Needs an interactive (web) sign-in; the server refuses personal access tokens.
    """
    row = _resolve_agent(slug)
    resp = api_patch(f"/api/v1/agents/{row['id']}/memories/{memory_id}", json={"action": "edit", "content": content})
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    typer.echo(f"Memory {memory_id} edited")


@memory_app.command("restore", rich_help_panel=_MEMORY_NOTES)
def memory_restore(
    slug: str = typer.Argument(..., help="Agent slug"),
    memory_id: str = typer.Argument(..., help="Memory id (from `agnes agent memory list --status archived`)"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Bring a removed memory back into use.

    Needs an interactive (web) sign-in; the server refuses personal access tokens.
    """
    row = _resolve_agent(slug)
    resp = api_patch(f"/api/v1/agents/{row['id']}/memories/{memory_id}", json={"action": "restore"})
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    typer.echo(f"Memory {memory_id} restored (status={body.get('status')})")


@memory_app.command("delete", rich_help_panel=_MEMORY_NOTES)
def memory_delete(
    slug: str = typer.Argument(..., help="Agent slug"),
    memory_id: str = typer.Argument(..., help="Memory id (from `agnes agent memory list`)"),
    yes: bool = typer.Option(False, "--yes", "-y", help="Skip confirmation"),
):
    """Permanently delete one of an agent's memories.

    Needs an interactive (web) sign-in; the server refuses personal access tokens.
    """
    row = _resolve_agent(slug)
    if not yes:
        confirm = typer.confirm(f"Delete memory '{memory_id}' from agent '{slug}'?")
        if not confirm:
            raise typer.Abort()
    resp = api_delete(f"/api/v1/agents/{row['id']}/memories/{memory_id}")
    if resp.status_code != 204:
        _fail(resp)
    typer.echo(f"Deleted memory {memory_id}")


# ---------------------------------------------------------------------------
# credential — the agent credential vault (§A of
# docs/superpowers/specs/2026-09-23-autonomous-coding-agents-design.md).
# `GET/PUT/DELETE /api/v1/agents/{id}/credentials[/{kind}/{ref}]`. The value
# travels in the request body only, is read from stdin (or a hidden prompt)
# unless `--value` is given, and is never echoed or returned. Writes need an
# interactive session token — the server refuses every PAT.
# ---------------------------------------------------------------------------


def _credential_target(mcp_source: Optional[str], git_host: Optional[str]) -> tuple[str, str]:
    """``(kind, ref)`` from the two mutually exclusive target flags; exits 2
    unless exactly one is given."""
    if bool(mcp_source) == bool(git_host):
        typer.echo("Give exactly one of --mcp-source <id> or --git-host <host>.", err=True)
        raise typer.Exit(2)
    if mcp_source:
        return "mcp_source", mcp_source
    return "git", git_host  # type: ignore[return-value]


def _read_secret_value() -> str:
    import sys

    if sys.stdin.isatty():
        return typer.prompt("Credential value", hide_input=True, default="", show_default=False)
    return sys.stdin.readline().rstrip("\n")


@credential_app.command("list")
def credential_list(
    slug: str = typer.Argument(..., help="Agent slug"),
    as_json: bool = typer.Option(False, "--json"),
):
    """List the credentials an agent holds — bindings only, never values."""
    row = _resolve_agent(slug)
    resp = api_get(f"/api/v1/agents/{row['id']}/credentials")
    if resp.status_code != 200:
        _fail(resp)
    rows = resp.json().get("data", [])
    if as_json:
        typer.echo(json.dumps(rows, indent=2))
        return
    if not rows:
        typer.echo(
            f"Agent '{slug}' holds no credentials of its own — it forwards under yours. "
            f"Add one with: agnes agent credential set {slug} --mcp-source <id>"
        )
        return
    typer.echo(f"Credentials: {len(rows)}")
    for r in rows:
        line = f"  {r.get('kind'):<11} {r.get('ref')}"
        if r.get("label") and r.get("label") != r.get("ref"):
            line += f" ({r.get('label')})"
        repos = (r.get("config") or {}).get("allowed_repos")
        if repos:
            line += f"  repos: {', '.join(repos)}"
        app = (r.get("config") or {}).get("github_app")
        if app:
            line += f"  github app {app.get('app_id')} (installation {app.get('installation_id')})"
        line += f"  updated {r.get('updated_at')}"
        typer.echo(line)


@credential_app.command("set")
def credential_set(
    slug: str = typer.Argument(..., help="Agent slug"),
    mcp_source: Optional[str] = typer.Option(None, "--mcp-source", help="MCP source id to bind the credential to"),
    git_host: Optional[str] = typer.Option(None, "--git-host", help="Git host alias (github.com)"),
    allow_repo: Optional[list[str]] = typer.Option(
        None, "--allow-repo", help="owner/repo or owner/* the git credential may reach (repeatable)"
    ),
    value: Optional[str] = typer.Option(
        None,
        "--value",
        help="Credential value. Omit to read it from stdin or a hidden prompt (keeps it out of shell history).",
    ),
    github_app_id: str | None = typer.Option(
        None, "--github-app-id", help="GitHub App ID or client ID: the git credential is that App, not a token"
    ),
    github_app_installation_id: int | None = typer.Option(
        None, "--github-app-installation-id", help="Installation ID of the GitHub App on the repository owner"
    ),
    private_key_file: Path | None = typer.Option(
        None,
        "--private-key-file",
        exists=True,
        dir_okay=False,
        readable=True,
        help="PEM private key of the GitHub App (with --github-app-id)",
    ),
):
    """Store or rotate a credential the agent uses instead of yours.

    MCP source: the agent's passthrough calls to that source forward this
    credential. Git host: used by the git broker, limited to --allow-repo.
    With --github-app-id, --github-app-installation-id and --private-key-file
    the git credential is a GitHub App: the broker mints a short-lived token
    for each request and pushes are attributed to the App.

    Needs an interactive (web) sign-in; the server refuses personal access tokens.
    """
    kind, ref = _credential_target(mcp_source, git_host)
    repos = list(allow_repo or [])
    if kind == "git" and not repos:
        typer.echo("A git credential needs at least one --allow-repo owner/repo (or owner/*).", err=True)
        raise typer.Exit(2)
    if kind == "mcp_source" and repos:
        typer.echo("--allow-repo applies to --git-host credentials only.", err=True)
        raise typer.Exit(2)
    app_options = (github_app_id, github_app_installation_id, private_key_file)
    github_app = any(o is not None for o in app_options)
    if github_app:
        if kind != "git":
            typer.echo("--github-app-* and --private-key-file apply to --git-host credentials only.", err=True)
            raise typer.Exit(2)
        if any(o is None for o in app_options):
            typer.echo(
                "A GitHub App credential needs --github-app-id, --github-app-installation-id and --private-key-file.",
                err=True,
            )
            raise typer.Exit(2)
        if value is not None:
            typer.echo("--value and --private-key-file are exclusive.", err=True)
            raise typer.Exit(2)
        assert private_key_file is not None
        value = read_user_text(private_key_file)
    if value is None:
        value = _read_secret_value()
    if not value:
        typer.echo("set: credential value is empty — refusing.", err=True)
        raise typer.Exit(2)
    row = _resolve_agent(slug)
    body: dict = {"value": value}
    if kind == "git":
        body["config"] = {"allowed_repos": repos}
        if github_app:
            body["config"]["github_app"] = {"app_id": github_app_id, "installation_id": github_app_installation_id}
    resp = api_put(f"/api/v1/agents/{row['id']}/credentials/{kind}/{ref}", json=body)
    if resp.status_code not in (200, 204):
        _fail(resp)
    typer.echo(f"Stored agent '{slug}' credential for {kind} {ref}.")


@credential_app.command("remove")
def credential_remove(
    slug: str = typer.Argument(..., help="Agent slug"),
    mcp_source: Optional[str] = typer.Option(None, "--mcp-source", help="MCP source id"),
    git_host: Optional[str] = typer.Option(None, "--git-host", help="Git host alias (github.com)"),
    yes: bool = typer.Option(False, "--yes", "-y", help="Skip confirmation"),
):
    """Remove one of the agent's credentials; its calls fall back to yours.

    Needs an interactive (web) sign-in; the server refuses personal access tokens.
    """
    kind, ref = _credential_target(mcp_source, git_host)
    row = _resolve_agent(slug)
    if not yes and not typer.confirm(f"Remove agent '{slug}' credential for {kind} {ref}?"):
        raise typer.Abort()
    resp = api_delete(f"/api/v1/agents/{row['id']}/credentials/{kind}/{ref}")
    if resp.status_code != 204:
        _fail(resp)
    typer.echo(f"Removed agent '{slug}' credential for {kind} {ref}.")


# ---------------------------------------------------------------------------
# schedule — scheduled runs (agent-schedules design,
# docs/superpowers/specs/2026-08-17-agent-schedules-design.md). Slug-keyed,
# same as webhooks — `app/api/agent_schedules.py`'s CRUD has no get-by-name
# route (only list + PATCH/DELETE by id), so `remove`/`enable`/`disable`
# resolve a schedule name via one `list` round trip, same pattern
# `_resolve_agent` uses for slug -> id.
# ---------------------------------------------------------------------------


def _print_schedule(row: dict) -> None:
    typer.echo(f"id:          {row.get('id')}")
    typer.echo(f"name:        {row.get('name')}")
    # Only the owner-wide listing joins the agent in; the per-agent one is
    # already scoped to it, so printing "agent: None" there would be noise.
    if row.get("agent_name"):
        typer.echo(f"agent:       {row.get('agent_name')} ({row.get('agent_slug')})")
    label = row.get("schedule_label")
    raw = row.get("schedule")
    # The cadence the way a person says it, with the stored expression beside
    # it when they differ — the expression is what `schedule edit` takes.
    typer.echo(f"schedule:    {label} ({raw})" if label and label != raw else f"schedule:    {raw}")
    typer.echo(f"timezone:    {row.get('timezone') or 'UTC'}")
    typer.echo(f"prompt:      {row.get('prompt')}")
    typer.echo(f"enabled:     {row.get('enabled')}")
    if "next_run_at" in row:
        # Two different reasons for no next run, and they have different fixes.
        # "(paused)" over a draft agent would send someone to the schedule's own
        # switch, which is already on and cannot help.
        held = "(agent is a draft)" if row.get("agent_is_draft") else "(paused)"
        typer.echo(f"next_run:    {row.get('next_run_at') or held}")
    typer.echo(f"last_run_at: {row.get('last_run_at') or '(never)'}")
    # Two different facts, never collapsed: dispatch says whether Agnes queued
    # a job, the run says whether the agent succeeded.
    dispatch = row.get("last_dispatch_status") or row.get("last_status")
    typer.echo(f"last_queued: {dispatch or '-'}")
    last_run = row.get("last_run")
    if last_run:
        summary = last_run.get("summary") or last_run.get("error_message") or ""
        typer.echo(f"last_run:    {last_run.get('status')}{(' — ' + summary) if summary else ''}")
    elif "last_run" in row:
        typer.echo("last_run:    (no run recorded)")
    # Unseen failures, HOWEVER old — the newest run above may well have
    # succeeded since, which is exactly when a reader could not otherwise
    # tell this schedule is what the rail badge is counting.
    if row.get("attention_count"):
        n = row["attention_count"]
        typer.echo(f"needs_you:   {n} run{'s' if n != 1 else ''} not yet dismissed")
    typer.echo(f"last_job_id: {row.get('last_job_id') or '-'}")


def _resolve_schedule(slug: str, name: str) -> dict:
    resp = api_get(f"/api/v1/agents/{slug}/schedules")
    if resp.status_code != 200:
        _fail(resp)
    rows = resp.json().get("data", [])
    for row in rows:
        if row.get("name") == name:
            return row
    typer.echo(
        f"Schedule not found: {name}. List this agent's schedules with: agnes agent schedule list {slug}",
        err=True,
    )
    raise typer.Exit(1)


@schedule_app.command("list")
def schedule_list(
    slug: str = typer.Argument("", help="Agent slug. Omit for every agent you own."),
    as_json: bool = typer.Option(False, "--json"),
):
    """List scheduled runs — every agent you own, or just one.

    Default scope is EVERYWHERE, per the command-UX standard: "what have I got
    scheduled" is the question people arrive with, and answering it used to
    mean running this command once per agent. Naming a slug narrows it.

    The owner-wide form also carries what the per-agent one cannot: when each
    schedule next runs, and how its last run actually went (as opposed to
    whether Agnes managed to queue it).
    """
    if slug:
        resp = api_get(f"/api/v1/agents/{slug}/schedules")
    else:
        resp = api_get("/api/v1/agent-schedules")
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    rows = body.get("data", [])
    if as_json:
        typer.echo(json.dumps(rows, indent=2))
        return
    scope = f"for {slug}" if slug else "across every agent you own"
    typer.echo(f"Schedules {scope}: {len(rows)}")
    if not rows:
        target = slug or "<agent-slug>"
        typer.echo(
            f"No schedules yet. Add one with: agnes agent schedule add {target} "
            f'--name <name> --schedule "cron 0 7 * * 1-5" --prompt <prompt>'
        )
        return
    # Outcomes need Postgres (`agent_runs` is PG-only). Say so once, rather
    # than printing "-" on every row and letting it read as "nothing ran".
    if not slug and body.get("runs_available") is False:
        typer.echo("Run outcomes are unavailable on this instance (they need the Postgres backend).")
    for i, row in enumerate(rows):
        if i:
            typer.echo("")
        _print_schedule(row)


def _skill_templated_prompt(skill: str) -> str:
    """Resolve ``skill`` against ``GET /api/v2/marketplace/skills`` and render
    the same prompt template the builder UI's Skill dropdown uses. Pure
    client-side sugar — the API payload stays a plain ``prompt`` string.

    Matches (case-insensitively) on a skill's display ``name``, its directory
    ``skill_name``, or the qualified ``<plugin_name>:<skill_name>`` — the
    qualified form disambiguates when two plugins ship a same-named skill.
    """
    resp = api_get("/api/v2/marketplace/skills")
    if resp.status_code != 200:
        _fail(resp)
    entries = resp.json().get("skills", [])
    want = skill.strip().lower()
    matches = [
        s
        for s in entries
        if want
        in {
            (s.get("name") or "").lower(),
            (s.get("skill_name") or "").lower(),
            f"{s.get('plugin_name')}:{s.get('skill_name')}".lower(),
        }
    ]
    if not matches:
        typer.echo(f"Skill not found: {skill}.", err=True)
        if entries:
            names = sorted({f"{s.get('plugin_name')}:{s.get('skill_name')}" for s in entries})
            typer.echo("Available skills: " + ", ".join(names), err=True)
        else:
            typer.echo("No marketplace skills are available to you.", err=True)
        raise typer.Exit(1)
    if len({(s.get("plugin_name"), s.get("skill_name")) for s in matches}) > 1:
        names = sorted({f"{s.get('plugin_name')}:{s.get('skill_name')}" for s in matches})
        typer.echo(
            f"Skill name '{skill}' is ambiguous — qualify it as one of: " + ", ".join(names),
            err=True,
        )
        raise typer.Exit(1)
    entry = matches[0]
    label = entry.get("name") or entry.get("skill_name")
    description = (entry.get("description") or "").strip()
    return f"Run the {label} skill" + (f": {description}" if description else ".")


def _fail_schedule_write(resp) -> None:
    """`_fail` for a schedule CHANGE. Every one of them (add, edit, run,
    remove, enable, disable) needs an interactive session and the server
    refuses a personal access token, which is what `agnes auth login` stores
    — so the bare 403 left a CLI user with nothing to do. Say where the
    change can be made instead."""
    if resp.status_code == 403 and "interactive session" in (resp.text or ""):
        from cli.config import get_server_url

        typer.echo(
            "Error: changing a schedule needs a browser sign-in; the CLI's token can only read schedules.\n"
            f"Make this change on the Schedules tab: {get_server_url().rstrip('/')}/agents/schedules",
            err=True,
        )
        raise typer.Exit(1)
    _fail(resp)


@schedule_app.command("add")
def schedule_add(
    slug: str = typer.Argument(..., help="Agent slug"),
    name: str = typer.Option(..., "--name", help="What you call it, unique per agent (e.g. 'Morning briefing')"),
    schedule: str = typer.Option(
        ...,
        "--schedule",
        help="'every Nm'/'every Nh', 'daily HH:MM[,HH:MM]', or 'cron <5-field expr>' "
        "(times in --timezone, UTC when none is given)",
    ),
    timezone: str | None = typer.Option(
        None,
        "--timezone",
        help="IANA time zone the daily/cron times are written in, e.g. Europe/Prague (default UTC)",
    ),
    prompt: str | None = typer.Option(None, "--prompt", help="Prompt sent to the agent on each fire"),
    skill: str | None = typer.Option(
        None,
        "--skill",
        help="Template the prompt from a marketplace skill ('<name>' or '<plugin>:<skill>'); "
        "mutually exclusive with --prompt",
    ),
    disabled: bool = typer.Option(False, "--disabled", help="Create the schedule disabled"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Add a scheduled run for an agent.

    Needs an interactive (web) sign-in; the server refuses personal access tokens.
    """
    if (prompt is None) == (skill is None):
        typer.echo(
            "Provide exactly one of --prompt or --skill (--skill only templates a starting prompt; "
            "to tweak it, pass the full text via --prompt).",
            err=True,
        )
        raise typer.Exit(1)
    if prompt is None:
        prompt = _skill_templated_prompt(skill)  # type: ignore[arg-type]  # exactly-one guard above
    payload = {"name": name, "schedule": schedule, "prompt": prompt, "enabled": not disabled}
    if timezone is not None:
        payload["timezone"] = timezone
    resp = api_post(f"/api/v1/agents/{slug}/schedules", json=payload)
    if resp.status_code != 201:
        _fail_schedule_write(resp)
    row = resp.json()
    if as_json:
        typer.echo(json.dumps(row, indent=2))
        return
    typer.echo(f"Created schedule id={row.get('id')} name={row.get('name')} schedule={row.get('schedule')}")


@schedule_app.command("edit")
def schedule_edit(
    slug: str = typer.Argument(..., help="Agent slug"),
    name: str = typer.Argument(..., help="Schedule name"),
    new_name: str | None = typer.Option(None, "--name", help="Rename the schedule"),
    schedule: str | None = typer.Option(
        None,
        "--schedule",
        help="New cadence: 'every Nm'/'every Nh', 'daily HH:MM[,HH:MM]', or 'cron <5-field expr>' "
        "(times in the schedule's time zone)",
    ),
    timezone: str | None = typer.Option(
        None, "--timezone", help="IANA time zone the daily/cron times are written in, e.g. Europe/Prague"
    ),
    clear_timezone: bool = typer.Option(False, "--clear-timezone", help="Go back to UTC"),
    prompt: str | None = typer.Option(None, "--prompt", help="New prompt sent to the agent on each run"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Change a scheduled run; its run history stays.

    Change a scheduled run's name, cadence, time zone or prompt — its run history stays.

    A changed cadence or time zone counts from now: the next run is the new cadence's next
    tick, never an immediate catch-up. Maps to
    `PATCH /api/v1/agents/{slug}/schedules/{id}`.

    Needs an interactive (web) sign-in; the server refuses personal access tokens.
    """
    if timezone is not None and clear_timezone:
        typer.echo("Pass either --timezone or --clear-timezone, not both.", err=True)
        raise typer.Exit(2)
    payload: dict[str, str | None] = {
        k: v for k, v in (("name", new_name), ("schedule", schedule), ("prompt", prompt)) if v is not None
    }
    if timezone is not None:
        payload["timezone"] = timezone
    if clear_timezone:
        payload["timezone"] = None
    if not payload:
        typer.echo("Nothing to change — pass --name, --schedule, --timezone and/or --prompt.", err=True)
        typer.echo(f"Try: agnes agent schedule edit {slug} '{name}' --prompt '<new prompt>'", err=True)
        raise typer.Exit(2)
    row = _resolve_schedule(slug, name)
    resp = api_patch(f"/api/v1/agents/{slug}/schedules/{row['id']}", json=payload)
    if resp.status_code != 200:
        _fail_schedule_write(resp)
    out = resp.json()
    if as_json:
        typer.echo(json.dumps(out, indent=2))
        return
    changed = ", ".join(sorted(payload))
    typer.echo(f"Updated schedule {out.get('name')} ({changed}).")
    if "schedule" in payload or "timezone" in payload:
        typer.echo(f"Its next run is the next tick of '{out.get('schedule')}' from now.")


@schedule_app.command("run")
def schedule_run(
    slug: str = typer.Argument(..., help="Agent slug"),
    name: str = typer.Argument(..., help="Schedule name"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Run a scheduled run once, now — to test it without waiting for its tick.

    The next scheduled run is not moved, and a failure here does not count
    towards what needs you: you are watching this one. Works on a paused
    schedule and on a draft agent. Maps to
    `POST /api/v1/agents/{slug}/schedules/{id}/runs`.

    Needs an interactive (web) sign-in; the server refuses personal access tokens.
    """
    row = _resolve_schedule(slug, name)
    resp = api_post(f"/api/v1/agents/{slug}/schedules/{row['id']}/runs", json={})
    if resp.status_code == 409:
        detail = (resp.json() or {}).get("detail") or {}
        typer.echo(f"{name} is already running. Wait for it to finish.", err=True)
        if detail.get("run_id"):
            typer.echo(f"Follow it: agnes agent run {slug} {detail['run_id']}", err=True)
        raise typer.Exit(1)
    if resp.status_code != 202:
        _fail_schedule_write(resp)
    out = resp.json()
    if as_json:
        typer.echo(json.dumps(out, indent=2))
        return
    typer.echo(f"Started {name}.")
    if out.get("run_id"):
        typer.echo(f"Follow it: agnes agent run {slug} {out['run_id']}")


@schedule_app.command("remove")
def schedule_remove(
    slug: str = typer.Argument(..., help="Agent slug"),
    name: str = typer.Argument(..., help="Schedule name"),
    yes: bool = typer.Option(False, "--yes", "-y", help="Skip confirmation"),
):
    """Remove a scheduled run.

    Needs an interactive (web) sign-in; the server refuses personal access tokens.
    """
    row = _resolve_schedule(slug, name)
    if not yes:
        confirm = typer.confirm(f"Delete schedule '{name}' from agent '{slug}'?")
        if not confirm:
            raise typer.Abort()
    resp = api_delete(f"/api/v1/agents/{slug}/schedules/{row['id']}")
    if resp.status_code != 204:
        _fail_schedule_write(resp)
    typer.echo(f"Deleted schedule {name}")


def _set_schedule_enabled(slug: str, name: str, enabled: bool) -> None:
    row = _resolve_schedule(slug, name)
    resp = api_patch(f"/api/v1/agents/{slug}/schedules/{row['id']}", json={"enabled": enabled})
    if resp.status_code != 200:
        _fail_schedule_write(resp)
    typer.echo(f"Schedule {name} {'enabled' if enabled else 'disabled'}")


@schedule_app.command("enable")
def schedule_enable(
    slug: str = typer.Argument(..., help="Agent slug"),
    name: str = typer.Argument(..., help="Schedule name"),
):
    """Enable a scheduled run.

    Needs an interactive (web) sign-in; the server refuses personal access tokens.
    """
    _set_schedule_enabled(slug, name, True)


@schedule_app.command("disable")
def schedule_disable(
    slug: str = typer.Argument(..., help="Agent slug"),
    name: str = typer.Argument(..., help="Schedule name"),
):
    """Disable a scheduled run.

    Needs an interactive (web) sign-in; the server refuses personal access tokens.
    """
    _set_schedule_enabled(slug, name, False)


# ---------------------------------------------------------------------------
# approvals — unattended tool approvals (§B of
# docs/superpowers/specs/2026-09-23-autonomous-coding-agents-design.md).
# `GET|PUT /api/v1/agents/{id}/tool-approvals`. The server stores the whole
# set and PUT replaces it, so `add`/`remove` are a read-modify-write of the
# list the server just returned. Writes need an interactive session token —
# a standing grant of unattended write power is set by a person, never by a
# PAT an agent could hold.
# ---------------------------------------------------------------------------

approvals_app = typer.Typer(
    help=(
        "Manage which tools an agent may run unattended without asking.\n\nApproval keys: tool:<id>, source:<id>, agnes:<tool>."
    )
)
agent_app.add_typer(approvals_app, name="approvals", rich_help_panel=_SECTION_ACCESS)


def _approvals_url(agent_id: str) -> str:
    return f"/api/v1/agents/{agent_id}/tool-approvals"


def _get_approvals(agent_id: str) -> dict:
    resp = api_get(_approvals_url(agent_id))
    if resp.status_code != 200:
        _fail(resp)
    return resp.json()


def _put_approvals(agent_id: str, keys: list[str]) -> dict:
    resp = api_put(_approvals_url(agent_id), json={"approvals": keys})
    if resp.status_code != 200:
        _fail(resp)
    return resp.json()


def _print_approvals(body: dict, *, show_available: bool) -> None:
    approved = list(body.get("approvals") or [])
    typer.echo(f"Approved for unattended runs: {len(approved)}")
    for key in approved:
        typer.echo(f"  {key}")
    if not approved:
        typer.echo("  (none — every tool that asks is denied in unattended runs)")
    if not show_available:
        return
    available = body.get("available") or []
    typer.echo("")
    typer.echo(f"Available: {len(available)}")
    held = set(approved)
    for item in available:
        mark = "x" if item.get("key") in held else " "
        flags = " mutating" if item.get("mutating") else ""
        typer.echo(f"  [{mark}] {item.get('key')}  ({item.get('source')}: {item.get('label')}{flags})")
    if any(i.get("mutating") and i.get("kind") == "passthrough" for i in available):
        typer.echo("")
        typer.echo(
            "Note: a mutating MCP tool still needs `allow_mutating` on the owner's tool grant — "
            "an approval skips the question, never that check."
        )


@approvals_app.command("list")
def approvals_list(
    slug: str = typer.Argument(..., help="Agent slug"),
    available: bool = typer.Option(False, "--available", help="Also list every tool the agent could be approved for"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Show the tools an agent may run without asking in unattended runs."""
    row = _resolve_agent(slug)
    body = _get_approvals(row["id"])
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    _print_approvals(body, show_available=available)


@approvals_app.command("set")
def approvals_set(
    slug: str = typer.Argument(..., help="Agent slug"),
    keys: Optional[list[str]] = typer.Argument(None, help="Grant keys; none clears every approval"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Replace the agent's unattended approvals with exactly KEYS.

    Needs an interactive (web) sign-in; the server refuses personal access tokens.
    """
    row = _resolve_agent(slug)
    body = _put_approvals(row["id"], list(keys or []))
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    _print_approvals(body, show_available=False)


@approvals_app.command("add")
def approvals_add(
    slug: str = typer.Argument(..., help="Agent slug"),
    keys: list[str] = typer.Argument(..., help="Grant keys to approve (see `approvals list --available`)"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Approve more tools for unattended runs.

    Needs an interactive (web) sign-in; the server refuses personal access tokens.
    """
    row = _resolve_agent(slug)
    current = list(_get_approvals(row["id"]).get("approvals") or [])
    body = _put_approvals(row["id"], current + [k for k in keys if k not in current])
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    _print_approvals(body, show_available=False)


@approvals_app.command("remove")
def approvals_remove(
    slug: str = typer.Argument(..., help="Agent slug"),
    keys: list[str] = typer.Argument(..., help="Grant keys to withdraw"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Withdraw unattended approvals.

    Needs an interactive (web) sign-in; the server refuses personal access tokens.
    """
    row = _resolve_agent(slug)
    current = list(_get_approvals(row["id"]).get("approvals") or [])
    missing = [k for k in keys if k not in current]
    if missing:
        typer.echo(
            f"Not approved: {', '.join(missing)}. See what is with: agnes agent approvals list {slug}",
            err=True,
        )
        raise typer.Exit(1)
    body = _put_approvals(row["id"], [k for k in current if k not in keys])
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    _print_approvals(body, show_available=False)


def _print_voice_settings(slug: str, body: dict) -> None:
    usage = body.get("usage") or {}
    limits = body.get("limits") or {}
    typer.echo(f"agent:          {slug}")
    typer.echo(f"calls:          {'on' if body.get('enabled') else 'off'}")
    typer.echo(f"voice:          {body.get('voice_name') or '(default)'}")
    typer.echo(f"language:       {body.get('language_hint') or 'auto'}")
    typer.echo(f"phone number:   {body.get('twilio_number') or '(none)'}")
    typer.echo(f"extension:      {body.get('extension') or '(none)'}")
    typer.echo(f"switchboard:    {body.get('dial_string') or '(not set up)'}")
    typer.echo(f"phone PIN:      {'required' if body.get('require_pin') else 'not required'}")
    typer.echo(
        f"this month:     {usage.get('calls_this_month', 0)} calls, "
        f"{usage.get('minutes_this_month', 0)} min, {usage.get('active_calls', 0)} active"
    )
    typer.echo(
        f"limits:         {limits.get('max_concurrent_calls')} concurrent, "
        f"{limits.get('monthly_minutes')} min/month, {limits.get('max_call_minutes')} min/call"
    )


@agent_app.command("voice-settings", rich_help_panel=_SECTION_AGENTS)
def agent_voice_settings(
    slug: str = typer.Argument(..., help="Agent slug"),
    enabled: bool | None = typer.Option(None, "--enabled/--disabled", help="Turn calls to the agent on or off"),
    voice: str | None = typer.Option(None, "--voice", help="Voice name; an empty value restores the default voice"),
    language: VoiceLanguageChoice | None = typer.Option(None, "--language", help="Language the agent expects"),
    twilio_number: str | None = typer.Option(
        None, "--twilio-number", help="E.164 phone number that reaches the agent; an empty value removes it"
    ),
    require_pin: bool | None = typer.Option(
        None, "--require-pin/--no-require-pin", help="Ask phone callers for their personal phone PIN"
    ),
    as_json: bool = typer.Option(False, "--json"),
):
    """Show or change phone calls to the agent: voice, language, number, PIN.

    Show or change whether people can call the agent, its voice, language, phone number and PIN lock.

    The output also shows the agent's permanent switchboard extension and the
    dial string a phone contact uses.

    Without options it shows the current settings and this month's call usage.
    Owner or admin only.
    """
    row = _resolve_agent(slug)
    path = f"/api/v1/agents/{row['id']}/voice-settings"
    resp = api_get(path)
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if any(value is not None for value in (enabled, voice, language, twilio_number, require_pin)):
        payload = {
            "enabled": body.get("enabled", False) if enabled is None else enabled,
            "voice_name": body.get("voice_name") if voice is None else (voice or None),
            "language_hint": (body.get("language_hint") or "auto") if language is None else language,
            "twilio_number": body.get("twilio_number") if twilio_number is None else (twilio_number or None),
            "require_pin": bool(body.get("require_pin")) if require_pin is None else require_pin,
        }
        resp = api_put(path, json=payload)
        if resp.status_code != 200:
            _fail(resp)
        body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    _print_voice_settings(slug, body)


def _print_instruction_artifact(slug: str, body: dict) -> None:
    typer.echo(f"agent:        {slug}")
    typer.echo(f"instructions: {body.get('source_mode')}")
    if body.get("artifact_id"):
        typer.echo(f"artifact:     {body.get('title') or ''} ({body['artifact_id']})")
    editors = body.get("editors") or []
    if editors:
        typer.echo("editors:")
        for editor in editors:
            typer.echo(f"  {editor.get('kind')}: {editor.get('name')}")
    if body.get("warning"):
        typer.echo(f"warning:      {body['warning']}")


@agent_app.command("instruction-artifact", rich_help_panel=_SECTION_MEMORY)
def agent_instruction_artifact(
    slug: str = typer.Argument(..., help="Agent slug"),
    set_artifact: str | None = typer.Option(
        None, "--set", help="Artifact id whose current version becomes the agent's instructions"
    ),
    clear: bool = typer.Option(False, "--clear", help="Go back to the agent's stored prompt"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Show, set or clear the artifact an agent takes its instructions from.

    Owner or admin only.
    """
    if set_artifact is not None and clear:
        typer.echo("Use either --set or --clear, not both.", err=True)
        raise typer.Exit(2)
    row = _resolve_agent(slug)
    path = f"/api/v1/agents/{row['id']}/instruction-artifact"
    if set_artifact is not None:
        resp = api_put(path, json={"artifact_id": set_artifact})
        if resp.status_code != 200:
            _fail(resp)
    elif clear:
        resp = api_delete(path)
        if resp.status_code != 204:
            _fail(resp)
        resp = api_get(path)
        if resp.status_code != 200:
            _fail(resp)
    else:
        resp = api_get(path)
        if resp.status_code != 200:
            _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    _print_instruction_artifact(slug, body)


class _ComputerGroup(TyperGroup):
    def parse_args(self, ctx: typer.Context, args: list[str]) -> list[str]:  # type: ignore[override]
        if args and args[0] not in self.commands and not args[0].startswith("-"):
            args = ["show", *args]
        return super().parse_args(ctx, args)


computer_app = typer.Typer(cls=_ComputerGroup, help="Show, start, hibernate or assign the computer an agent works on.")
agent_app.add_typer(computer_app, name="computer", rich_help_panel=_SECTION_RUNS)

_COMPUTER_SOURCES = {
    "own": "its own computer",
    "shared": "shared with other agents of yours",
    "owner_default": "your My computer, shared with your other agents",
    "none": "none",
}


def _agent_computer_path(slug: str) -> str:
    return f"/api/v1/agents/{_segment(slug, 'agent slug')}/computer"


def _fail_computer(resp) -> None:
    detail = error_detail(resp)
    if resp.status_code == 404 and "computers_disabled" in detail:
        typer.echo("Computers are not turned on for this server.", err=True)
        raise typer.Exit(1)
    if resp.status_code == 501:
        typer.echo("This server keeps no computers (they need the Postgres app-state backend).", err=True)
        raise typer.Exit(1)
    _fail(resp, agent_not_found_hint=True)


def _emit_agent_computer(body: dict, as_json: bool, headline: str = "") -> None:
    if as_json:
        typer.echo(json.dumps({"source": "server", "data": body}, indent=2, default=str))
        return
    if headline:
        typer.echo(headline)
    computer = body.get("computer")
    source = _COMPUTER_SOURCES.get(body.get("source") or "", body.get("source"))
    if computer is None:
        typer.echo(f"No computer yet ({source}).")
    else:
        typer.echo(f"{computer.get('name')}  {computer.get('status')}  ({source})")
        typer.echo(f"  id      {computer.get('id')}")
        typer.echo(f"  screen  {body.get('view_path')}")
    typer.echo("source: server")


@computer_app.command("show")
def agent_computer_show(
    slug: str = typer.Argument(..., help="Agent slug"),
    as_json: bool = typer.Option(False, "--json", help="Emit raw JSON"),
):
    """Show the computer an agent works on, its state and its screen.

    Server-only: computers are server app-state and are never pulled locally.
    """
    resp = api_get(_agent_computer_path(slug))
    if resp.status_code != 200:
        _fail_computer(resp)
    _emit_agent_computer(resp.json(), as_json)


@computer_app.command("start")
def agent_computer_start(
    slug: str = typer.Argument(..., help="Agent slug"),
    as_json: bool = typer.Option(False, "--json", help="Emit raw JSON"),
):
    """Start the computer an agent works on, or your My computer when it has none."""
    resp = api_post(f"{_agent_computer_path(slug)}/start", timeout=180.0)
    if resp.status_code != 200:
        _fail_computer(resp)
    _emit_agent_computer(resp.json(), as_json, "Started.")


@computer_app.command("hibernate")
def agent_computer_hibernate(
    slug: str = typer.Argument(..., help="Agent slug"),
    as_json: bool = typer.Option(False, "--json", help="Emit raw JSON"),
):
    """Hibernate the computer an agent works on, keeping its files."""
    resp = api_post(f"{_agent_computer_path(slug)}/hibernate", timeout=120.0)
    if resp.status_code != 200:
        _fail_computer(resp)
    _emit_agent_computer(resp.json(), as_json, "Hibernated.")


@computer_app.command("assign")
def agent_computer_assign(
    slug: str = typer.Argument(..., help="Agent slug"),
    computer: str | None = typer.Option(
        None, "--computer", help="A computer of yours, as `agnes computer list` prints it"
    ),
    own: bool = typer.Option(False, "--own", help="The agent's own computer, created when it has none"),
    none: bool = typer.Option(False, "--none", help="No assignment: the agent works on your My computer"),
    as_json: bool = typer.Option(False, "--json", help="Emit raw JSON"),
):
    """Choose the computer an agent works on."""
    if sum((computer is not None, own, none)) != 1:
        typer.echo("Pass exactly one of --computer <id>, --own or --none.", err=True)
        raise typer.Exit(2)
    value = "own" if own else "" if none else str(computer).strip()
    agent = _resolve_agent(slug)
    resp = api_put(f"/api/v1/agents/{_segment(str(agent['id']), 'agent id')}", json={"computer": value})
    if resp.status_code != 200:
        _fail_computer(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps({"computer": body.get("computer")}, indent=2, default=str))
        return
    assigned = body.get("computer")
    typer.echo(f"{agent.get('name') or slug} works on computer {assigned}." if assigned else "No computer assigned.")
