from __future__ import annotations

import json
import shlex
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from urllib.parse import quote

import typer

from cli.client import api_get, api_post, api_put
from cli.commands.admin_directory import read_import_file
from cli.lib.user_input import read_user_file, read_user_text_or_stdin

_SECTION_FIND = "Find and follow"
_SECTION_C = "Your record"
_SECTION_A = "Admin"
directory_app = typer.Typer(help="Who sits where in the company and who reports to whom.")


AWAY_RANGE_CAPABILITY = "away-range"


def _require_away_range_support() -> None:
    from cli.lib.server_features import fetch_server_features

    live = fetch_server_features()
    if live is None or AWAY_RANGE_CAPABILITY not in live:
        typer.echo(
            "Error: this server did not confirm that it answers who is away in a range (an older release, or it "
            "could not be reached). Without that it would ignore --from and --to and list who is away today.",
            err=True,
        )
        raise typer.Exit(1)


def _away_range(away_from: str | None, away_to: str | None) -> tuple[str, str]:
    bounds = []
    for value in (away_from, away_to):
        try:
            bounds.append(date.fromisoformat((value or "").strip()).isoformat())
        except ValueError:
            typer.echo(
                "Error: give both --from and --to as dates, for example --from 2026-11-23 --to 2026-11-29", err=True
            )
            raise typer.Exit(2) from None
    _require_away_range_support()
    return bounds[0], bounds[1]


def _absence_line(absence: dict) -> str:
    halves = [
        text
        for flag, text in (("start_half_day", "starts at midday"), ("end_half_day", "ends at midday"))
        if absence.get(flag)
    ]
    tail = f", {', '.join(halves)}" if halves else ""
    return f"    away {absence['start_date']} to {absence['end_date']}{tail}"


def _fail(resp) -> None:
    try:
        body = resp.json()
        detail = body.get("detail") or body.get("error") or resp.text
    except (ValueError, AttributeError):
        detail = resp.text
    if isinstance(detail, dict):
        message = detail.get("message")
        code = detail.get("error") or detail.get("code")
        if message:
            typer.echo(f"Error: {message}" + (f" ({code})" if code else ""), err=True)
        else:
            typer.echo(f"Error ({resp.status_code}): {code}", err=True)
    else:
        typer.echo(f"Error ({resp.status_code}): {detail}", err=True)
    raise typer.Exit(1)


def _noun(count: int, one: str, many: str) -> str:
    return f"{count:,} {one if count == 1 else many}"


def _source() -> None:
    typer.echo("source: server")


def _status_label(person: dict) -> str | None:
    status = person.get("status")
    if status == "deactivated":
        return "No longer active"
    if status == "not_reported":
        label = f"Not reported by {person.get('not_reported_by') or 'the directory sync provider'}"
        since = str(person.get("not_reported_since") or "")[:10]
        return f"{label} since {since}" if since else label
    return None


def _away_label(person: dict) -> str | None:
    away = person.get("away")
    if not away:
        return None
    if not away.get("today"):
        return f"Away {away['start_date']} to {away['end_date']}"
    if away.get("end_half_day"):
        return f"Away until {away['end_date']}, midday"
    return f"Away until {away['end_date']}"


def _card(card: dict) -> str:
    parts: list[str] = [str(card.get("name") or card.get("email") or "")]
    if card.get("title"):
        parts.append(card["title"])
    if card.get("unit"):
        parts.append(card["unit"])
    for label in (_status_label(card), _away_label(card)):
        if label:
            parts.append(label)
    return " · ".join(parts)


@directory_app.command("person", rich_help_panel=_SECTION_FIND)
def person(
    email: str | None = typer.Argument(None, help="Whose card; your own when left out"),
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output"),
) -> None:
    """Show where a person sits: unit, manager, title and direct reports.

    The directory lives only on the server, imported by an admin, so there is no local copy to choose;
    the output ends with `source: server`.
    """
    resp = api_get("/api/directory/person", params={"email": email} if email else None)
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    typer.echo(_card(body))
    if not body.get("in_directory"):
        typer.echo("  not in the imported directory")
    if body.get("unit_path"):
        typer.echo(f"  unit: {' / '.join(body['unit_path'])}")
    if body.get("manager"):
        typer.echo(f"  reports to: {_card(body['manager'])}")
    for report in body.get("reports") or []:
        typer.echo(f"  direct report: {_card(report)}")
    for colleague in body.get("colleagues") or []:
        typer.echo(f"  same manager: {_card(colleague)}")
    _source()


@directory_app.command("unit", rich_help_panel=_SECTION_FIND)
def unit(
    name: str = typer.Argument(..., help="The unit's name, or its path with ' / ' between levels"),
    responsibilities: str = typer.Option(
        "", "--responsibilities", help="Only the Responsibilities containing these words, searched across all of them"
    ),
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output"),
) -> None:
    """Show one unit: its place in the tree, its sub-units and its own people.

    The directory lives only on the server, imported by an admin, so there is no local copy to choose;
    the output ends with `source: server`. With the People section on it also shows the unit's derived
    lead, agents, Responsibilities, last week's agent questions, coverage gaps and what the unit owns.
    """
    params = {"name": name}
    if responsibilities:
        params["responsibilities"] = responsibilities
    resp = api_get("/api/directory/unit", params=params)
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    members = body["direct_members"] if "direct_members" in body else body.get("members") or []
    below = _noun(body["member_count"], "person", "people")
    direct = body.get("direct_member_count", len(members))
    typer.echo(f"{' / '.join(body['unit_path'])} ({below} in it or below, {direct:,} directly in it)")
    for sub in body.get("sub_units") or []:
        typer.echo(f"  sub-unit: {sub}")
    for member in members:
        typer.echo(f"  {_card(member)}")
    _unit_home(body)
    _source()


