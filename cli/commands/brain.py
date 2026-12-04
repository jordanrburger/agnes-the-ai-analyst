from __future__ import annotations

import json
from typing import Any

import typer

from cli.client import api_get, error_detail, error_detail_object
from cli.lib.terminal_text import terminal_plain

brain_app = typer.Typer(
    help=(
        "See what your Brain holds.\n\n"
        "The Brain lives only on the server, so there is no --scope; text output ends with source: server and "
        "--json labels origin: server."
    ),
    no_args_is_help=True,
)

_DISABLED = "brain_home_disabled"


def _plain(value: object) -> str:
    return " ".join(terminal_plain(str(value if value is not None else "")).split())


def _many(count: int, one: str, many: str) -> str:
    return f"{count} {one if count == 1 else many}"


def _counted(row: dict[str, Any]) -> str:
    if row.get("count") is None:
        return ""
    return f"  {row['count']} {_plain(row.get('noun') or '')}".rstrip()


def _lines(body: dict[str, Any], link: Any) -> list[str]:
    out: list[str] = []
    for part in body.get("parts") or []:
        pages = part.get("pages") or []
        if not pages:
            continue
        out.append(_plain(part["label"]))
        for page in pages:
            out.append(f"  {_plain(page['label'])}{_counted(page)}  {link(page['href'])}")
            for sub in page.get("sub_pages") or []:
                out.append(f"    {_plain(sub['label'])}{_counted(sub)}  {link(sub['href'])}")
    waiting = body.get("waiting") or {}
    out.append(f"Waiting for you: {waiting.get('count', 0)}  {link(waiting.get('href') or '/knowledge/review')}")
    domains = body.get("domains") or []
    if domains:
        out.append("Your domains")
        for domain in domains:
            out.append(
                f"  {_plain(domain['name'])}  {_many(domain['facts'], 'fact', 'facts')}, "
                f"{_many(domain['metrics'], 'metric', 'metrics')}  "
                f"{link(domain['href'])}"
            )
    admin = body.get("admin")
    if admin:
        totals = admin.get("totals") or {}
        shown = [
            _many(totals[key], one, many)
            for key, one, many in (
                ("facts", "fact", "facts"),
                ("brain_pages", "Brain page", "Brain pages"),
                ("domains", "domain", "domains"),
                ("proposals_waiting", "proposal waiting", "proposals waiting"),
            )
            if totals.get(key) is not None
        ]
        out.append("Everyone (admins): " + (", ".join(shown) or "nothing counted"))
        score = admin.get("brain_score")
        if score and score.get("score") is not None:
            change = score.get("change")
            delta = f" ({change:+d} since the last run)" if isinstance(change, int) else ""
            out.append(f"Brain Score: {score['score']}{delta}, {_plain(score['title'])}")
        if admin.get("conversations_analysed") is not None:
            out.append(f"Conversations analysed: {admin['conversations_analysed']}")
    return out


@brain_app.command("overview")
def overview(as_json: bool = typer.Option(False, "--json", help="Print the server's answer as JSON.")):
    """Show what your Brain holds, part by part, and what waits for you.

    Counts only what you may read: company memory facts that reach you, your notes, metrics, terms, models,
    certified queries and Brain pages, plus your domains. Admins also get totals across all people, the Brain
    Score and the conversations analysed. The Brain lives only on the server, so there is no --scope.
    """
    from cli.config import conversation_link

    resp = api_get("/api/brain/overview")
    if resp.status_code != 200:
        typer.echo(f"Failed: {_plain(error_detail(resp))}", err=True)
        detail = error_detail_object(resp)
        if resp.status_code == 404 and isinstance(detail, dict) and detail.get("error") == _DISABLED:
            typer.echo("Brain home is switched off on this server.", err=True)
        raise typer.Exit(1)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps({**body, "origin": "server"}, indent=2))
        return
    for line in _lines(body, lambda href: conversation_link(href, None) or href):
        typer.echo(line)
    typer.echo("source: server")
