from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import typer

from cli.api_paths import encode_segment
from cli.client import api_delete, api_get, api_post, api_put, error_detail

monitoring_app = typer.Typer(help="Follow important numbers and their contextual assessments.")
sets_app = typer.Typer(help="Manage your personal and shared indicator sets.")
indicators_app = typer.Typer(help="Manage the numbers followed by an indicator set.")
findings_app = typer.Typer(help="Read and acknowledge situations that need attention.")
monitoring_app.add_typer(sets_app, name="sets")
monitoring_app.add_typer(indicators_app, name="indicators")
monitoring_app.add_typer(findings_app, name="findings")
BASE = "/api/v1/monitoring"


def _output(response: Any, as_json: bool = True) -> dict:
    if not response.is_success:
        typer.echo(f"Failed: {error_detail(response)}", err=True)
        if response.status_code == 404:
            typer.echo(
                "List accessible sets with agnes monitoring sets list; monitoring may be off on this server.", err=True
            )
        raise typer.Exit(1)
    data = {"deleted": True} if response.status_code == 204 else response.json()
    data["origin"] = "server"
    if as_json:
        typer.echo(json.dumps(data, indent=2, default=str))
    else:
        for row in data.get("data", [data]):
            typer.echo(f"{row.get('id', '')}  {row.get('name') or row.get('headline') or row.get('status') or ''}")
        if data.get("next_cursor"):
            typer.echo(f"Next cursor: {data['next_cursor']}")
        typer.echo("source: server")
    return data


def _body(file: str) -> dict:
    try:
        raw = sys.stdin.read() if file == "-" else Path(file).read_text()
        data = json.loads(raw)
        if not isinstance(data, dict):
            raise ValueError("Expected a JSON object.")
        return data
    except (OSError, ValueError) as exc:
        typer.echo(f"Could not read settings: {exc}", err=True)
        raise typer.Exit(2) from None


@sets_app.command("list")
def list_sets(
    term: str = typer.Argument(""),
    limit: int = typer.Option(25, min=1, max=100),
    cursor: str | None = None,
    json_output: bool = typer.Option(False, "--json"),
) -> None:
    """List accessible indicator sets.

    Reads the server; no indicator sets are stored locally.
    """
    _output(
        api_get(f"{BASE}/sets", params={"query": term, "limit": limit, **({"cursor": cursor} if cursor else {})}),
        json_output,
    )


@sets_app.command("show")
def show_set(set_id: str, json_output: bool = typer.Option(False, "--json")) -> None:
    """Show an indicator set and its sources.

    Reads server app-state; no local copy is kept.
    """
    _output(api_get(f"{BASE}/sets/{encode_segment(set_id)}"), json_output)


@sets_app.command("create")
def create_set(
    file: str = typer.Option(..., "--file", help="Settings JSON file, or - to read standard input."),
) -> None:
    """Create a personal or shared indicator set."""
    _output(api_post(f"{BASE}/sets", json=_body(file)))


@sets_app.command("update")
def update_set(
    set_id: str, file: str = typer.Option(..., "--file", help="Settings JSON including its current revision.")
) -> None:
    """Replace the settings of an indicator set."""
    _output(api_put(f"{BASE}/sets/{encode_segment(set_id)}", json=_body(file)))


@sets_app.command("delete")
def delete_set(set_id: str) -> None:
    """Delete an indicator set you manage.

    Deleting your automatic Home set also unpins its numbers.
    """
    _output(api_delete(f"{BASE}/sets/{encode_segment(set_id)}"))


@indicators_app.command("add")
def add_indicator(set_id: str, file: str = typer.Option(..., "--file", help="Number source settings as JSON.")) -> None:
    """Add a metric or artifact number to an indicator set."""
    _output(api_post(f"{BASE}/sets/{encode_segment(set_id)}/indicators", json=_body(file)))


@indicators_app.command("update")
def update_indicator(
    set_id: str,
    indicator_id: str,
    file: str = typer.Option(
        ..., "--file", help="Number settings with revision set to the parent set config_revision from sets show."
    ),
) -> None:
    """Replace an indicator's source and settings.

    Omit source to rename an automatic Home indicator; its source is fixed.
    """
    _output(
        api_put(f"{BASE}/sets/{encode_segment(set_id)}/indicators/{encode_segment(indicator_id)}", json=_body(file))
    )