def _ref_name(ref: dict | None) -> str:
    return (ref or {}).get("name") or (ref or {}).get("email") or ""


_GAP_WORDS = {
    "agent_no_backup": "has no backup",
    "owner_deactivated": "its owner is deactivated",
    "no_backup": "has Responsibilities and no backup",
    "only_holder": "is the only person holding",
}


def _unit_home(body: dict) -> None:
    led = body.get("lead_agent")
    if led:
        typer.echo(f"  led by agent {led['name']}")
    lead = body.get("lead")
    if lead:
        who = _ref_name(lead.get("person")) or "tie: " + ", ".join(_ref_name(c) for c in lead.get("candidates") or [])
        typer.echo(f"  lead: {who} ({lead.get('why')})")
    if body.get("agents") is None:
        return
    typer.echo(f"  agents: {body.get('agent_count') or 0}")
    for agent in body["agents"]:
        owner = _ref_name(agent.get("owner"))
        typer.echo(f"    agent {agent['name']}" + (f" · {owner}" if owner else ""))
    total = body.get("responsibility_count") or 0
    if total:
        typer.echo(f"  responsibilities: {total}")
        for item in body.get("responsibilities") or []:
            typer.echo(f"    {item['text']} · {_ref_name(item.get('person'))}")
    ops = body.get("operations") or {}
    median = ops.get("median_answer_seconds")
    typer.echo(
        f"  operations: {_noun(ops.get('questions') or 0, 'question', 'questions')} to {_noun(ops.get('people_asked') or 0, 'person', 'people')} in 7 days"
        + (f", median answer {round(median / 60):,} min" if median is not None else "")
    )
    for gap in body.get("coverage") or []:
        subject = _ref_name(gap.get("person")) or (gap.get("agent") or {}).get("name") or ""
        detail = f" {gap['detail']}" if gap.get("detail") else ""
        typer.echo(f"  gap: {subject} {_GAP_WORDS.get(gap['reason'], gap['reason'])}{detail}")
    owned = body.get("owned") or []
    hidden = body.get("owned_hidden_count") or 0
    if owned or hidden:
        typer.echo(f"  owns: {len(owned)} you may open" + (f", {hidden} you may not" if hidden else ""))
        for item in owned:
            typer.echo(f"    {item['kind']} {item['name']}")


_VIEWS = {
    "everyone": "everyone",
    "my-unit": "my_unit",
    "leads": "leads",
    "agents": "agents",
    "operations": "operations",
    "coverage": "coverage",
    "away": "away",
}


def _row_line(row: dict) -> str:
    if row.get("kind") == "agent":
        line = f"agent {row.get('name') or row.get('key')}"
        if row.get("accountable"):
            line += f" · {row['accountable'].get('name') or row['accountable'].get('email')}"
        if row.get("under"):
            line += f" · under {row['under'].get('name') or row['under'].get('id')}"
        if row.get("unit_path"):
            line += f" · {' / '.join(row['unit_path'])}"
        return line
    line = _card(row)
    if not row.get("in_directory"):
        line += " · not in the directory"
    if row.get("agent_count"):
        line += f" · {_noun(row['agent_count'], 'agent', 'agents')}"
    return line


