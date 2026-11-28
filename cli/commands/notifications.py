from __future__ import annotations

import json as json_lib

import typer

from cli.api_paths import encode_segment
from cli.client import api_delete, api_get, api_post, error_detail

notifications_app = typer.Typer(help="Your notification inbox: what happened, why you got it, where to act.")


def _fail(resp) -> None:
    if resp.status_code == 501:
        typer.echo("This server keeps no notification inbox (it needs the Postgres app-state backend).", err=True)
    else:
        typer.echo(f"Failed: {error_detail(resp)}", err=True)
    raise typer.Exit(1)


@notifications_app.command("list")
def notifications_list(
    unread: bool = typer.Option(False, "--unread", help="Only unread notifications"),
    limit: int = typer.Option(50, "--limit", min=1, max=200, help="Max notifications"),
    before: str = typer.Option(None, "--before", help="Cursor printed by the previous page"),
    needs_you: bool = typer.Option(False, "--needs-you", help="Only work still waiting on you"),
    updates: bool = typer.Option(False, "--updates", help="Only notifications that ask nothing of you"),
    json: bool = typer.Option(False, "--json", help="Emit raw JSON"),
) -> None:
    """List your notifications, most recent first.

    Items marked ``!`` still need you: reading them does not change that, only
    handling the work does. Server-only: the inbox is server app-state and is
    never pulled locally.
    """
    if needs_you and updates:
        typer.echo("Choose one of --needs-you or --updates.", err=True)
        raise typer.Exit(2)
    params: dict[str, object] = {"limit": limit}
    if unread:
        params["unread"] = "true"
    if before:
        params["before"] = before
    if needs_you or updates:
        params["section"] = "needs_you" if needs_you else "updates"
    resp = api_get("/api/notifications", params=params)
    if resp.status_code != 200:
        _fail(resp)
    data = resp.json()
    items = data.get("items", [])
    if json:
        typer.echo(json_lib.dumps({**data, "source": "server"}, indent=2, default=str))
        return
    if not items:
        typer.echo("No unread notifications." if unread else "No notifications.")
        typer.echo("source: server")
        return
    for item in items:
        mark = "!" if item.get("needs_you") else " " if item.get("read_at") or item.get("resolved_at") else "*"
        handled = "  (handled)" if item.get("resolved_at") else ""
        typer.echo(f"{mark} {item['id']}  {str(item.get('created_at', ''))[:16]}  {item.get('title', '')}{handled}")
        typer.echo(f"    {item.get('reason', '')}")
        if item.get("url"):
            typer.echo(f"    {item['url']}")
    if data.get("next_cursor"):
        flags = " --needs-you" if needs_you else " --updates" if updates else ""
        typer.echo(f"Older notifications: agnes notifications list{flags} --before {data['next_cursor']}")
    typer.echo("Mark one read with: agnes notifications read <id>")
    typer.echo("source: server")


@notifications_app.command("show")
def notifications_show(
    notification_id: str = typer.Argument(..., help="The notification's id, as `agnes notifications list` prints it"),
    json: bool = typer.Option(False, "--json", help="Emit raw JSON"),
) -> None:
    """Show one of your notifications, read from the server."""
    resp = api_get(f"/api/notifications/{encode_segment(notification_id)}")
    if resp.status_code == 404:
        typer.echo(f"No notification '{notification_id}' in your inbox. See `agnes notifications list`.", err=True)
        raise typer.Exit(1)
    if resp.status_code != 200:
        _fail(resp)
    item = resp.json()
    if json:
        typer.echo(json_lib.dumps({**item, "source": "server"}, indent=2, default=str))
        return
    typer.echo(f"{item['id']}  {str(item.get('created_at', ''))[:16]}  {item.get('title', '')}")
    typer.echo(f"    {item.get('reason', '')}")
    if item.get("body"):
        typer.echo(f"    {item['body']}")
    if item.get("url"):
        typer.echo(f"    {item['url']}")
    if item.get("deadline"):
        typer.echo(f"    deadline {str(item['deadline'])[:16]}")
    if item.get("resolved_at"):
        typer.echo(f"    handled: {item.get('resolution') or 'yes'}")
    typer.echo("source: server")


@notifications_app.command("read")
def notifications_read(
    notification_id: str = typer.Argument(None, help="The notification's id, as `agnes notifications list` prints it"),
    all_: bool = typer.Option(False, "--all", help="Mark every notification as read"),
    needs_you: bool = typer.Option(False, "--needs-you", help="With --all: only work still waiting on you"),
    updates: bool = typer.Option(False, "--updates", help="With --all: only notifications that ask nothing of you"),
    json: bool = typer.Option(False, "--json", help="Emit raw JSON"),
) -> None:
    """Mark one notification, or all of them, as read."""
    if all_ == bool(notification_id):
        typer.echo("Give either a notification id or --all.", err=True)
        raise typer.Exit(2)
    if (needs_you or updates) and not all_:
        typer.echo("--needs-you and --updates go with --all.", err=True)
        raise typer.Exit(2)
    if needs_you and updates:
        typer.echo("Choose one of --needs-you or --updates.", err=True)
        raise typer.Exit(2)
    if all_:
        section = "needs_you" if needs_you else "updates" if updates else None
        resp = api_post("/api/notifications/read-all", params={"section": section} if section else None)
    else:
        resp = api_post(f"/api/notifications/{encode_segment(notification_id)}/read")
    if resp.status_code == 404:
        typer.echo(f"No notification '{notification_id}' in your inbox. See `agnes notifications list`.", err=True)
        raise typer.Exit(1)
    if resp.status_code != 200:
        _fail(resp)
    data = resp.json()
    if json:
        typer.echo(json_lib.dumps(data, indent=2))
    elif all_:
        typer.echo(f"Marked {data.get('marked', 0)} notification(s) as read.")
    else:
        typer.echo("Marked as read.")


