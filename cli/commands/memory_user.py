import json as _json

import typer

from cli.client import api_delete, api_get, api_post, api_put, error_detail
from cli.query_hints import memory_item_not_received_hint

memory_app = typer.Typer(help="Corporate memory you receive", no_args_is_help=True)

items_app = typer.Typer(help="The memory items Agnes uses when it answers you", no_args_is_help=True)
memory_app.add_typer(items_app, name="items")


def _plain(value: object) -> str:
    text = str(value or "")
    return "".join(ch for ch in text if ch == "\t" or (ch.isprintable() and ch not in "\r\n"))


def _fail(resp, what: str) -> None:
    if resp.status_code == 404:
        typer.echo(f"Failed to {what}: {memory_item_not_received_hint()}", err=True)
    else:
        typer.echo(f"Failed to {what}: {error_detail(resp)}", err=True)
    raise typer.Exit(1)


def _line(item: dict) -> str:
    domains = ", ".join(_plain(d) for d in item.get("domain_names") or []) or "no domain"
    dismissed = " (dismissed)" if item.get("dismissed") else ""
    count = int(item.get("evidence_count") or 0)
    taught = f"taught in {count} conversation{'' if count == 1 else 's'}"
    return (
        f"{_plain(item.get('id'))}{dismissed}  {_plain(item.get('title'))} [{domains}; {taught}]\n"
        f"    {_plain(item.get('statement'))}"
    )


@items_app.command("list")
def items_list(
    include_dismissed: bool = typer.Option(False, "--include-dismissed", help="Also list the items you dismissed"),
    as_json: bool = typer.Option(False, "--json"),
):
    """List the memory items you receive."""
    resp = api_get("/api/memory/received", params={"include_dismissed": str(include_dismissed).lower()})
    if resp.status_code != 200:
        _fail(resp, "list memory items")
    data = resp.json()
    if as_json:
        typer.echo(_json.dumps(data, indent=2))
        return
    items = data.get("items") or []
    if not items:
        typer.echo("You receive no memory items.")
        return
    for item in items:
        typer.echo(_line(item))


def _show(resp, what: str, as_json: bool) -> None:
    if resp.status_code != 200:
        _fail(resp, what)
    data = resp.json()
    typer.echo(_json.dumps(data, indent=2) if as_json else _line(data))


@items_app.command("dismiss")
def items_dismiss(
    item_id: str = typer.Argument(..., help="Memory item id"), as_json: bool = typer.Option(False, "--json")
):
    """Stop an item reaching you. It still reaches everyone else."""
    _show(api_put(f"/api/memory/received/{item_id}/dismissal"), "dismiss memory item", as_json)


@items_app.command("restore")
def items_restore(
    item_id: str = typer.Argument(..., help="Memory item id"), as_json: bool = typer.Option(False, "--json")
):
    """Undo a dismissal, so the item reaches you again."""
    resp = api_delete(f"/api/memory/received/{item_id}/dismissal")
    if resp.status_code != 204:
        _fail(resp, "restore memory item")
    typer.echo(_json.dumps({"id": item_id, "dismissed": False}) if as_json else f"Restored {_plain(item_id)}.")


@items_app.command("report")
def items_report(
    item_id: str = typer.Argument(..., help="Memory item id"),
    note: str = typer.Option(..., "--note", help="What is wrong or missing"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Report a problem with an item. A reviewer sees it as a correction."""
    resp = api_post(f"/api/memory/received/{item_id}/reports", json={"note": note})
    if resp.status_code != 202:
        _fail(resp, "report memory item")
    if as_json:
        typer.echo(_json.dumps(resp.json(), indent=2))
        return
    typer.echo("Thanks. A reviewer will look at it.")