@directory_app.command("search", rich_help_panel=_SECTION_FIND)
def search(
    query: str = typer.Argument("", help="Words to find in a name, title, unit or Responsibility"),
    view: list[str] | None = typer.Option(
        None,
        "--view",
        help="everyone, my-unit, leads, agents, operations, coverage or away; repeat to keep the rows of several",
    ),
    unit_path: str | None = typer.Option(None, "--unit", help='Keep one unit and below, e.g. "Finance / Treasury"'),
    agents: bool = typer.Option(False, "--agents", help="Also list the agents you may run or own"),
    limit: int = typer.Option(50, "--limit", min=1, max=200, help="Rows to show"),
    cursor: str | None = typer.Option(None, "--cursor", help="next_cursor of the previous page"),
    away_from: str | None = typer.Option(None, "--from", help="With --to: list each person's absences in this range"),
    away_to: str | None = typer.Option(None, "--to", help="With --from: the last day of the range"),
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output"),
) -> None:
    """Find colleagues by name, title, unit or Responsibility.

    People whose Responsibility matched come first, with the matched line under them. The directory
    lives only on the server, so there is no local copy to choose; the output ends with `source: server`.
    With --from and --to each person shows their absences in that range, and --view away keeps the people
    away at any time in it, for example who is away next week.
    """
    views = view or ["everyone"]
    if any(v not in _VIEWS for v in views):
        typer.echo("Error: --view is everyone, my-unit, leads, agents, operations, coverage or away", err=True)
        raise typer.Exit(2)
    if len(views) > 1 and {"everyone", "my-unit"} & set(views):
        typer.echo("Error: --view everyone and --view my-unit work alone; repeat only the other views.", err=True)
        raise typer.Exit(2)
    params: dict = {"view": [_VIEWS[v] for v in views], "limit": limit}
    if cursor:
        params["cursor"] = cursor
    if query.strip():
        params["q"] = query.strip()
    if unit_path:
        params["unit"] = unit_path
    if agents:
        params["include_agents"] = "true"
    if away_from is not None or away_to is not None:
        params["away_from"], params["away_to"] = _away_range(away_from, away_to)
    resp = api_get("/api/directory/people", params=params)
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if len(views) > 1 and any("matched_views" not in row for row in body.get("data") or []):
        typer.echo(_OLDER_SERVER.format(flag="--view"), err=True)
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    if body.get("view_unavailable") == "not_in_directory":
        typer.echo("The directory does not know your unit; try --view everyone.")
        _source()
        return
    if body.get("directory_empty"):
        typer.echo("No directory has been imported yet; only accounts are listed.")
    for row in body.get("data") or []:
        line = _row_line(row)
        if len(views) > 1 and row.get("matched_views"):
            line += " · lit for " + ", ".join(row["matched_views"])
        typer.echo(line)
        for absence in row.get("absences") or []:
            typer.echo(_absence_line(absence))
        if row.get("absences_truncated"):
            typer.echo("    more absences in this range than shown; ask for a shorter range")
        index = row.get("matched_responsibility")
        if index is not None and index < len(row.get("responsibilities") or []):
            typer.echo(f"    {row['responsibilities'][index]['text']}")
    shown = len(body.get("data") or [])
    if body.get("has_more"):
        typer.echo(f"({shown} of {body['total']}; more: add --cursor {body['next_cursor']})")
    _source()


def _tree(nodes: list[dict], depth: int) -> None:
    for node in nodes:
        people = _noun(node["member_count"], "person", "people")
        agents = _noun(node["agent_count"], "agent", "agents")
        if node.get("kind") == "agent_led":
            lead = (node.get("lead") or {}).get("name") or "an agent"
            person = (node.get("accountable") or {}).get("name") or (node.get("accountable") or {}).get("email")
            led_by = f"led by {lead} ({person})" if person else f"led by {lead}"
            typer.echo(f"{'  ' * depth}{node['name']} · agent-led · {led_by} · {agents}")
        else:
            typer.echo(f"{'  ' * depth}{node['name']} ({people}, {agents})")
        _tree(node.get("children") or [], depth + 1)


@directory_app.command("units", rich_help_panel=_SECTION_FIND)
def units(
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output"),
) -> None:
    """Show the company's units as a tree, with people and agents in each.

    The directory lives only on the server, so there is no local copy to choose; the output ends with
    `source: server`. A unit of people names no lead; an agent-led unit names its lead agent.
    """
    resp = api_get("/api/directory/units")
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    _tree(body.get("units") or [], 0)
    _source()


_ORIGIN_LABELS = {
    "google": "Google Workspace",
    "okta": "Okta",
    "microsoft": "Microsoft Entra ID",
    "keboola": "Keboola",
    "agnes": "Agnes",
}


def _origin_label(origin: str | None) -> str:
    return _ORIGIN_LABELS.get(origin or "", origin or "")


def _group_line(group: dict) -> str:
    line = (
        f"{group['label']} ({group['id']}) · {_origin_label(group.get('origin'))}"
        f" · {_noun(group['member_count'], 'person', 'people')}"
    )
    return line + " · unlisted" if group.get("unlisted") else line


def _paging_hint(shown: int, body: dict) -> None:
    if body.get("has_more"):
        typer.echo(f"({shown} of {body['total']}; more: add --cursor {body['next_cursor']})")


@directory_app.command("groups", rich_help_panel=_SECTION_FIND)
def groups(
    query: str = typer.Argument("", help="Words to find in a group's label, Group Key or description"),
    limit: int = typer.Option(50, "--limit", min=1, max=200, help="Rows to show"),
    cursor: str | None = typer.Option(None, "--cursor", help="next_cursor of the previous page"),
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output"),
) -> None:
    """List the groups People shows and how many people each has.

    Groups live only on the server, so there is no local copy to choose; the output ends with
    `source: server`. Everyone, service-account groups and protected groups are never listed; a group
    named in people.unlisted_groups is listed only for an admin with admin rights active, marked unlisted.
    """
    params: dict = {"limit": limit}
    if query.strip():
        params["q"] = query.strip()
    if cursor:
        params["cursor"] = cursor
    resp = api_get("/api/directory/groups", params=params)
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    rows = body.get("data") or []
    for row in rows:
        typer.echo(_group_line(row))
    _paging_hint(len(rows), body)
    _source()


