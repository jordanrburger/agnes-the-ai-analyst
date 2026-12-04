from __future__ import annotations

import json
import re
import shlex
from urllib.parse import quote

import typer

from cli.client import api_get, api_post
from cli.error_render import render_error

flag_app = typer.Typer(help="Read and dismiss the findings and actions agents flagged for you.")

_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f\u200b-\u200f\u2028-\u202e\u2066-\u2069]")


def _plain(value: object) -> str:
    return " ".join(_CONTROL.sub(" ", str(value or "")).split())


def _fail(resp) -> None:
    try:
        body = resp.json()
    except ValueError:
        body = resp.text
    typer.echo(render_error(resp.status_code, body, web_path="/inbox"), err=True)
    raise typer.Exit(1)


def _line(row: dict) -> str:
    report = row.get("report_label") or row.get("report")
    place = ", ".join(_plain(v) for v in (report, row.get("line")) if v)
    parts = [_plain(row["id"]), _plain(row["state"]), _plain(row["kind"]), _plain(row["title"])]
    if row.get("entity_label") or row.get("entity"):
        parts.append(_plain(row.get("entity_label") or row.get("entity")))
    if row.get("blocks_close"):
        parts.append("blocks the close")
    if row.get("check"):
        parts.append(f"check {_plain(row['check'])}")
    documents = row.get("documents") or ([row["document_number"]] if row.get("document_number") else [])
    if documents:
        parts.append(f"{'documents' if len(documents) > 1 else 'document'} {', '.join(_plain(d) for d in documents)}")
    if place:
        parts.append(place)
    parts.append(f"by {_plain(row['agent']['name'])}")
    return "  ".join(parts)


@flag_app.command("list")
def list_flags(
    agent: str = typer.Option("", "--agent", help="Only flags this agent raised (its id)"),
    report: str = typer.Option("", "--report", help="Only flags about this report, such as balance_sheet"),
    state: str = typer.Option("open", "--state", help="open, resolved or all"),
    limit: int = typer.Option(100, "--limit", min=1, max=200),
    offset: int = typer.Option(0, "--offset", min=0, help="Skip this many, for the next page"),
    as_json: bool = typer.Option(False, "--json"),
):
    """List the flags addressed to you, your groups or agents you own.

    Flags live only in the server's app-state and are never pulled locally, so there is no --scope;
    the output says source: server.
    """
    params: dict[str, str | int] = {"state": state, "limit": limit, "offset": offset}
    if agent:
        params["agent"] = agent
    if report:
        params["report"] = report
    resp = api_get("/api/v1/agent-flags", params=params)
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps({**body, "origin": "server"}, indent=2, default=str))
        return
    rows = body.get("data") or []
    if not rows:
        typer.echo("No flags.")
    for row in rows:
        typer.echo(_line(row))
    if body.get("has_more"):
        again = ["agnes", "agent", "flag", "list", "--state", state, "--limit", str(limit)]
        if agent:
            again += ["--agent", agent]
        if report:
            again += ["--report", report]
        again += ["--offset", str(offset + len(rows))]
        typer.echo(f"More flags: {shlex.join(again)}")
    typer.echo("source: server")


@flag_app.command("show")
def show_flag(
    flag_id: str = typer.Argument(..., help="The flag's id"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Show one flag: what the agent found, where, and the run that raised it.

    Flags live only in the server's app-state and are never pulled locally, so there is no --scope;
    the output says source: server.
    """
    cleaned = flag_id.strip()
    if not cleaned or "/" in cleaned:
        typer.echo(f"Invalid flag id: {_plain(cleaned)!r}.", err=True)
        raise typer.Exit(2)
    resp = api_get(f"/api/v1/agent-flags/{quote(cleaned, safe='')}")
    if resp.status_code != 200:
        _fail(resp)
    row = resp.json()
    if as_json:
        typer.echo(json.dumps({**row, "origin": "server"}, indent=2, default=str))
        return
    typer.echo(_line(row))
    if row.get("body"):
        for text in str(row["body"]).split("\n"):
            typer.echo(_plain(text))
    to = row.get("to") or {}
    typer.echo(f"For: {_plain(to.get('name') or to.get('email') or to.get('id'))} ({_plain(to.get('type'))})")
    for amount in row.get("amounts") or []:
        on = f" ({_plain(amount['document'])})" if amount.get("document") else ""
        typer.echo(f"Amount: {amount['value']:+,} {_plain(amount['currency'])}{on}")
    if row.get("period"):
        typer.echo(f"Period: {_plain(row['period'])}")
    action = row.get("action") or {}
    if action.get("label"):
        typer.echo(f"Do: {_plain(action['label'])} {_plain(action.get('link') or row.get('link') or '')}".rstrip())
    if row.get("link"):
        typer.echo(f"Link: {_plain(row['link'])}")
    if row.get("run_url"):
        typer.echo(f"Run: {_plain(row['run_url'])}")
    back = row.get("back_again") or {}
    if back.get("reason"):
        who = _plain((back.get("by") or {}).get("name") or "someone")
        typer.echo(f"Back again: {who} dismissed it on {_plain(back.get('at'))}: {_plain(back['reason'])}")
    if row.get("resolved_at"):
        by = row.get("resolved_by") or {}
        who = f" by {_plain(by['name'])}" if by.get("type") == "person" and by.get("name") else ""
        typer.echo(f"Resolved{who} {_plain(row['resolved_at'])}: {_plain(row.get('resolution'))}")
    typer.echo("source: server")


def _flag_path(flag_id: str, action: str) -> str:
    cleaned = flag_id.strip()
    if not cleaned or "/" in cleaned:
        typer.echo(f"Invalid flag id: {_plain(cleaned)!r}.", err=True)
        raise typer.Exit(2)
    return f"/api/v1/agent-flags/{quote(cleaned, safe='')}/{action}"


@flag_app.command("dismiss")
def dismiss_flag(
    flag_id: str = typer.Argument(..., help="The flag's id"),
    reason: str = typer.Option(..., "--reason", help="Why it can be set aside, in one line, such as 'Fixed at the source'"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Dismiss a flag that reached you, with a reason the agent sees.

    It leaves Needs you for everyone it reached and stays dismissed while the agent keeps raising the same
    thing. A flag that blocks the close can't be dismissed: fix what blocks instead.
    """
    resp = api_post(_flag_path(flag_id, "dismiss"), json={"reason": reason})
    if resp.status_code != 200:
        _fail(resp)
    row = resp.json()
    if as_json:
        typer.echo(json.dumps({**row, "origin": "server"}, indent=2, default=str))
        return
    typer.echo(f"Dismissed: {_plain(row['title'])} ({_plain(reason)})")
    typer.echo(f"Undo: agnes agent flag undo-dismiss {_plain(row['id'])}")


@flag_app.command("undo-dismiss")
def undo_dismiss_flag(
    flag_id: str = typer.Argument(..., help="The flag's id"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Take back your own dismissal: the flag is open again for everyone it reached."""
    resp = api_post(_flag_path(flag_id, "undo-dismiss"))
    if resp.status_code != 200:
        _fail(resp)
    row = resp.json()
    if as_json:
        typer.echo(json.dumps({**row, "origin": "server"}, indent=2, default=str))
        return
    typer.echo(f"Open again: {_plain(row['title'])}")
