import json as _json
from typing import Optional

import typer

from cli.client import api_get, api_post

session_analysis_app = typer.Typer(
    help="Session analysis: the Conversation Taxonomy (admin only).", no_args_is_help=True
)

taxonomy_app = typer.Typer(
    help="Read and curate the Conversation Taxonomy: Themes, Categories and Topics.", no_args_is_help=True
)
session_analysis_app.add_typer(taxonomy_app, name="taxonomy")

_ROOT = "/api/admin/session-analysis/taxonomy"
_LIST_HINT = "Run `agnes admin session-analysis taxonomy list` to see node ids."
_EVENT_KINDS = ("created", "renamed", "moved", "merged", "split", "dormant", "reactivated", "retired")
_EVENT_KINDS_LIST = ", ".join(_EVENT_KINDS)


def _plain(value: object) -> str:
    text = str(value if value is not None else "")
    return "".join(ch for ch in text if ch == "\t" or (ch.isprintable() and ch not in "\r\n"))


def _echo_json(payload: object) -> None:
    typer.echo(_json.dumps(payload, indent=2, default=str))


def _fail(resp, what: str) -> None:
    try:
        detail = resp.json().get("detail")
    except Exception:  # noqa: BLE001
        detail = resp.text
    message = detail.get("message") if isinstance(detail, dict) else detail
    typer.echo(f"Failed to {what}: {_plain(message or resp.text)}", err=True)
    if resp.status_code == 404:
        typer.echo(_LIST_HINT, err=True)
    raise typer.Exit(1)


def _tree(days: int = 30) -> dict:
    resp = api_get(_ROOT, params={"days": days})
    if resp.status_code != 200:
        _fail(resp, "read the taxonomy")
    return resp.json()


def _resolve(ref: str) -> str:
    if len(ref) >= 32:
        return ref
    matches = [n["id"] for n in _tree()["nodes"] if n["id"].startswith(ref)]
    if len(matches) == 1:
        return matches[0]
    problem = "matches no live node" if not matches else f"matches {len(matches)} nodes; give more characters"
    typer.echo(f"Node id prefix {ref!r} {problem}.", err=True)
    typer.echo(_LIST_HINT, err=True)
    raise typer.Exit(1)


def _label(node: dict) -> str:
    status = "" if node.get("status") == "active" else f" [{node.get('status')}]"
    pinned = " (pinned)" if node.get("name_pinned") else ""
    name = _plain(node.get("name")) or "(unnamed)"
    health = node.get("health") or {}
    rate = health.get("success_rate")
    success = f", {rate:.0%} succeeded" if rate is not None else ""
    return f"{node['id'][:8]}  {name}{pinned}{status}  {node.get('conversations', 0)} conversations{success}"


def _rate(value: float | None) -> str:
    return "—" if value is None else f"{value:.0%}"


@taxonomy_app.command("list")
def taxonomy_list(
    days: int = typer.Option(30, "--days", min=1, max=365, help="Window for each node's success rate."),
    as_json: bool = typer.Option(False, "--json"),
):
    """Show the taxonomy as a tree: Themes, their Categories, and their Topics."""
    data = _tree(days)
    if as_json:
        _echo_json(data)
        return
    nodes = data.get("nodes") or []
    if not nodes:
        typer.echo("No Conversation Taxonomy yet: it appears once a clustering run has been fitted and named.")
    children: dict = {}
    for node in nodes:
        children.setdefault(node.get("parent_id"), []).append(node)
    known = {node["id"] for node in nodes}
    shown: set = set()

    def walk(node: dict, depth: int) -> None:
        shown.add(node["id"])
        typer.echo("  " * depth + _label(node))
        for child in sorted(children.get(node["id"], []), key=lambda n: -int(n.get("conversations") or 0)):
            walk(child, depth + 1)

    for level in ("theme", "category", "topic"):
        roots = [n for n in nodes if n["level"] == level and n.get("parent_id") not in known and n["id"] not in shown]
        if roots and level != "theme":
            typer.echo(f"Without a parent ({level}s):")
        for node in sorted(roots, key=lambda n: -int(n.get("conversations") or 0)):
            walk(node, 1 if level != "theme" else 0)
    placement = data.get("placement") or {}
    typer.echo(
        f"Placed: {placement.get('placed', 0)}  Unplaced: {placement.get('unplaced', 0)}"
        f"  Probe & test: {placement.get('probe', 0)}"
    )


