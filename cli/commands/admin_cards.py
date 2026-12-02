from __future__ import annotations

import json
from typing import Any

import typer

from cli.client import api_get, error_detail

admin_cards_app = typer.Typer(
    help="Show how chat approvals and questions are answered.",
    no_args_is_help=True,
)


_PUSH_LABELS = {"inbox": "inbox item", "inbox_summary": "inbox summary"}


def _seconds(value: float | None) -> str:
    return "n/a" if value is None else f"{value:.0f} s"


def _lines(data: dict[str, Any]) -> list[str]:
    lines = [f"Chat cards raised in the last {data['days']} days", ""]
    for row in data["kinds"]:
        lines.append(
            f"{row['kind']}: {row['raised']} raised, {row['answered_by_people']} answered by people "
            f"(median {_seconds(row['median_seconds'])}, p90 {_seconds(row['p90_seconds'])}), "
            f"{row['pending']} pending, {row['unknown']} unknown"
        )
        for outcome in data["outcomes"]:
            if outcome["kind"] != row["kind"]:
                continue
            surface = f" from {outcome['surface']}" if outcome["surface"] else ""
            timing = ""
            if outcome["median_seconds"] is not None:
                timing = f", median {_seconds(outcome['median_seconds'])}, p90 {_seconds(outcome['p90_seconds'])}"
            lines.append(f"  {outcome['outcome']}{surface}: {outcome['cards']}{timing}")
    if not data["kinds"]:
        lines.append("No cards were raised in this period.")
    lines += [
        "",
        f"Push notifications since {str(data['pushes_since'])[:16]} UTC, phones still registered (kept for 30 days):",
    ]
    for row in data["pushes"]:
        label = _PUSH_LABELS.get(row["kind"], row["kind"])
        lines.append(f"  {label}: {row['sent']} sent, {row['opened']} opened")
    if not data["pushes"]:
        lines.append("  none")
    lines += ["", "source: server"]
    return lines


@admin_cards_app.command("report")
def report(
    days: int = typer.Option(7, "--days", min=1, max=365, help="How many days back to count."),
    as_json: bool = typer.Option(False, "--json", help="Emit raw JSON instead of a summary."),
) -> None:
    """Show how fast and where chat approvals and questions are answered.

    Per kind: how many were raised, answered by a person, still pending or of unknown outcome, and the median and 90th percentile time to an answer, split by outcome and by the client that answered. Also how many push notifications were sent in the period and how many of those were opened; only phones that are still registered are counted, and at most 30 days back.
    Server-only: the server records these numbers and they are never pulled locally.
    """
    resp = api_get("/api/admin/cards/report", params={"days": days})
    if resp.status_code == 501:
        typer.echo("This server keeps no card numbers (it needs the Postgres app-state backend).", err=True)
        raise typer.Exit(1)
    if resp.status_code != 200:
        typer.echo(f"Error ({resp.status_code}): {error_detail(resp)}", err=True)
        raise typer.Exit(1)
    data = {**resp.json(), "origin": "server"}
    if as_json:
        typer.echo(json.dumps(data, indent=2, default=str))
        return
    for line in _lines(data):
        typer.echo(line)
