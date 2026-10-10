"""Admin commands for corporate memory — ``agnes admin memory ...``.

Mounted under the existing ``agnes admin`` Typer group: memory signals,
proposals and items. Output defaults to a compact human-readable form; pass
``--json`` for machine-friendly output.
"""

import json as _json
from typing import Optional

import typer

from cli.client import api_get, api_post, api_patch

memory_admin_app = typer.Typer(
    help="Corporate memory admin operations (requires admin role)",
    no_args_is_help=True,
)

signals_app = typer.Typer(help="List memory signals recorded by session analysis", no_args_is_help=True)
memory_admin_app.add_typer(signals_app, name="signals")

proposals_app = typer.Typer(help="Review memory proposals (rebuilt corporate memory)", no_args_is_help=True)
memory_admin_app.add_typer(proposals_app, name="proposals")

items_app = typer.Typer(help="Browse and retire memory items (rebuilt corporate memory)", no_args_is_help=True)
memory_admin_app.add_typer(items_app, name="items")


def _plain_excerpt(value: object) -> str:
    """A note's own words, with nothing that can rewrite the admin's terminal.

    The excerpt is analyst-authored text echoed to a TTY. `click.echo` does not
    strip ANSI escapes when stdout is a terminal, so a crafted note could
    repaint or erase the warning line printed about it — the one line whose
    job is to be read. Control characters are dropped; the words are not
    touched. (Adversarial review of #1268.)
    """
    text = str(value or "")
    return "".join(ch for ch in text if ch == "\t" or (ch.isprintable() and ch not in "\r\n"))


def _fail(resp, what: str) -> None:
    """Print a CLI-friendly error and exit non-zero."""
    try:
        body = resp.json()
        detail = body.get("detail") or body.get("error") or resp.text
        msg = detail.get("error") or _json.dumps(detail) if isinstance(detail, dict) else detail
    except Exception:  # noqa: BLE001
        msg = resp.text
    typer.echo(f"Failed to {what}: {msg}", err=True)
    raise typer.Exit(1)


@signals_app.command("list")
def signals_list(
    kind: Optional[str] = typer.Option(
        None, "--kind", help="user_taught, user_corrected, source_gap or knowledge_missing"
    ),
    limit: int = typer.Option(50, "--limit"),
    as_json: bool = typer.Option(False, "--json"),
):
    """List memory signals, newest first."""
    params: dict = {"limit": limit}
    if kind:
        params["kind"] = kind
    resp = api_get("/api/memory/signals", params=params)
    if resp.status_code != 200:
        _fail(resp, "list memory signals")
    data = resp.json()
    if as_json:
        typer.echo(_json.dumps(data, indent=2))
        return
    for signal in data.get("signals") or []:
        typer.echo(
            f"[{signal.get('signal_kind')}] {_plain_excerpt(signal.get('subject'))}"
            f" - {_plain_excerpt(signal.get('statement'))}"
            f" ({_plain_excerpt(signal.get('source'))}/{_plain_excerpt(signal.get('thread_id'))})"
        )
    counts = ", ".join(f"{k}: {v}" for k, v in (data.get("counts") or {}).items())
    typer.echo(f"Totals: {counts or 'none'}")


def _echo_json(payload) -> None:
    typer.echo(_json.dumps(payload, indent=2, default=str))


@proposals_app.command("list")
def proposals_list(
    status: Optional[str] = typer.Option(None, "--status", help="unverified, verified, rejected or applied"),
    limit: int = typer.Option(50, "--limit", min=1, max=200),
    as_json: bool = typer.Option(False, "--json"),
):
    """List memory proposals."""
    params: dict = {"limit": limit}
    if status:
        params["status"] = status
    resp = api_get("/api/memory/proposals", params=params)
    if resp.status_code != 200:
        _fail(resp, "list memory proposals")
    rows = resp.json()["proposals"]
    if as_json:
        _echo_json(rows)
        return
    for row in rows:
        typer.echo(
            f"{row['id']}  {row['status']:<10}  {row['action']:<16}  "
            f"users={row['support_distinct_users']}  {_plain_excerpt(row['title'])}"
        )