@notifications_app.command("unread")
def notifications_unread(
    notification_id: str = typer.Argument(..., help="The notification's id, as `agnes notifications list` prints it"),
    json: bool = typer.Option(False, "--json", help="Emit raw JSON"),
) -> None:
    """Mark one notification as unread again."""
    resp = api_post(f"/api/notifications/{encode_segment(notification_id)}/unread")
    if resp.status_code == 404:
        typer.echo(f"No notification '{notification_id}' in your inbox. See `agnes notifications list`.", err=True)
        raise typer.Exit(1)
    if resp.status_code != 200:
        _fail(resp)
    if json:
        typer.echo(json_lib.dumps(resp.json(), indent=2))
    else:
        typer.echo("Marked as unread.")


@notifications_app.command("delete")
def notifications_delete(
    notification_id: str = typer.Argument(None, help="The notification's id, as `agnes notifications list` prints it"),
    read: bool = typer.Option(False, "--read", help="Delete every update you have already read"),
    updates: bool = typer.Option(False, "--updates", help="With --read: the updates section"),
    json: bool = typer.Option(False, "--json", help="Emit raw JSON"),
) -> None:
    """Delete one notification, or every update you have already read.

    Work that still waits on you cannot be deleted until it is handled.
    """
    if read == bool(notification_id):
        typer.echo("Give either a notification id or --read --updates.", err=True)
        raise typer.Exit(2)
    if read and not updates:
        typer.echo("--read goes with --updates.", err=True)
        raise typer.Exit(2)
    if read:
        resp = api_delete("/api/notifications", params={"section": "updates", "read": "true"})
    else:
        resp = api_delete(f"/api/notifications/{encode_segment(notification_id)}")
    if resp.status_code == 404:
        typer.echo(f"No notification '{notification_id}' in your inbox. See `agnes notifications list`.", err=True)
        raise typer.Exit(1)
    if resp.status_code not in (200, 204):
        _fail(resp)
    data = {"deleted": resp.json().get("deleted", 0)} if read else {"id": notification_id, "deleted": True}
    if json:
        typer.echo(json_lib.dumps(data, indent=2))
    elif read:
        typer.echo(f"Deleted {data.get('deleted', 0)} read update(s).")
    else:
        typer.echo("Deleted.")


@notifications_app.command("count")
def notifications_count(
    json: bool = typer.Option(
        False,
        "--json",
        help="Emit {count, needs_you, needs_you_new, needs_you_badge, needs_fixing, updates_unread, source}",
    ),
) -> None:
    """What the bell counts: work waiting on you, how much of it is new, and unread updates.

    ``count`` is every unread notification still waiting to be handled;
    ``needs_you`` is the work waiting on you by name, read or not, one per row,
    and ``needs_you_new`` how many items of it arrived or came back since you last
    ran ``agnes notifications seen``; ``needs_you_badge`` is the same without
    roll-up rows; ``needs_fixing`` is shared admin work (admin queues, service
    problems), one per queue, never part of ``needs_you``; ``updates_unread``
    counts unread items that ask nothing of you. Server-only: the inbox is server app-state and is
    never pulled locally.
    """
    resp = api_get("/api/notifications/unread-count")
    if resp.status_code != 200:
        _fail(resp)
    data = resp.json()
    if json:
        typer.echo(json_lib.dumps({**data, "source": "server"}, indent=2))
        return
    typer.echo(f"Needs you: {data.get('needs_you', 0)} ({data.get('needs_you_new', 0)} new)")
    if data.get("needs_fixing"):
        typer.echo(f"Needs fixing (shared admin work, not counted above): {data['needs_fixing']}")
    typer.echo(f"Unread updates: {data.get('updates_unread', 0)}")
    typer.echo(f"Unread in total: {data.get('count', 0)}")
    typer.echo("source: server")


@notifications_app.command("seen")
def notifications_seen(
    json: bool = typer.Option(False, "--json", help="Emit {seen: true}"),
) -> None:
    """Record that you have just looked at your Inbox.

    Only the "new" count moves: nothing is marked read and nothing is
    handled, so work that waits on you keeps waiting until it is done.
    """
    resp = api_post("/api/notifications/seen")
    if resp.status_code not in (200, 204):
        _fail(resp)
    if json:
        typer.echo(json_lib.dumps({"seen": True}, indent=2))
    else:
        typer.echo("Inbox marked as seen. Nothing was marked read or handled.")