def _group_by_name(name: str) -> str:
    wanted = name.strip().casefold()
    found: list[dict] = []
    cursor: str | None = None
    while len(found) < 2:
        params: dict = {"q": name, "limit": 200}
        if cursor:
            params["cursor"] = cursor
        resp = api_get("/api/directory/groups", params=params)
        if resp.status_code != 200:
            _fail(resp)
        body = resp.json()
        found.extend(
            row
            for row in body.get("data") or []
            if wanted in {str(row.get("label") or "").casefold(), str(row.get("name") or "").casefold()}
        )
        cursor = body.get("next_cursor") if body.get("has_more") else None
        if not cursor:
            break
    if not found:
        typer.echo(f"No group you can see is named {name}; list them with agnes directory groups.", err=True)
        raise typer.Exit(1)
    if len(found) > 1:
        named = ", ".join(f"{row['label']} ({row['id']})" for row in found)
        typer.echo(f"Several groups are named {name}: {named}; pass the id.", err=True)
        raise typer.Exit(1)
    return found[0]["id"]


@directory_app.command("group", rich_help_panel=_SECTION_FIND)
def group(
    group_ref: str = typer.Argument(..., metavar="GROUP", help="The group's id, its label or its Group Key"),
    query: str = typer.Argument("", help="Words to find in a member's name, email, title or unit"),
    limit: int = typer.Option(100, "--limit", min=1, max=2000, help="Members to show, up to 2,000"),
    cursor: str | None = typer.Option(None, "--cursor", help="next_cursor of the previous page"),
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output"),
) -> None:
    """Show a group and the people in it.

    Groups live only on the server, so there is no local copy to choose; the output ends with
    `source: server`. A label or Group Key shared by several groups asks for the id instead.
    """
    params: dict = {"limit": limit}
    if query.strip():
        params["q"] = query.strip()
    if cursor:
        params["cursor"] = cursor
    if "/" in group_ref:
        resp = api_get(f"/api/directory/groups/{quote(_group_by_name(group_ref), safe='')}", params=params)
    else:
        resp = api_get(f"/api/directory/groups/{quote(group_ref, safe='')}", params=params)
    if resp.status_code != 200 and _error_code(resp) == "people_group_not_found" and "/" not in group_ref:
        resp = api_get(f"/api/directory/groups/{quote(_group_by_name(group_ref), safe='')}", params=params)
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    members = body.get("members") or {}
    typer.echo(
        f"{body['label']} · {_origin_label(body.get('origin'))} · {_noun(body['member_count'], 'person', 'people')}"
        + (" · unlisted" if body.get("unlisted") else "")
    )
    if body.get("description"):
        typer.echo(body["description"])
    rows = members.get("data") or []
    for member in rows:
        typer.echo(_card(member) + ("" if member.get("in_directory") else " · not in the directory"))
    _paging_hint(len(rows), members)
    _source()


def _who(ref: dict | None) -> str:
    return str((ref or {}).get("name") or (ref or {}).get("email") or "")


@directory_app.command("route", rich_help_panel=_SECTION_FIND)
def route(
    topic: str = typer.Argument(..., help="What needs handling, in a few words"),
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output"),
) -> None:
    """Show who handles a topic, the agent you may run for it and who comes next.

    The answer names the person who answers for the topic and why, an agent you may run for it, their
    backup and the line above. The topic is matched against Responsibilities the way `agnes directory search` ranks them. When nothing
    matches, the answer says so and lists people whose title or unit matched. The output ends with `source: server`.

    This command is server-only: the directory, Responsibilities and the agents you may run live in the server's app data,
    which `agnes pull` never copies, so there is no local copy to search and no `--scope` flag.
    """
    resp = api_get("/api/directory/route", params={"topic": topic})
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    answers = body.get("answers_for")
    if answers is None:
        typer.echo(f"Nobody has a Responsibility matching {topic!r}.")
        for near in body.get("near") or []:
            typer.echo(f"  near: {_who(near['person'])}" + (f" · {near['title']}" if near.get("title") else ""))
    else:
        typer.echo(
            f"Answers for it: {_who(answers['person'])}" + (f" · {answers['title']}" if answers.get("title") else "")
        )
        typer.echo(f"  {answers['why']}")
    doing = body.get("can_do_now")
    if doing:
        typer.echo(f"Can do it now: agent {doing['agent']['name']} (accountable: {_who(doing['accountable'])})")
    backup = body.get("backup")
    if backup:
        typer.echo(f"Backup: {_who(backup['person'])} after {backup['after_hours']} working hours without an answer")
    line = body.get("escalation") or []
    if line:
        typer.echo("Escalation: " + " > ".join(_who(p) for p in line))
    _source()


@directory_app.command("resolve", rich_help_panel=_SECTION_FIND)
def resolve_role(
    address: str = typer.Argument(..., help="lead:<unit path>, manager:<email> or responsible:<topic>"),
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output"),
) -> None:
    """Show who holds a role right now.

    The address is `lead:<unit path>`, `manager:<email>` or `responsible:<topic>`.
    `since` is when the directory row behind the answer was last written, not a hire or promotion date.
    A role nobody holds or two people tie for is an error that says so. The output ends with `source: server`.

    This command is server-only: the directory and the Job Descriptions behind a role live in the server's app data,
    which `agnes pull` never copies, so there is no local copy to search and no `--scope` flag.
    """
    resp = api_get("/api/directory/resolve", params={"address": address})
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    since = str(body.get("since") or "")[:10]
    typer.echo(f"{body['address']} is {_who(body['person'])}" + (f" since {since}" if since else ""))
    typer.echo(f"  {body['why']}")
    _source()