@proposals_app.command("show")
def proposals_show(proposal_id: str, as_json: bool = typer.Option(False, "--json")):
    """Show one memory proposal with its evidence."""
    resp = api_get(f"/api/memory/proposals/{proposal_id}")
    if resp.status_code != 200:
        _fail(resp, "show memory proposal")
    row = resp.json()
    if as_json:
        _echo_json(row)
        return
    typer.echo(f"{row['id']}  {row['action']}  {row['status']}")
    typer.echo(f"Statement: {_plain_excerpt(row['statement'])}")
    domains = ", ".join(_plain_excerpt(d) for d in row["domain_ids"]) or "(none)"
    hint = f" (hint: {_plain_excerpt(row['audience_hint'])})" if row.get("audience_hint") else ""
    typer.echo(f"Domains: {domains}  Audience: {_plain_excerpt(row['audience'])}{hint}")
    for evidence in row["evidence"]:
        origin = "/".join(_plain_excerpt(evidence.get(k)) for k in ("source", "thread_id") if evidence.get(k)) or "-"
        typer.echo(f'  - {origin}: "{_plain_excerpt(evidence["evidence_quote"])}"')


def _decide(proposal_id: str, body: dict, yes: bool, verb: str) -> None:
    if not yes:
        typer.confirm(f"{verb} memory proposal {proposal_id}?", abort=True)
    resp = api_patch(f"/api/memory/proposals/{proposal_id}", json=body)
    if resp.status_code != 200:
        _fail(resp, f"{verb.lower()} memory proposal")
    result = resp.json()
    item = result.get("item")
    typer.echo(f"{proposal_id}: {result['proposal']['status']}" + (f" -> {item['id']}" if item else ""))


@proposals_app.command("approve")
def proposals_approve(
    proposal_id: str,
    statement: Optional[str] = typer.Option(None, "--statement"),
    title: Optional[str] = typer.Option(None, "--title"),
    domain: list[str] = typer.Option([], "--domain", help="Domain id; repeat for several"),
    note: Optional[str] = typer.Option(None, "--note"),
    yes: bool = typer.Option(False, "--yes", "-y"),
):
    """Approve a memory proposal, optionally editing it first."""
    body: dict = {"decision": "approve"}
    if statement:
        body["statement"] = statement
    if title:
        body["title"] = title
    if domain:
        body["domain_ids"] = list(domain)
    if note:
        body["note"] = note
    _decide(proposal_id, body, yes, "Approve")


@proposals_app.command("reject")
def proposals_reject(
    proposal_id: str,
    note: Optional[str] = typer.Option(None, "--note"),
    yes: bool = typer.Option(False, "--yes", "-y"),
):
    """Reject a memory proposal."""
    body: dict = {"decision": "reject"}
    if note:
        body["note"] = note
    _decide(proposal_id, body, yes, "Reject")


@items_app.command("list")
def items_list(
    status: Optional[str] = typer.Option(None, "--status", help="active or retired"),
    domain: Optional[str] = typer.Option(None, "--domain", help="Domain id"),
    limit: int = typer.Option(50, "--limit", min=1, max=200),
    as_json: bool = typer.Option(False, "--json"),
):
    """List memory items."""
    params: dict = {"limit": limit}
    if status:
        params["status"] = status
    if domain:
        params["domain_id"] = domain
    resp = api_get("/api/memory/items", params=params)
    if resp.status_code != 200:
        _fail(resp, "list memory items")
    rows = resp.json()["items"]
    if as_json:
        _echo_json(rows)
        return
    for row in rows:
        typer.echo(f"{row['id']}  {row['status']:<8}  r{row['revision']}  {_plain_excerpt(row['title'])}")


@items_app.command("show")
def items_show(item_id: str, as_json: bool = typer.Option(False, "--json")):
    """Show one memory item with its revisions."""
    resp = api_get(f"/api/memory/items/{item_id}")
    if resp.status_code != 200:
        _fail(resp, "show memory item")
    row = resp.json()
    if as_json:
        _echo_json(row)
        return
    typer.echo(f"{row['id']}  {row['status']}  revision {row['revision']}  ({row['provenance']})")
    typer.echo(f"Statement: {_plain_excerpt(row['statement'])}")
    for revision in row["revisions"]:
        typer.echo(f"  r{revision['revision']}: {_plain_excerpt(revision['statement'])}")


@items_app.command("retire")
def items_retire(
    item_id: str,
    note: Optional[str] = typer.Option(None, "--note"),
    yes: bool = typer.Option(False, "--yes", "-y"),
):
    """Retire a memory item so it is no longer delivered."""
    if not yes:
        typer.confirm(f"Retire memory item {item_id}?", abort=True)
    resp = api_post(f"/api/memory/items/{item_id}/retire", json={"note": note} if note else {})
    if resp.status_code != 200:
        _fail(resp, "retire memory item")
    typer.echo(f"{item_id}: {resp.json()['status']}")