@indicators_app.command("remove")
def remove_indicator(
    indicator_id: str,
    revision: int = typer.Option(..., min=1, help="Parent set config_revision from sets show."),
) -> None:
    """Remove an indicator you manage.

    An automatic Home indicator is also unpinned.
    """
    _output(api_delete(f"{BASE}/indicators/{encode_segment(indicator_id)}", params={"revision": revision}))


@monitoring_app.command("selection")
def selection(json_output: bool = typer.Option(False, "--json")) -> None:
    """Read which indicator sets and numbers you follow.

    Reads server app-state; no local copy is kept.
    """
    _output(api_get(f"{BASE}/selection"), json_output)


def _select(target_id: str, indicator: bool, selected: bool) -> None:
    _output(
        api_put(f"{BASE}/selection", json={"indicator_id" if indicator else "set_id": target_id, "selected": selected})
    )


@monitoring_app.command("follow")
def follow(
    target_id: str, indicator: bool = typer.Option(False, help="Follow one indicator instead of its whole set.")
) -> None:
    """Follow an indicator set or one number."""
    _select(target_id, indicator, True)


@monitoring_app.command("unfollow")
def unfollow(
    target_id: str, indicator: bool = typer.Option(False, help="Stop following one indicator instead of a set.")
) -> None:
    """Stop following an indicator set or one number.

    Stopping automatic Home tracking also removes the corresponding pins.
    """
    _select(target_id, indicator, False)


@monitoring_app.command("brief")
def brief(
    term: str = typer.Argument(""),
    limit: int = typer.Option(25, min=1, max=100),
    cursor: str | None = None,
    client_id: str = "default",
    json_output: bool = typer.Option(False, "--json"),
) -> None:
    """Read your latest numbers and contextual assessments.

    Reads server app-state; no local copy is kept.
    Does not mark anything delivered or acknowledged.
    """
    _output(
        api_get(
            f"{BASE}/brief",
            params={"query": term, "limit": limit, "client_id": client_id, **({"cursor": cursor} if cursor else {})},
        ),
        json_output,
    )


@monitoring_app.command("evaluate")
def evaluate(
    set_id: str, request_id: str | None = typer.Option(None, help="Reuse this request id when retrying.")
) -> None:
    """Request a new contextual assessment of an indicator set."""
    _output(api_post(f"{BASE}/sets/{encode_segment(set_id)}/evaluate", json={"request_id": request_id}))


@monitoring_app.command("evaluation")
def evaluation(evaluation_id: str, json_output: bool = typer.Option(False, "--json")) -> None:
    """Read a stored evaluation and its current state.

    Reads server app-state; no local copy is kept.
    """
    _output(api_get(f"{BASE}/evaluations/{encode_segment(evaluation_id)}"), json_output)


@findings_app.command("list")
def findings(
    set_id: str | None = None,
    finding_id: str | None = None,
    limit: int = typer.Option(25, min=1, max=100),
    cursor: str | None = None,
    json_output: bool = typer.Option(False, "--json"),
) -> None:
    """List findings you may read without changing their state.

    Reads server app-state; no local copy is kept.
    """
    params: dict[str, Any] = {"limit": limit}
    if set_id:
        params["set_id"] = set_id
    if cursor:
        params["cursor"] = cursor
    if finding_id:
        params["finding_id"] = finding_id
    _output(api_get(f"{BASE}/findings", params=params), json_output)


@findings_app.command("acknowledge")
def acknowledge(finding_id: str, revision: int = typer.Option(..., min=1)) -> None:
    """Acknowledge a finding without resolving the situation."""
    _output(
        api_post(f"{BASE}/findings/{encode_segment(finding_id)}/acknowledge", json={"attention_revision": revision})
    )


@findings_app.command("snooze")
def snooze(
    finding_id: str,
    revision: int = typer.Option(..., min=1),
    until: str = typer.Option(..., help="Future ISO timestamp including time zone."),
) -> None:
    """Snooze a known finding revision until a future time."""
    _output(
        api_put(
            f"{BASE}/findings/{encode_segment(finding_id)}/snooze",
            json={"attention_revision": revision, "until": until},
        )
    )


@findings_app.command("delivered")
def delivered(finding_id: str, revision: int = typer.Option(..., min=1), client_id: str = "default") -> None:
    """Record a finding revision actually shown to the person."""
    _output(
        api_post(
            f"{BASE}/deliveries",
            json={"client_id": client_id, "findings": [{"finding_id": finding_id, "attention_revision": revision}]},
        )
    )