def _since_value(value: str | None) -> str | None:
    text = (value or "").strip()
    if not text:
        return None
    if text[:-1].isdigit() and text[-1] in "dwh":
        unit = {"d": "days", "w": "weeks", "h": "hours"}[text[-1]]
        return (datetime.now(UTC) - timedelta(**{unit: int(text[:-1])})).isoformat()
    return text


@directory_app.command("changes", rich_help_panel=_SECTION_FIND)
def changes(
    since: str = typer.Option("", "--since", help="A date or time, or 7d, 2w, 12h ago; the last 7 days when left out"),
    limit: int = typer.Option(100, "--limit", min=1, max=500, help="How many changes at most"),
    cursor: str = typer.Option("", "--cursor", help="next_cursor of the previous page, with the same --since"),
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output"),
) -> None:
    """List what changed in the directory, newest first.

    Shows who joined, left, moved unit, changed manager or title.
    An admin with admin rights active also sees agents whose owner was deactivated in the period. When older changes
    remain, the output says so and gives the --cursor that reads them. The output ends with `source: server`.

    This command is server-only: the directory and its change log live in the server's app data, which `agnes pull`
    never copies, so there is no local copy to search and no `--scope` flag.
    """
    params: dict = {"limit": limit}
    if cursor:
        params["cursor"] = cursor
    start = _since_value(since)
    if start:
        params["since"] = start
    resp = api_get("/api/directory/changes", params=params)
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    rows = body.get("data") or []
    if not rows:
        typer.echo("No changes in this period.")
    for row in rows:
        who = row.get("name") or row["email"]
        kind = row["kind"]
        if kind in ("moved", "manager", "title"):
            detail = f": {row.get('before') or '-'} -> {row.get('after') or '-'}"
        elif kind == "agent_orphaned":
            detail = f": agent {(row.get('after') or {}).get('agent_name') or (row.get('after') or {}).get('agent_id')}"
        else:
            detail = ""
        typer.echo(f"{str(row['at'])[:10]} {who} {kind}{detail}")
    if body.get("has_more"):
        typer.echo(f"More changes: --cursor {body['next_cursor']}")
    _source()


def _line_node(node: dict, focus_id: str | None) -> str:
    parts = [str(node.get("name") or node.get("email") or node.get("id"))]
    if node.get("kind") == "agent":
        parts[0] = f"agent {parts[0]}"
        leads = (node.get("agent") or {}).get("leads_unit")
        if leads:
            parts.append(f"leads {leads['name']}")
    if node.get("title"):
        parts.append(node["title"])
    if node.get("email") and node.get("name") and node.get("name") != node.get("email"):
        parts.append(node["email"])
    for label in (_status_label(node), _away_label(node)):
        if label:
            parts.append(label)
    below = node.get("descendants_count") or 0
    if below:
        direct = node.get("children_count") or 0
        hidden = "" if node.get("children_included") else ", not shown"
        parts.append(f"{direct:,} direct, {below:,} below{hidden}")
    reason = {
        "manager_not_listed": "manager not in the directory",
        "manager_cycle": "manager loop",
        "accountable_not_listed": "accountable person not in the directory",
    }.get(node.get("root_reason") or "")
    if reason:
        parts.append(reason)
    fix = _FIX_REASONS.get(node.get("fix_reason") or "")
    if fix:
        parts.append(f"needs fixing: {fix}")
    if node.get("operations_count"):
        parts.append(f"{_noun(node['operations_count'], 'question', 'questions')} this week")
    gap = _GAP_WORDS.get(node.get("coverage_reason") or "")
    if gap:
        parts.append(f"gap: {gap}" + (f" {node['coverage_detail']}" if node.get("coverage_detail") else ""))
    matching = node.get("highlight_below") or 0
    if matching:
        parts.append(f"{matching:,} matching below")
    marker = "> " if node.get("id") == focus_id else ""
    if node.get("highlight_match"):
        marker += "* "
    return marker + " · ".join(parts)


_OLDER_SERVER = (
    "Warning: this server answers one {flag} at a time; the result may cover only one of them. "
    "Ask for each one separately, or update the server."
)

_LENSES = ("my_unit", "leads", "agents", "needs_fixing", "operations", "coverage", "access_group", "away")


def _error_code(resp) -> str | None:
    try:
        detail = resp.json().get("detail")
    except (ValueError, AttributeError):
        return None
    return detail.get("error") if isinstance(detail, dict) else None


_FIX_REASONS = {
    "manager_not_listed": "manager not in the directory",
    "manager_cycle": "manager loop",
    "deactivated": "account deactivated",
    "not_reported": "no longer reported by directory sync",
    "no_manager": "no manager and nobody under them",
    "accountable_not_listed": "accountable person not in the directory",
}


