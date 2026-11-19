import json as _json
from datetime import UTC, datetime
from typing import Optional

import typer

from cli.client import api_get, api_post

session_analysis_app = typer.Typer(
    help="Session analysis: its status and the Conversation Taxonomy (admin only).", no_args_is_help=True
)

taxonomy_app = typer.Typer(
    help="Read and curate the Conversation Taxonomy: Themes, Categories and Topics.", no_args_is_help=True
)
session_analysis_app.add_typer(taxonomy_app, name="taxonomy")

_ROOT = "/api/admin/session-analysis/taxonomy"
_LIST_HINT = "Run `agnes admin session-analysis taxonomy list` to see node ids."
_MIN_RATE_COUNT = 10
_EVENT_KINDS = ("created", "renamed", "description_changed", "moved", "merged", "split", "dormant", "reactivated", "retired")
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
    disabled = isinstance(detail, dict) and detail.get("code") == "session_analysis_hierarchy_disabled"
    if resp.status_code == 404 and not disabled:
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


def _window_count(node: dict) -> int:
    return int((node.get("health") or {}).get("conversations") or 0)


def _label(node: dict) -> str:
    status = "" if node.get("status") == "active" else f" [{node.get('status')}]"
    pinned = " (pinned)" if node.get("name_pinned") else ""
    name = _plain(node.get("name")) or "(unnamed)"
    health = node.get("health")
    if health is None:
        return f"{node['id'][:8]}  {name}{pinned}{status}  {node.get('conversations', 0)} all time"
    count = _window_count(node)
    succeeded = int(health.get("succeeded") or 0)
    success = f", {succeeded} succeeded" if count else ""
    if count >= _MIN_RATE_COUNT:
        success = f", {succeeded / count:.0%} succeeded"
    return (
        f"{node['id'][:8]}  {name}{pinned}{status}  {count} conversation{'' if count == 1 else 's'}{success}"
        f"  ({node.get('conversations', 0)} all time)"
    )


def _rate(value: float | None) -> str:
    return "—" if value is None else f"{value:.0%}"