@taxonomy_app.command("show")
def taxonomy_show(
    node: str = typer.Argument(..., help="Node id, or a unique prefix of a live node's id."),
    limit: int = typer.Option(20, "--limit", min=0, max=200, help="Member conversations to show."),
    days: int = typer.Option(30, "--days", min=1, max=365, help="Window for the node's health."),
    as_json: bool = typer.Option(False, "--json"),
):
    """Show one node: its path, children, health and member conversations."""
    node_id = _resolve(node)
    resp = api_get(f"{_ROOT}/nodes/{node_id}", params={"limit": limit, "days": days})
    if resp.status_code != 200:
        _fail(resp, "read the node")
    data = resp.json()
    if as_json:
        _echo_json(data)
        return
    current = data["node"]
    path = " > ".join(_plain(p.get("name")) or "(unnamed)" for p in data.get("path") or [])
    typer.echo(f"{current['level'].capitalize()}: {_label(current)}")
    if path:
        typer.echo(f"Path: {path}")
    if current.get("description"):
        typer.echo(f"Description: {_plain(current['description'])}")
    impact = current.get("impact")
    if impact:
        typer.echo(
            f"Memory impact: {impact['attributed']} used an item, {_rate(impact['attributed_success_rate'])} succeeded;"
            f" {impact['unattributed']} in the same Topics used none, {_rate(impact['unattributed_success_rate'])} succeeded"
        )
    for child in data.get("children") or []:
        typer.echo(f"  {_label(child)}")
    conversations = data.get("conversations") or []
    if conversations:
        typer.echo(f"Conversations ({len(conversations)} of {data.get('conversations_total', 0)}):")
    for row in conversations:
        verdict = {True: "succeeded", False: "failed"}.get(row.get("task_succeeded"), "unknown")
        typer.echo(
            f"  {_plain(row.get('source'))}/{_plain(row.get('thread_id'))} [{verdict}] {_plain(row.get('task_label'))}"
        )


@taxonomy_app.command("events")
def taxonomy_events(
    since: Optional[str] = typer.Option(None, "--since", help="Only events on or after this day (YYYY-MM-DD)."),
    until: Optional[str] = typer.Option(None, "--until", help="Only events before this day (YYYY-MM-DD)."),
    kind: Optional[list[str]] = typer.Option(None, "--kind", help=f"Repeatable: {_EVENT_KINDS_LIST}."),
    node: Optional[str] = typer.Option(None, "--node", help="Only events naming this node (id or prefix)."),
    limit: int = typer.Option(200, "--limit", min=1, max=1000),
    as_json: bool = typer.Option(False, "--json"),
):
    """List taxonomy events, newest first."""
    for value in kind or []:
        if value not in _EVENT_KINDS:
            typer.echo(f"Unknown kind {value!r}: expected one of {', '.join(_EVENT_KINDS)}", err=True)
            raise typer.Exit(2)
    params: dict = {"limit": limit}
    if since:
        params["since"] = since
    if until:
        params["until"] = until
    if kind:
        params["kind"] = kind
    if node:
        params["node_id"] = _resolve(node)
    resp = api_get(f"{_ROOT}/events", params=params)
    if resp.status_code != 200:
        _fail(resp, "list taxonomy events")
    data = resp.json()
    if as_json:
        _echo_json(data)
        return
    events = data.get("events") or []
    if not events:
        typer.echo("No taxonomy events in that range.")
    for event in events:
        actor = f"admin {_plain(event['actor_user_id'])}" if event.get("actor_user_id") else "job"
        change = _json.dumps({"before": event.get("before"), "after": event.get("after")}, default=str)
        typer.echo(
            f"{_plain(event['created_at'])}  {event['kind']:<11} {event['node_id'][:8]}  by {actor}  {_plain(change)}"
        )