@directory_app.command("reporting-lines", rich_help_panel=_SECTION_FIND)
def reporting_lines(
    focus: str | None = typer.Option(None, "--focus", help="Open the chain down to this person (email) or agent"),
    root: str | None = typer.Option(None, "--root", help="Start from this person or agent instead of the top"),
    depth: int = typer.Option(1, "--depth", min=0, max=64, help="Levels below the start to show"),
    agents: bool = typer.Option(False, "--agents", help="Also place the agents you may run or own"),
    roots_offset: int = typer.Option(
        0, "--roots-offset", min=0, help="Skip this many people at the top of the company (50 are shown at a time)"
    ),
    highlight: list[str] | None = typer.Option(
        None,
        "--highlight",
        help="Mark a view and count it under every line: my_unit, leads, agents, needs_fixing (admins), operations, coverage, away or access_group (with --access-group); repeat to light up several at once",
    ),
    access_group: list[str] | None = typer.Option(
        None,
        "--access-group",
        help="Mark the people of a group by its id (find it with agnes directory groups); repeat for up to 8 groups",
    ),
    unit: str | None = typer.Option(
        None, "--unit", help="Narrow the view to one unit and below (levels joined with ' / '); alone, mark that unit"
    ),
    reveal: bool = typer.Option(False, "--reveal", help="Also open the line down to each match, 200 at a time"),
    reveal_offset: int = typer.Option(0, "--reveal-offset", min=0, help="With --reveal, skip this many matches"),
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output"),
) -> None:
    """Show who reports to whom, from the top of the company or one person.

    Reporting lines live only on the server, built from the directory an admin imported, so there is no
    local copy to choose; the output ends with `source: server`. Only people in the directory are in the
    tree; the output says how many have an account but are not in it. A branch whose people are not shown
    says how many sit below it; open it with --root and its email.
    """
    lenses = list(dict.fromkeys(highlight or []))
    if access_group and "access_group" not in lenses:
        lenses.append("access_group")
    if any(lens not in _LENSES for lens in lenses):
        typer.echo(
            "Error: --highlight takes my_unit, leads, agents, needs_fixing, operations, coverage, away or access_group.",
            err=True,
        )
        raise typer.Exit(2)
    if "my_unit" in lenses and len(lenses) > 1:
        typer.echo("Error: --highlight my_unit works alone; use --unit to narrow the other highlights.", err=True)
        raise typer.Exit(2)
    if "access_group" in lenses and not access_group:
        typer.echo("Error: --highlight access_group needs --access-group with the group's id.", err=True)
        raise typer.Exit(2)
    params: dict = {"depth": depth}
    if focus:
        params["focus"] = focus
    if root:
        params["root"] = root
    if agents:
        params["include_agents"] = "true"
    if roots_offset:
        params["roots_offset"] = roots_offset
    if lenses:
        params["highlight"] = lenses
    if access_group:
        params["access_group"] = access_group
    if unit:
        params["unit"] = unit
    if reveal:
        params["reveal"] = "true"
    if reveal_offset:
        params["reveal_offset"] = reveal_offset
    resp = api_get("/api/directory/reporting-lines", params=params)
    if _error_code(resp) == "reporting_lines_focus_outside_root" and root and focus:
        typer.echo(
            f"{focus} is not under {root} in the reporting lines; leave out --root to open their line from the top.",
            err=True,
        )
        raise typer.Exit(1)
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if len(lenses) > 1 and any("highlight_lenses" not in node for node in body.get("nodes") or []):
        typer.echo(_OLDER_SERVER.format(flag="--highlight"), err=True)
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    nodes = body.get("nodes") or []
    if body.get("directory_empty"):
        typer.echo("Nobody is in the directory yet; an admin imports one with agnes admin directory import.")
    elif nodes:
        top = min(node.get("level", 0) for node in nodes)
        for node in nodes:
            line = _line_node(node, body.get("focus_id"))
            if len(lenses) > 1 and node.get("highlight_lenses"):
                line += " · lit for " + ", ".join(node["highlight_lenses"])
            typer.echo("  " * (node.get("level", 0) - top) + line)
        shown = len(nodes)
        typer.echo(f"({shown:,} of {body.get('total', shown):,} shown)")
        if lenses or unit:
            matched = body.get("highlight_total") or 0
            typer.echo(f"{matched:,} match{'' if matched == 1 else 'es'} (marked *)")
            opened = body.get("highlight_revealed") or 0
            if reveal and reveal_offset + opened < matched:
                typer.echo(
                    f"{matched - reveal_offset - opened:,} more to open: add --reveal-offset {reveal_offset + opened}"
                )
        tops = body.get("roots_total") or 0
        after = min(tops, roots_offset + 50)
        if not root and after < tops:
            typer.echo(f"{tops - after:,} more at the top: add --roots-offset {after}")
    else:
        typer.echo(f"Nobody at the top past {roots_offset:,}; lower --roots-offset.")
    outside = 0 if root else body.get("outside_directory_count") or 0
    if outside:
        noun = "person has" if outside == 1 else "people have"
        typer.echo(f"{outside:,} {noun} an account but {'is' if outside == 1 else 'are'} not in the directory")
    typer.echo("source: server")


