"""`agnes watch` — poll for sync completion (issue #2535, polling re-scope
of #412).

#412 originally asked for a WebSocket push. Re-scoped to plain polling: there
is no persisted notifications backlog (`app.notifications.publish_notification`
is pure ephemeral pub/sub — a CLI client that connects late or reconnects can
never catch up on missed events), the codebase already has a working
`--watch` polling convention (`cli.commands.admin_sharepoint`), and no actual
analyst demand for sub-second push turned up anywhere in the repo.

Polls `GET /api/catalog/tables` (PAT-authenticated via `api_get`, RBAC-scoped
to the caller same as every other catalog read) and diffs each table's
`last_sync` against the previous poll to notice a completed sync. Does NOT
trigger `agnes pull` on a detected change — that is a follow-up, not required
for a mergeable first cut.
"""

import json
import time
from typing import Any

import typer

from cli.client import api_get

POLL_INTERVAL_SECONDS = 10


def _fetch() -> dict[str, Any]:
    resp = api_get("/api/catalog/tables")
    if resp.status_code != 200:
        try:
            body = resp.json()
            detail = body.get("detail", resp.text) if isinstance(body, dict) else resp.text
        except ValueError:
            detail = resp.text
        typer.echo(f"Error: {detail}", err=True)
        raise typer.Exit(1)
    return resp.json()


def _snapshot(body: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Key each table by id, keeping only the fields the diff needs."""
    return {
        t["id"]: {"name": t.get("name"), "last_sync": t.get("last_sync"), "last_sync_status": t.get("last_sync_status")}
        for t in body.get("tables", [])
    }


def _print_changes(previous: dict[str, dict[str, Any]], current: dict[str, dict[str, Any]]) -> None:
    for table_id, state in current.items():
        prev_state = previous.get(table_id)
        if prev_state is None:
            continue  # new table this tick — not a "changed" sync, no baseline to diff against
        if state["last_sync"] and state["last_sync"] != prev_state["last_sync"]:
            typer.echo(f"[synced] {state['name']}: last_sync={state['last_sync']} status={state['last_sync_status']}")


def watch_command(
    once: bool = typer.Option(False, "--once", help="Poll a single time and print current state, then exit"),
    as_json: bool = typer.Option(
        False, "--json", help="Print raw JSON per poll instead of human-readable notifications"
    ),
):
    """Poll for tables that finished syncing since the last check.

    Default: loops forever on a 10s interval, printing one notification line
    per table whose `last_sync` advanced since the previous poll, until
    interrupted with Ctrl-C. `--once` polls a single time and exits — useful
    for scripting or a one-shot check without needing to simulate Ctrl-C.
    """
    if once:
        body = _fetch()
        if as_json:
            typer.echo(json.dumps(body, indent=2))
        else:
            typer.echo(f"{body.get('count', 0)} table(s) in catalog")
        return

    previous: dict[str, dict[str, Any]] = {}
    try:
        while True:
            body = _fetch()
            current = _snapshot(body)
            if as_json:
                typer.echo(json.dumps(body, indent=2))
            elif not previous:
                typer.echo(f"Watching {len(current)} table(s) for sync completion (Ctrl-C to stop)...")
            else:
                _print_changes(previous, current)
            previous = current
            time.sleep(POLL_INTERVAL_SECONDS)
    except KeyboardInterrupt:
        raise typer.Exit(0) from None