def _edit(node: str, verb: str, body: dict | None, as_json: bool) -> None:
    node_id = _resolve(node)
    resp = api_post(f"{_ROOT}/nodes/{node_id}/{verb}", json=body or {})
    if resp.status_code != 200:
        _fail(resp, f"{verb} the node")
    data = resp.json()
    if as_json:
        _echo_json(data)
        return
    outcome = "Done" if data.get("changed") else "No change"
    typer.echo(f"{outcome}: {_label(data['node'])}")


@taxonomy_app.command("rename")
def taxonomy_rename(
    node: str = typer.Argument(..., help="Node id, or a unique prefix."),
    name: str = typer.Argument(..., help="The new name. Renaming pins it, so later regroupings keep it."),
    description: Optional[str] = typer.Option(None, "--description", help="A new description, 1-2 sentences."),
    as_json: bool = typer.Option(False, "--json"),
):
    """Rename a Theme, Category or Topic and pin the name."""
    body: dict = {"name": name}
    if description is not None:
        body["description"] = description
    _edit(node, "rename", body, as_json)


@taxonomy_app.command("move")
def taxonomy_move(
    node: str = typer.Argument(..., help="The Topic or Category to move (id or prefix)."),
    parent: str = typer.Argument(..., help="The Category (for a Topic) or Theme (for a Category) to move it under."),
    as_json: bool = typer.Option(False, "--json"),
):
    """Move a Topic to another Category, or a Category to another Theme."""
    _edit(node, "move", {"parent_id": _resolve(parent)}, as_json)


@taxonomy_app.command("merge")
def taxonomy_merge(
    node: str = typer.Argument(..., help="The node to merge away (id or prefix)."),
    into: str = typer.Argument(..., help="The surviving node at the same level (id or prefix)."),
    as_json: bool = typer.Option(False, "--json"),
):
    """Merge one node into another at the same level; children move to the survivor."""
    _edit(node, "merge", {"into_id": _resolve(into)}, as_json)


@taxonomy_app.command("retire")
def taxonomy_retire(
    node: str = typer.Argument(..., help="The node to retire (id or prefix)."),
    as_json: bool = typer.Option(False, "--json"),
):
    """Retire a node; its children lose their parent.

    Its conversations are Unplaced until a later regrouping places them again.
    """
    _edit(node, "retire", None, as_json)


@taxonomy_app.command("rebuild")
def taxonomy_rebuild(as_json: bool = typer.Option(False, "--json")):
    """Queue a rebuild of the Categories and Themes. Pinned nodes stay where they are."""
    resp = api_post(f"{_ROOT}/rebuilds")
    if resp.status_code != 200:
        _fail(resp, "queue the rebuild")
    data = resp.json()
    if as_json:
        _echo_json(data)
        return
    if data.get("status") == "enqueued":
        typer.echo("Rebuild queued. Follow it with `agnes admin session-analysis taxonomy events --since <today>`.")
    else:
        typer.echo(f"Not queued: {_plain(data.get('reason'))}")
        raise typer.Exit(1)


@taxonomy_app.command("refit")
def taxonomy_refit(as_json: bool = typer.Option(False, "--json")):
    """Queue a cold refit: regroup conversations into Topics from scratch.

    The new Topics are matched back onto the taxonomy and named.
    """
    resp = api_post("/api/admin/session-analysis/topics/refit", params={"cold": "true"})
    if resp.status_code != 200:
        _fail(resp, "queue the cold refit")
    data = resp.json()
    if as_json:
        _echo_json(data)
        return
    if data.get("status") == "enqueued":
        typer.echo("Cold refit queued. Naming follows the fit automatically.")
    else:
        typer.echo(f"Not queued ({data.get('status')}): {_plain(data.get('reason'))}")
        raise typer.Exit(1)