job_description_app = typer.Typer(help="Your Job Description and Responsibilities.")
directory_app.add_typer(job_description_app, name="job-description", rich_help_panel=_SECTION_C)


def _stored_job_description() -> dict:
    resp = api_get("/api/directory/me/job-description")
    if resp.status_code != 200:
        _fail(resp)
    return resp.json()


@job_description_app.command("show")
def job_description_show(
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output"),
) -> None:
    """Show your Job Description and Responsibilities.

    They live only on the server, so there is no local copy to choose; the output ends with
    `source: server`.
    """
    body = _stored_job_description()
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    typer.echo(body.get("text") or "(no Job Description yet)")
    for item in body.get("responsibilities") or []:
        extra = " · ".join(p for p in (item.get("cadence"), item.get("note")) if p)
        typer.echo(f"  - {item['text']}" + (f" ({extra})" if extra else ""))
    if body.get("help_counts_hidden"):
        typer.echo("  help counts hidden from your card")
    _source()


@job_description_app.command("set")
def job_description_set(
    file: str | None = typer.Option(None, "--file", help="Markdown file with the text, or - for stdin"),
    responsibility: list[str] | None = typer.Option(
        None, "--responsibility", help="A Responsibility; repeat it; replaces the stored list"
    ),
    hide_help_counts: bool | None = typer.Option(
        None, "--hide-help-counts/--show-help-counts", help="Keep how many people you helped off your card"
    ),
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output"),
) -> None:
    """Replace your Job Description; options you leave out keep their stored value."""
    stored = _stored_job_description()
    text = stored.get("text") or ""
    if file is not None:
        text = read_user_text_or_stdin(file) if file == "-" else read_user_file(file)
    payload = {
        "text": text,
        "responsibilities": [{"text": r} for r in responsibility]
        if responsibility
        else stored.get("responsibilities") or [],
        "help_counts_hidden": bool(stored.get("help_counts_hidden")) if hide_help_counts is None else hide_help_counts,
    }
    resp = api_put("/api/directory/me/job-description", json=payload)
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    typer.echo(f"Saved your Job Description ({len(body.get('responsibilities') or [])} Responsibilities).")


@directory_app.command("correction", rich_help_panel=_SECTION_C)
def correction(
    email: str = typer.Argument(..., help="Whose place the directory has wrong"),
    field: str = typer.Option(..., "--field", help="manager, unit, title, name or other"),
    proposed: str = typer.Option(
        ..., "--proposed", help="What it should be: an email, a unit path with ' / ' between levels, a title or a name"
    ),
    note: str | None = typer.Option(None, "--note", help="Context for the admin who decides"),
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output"),
) -> None:
    """Report a wrong manager, unit, title or name; an admin applies or declines it."""
    payload: dict = {"about_email": email, "field": field, "proposed": proposed}
    if note:
        payload["note"] = note
    resp = api_post("/api/directory/corrections", json=payload)
    if resp.status_code not in (200, 201):
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    current = body.get("current") or "nothing"
    typer.echo(f"Reported: {body['field']} of {body['about']['email']} should be {body['proposed']} (now {current})")
    if resp.status_code == 200:
        typer.echo("You already reported this and it is still open; no second report was made.")
    typer.echo("An admin decides; you get an Inbox update either way.")


@directory_app.command("correction-confirm", rich_help_panel=_SECTION_C)
def correction_confirm(
    correction_id: str = typer.Argument(..., help="The report's id"),
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output"),
) -> None:
    """Confirm a correction report about someone on your team; an admin still decides."""
    resp = api_post(f"/api/directory/corrections/{quote(correction_id, safe='')}/confirm")
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    typer.echo(f"Confirmed: {body['field']} of {body['about']['email']} should be {body['proposed']}")
    typer.echo("An admin decides; the report now shows that you confirmed it.")


@directory_app.command("capabilities", rich_help_panel=_SECTION_FIND)
def capabilities(
    query: str = typer.Argument("", help="Words to find in a Capability's name or description"),
    person: str | None = typer.Option(None, "--person", help="Only this person's Capabilities, by email"),
    agent: str | None = typer.Option(None, "--agent", help="Only this agent's Capabilities, by id"),
    limit: int = typer.Option(50, "--limit", min=1, max=200, help="Rows to show"),
    cursor: str | None = typer.Option(None, "--cursor", help="next_cursor of the previous page"),
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output"),
) -> None:
    """Find who can help with something, confirmed Capabilities first.

    Then declared ones, then stale ones. Capabilities live only on the server, so there is no local copy
    to choose; the output ends with `source: server`.
    """
    from cli.commands.capabilities import capability_line

    params: dict = {"limit": limit}
    if cursor:
        params["cursor"] = cursor
    if query.strip():
        params["q"] = query.strip()
    if person:
        params["person"] = person
    if agent:
        params["agent_id"] = agent
    resp = api_get("/api/directory/capabilities", params=params)
    if resp.status_code != 200:
        _fail(resp)
    body = resp.json()
    if as_json:
        typer.echo(json.dumps(body, indent=2))
        return
    items = body.get("data") or []
    if not items:
        typer.echo("Nobody has declared a Capability that matches.")
        _source()
        return
    for item in items:
        typer.echo(capability_line(item))
    if body.get("has_more"):
        typer.echo(f"({len(items)} of {body['total']}; more: add --cursor {body['next_cursor']})")
    _source()