def _waiting_since(stamp: str) -> str:
    waited = datetime.now(UTC) - datetime.fromisoformat(stamp)
    hours = int(waited.total_seconds() // 3600)
    if hours >= 48:
        return f"{hours // 24} days"
    if hours >= 1:
        return f"{hours} h"
    return f"{max(int(waited.total_seconds() // 60), 0)} min"


@session_analysis_app.command("correct-refusals")
def correct_refusals(
    store: bool = typer.Option(False, "--store", help="Store the marks. Without it nothing is written."),
    limit: int = typer.Option(50, "--limit", min=1, max=500, help="How many unchecked failed conversations to read."),
    as_json: bool = typer.Option(False, "--json"),
):
    """Check failed conversations for a Correct Refusal.

    A Correct Refusal is a failed conversation in which the assistant rightly withheld what was asked.
    Each conversation costs one small AI call on its stored summary. By default this is a dry run that
    reports the labels, tokens and cost and writes nothing; `--store` saves the marks.
    """
    resp = api_post(
        "/api/admin/session-analysis/correct-refusal-checks",
        params={"dry_run": "false" if store else "true", "limit": limit},
        timeout=600.0,
    )
    if resp.status_code != 200:
        typer.echo(f"Error {resp.status_code}: {resp.text}", err=True)
        raise typer.Exit(1)
    body = resp.json()
    if as_json:
        typer.echo(_json.dumps(body, indent=2))
        return
    flagged = sum(1 for row in body["results"] if row["correct_refusal"])
    mode = "Dry run, nothing stored" if body["dry_run"] else f"Stored {body['marked']} mark(s)"
    typer.echo(
        f"{mode}. Read {body['checked']} conversation(s) on {body['model'] or 'unknown model'}: "
        f"{flagged} Correct Refusal(s). {body['calls']} call(s), {body['failed_calls']} failed, "
        f"{body['input_tokens']} input and {body['output_tokens']} output token(s), ${body['cost_usd']:.4f}."
    )


@session_analysis_app.command("status")
def status(as_json: bool = typer.Option(False, "--json")):
    """Show whether session analysis runs, its schedule and how many sessions wait.

    Waiting counts sessions in the session store that have been quiet for 30
    minutes and are not yet analysed at their latest revision. Skipped as
    unchanged counts new revisions recorded in the last 7 days with no AI
    call, because they render the same prompt as the analysed one. Server-only:
    the schedule, the analysed rows and the queue live on the server, so there
    is no local copy and no --scope. Text output ends with `source: server`.
    """
    resp = api_get("/api/admin/session-analysis/status")
    if resp.status_code != 200:
        _fail(resp, "read the session analysis status")
    data = resp.json()
    if as_json:
        _echo_json(data)
        return
    if not data.get("enabled"):
        typer.echo("Session analysis is off.")
    else:
        typer.echo(f"Corpora: {', '.join(data.get('corpora') or []) or '-'}")
        typer.echo(f"Model: {_plain(data.get('model'))}")
        typer.echo(
            f"Runs every {_plain(data.get('interval_label') or '-')}, up to "
            f"{data.get('max_conversations_per_run') or '-'} conversations per run"
        )
        typer.echo(f"Analysed: {data.get('analyzed_count', 0)}")
        waiting = data.get("waiting_count")
        if waiting is None:
            typer.echo("Waiting: unknown")
        elif waiting and data.get("oldest_waiting_at"):
            typer.echo(f"Waiting: {waiting}, the oldest for {_waiting_since(data['oldest_waiting_at'])}")
        else:
            typer.echo(f"Waiting: {waiting}")
        skipped = data.get("skipped_unchanged_7d")
        if skipped is not None:
            last_skip = data.get("last_skip_at")
            suffix = f", the last at {_plain(last_skip)}" if skipped and last_skip else ""
            typer.echo(f"Skipped as unchanged in 7 days: {skipped}{suffix}")
        typer.echo(f"Last run: {_plain(data.get('last_analyst_run') or 'never')}")
    typer.echo("source: server")


@taxonomy_app.command("list")
def taxonomy_list(
    days: int = typer.Option(
        30, "--days", min=1, max=365, help="Window for each node's conversations and success rate."
    ),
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
        for child in sorted(children.get(node["id"], []), key=lambda n: -_window_count(n)):
            walk(child, depth + 1)

    for level in ("theme", "category", "topic"):
        roots = [n for n in nodes if n["level"] == level and n.get("parent_id") not in known and n["id"] not in shown]
        if roots and level != "theme":
            typer.echo(f"Without a parent ({level}s):")
        for node in sorted(roots, key=lambda n: -_window_count(n)):
            walk(node, 1 if level != "theme" else 0)
    placement = data.get("placement") or {}
    typer.echo(
        f"All time: Placed: {placement.get('placed', 0)}  Unplaced: {placement.get('unplaced', 0)}"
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
            f"Success with and without a memory item: {impact['attributed']} reached by an item,"
            f" {_rate(impact['attributed_success_rate'])} succeeded;"
            f" {impact['unattributed']} in the same Topics reached by none, {_rate(impact['unattributed_success_rate'])} succeeded"
            " (not a measure of effect: who an item reaches isn't random)"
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


findings_app = typer.Typer(
    help="Topic Findings: Conversation Topics, Categories and agents that need attention.", no_args_is_help=True
)
session_analysis_app.add_typer(findings_app, name="findings")

_FINDING_KINDS = ("low_success", "recurring_missing_knowledge", "repeated_teaching", "agent_low_success")
_FINDING_LEVELS = ("topic", "category", "agent")
_FINDING_STATUSES = ("open", "acted", "dismissed", "resolved")
_FINDING_KINDS_LIST = ", ".join(_FINDING_KINDS)
_FINDING_STATUSES_LIST = ", ".join(_FINDING_STATUSES)
_FINDING_LIST_HINT = "Run `agnes admin session-analysis findings list` to see finding ids."


def _check_choices(values: list[str] | None, allowed: tuple[str, ...], what: str) -> None:
    for value in values or []:
        if value not in allowed:
            typer.echo(f"Unknown {what} {value!r}: expected one of {', '.join(allowed)}", err=True)
            raise typer.Exit(2)


def _qualification_summary(finding: dict) -> str | None:
    qualification = finding.get("qualification")
    if not qualification:
        return None
    if qualification.get("qualifies"):
        return "qualifies for an Instruction Proposal"
    failed = [rule for rule, ok in (qualification.get("rules") or {}).items() if not ok]
    waiting = qualification.get("waiting_on") or []
    detail = f"; waiting on {', '.join(p[:8] for p in waiting)}" if waiting else ""
    return f"does not qualify yet: {', '.join(failed)}{detail}"


def _finding_summary(finding: dict) -> str:
    metrics = finding.get("metrics") or {}
    kind = finding.get("kind")
    if kind in ("low_success", "agent_low_success"):
        rate, instance = metrics.get("success_rate"), metrics.get("instance_success_rate")
        where = "the rest of the instance on the same Topics" if kind == "agent_low_success" else "instance-wide"
        detail = f"{rate:.0%} succeeded vs {instance:.0%} {where}" if rate is not None and instance is not None else ""
    elif kind == "recurring_missing_knowledge":
        detail = (
            f"{metrics.get('knowledge_missing', 0)} knowledge_missing signals from {metrics.get('users', 0)} people"
        )
    else:
        multiple = metrics.get("multiple")
        detail = f"{multiple}x the instance's teaching per conversation" if multiple is not None else ""
    return detail


@findings_app.command("list")
def findings_list(
    status: list[str] | None = typer.Option(
        None, "--status", help=f"Repeatable: {_FINDING_STATUSES_LIST}. Default: open and acted."
    ),
    kind: list[str] | None = typer.Option(None, "--kind", help=f"Repeatable: {_FINDING_KINDS_LIST}."),
    level: str | None = typer.Option(None, "--level", help="topic, category or agent."),
    node: str | None = typer.Option(None, "--node", help="Only findings on this node (id or prefix)."),
    agent: str | None = typer.Option(None, "--agent", help="Only findings about this agent (id)."),
    limit: int = typer.Option(200, "--limit", min=1, max=1000),
    as_json: bool = typer.Option(False, "--json"),
):
    """List Topic Findings, newest first, with the sample conversations behind each."""
    _check_choices(status, _FINDING_STATUSES, "status")
    _check_choices(kind, _FINDING_KINDS, "kind")
    if level is not None and level not in _FINDING_LEVELS:
        typer.echo(f"Unknown level {level!r}: expected {', '.join(_FINDING_LEVELS)}", err=True)
        raise typer.Exit(2)
    params: dict = {"limit": limit, "status": status or ["open", "acted"]}
    if kind:
        params["kind"] = kind
    if level:
        params["level"] = level
    if node:
        params["node_id"] = _resolve(node)
    if agent:
        params["agent_id"] = agent
    resp = api_get(f"{_ROOT}/findings", params=params)
    if resp.status_code != 200:
        _fail(resp, "list Topic Findings")
    data = resp.json()
    if as_json:
        _echo_json(data)
        return
    availability = data.get("availability") or {}
    if not availability.get("available"):
        typer.echo(f"Topic Findings are not running: {_plain(availability.get('reason'))}")
    findings = data.get("findings") or []
    if not findings:
        typer.echo("No Topic Findings match.")
    for finding in findings:
        subject = finding.get("node_id") or finding.get("agent_id") or ""
        name = _plain(finding.get("node_name") or finding.get("agent_name")) or "(unnamed)"
        typer.echo(
            f"{finding['id'][:8]}  {finding['kind']:<27} {finding['status']:<9} "
            f"{finding['level']} {subject[:8]} {name}  {_plain(_finding_summary(finding))}"
        )
        routing = finding.get("routing")
        if routing:
            proposal = f" proposal {_plain(finding['proposal_id'])}" if finding.get("proposal_id") else ""
            typer.echo(f"    routed to {_plain(routing.get('route'))}{proposal}: {_plain(routing.get('reason'))}")
        qualification = _qualification_summary(finding)
        if qualification:
            typer.echo(f"    {qualification}")
        for key in finding.get("evidence") or []:
            typer.echo(f"    {_plain(key)}")


def _resolve_finding(ref: str) -> str:
    if len(ref) >= 32:
        return ref
    resp = api_get(f"{_ROOT}/findings", params={"limit": 1000})
    if resp.status_code != 200:
        _fail(resp, "list Topic Findings")
    matches = [f["id"] for f in resp.json().get("findings") or [] if f["id"].startswith(ref)]
    if len(matches) == 1:
        return matches[0]
    problem = "matches no finding" if not matches else f"matches {len(matches)} findings; give more characters"
    typer.echo(f"Finding id prefix {ref!r} {problem}.", err=True)
    typer.echo(_FINDING_LIST_HINT, err=True)
    raise typer.Exit(1)


@findings_app.command("dismiss")
def findings_dismiss(
    finding: str = typer.Argument(..., help="Finding id, or a unique prefix of one."),
    as_json: bool = typer.Option(False, "--json"),
):
    """Dismiss an open or acted-on finding.

    Its node is flagged again only after the condition clears for a full window and then returns.
    """
    finding_id = _resolve_finding(finding)
    resp = api_post(f"{_ROOT}/findings/{finding_id}/dismiss", json={})
    if resp.status_code != 200:
        _fail(resp, "dismiss the finding")
    data = resp.json()
    if as_json:
        _echo_json(data)
        return
    subject = (
        _plain(data.get("node_name") or data.get("agent_name"))
        or (data.get("node_id") or data.get("agent_id") or "")[:8]
    )
    typer.echo(f"Dismissed: {data['id'][:8]} {data['kind']} on {subject}")


_SA_ROOT = "/api/admin/session-analysis"
_RANGES = ("4w", "3m", "launch", "all")
_SNAPSHOT_LIST_HINT = "Run `agnes admin session-analysis snapshots list` to see snapshot ids."

snapshots_app = typer.Typer(
    help="Save, list, compare and export dated session analysis snapshots.", no_args_is_help=True
)
session_analysis_app.add_typer(snapshots_app, name="snapshots")


def _share(row: dict) -> str:
    rate = _rate(row.get("success_rate"))
    return f"{rate} (small sample)" if row.get("small_sample") and row.get("success_rate") is not None else rate


def _day(value: object) -> str:
    return _plain(value)[:10] or "—"


def _launch_text(launch: dict) -> str:
    source = {"admin_set": "set by an admin", "first_conversation": "first analysed conversation"}.get(
        launch.get("source") or "", "no conversations yet"
    )
    return f"{_day(launch.get('date'))} ({source})"


@session_analysis_app.command("history")
def history(
    range_: str = typer.Option(
        "4w",
        "--range",
        help="4w (last four weeks), 3m (13 weeks), launch (since the launch date) or all (since the first analysed conversation).",
    ),
    as_json: bool = typer.Option(False, "--json"),
):
    """Show the instance's success rate week by week, from launch onward.

    Weeks with fewer conversations than the history's minimum are marked as a small sample.
    Server-only: analysed conversations live on the server, so there is no local copy and no
    --scope. Text output ends with `source: server`.
    """
    if range_ not in _RANGES:
        typer.echo(f"--range must be one of {', '.join(_RANGES)}.", err=True)
        raise typer.Exit(2)
    resp = api_get(f"{_SA_ROOT}/history", params={"range": range_})
    if resp.status_code != 200:
        _fail(resp, "read the session analysis history")
    data = resp.json()
    if as_json:
        _echo_json(data)
        return
    typer.echo(f"Launch: {_launch_text(data['launch'])}")
    for week in data.get("weeks") or []:
        typer.echo(
            f"  {_day(week['since'])}  {week['conversations']} conversation{'' if week['conversations'] == 1 else 's'}, "
            f"{week['people']} {'person' if week['people'] == 1 else 'people'}, {_share(week)} succeeded"
        )
    totals = data["totals"]
    typer.echo(
        f"Total: {totals['conversations']} conversations, {totals['people']} people, {_share(totals)} succeeded"
    )
    typer.echo("source: server")


def _snapshot_fail(resp, what: str) -> None:
    try:
        detail = resp.json().get("detail")
    except Exception:  # noqa: BLE001
        detail = resp.text
    message = detail.get("message") if isinstance(detail, dict) else detail
    typer.echo(f"Failed to {what}: {_plain(message or resp.text)}", err=True)
    if resp.status_code == 404 and not (isinstance(detail, dict) and detail.get("code", "").endswith("_disabled")):
        typer.echo(_SNAPSHOT_LIST_HINT, err=True)
    raise typer.Exit(1)


def _snapshot_line(row: dict) -> str:
    label = f"  {_plain(row['label'])}" if row.get("label") else ""
    backdated = f"  back-dated, Themes of {_day(row['taken_at'])}" if row.get("backdated") else ""
    return f"{row['id'][:8]}  as of {_day(row['as_of'])}{label}{backdated}"


def _all_snapshots() -> list[dict]:
    rows: list[dict] = []
    offset: int | None = 0
    while offset is not None:
        resp = api_get(f"{_SA_ROOT}/snapshots", params={"limit": 200, "offset": offset})
        if resp.status_code != 200:
            _snapshot_fail(resp, "list snapshots")
        page = resp.json()
        rows.extend(page["snapshots"])
        offset = page.get("next_offset")
    return rows


def _resolve_snapshot(ref: str) -> str:
    if len(ref) >= 32:
        return ref
    matches = [row["id"] for row in _all_snapshots() if row["id"].startswith(ref)]
    if len(matches) == 1:
        return matches[0]
    problem = "matches no snapshot" if not matches else f"matches {len(matches)} snapshots; give more characters"
    typer.echo(f"Snapshot id prefix {ref!r} {problem}.", err=True)
    typer.echo(_SNAPSHOT_LIST_HINT, err=True)
    raise typer.Exit(1)


@snapshots_app.command("list")
def snapshots_list(as_json: bool = typer.Option(False, "--json")):
    """List saved snapshots, newest first.

    Server-only: snapshots are server app-state, so there is no local copy and no --scope.
    Text output ends with `source: server`.
    """
    data = {"snapshots": _all_snapshots()}
    if as_json:
        _echo_json(data)
        return
    if not data["snapshots"]:
        typer.echo("No snapshots yet. Take one with `agnes admin session-analysis snapshots take`.")
    for row in data["snapshots"]:
        typer.echo(_snapshot_line(row))
    typer.echo("source: server")


@snapshots_app.command("take")
def snapshots_take(
    label: Optional[str] = typer.Option(None, "--label", help="A name for the snapshot, such as 'Two months in'."),
    as_of: Optional[str] = typer.Option(
        None, "--as-of", help="Count conversations up to the end of this day (YYYY-MM-DD). A past day back-dates it."
    ),
    as_json: bool = typer.Option(False, "--json"),
):
    """Save a dated snapshot of adoption and success by Conversation Theme.

    It counts conversations since the launch date and over the four weeks before the snapshot's
    day. A back-dated snapshot counts old conversations under today's Themes, and says so.
    """
    body = {key: value for key, value in (("label", label), ("as_of", as_of)) if value}
    resp = api_post(f"{_SA_ROOT}/snapshots", json=body, timeout=120.0)
    if resp.status_code != 201:
        _snapshot_fail(resp, "take the snapshot")
    data = resp.json()
    if as_json:
        _echo_json(data)
        return
    adoption = data["payload"]["adoption"]
    typer.echo(f"Saved {_snapshot_line(data)}")
    typer.echo(
        f"Since launch: {adoption['conversations']} conversations, {adoption['people']} people, "
        f"{_share(adoption)} succeeded, {len(data['payload']['themes'])} Themes"
    )


def _counts(row: dict | None) -> str:
    if not row:
        return "—"
    return f"{row['conversations']} conv, {row['people']} people, {_share(row)}"


@snapshots_app.command("show")
def snapshots_show(
    snapshot: str = typer.Argument(..., help="Snapshot id, or a unique prefix of one."),
    as_json: bool = typer.Option(False, "--json"),
):
    """Show one snapshot: adoption and success by Theme.

    Server-only: snapshots are server app-state, so there is no local copy and no --scope.
    Text output ends with `source: server`.
    """
    resp = api_get(f"{_SA_ROOT}/snapshots/{_resolve_snapshot(snapshot)}")
    if resp.status_code != 200:
        _snapshot_fail(resp, "read the snapshot")
    data = resp.json()
    if as_json:
        _echo_json(data)
        return
    payload = data["payload"]
    typer.echo(_snapshot_line(data))
    typer.echo(f"Launch: {_launch_text(payload['launch'])}")
    typer.echo(f"Since launch: {_counts(payload['adoption'])}")
    typer.echo(f"Last 4 weeks: {_counts(payload['recent'])}")
    for row in payload["themes"]:
        typer.echo(f"  {_plain(row['name']) or '(unnamed)'}: {_counts(row)}; last 4 weeks {_counts(row['recent'])}")
    typer.echo("source: server")


@snapshots_app.command("compare")
def snapshots_compare(
    before: str = typer.Argument(..., help="The earlier snapshot's id or prefix."),
    after: str = typer.Argument(..., help="The later snapshot's id or prefix."),
    as_json: bool = typer.Option(False, "--json"),
):
    """Compare two snapshots: adoption change, and each Theme as new, gone or in both.

    Themes are matched by id: a renamed Theme stays one row under its later name, a merged or
    retired one is gone, and one split off or discovered since is new.
    Server-only: snapshots are server app-state, so there is no local copy and no --scope.
    Text output ends with `source: server`.
    """
    params = {"before": _resolve_snapshot(before), "after": _resolve_snapshot(after)}
    resp = api_get(f"{_SA_ROOT}/snapshots/compare", params=params)
    if resp.status_code != 200:
        _snapshot_fail(resp, "compare the snapshots")
    data = resp.json()
    if as_json:
        _echo_json(data)
        return
    adoption = data["adoption"]
    typer.echo(f"From {_snapshot_line(data['before'])}")
    typer.echo(f"To   {_snapshot_line(data['after'])}")
    typer.echo(
        f"Adoption: {_counts(adoption['before'])} -> {_counts(adoption['after'])} "
        f"({adoption['conversations_change']:+d} conversations, {adoption['people_change']:+d} people)"
    )
    for row in data["themes"]:
        typer.echo(
            f"  [{row['status']}] {_plain(row['name']) or '(unnamed)'}: {_counts(row['before'])} -> {_counts(row['after'])}"
        )
    typer.echo("source: server")


@snapshots_app.command("export")
def snapshots_export(
    snapshot: str = typer.Argument(..., help="Snapshot id, or a unique prefix of one."),
    fmt: str = typer.Option("markdown", "--format", help="markdown or csv."),
    output: Optional[str] = typer.Option(None, "--output", "-o", help="Write to this file instead of stdout."),
):
    """Export one snapshot as a Markdown report or a CSV table (counts only).

    Server-only: snapshots are server app-state, so there is no local copy and no --scope.
    """
    if fmt not in ("markdown", "csv"):
        typer.echo("--format must be markdown or csv.", err=True)
        raise typer.Exit(2)
    resp = api_get(f"{_SA_ROOT}/snapshots/{_resolve_snapshot(snapshot)}/download", params={"format": fmt})
    if resp.status_code != 200:
        _snapshot_fail(resp, "export the snapshot")
    if output:
        with open(output, "w", encoding="utf-8", newline="") as handle:
            handle.write(resp.text)
        typer.echo(f"Wrote {output}", err=True)
        return
    typer.echo(resp.text, nl=False)