@directory_app.command("import-absences", rich_help_panel=_SECTION_A)
def import_absences_from_job(
    file: Path = typer.Argument(..., exists=True, dir_okay=False, readable=True, help="A .json or .csv file"),
    source: str = typer.Option(..., "--source", help="The source the token may refresh, e.g. hr"),
    from_date: str | None = typer.Option(None, "--from", help="First day of the range this import replaces"),
    to_date: str | None = typer.Option(None, "--to", help="Last day of the range this import replaces"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Count what the import would do; nothing is written"),
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output"),
) -> None:
    """Replace one source's approved absences from a job, with a token limited to it.

    A scheduled job runs this with the same service account token as `agnes directory import`, carrying the
    scope `directory-import:<source>`. FILE is the same JSON or CSV as `agnes admin directory absences import`:
    `email`, `start_date`, `end_date` and optional `start_half_day` and `end_half_day`; a row whose `status`
    is not `approved` is skipped, and every other column stays on this computer. Without --from and --to it
    replaces every absence the source holds; with them only the absences overlapping that range. Output has
    counts only, never emails.
    """
    from cli.commands.admin_directory_absences import (
        range_flags,
        read_absences_file,
        report,
        require_range_support,
        resolve_range,
    )

    rows, file_from, file_to = read_absences_file(file)
    from_date, to_date = resolve_range(from_date, to_date, file_from, file_to)
    require_range_support(from_date, to_date)
    resp = api_put(
        f"/api/directory/sources/{quote(source, safe='')}/absences",
        json={"rows": rows, "dry_run": dry_run, "from_date": from_date, "to_date": to_date},
        timeout=300.0,
    )
    if resp.status_code != 200:
        try:
            detail = resp.json().get("detail")
        except ValueError:
            detail = None
        message = detail.get("message") if isinstance(detail, dict) else (detail or resp.text)
        typer.echo(f"Error ({resp.status_code}): {message}", err=True)
        raise typer.Exit(1)
    report(
        resp.json(),
        as_json,
        f"agnes directory import-absences {shlex.quote(str(file))} --source {shlex.quote(source)}"
        + range_flags(from_date, to_date),
    )


@directory_app.command("import", rich_help_panel=_SECTION_A)
def import_rows(
    file: Path = typer.Argument(..., exists=True, dir_okay=False, readable=True, help="A .json or .csv file"),
    source: str = typer.Option(..., "--source", help="The source the token may refresh, e.g. hr"),
    generated_at: str | None = typer.Option(
        None,
        "--generated-at",
        help="When the directory produced the file (ISO 8601). Default: the file's own value, else now",
    ),
    mode: str = typer.Option("replace", "--mode", help="replace, upsert or delete"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Plan the import and report it; nothing is written"),
    accept: list[str] | None = typer.Option(None, "--accept", help="Accept a guard by code, repeatable"),
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output"),
) -> None:
    """Refresh one directory source from a job, with a token limited to it.

    A scheduled job runs this with a service account token carrying the scope `directory-import:<source>`
    (an admin mints it on a service account). FILE is the same JSON or CSV as `agnes admin directory import`,
    read on the server. Guards refuse an empty file, one that removes many people, an older snapshot and rows
    with a bad email, and nothing changes; accept one with --accept CODE. Output has counts only, never emails.
    """
    payload, meta = read_import_file(file)
    body = {
        **payload,
        "mode": mode,
        "dry_run": dry_run,
        "accept": list(accept or []),
        "generated_at": generated_at or meta.get("generated_at") or datetime.now(UTC).isoformat(),
    }
    resp = api_put(f"/api/directory/sources/{quote(source, safe='')}", json=body, timeout=300.0)
    if resp.status_code != 200:
        try:
            detail = resp.json().get("detail")
        except ValueError:
            detail = None
        if isinstance(detail, dict) and detail.get("guards"):
            if as_json:
                typer.echo(json.dumps(detail, indent=2))
            else:
                for guard in detail["guards"]:
                    typer.echo(f"{guard['code']}: {guard['message']} Accept with --accept {guard['accept']}.", err=True)
                typer.echo("Nothing was changed.", err=True)
            raise typer.Exit(1)
        message = detail.get("message") if isinstance(detail, dict) else (detail or resp.text)
        typer.echo(f"Error ({resp.status_code}): {message}", err=True)
        raise typer.Exit(1)
    result = resp.json()
    if as_json:
        typer.echo(json.dumps(result, indent=2))
        return
    if result.get("dry_run"):
        typer.echo(
            f"{result['source']} (dry run, nothing written): would add {result['would_add']}, "
            f"remove {result['would_remove']}, keep {result['would_keep']}"
        )
        for guard in result["guards"]:
            typer.echo(f"  would be refused by {guard['code']}: {guard['message']}")
        return
    typer.echo(
        f"{result['source']}: {result['row_count']} people stored, {result['added_count']} added, "
        f"{result['removed_count']} removed, {result['kept_count']} kept (version {result['version']})"
    )
