from __future__ import annotations

import json as json_lib
from typing import Any

import typer

from cli.api_paths import encode_segment
from cli.client import api_delete, api_get, api_post, api_put, error_detail

computer_app = typer.Typer(help="Your computers: the machines your agents run their work on.")


_MACHINES = "Machines"
_INSIDE = "What runs inside"
_BROWSER = "Browser and screen"

login_app = typer.Typer(help="Logins saved for a computer's browser. The agent never sees the password.")
computer_app.add_typer(login_app, name="login", rich_help_panel=_BROWSER)

snapshot_app = typer.Typer(help="Snapshots of a computer: take one, list them, restore one.")
computer_app.add_typer(snapshot_app, name="snapshot", rich_help_panel=_MACHINES)

teach_app = typer.Typer(help="Teach a task: record the browser while you hold the screen.")
computer_app.add_typer(teach_app, name="teach", rich_help_panel=_BROWSER)


def _base(computer_id: str) -> str:
    return f"/api/v1/computers/{encode_segment(computer_id)}"


def _fail(resp: Any) -> None:
    status = resp.status_code
    if status == 404 and "computers_disabled" in error_detail(resp):
        typer.echo("Computers are not turned on for this server.", err=True)
    elif status == 404 and "computer_browser_disabled" in error_detail(resp):
        typer.echo("The computer browser is not turned on for this server.", err=True)
    elif status == 404 and "snapshot_not_found" in error_detail(resp):
        typer.echo("That snapshot does not exist; `agnes computer snapshot list <computer>` shows them.", err=True)
    elif status == 409 and "computer_busy" in error_detail(resp):
        typer.echo("The computer has running sessions; stop them first.", err=True)
    elif status == 501:
        typer.echo("This server keeps no computers (they need the Postgres app-state backend).", err=True)
    else:
        typer.echo(f"Failed: {error_detail(resp)}", err=True)
    raise typer.Exit(1)


def _line(item: dict) -> str:
    mark = "*" if item.get("is_default") else " "
    return f"{mark} {item['id']}  {item.get('status', ''):<10}  {item.get('kind', ''):<9}  {item.get('name', '')}"


def _emit(data: Any, json: bool, text: str) -> None:
    if json:
        typer.echo(json_lib.dumps({"source": "server", "data": data}, indent=2, default=str))
        return
    typer.echo(text)
    typer.echo("source: server")


@computer_app.command("list", rich_help_panel=_MACHINES)
def computer_list(json: bool = typer.Option(False, "--json", help="Emit raw JSON")) -> None:
    """List your computers.

    Server-only: computers are server app-state and are never pulled locally.
    """
    resp = api_get("/api/v1/computers")
    if resp.status_code != 200:
        _fail(resp)
    rows = resp.json()
    _emit(rows, json, "\n".join(_line(r) for r in rows) if rows else "You have no computers.")


@computer_app.command("show", rich_help_panel=_MACHINES)
def computer_show(
    computer_id: str = typer.Argument(..., help="The computer's id, as `agnes computer list` prints it"),
    json: bool = typer.Option(False, "--json", help="Emit raw JSON"),
) -> None:
    """Show one computer: its state, size and the agents that work on it.

    Server-only: computers are server app-state and are never pulled locally.
    """
    resp = api_get(_base(computer_id))
    if resp.status_code != 200:
        _fail(resp)
    row = resp.json()
    agents = ", ".join(a["name"] for a in row.get("agents", [])) or "none"
    lines = [
        _line(row),
        f"  cpus {row.get('cpus')}  memory {row.get('memory_mb')} MB  disk {row.get('disk_gb')} GB",
        f"  ready {'yes' if row.get('ready') else 'no'}  last used {row.get('last_used_at') or 'never'}",
        f"  agents: {agents}",
    ]
    if row.get("browser_ready") is False:
        lines.append(
            "  browser: this computer's image has no browser; Agnes builds a new image on the host, "
            "then restart the computer"
        )
    _emit(row, json, "\n".join(lines))


@computer_app.command("create", rich_help_panel=_MACHINES)
def computer_create(
    name: str = typer.Argument(..., help="A name for the computer"),
    kind: str = typer.Option(None, "--kind", help="auto, vm or container (default: the server's choice)"),
    json: bool = typer.Option(False, "--json", help="Emit raw JSON"),
) -> None:
    """Create a computer."""
    body: dict[str, Any] = {"name": name}
    if kind:
        body["kind"] = kind
    resp = api_post("/api/v1/computers", json=body)
    if resp.status_code != 201:
        _fail(resp)
    row = resp.json()
    _emit(row, json, f"Created {row['id']}.\n{_line(row)}")


def _power(verb: str, done: str, computer_id: str, json: bool, timeout: float) -> None:
    resp = api_post(f"{_base(computer_id)}/{verb}", timeout=timeout)
    if resp.status_code != 200:
        _fail(resp)
    row = resp.json()
    _emit(row, json, f"{done}.\n{_line(row)}")


@computer_app.command("start", rich_help_panel=_MACHINES)
def computer_start(
    computer_id: str = typer.Argument(..., help="The computer's id"),
    json: bool = typer.Option(False, "--json", help="Emit raw JSON"),
) -> None:
    """Start a computer."""
    _power("start", "Started", computer_id, json, 180.0)


@computer_app.command("hibernate", rich_help_panel=_MACHINES)
def computer_hibernate(
    computer_id: str = typer.Argument(..., help="The computer's id"),
    json: bool = typer.Option(False, "--json", help="Emit raw JSON"),
) -> None:
    """Hibernate a computer, keeping its files."""
    _power("hibernate", "Hibernated", computer_id, json, 120.0)


@computer_app.command("reset", rich_help_panel=_MACHINES)
def computer_reset(
    computer_id: str = typer.Argument(..., help="The computer's id"),
    json: bool = typer.Option(False, "--json", help="Emit raw JSON"),
) -> None:
    """Rebuild a computer from its image, keeping your home folder."""
    _power("reset", "Reset", computer_id, json, 360.0)


@computer_app.command("remove", rich_help_panel=_MACHINES)
def computer_remove(
    computer_id: str = typer.Argument(..., help="The computer's id"),
    yes: bool = typer.Option(False, "--yes", help="Do not ask for confirmation"),
) -> None:
    """Remove a computer and its home folder."""
    if not yes and not typer.confirm(f"Remove computer {computer_id} and everything on it?"):
        raise typer.Exit(1)
    resp = api_delete(_base(computer_id), timeout=180.0)
    if resp.status_code != 204:
        _fail(resp)
    typer.echo(f"Removed {computer_id}.")


@computer_app.command("assign", rich_help_panel=_MACHINES)
def computer_assign(
    agent_id: str = typer.Argument(..., help="The agent's id"),
    computer: str = typer.Option(..., "--computer", help="The computer's id"),
    json: bool = typer.Option(False, "--json", help="Emit raw JSON"),
) -> None:
    """Let one of your agents work on a computer."""
    current = api_get(_base(computer))
    if current.status_code != 200:
        _fail(current)
    ids = [a["id"] for a in current.json().get("agents", [])]
    if agent_id not in ids:
        ids.append(agent_id)
    resp = api_put(f"{_base(computer)}/agents", json={"agent_ids": ids})
    if resp.status_code != 200:
        _fail(resp)
    row = resp.json()
    _emit(row, json, f"Assigned {agent_id} to {row['id']}.")


@computer_app.command("sites", rich_help_panel=_BROWSER)
def computer_sites(
    computer_id: str = typer.Argument(..., help="The computer's id"),
    sites: list[str] = typer.Argument(None, help="Sites its browser may open, such as example.com"),
    clear: bool = typer.Option(False, "--clear", help="Allow any site again"),
    json: bool = typer.Option(False, "--json", help="Emit raw JSON"),
) -> None:
    """Show or set the sites a computer's browser may open.

    Without sites it shows the list; with sites it replaces it; --clear allows any site again.
    """
    if not sites and not clear:
        resp = api_get(_base(computer_id))
    else:
        resp = api_put(f"{_base(computer_id)}/sites", json={"sites": [] if clear else list(sites)})
    if resp.status_code != 200:
        _fail(resp)
    row = resp.json()
    allowed = row.get("allowed_sites") or []
    _emit(row, json, "\n".join(allowed) if allowed else "Any site.")


def _login_line(item: dict) -> str:
    label = f"  {item['label']}" if item.get("label") else ""
    return f"{item['id']}  {item['origin']}  {item['username']}{label}"


@computer_app.command("logins", rich_help_panel=_BROWSER)
def computer_logins(
    computer_id: str = typer.Argument(..., help="The computer's id"),
    check: bool = typer.Option(False, "--check", help="Say whether the filler in the computer's browser answers"),
    json: bool = typer.Option(False, "--json", help="Emit raw JSON"),
) -> None:
    """List a computer's saved logins, or check the filler with --check.

    Shows the site, label and username of each, never a password.
    """
    resp = api_get(f"{_base(computer_id)}/logins{'/check' if check else ''}")
    if resp.status_code != 200:
        _fail(resp)
    data = resp.json()
    if check:
        if data.get("connected"):
            text = f"The filler answers (last seen {data.get('seen_seconds_ago')} s ago); {data.get('logins')} saved."
        else:
            text = "The filler does not answer. It connects while the computer's browser is open in a conversation."
        _emit(data, json, text)
        return
    _emit(data, json, "\n".join(_login_line(r) for r in data) if data else "No saved logins.")


@computer_app.command("screens", rich_help_panel=_BROWSER)
def computer_screens(
    computer_id: str = typer.Argument(..., help="The computer's id"),
    json: bool = typer.Option(False, "--json", help="Emit raw JSON"),
) -> None:
    """List the screens open on a computer: yours and each agent's.

    Each agent that has a browser open works on a screen of its own. The page of the computer shows them.
    """
    resp = api_get(_base(computer_id))
    if resp.status_code != 200:
        _fail(resp)
    row = resp.json()
    if row.get("screens") is None:
        typer.echo("Screens for each agent are not turned on for this server.", err=True)
        raise typer.Exit(1)
    lines = [f"{row['view_path']}  :99  your screen"]
    lines += [
        f"{item['view_path']}  {item['display']}  {item.get('agent_name') or 'a conversation'}"
        for item in row["screens"]
    ]
    _emit({"owner": row["view_path"], "screens": row["screens"]}, json, "\n".join(lines))


@computer_app.command("login-store", rich_help_panel=_BROWSER)
def computer_login_store(
    computer_id: str = typer.Argument(..., help="The computer's id"),
    clear: bool = typer.Option(False, "--clear", help="Delete the captured sign-ins"),
    yes: bool = typer.Option(False, "--yes", help="Do not ask for confirmation"),
    json: bool = typer.Option(False, "--json", help="Emit raw JSON"),
) -> None:
    """List the sites in a computer's login store, or clear it with --clear.

    The store holds the cookies and local storage of the sites you signed in to on the computer's screen. It
    shows the sites and counts, never a value.
    """
    if clear:
        if not yes and not typer.confirm(f"Clear the login store of computer {computer_id}?"):
            raise typer.Exit(1)
        resp = api_delete(f"{_base(computer_id)}/login-store")
        if resp.status_code != 204:
            _fail(resp)
        _emit({"cleared": True}, json, "Login store cleared.")
        return
    resp = api_get(f"{_base(computer_id)}/login-store")
    if resp.status_code != 200:
        _fail(resp)
    data = resp.json()
    lines = [
        f"{item['origin']}  {item['cookies']} cookies  {item['local_items']} local items" for item in data["sites"]
    ]
    _emit(data, json, "\n".join(lines) if lines else "The login store is empty.")


@login_app.command("add")
def computer_login_add(
    computer_id: str = typer.Argument(..., help="The computer's id"),
    origin: str = typer.Option(..., "--origin", help="The site, such as example.com"),
    username: str = typer.Option(..., "--username", help="The username or email to sign in with"),
    label: str = typer.Option("", "--label", help="A name for this login"),
    password_stdin: bool = typer.Option(False, "--password-stdin", help="Read the password from standard input"),
    json: bool = typer.Option(False, "--json", help="Emit raw JSON"),
) -> None:
    """Save a login for a site on a computer.

    The password is asked for without echo, or read from standard input with --password-stdin.
    """
    import sys

    password = sys.stdin.readline().rstrip("\r\n") if password_stdin else typer.prompt("Password", hide_input=True)
    resp = api_post(
        f"{_base(computer_id)}/logins",
        json={"origin": origin, "username": username, "label": label, "password": password},
    )
    if resp.status_code != 201:
        _fail(resp)
    row = resp.json()
    _emit(row, json, f"Saved {row['id']} for {row['origin']}.")


@login_app.command("fill")
def computer_login_fill(
    computer_id: str = typer.Argument(..., help="The computer's id"),
    site: str = typer.Option("", "--site", help="The site to sign in to, such as example.com"),
    login_id: str = typer.Option("", "--login", help="The saved login's id, when a site has several"),
    json: bool = typer.Option(False, "--json", help="Emit raw JSON"),
) -> None:
    """Fill a saved login into the computer's browser page, as an agent does.

    Works only from inside an agent's session on the computer; the password never reaches this command.
    """
    resp = api_post(f"{_base(computer_id)}/logins/fill", json={"site": site, "login_id": login_id})
    if resp.status_code != 200:
        _fail(resp)
    row = resp.json()
    _emit(row, json, f"Filled {', '.join(row.get('fields') or [])} for {row['origin']}.")


@login_app.command("remove")
def computer_login_remove(
    computer_id: str = typer.Argument(..., help="The computer's id"),
    login_id: str = typer.Argument(..., help="The saved login's id, as `agnes computer logins` prints it"),
) -> None:
    """Remove a saved login and its password."""
    resp = api_delete(f"{_base(computer_id)}/logins/{encode_segment(login_id)}")
    if resp.status_code != 204:
        _fail(resp)
    typer.echo(f"Removed {login_id}.")


def _hand_line(row: dict) -> str:
    if row.get("held"):
        return "You hold the screen; its agents' browser waits."
    request = row.get("hand_request")
    if request:
        return f"An agent asks you to take over: {request.get('reason')}"
    return "Its agents have the screen."


@computer_app.command("take-control", rich_help_panel=_BROWSER)
def computer_take_control(
    computer_id: str = typer.Argument(..., help="The computer's id"),
    display: str = typer.Option("", "--display", help="The agent's screen to take, by its display (e.g. :100)"),
    json: bool = typer.Option(False, "--json", help="Emit raw JSON"),
) -> None:
    """Take control of a computer's screen so its agents' browser waits."""
    resp = api_post(f"{_base(computer_id)}/take-control", json={"display": display} if display else None)
    if resp.status_code != 200:
        _fail(resp)
    row = resp.json()
    _emit(row, json, _hand_line(row))


@computer_app.command("hand-back", rich_help_panel=_BROWSER)
def computer_hand_back(
    computer_id: str = typer.Argument(..., help="The computer's id"),
    note: str = typer.Option("", "--note", help="A note for the agent that asked for your hand"),
    reopen: bool = typer.Option(
        False, "--reopen", help="The agent's browser closed while it waited: ask it to open the page again and ask once more"
    ),
    json: bool = typer.Option(False, "--json", help="Emit raw JSON"),
) -> None:
    """Hand a computer back to its agents.

    An agent that asked for your hand gets a message to carry on, or with
    --reopen to open the page again and ask once more.
    """
    body: dict[str, Any] = {"note": note}
    if reopen:
        current = api_get(_base(computer_id))
        if current.status_code != 200:
            _fail(current)
        request = current.json().get("hand_request") or {}
        body.update(reopen=True, requested_at=request.get("requested_at"))
    resp = api_post(f"{_base(computer_id)}/hand-back", json=body)
    if resp.status_code != 200:
        _fail(resp)
    row = resp.json()
    _emit(row, json, "Handed back.")


@computer_app.command("hand-request", rich_help_panel=_BROWSER)
def computer_hand_request(
    computer_id: str = typer.Argument(..., help="The computer's id"),
    reason: str = typer.Argument(..., help="What the owner should do on the screen"),
    json: bool = typer.Option(False, "--json", help="Emit raw JSON"),
) -> None:
    """Ask a computer's owner to take over its screen, as an agent does."""
    resp = api_post(f"{_base(computer_id)}/hand-request", json={"reason": reason})
    if resp.status_code != 200:
        _fail(resp)
    row = resp.json()
    _emit(row, json, _hand_line(row))


@computer_app.command("files", rich_help_panel=_INSIDE)
def computer_files(
    computer_id: str = typer.Argument(..., help="The computer's id"),
    path: str = typer.Argument(None, help="Folder on the computer (default: your home folder)"),
    json: bool = typer.Option(False, "--json", help="Emit raw JSON"),
) -> None:
    """List the files in a folder on a computer.

    Server-only: the computer's files are read through the server, never pulled locally.
    """
    resp = api_get(f"{_base(computer_id)}/files", params={"path": path} if path else None)
    if resp.status_code != 200:
        _fail(resp)
    rows = resp.json()
    text = "\n".join(f"{'d' if r['type'] == 'dir' else '-'} {r['size']:>10}  {r['name']}" for r in rows)
    _emit(rows, json, text or "The folder is empty.")


@computer_app.command("services", rich_help_panel=_INSIDE)
def computer_services(
    computer_id: str = typer.Argument(..., help="The computer's id"),
    stop: str = typer.Option(None, "--stop", help="Stop this container instead of listing"),
    json: bool = typer.Option(False, "--json", help="Emit raw JSON"),
) -> None:
    """List the containers running on a computer, or stop one with --stop.

    Server-only when listing: the containers are read through the server, never pulled locally.
    """
    if stop:
        resp = api_post(f"{_base(computer_id)}/services/{encode_segment(stop)}/stop")
        if resp.status_code != 204:
            _fail(resp)
        typer.echo(f"Stopped {stop}.")
        return
    resp = api_get(f"{_base(computer_id)}/services")
    if resp.status_code != 200:
        _fail(resp)
    rows = resp.json()
    text = "\n".join(f"{r['name']}  {r['image']}  {r['status']}  {r['ports']}" for r in rows)
    _emit(rows, json, text or "No containers are running.")


def _recording_line(item: dict) -> str:
    skill = f"  skill {item['skill_name']}" if item.get("skill_name") else ""
    test = f"  test {item['test_status']}" if item.get("test_status") not in (None, "none") else ""
    return f"{item['id']}  {item['status']:<9}  {item['step_count']} steps{skill}{test}"


@teach_app.command("start")
def computer_teach_start(
    computer_id: str = typer.Argument(..., help="The computer's id"),
    json: bool = typer.Option(False, "--json", help="Emit raw JSON"),
) -> None:
    """Start recording your clicks and typing; you must hold the screen."""
    resp = api_post(f"{_base(computer_id)}/teach/start")
    if resp.status_code != 201:
        _fail(resp)
    row = resp.json()
    note = "" if row.get("extension_connected") else " The recorder has not answered yet; open the browser first."
    _emit(
        row,
        json,
        f"Recording {row['id']} (up to {row['max_steps']} steps, {row['max_minutes']} minutes). "
        f"Do the task, then run `agnes computer teach stop {computer_id} --name <name> --recording {row['id']}`.{note}",
    )


@teach_app.command("stop")
def computer_teach_stop(
    computer_id: str = typer.Argument(..., help="The computer's id"),
    name: str = typer.Option(..., "--name", help="The skill's name: lowercase letters, digits and dashes"),
    description: str = typer.Option("", "--description", help="When to use the skill, in one line"),
    recording_id: str = typer.Option("", "--recording", help="A stopped recording to save; needed when none is open"),
    json: bool = typer.Option(False, "--json", help="Emit raw JSON"),
) -> None:
    """Stop recording and save the task as a private draft skill in your Library."""
    resp = api_post(
        f"{_base(computer_id)}/teach/stop",
        json={"name": name, "description": description, "recording_id": recording_id},
    )
    if resp.status_code != 201:
        _fail(resp)
    row = resp.json()
    lines = [
        f"Saved {row['skill_name']} ({row['skill_id']}) as a private draft with {row['recording']['step_count']} steps."
    ]
    lines.append("Sites: " + (", ".join(row["boundaries"]) or "none"))
    for item in row["needs_logins"]:
        lines.append(f"Needs a login: {item['origin']} ({'saved' if item['saved'] else 'not saved yet'})")
    lines.append(row["hint"])
    _emit(row, json, "\n".join(lines))


@teach_app.command("test")
def computer_teach_test(
    computer_id: str = typer.Argument(..., help="The computer's id"),
    recording_id: str = typer.Argument(..., help="The recording's id, as `teach list` prints it"),
    wait: bool = typer.Option(True, "--wait/--no-wait", help="Wait for the run and print each step"),
    json: bool = typer.Option(False, "--json", help="Emit raw JSON"),
) -> None:
    """Run the recorded steps in the computer's browser and report each step."""
    import time

    resp = api_post(f"{_base(computer_id)}/teach/{encode_segment(recording_id)}/test")
    if resp.status_code != 202:
        _fail(resp)
    row = resp.json()
    while wait and row["test_status"] == "running":
        time.sleep(2)
        shown = api_get(f"{_base(computer_id)}/teach/{encode_segment(recording_id)}")
        if shown.status_code != 200:
            _fail(shown)
        row = shown.json()
    lines = [f"Test {row['test_status']}."]
    for entry in row.get("test_report") or []:
        error = f" ({entry['error']})" if entry.get("error") else ""
        lines.append(f"{entry['index'] + 1}. {entry['status']}: {entry['description']}{error}")
    _emit(row, json, "\n".join(lines))
    if row["test_status"] == "failed":
        raise typer.Exit(1)


@teach_app.command("list")
def computer_teach_list(
    computer_id: str = typer.Argument(..., help="The computer's id"),
    recording_id: str = typer.Argument("", help="Show one recording with its steps"),
    json: bool = typer.Option(False, "--json", help="Emit raw JSON"),
) -> None:
    """List a computer's recordings, or show one with its steps."""
    if recording_id:
        resp = api_get(f"{_base(computer_id)}/teach/{encode_segment(recording_id)}")
        if resp.status_code != 200:
            _fail(resp)
        row = resp.json()
        lines = [_recording_line(row)] + [f"{i}. {s['description']}" for i, s in enumerate(row["steps"], 1)]
        _emit(row, json, "\n".join(lines))
        return
    resp = api_get(f"{_base(computer_id)}/teach")
    if resp.status_code != 200:
        _fail(resp)
    rows = resp.json()
    _emit(rows, json, "\n".join(_recording_line(r) for r in rows) if rows else "No recordings.")


@snapshot_app.command("list")
def computer_snapshot_list(
    computer_id: str = typer.Argument(..., help="The computer's id"),
    json: bool = typer.Option(False, "--json", help="Emit raw JSON"),
) -> None:
    """List a computer's snapshots, newest first.

    Server-only: snapshots live with the computer on the server.
    """
    resp = api_get(f"{_base(computer_id)}/snapshots")
    if resp.status_code != 200:
        _fail(resp)
    rows = resp.json()
    _emit(rows, json, "\n".join(f"{r['name']}  {r['created_at']}" for r in rows) if rows else "No snapshots.")


@snapshot_app.command("take")
def computer_snapshot_take(
    computer_id: str = typer.Argument(..., help="The computer's id"),
    json: bool = typer.Option(False, "--json", help="Emit raw JSON"),
) -> None:
    """Take a snapshot of a computer; the newest five are kept."""
    resp = api_post(f"{_base(computer_id)}/snapshots", timeout=360.0)
    if resp.status_code != 201:
        _fail(resp)
    row = resp.json()
    _emit(row, json, f"Took {row['name']}.")


@snapshot_app.command("restore")
def computer_snapshot_restore(
    computer_id: str = typer.Argument(..., help="The computer's id"),
    snapshot: str = typer.Argument(..., help="The snapshot's name, as `snapshot list` prints it"),
    yes: bool = typer.Option(False, "--yes", help="Do not ask for confirmation"),
    json: bool = typer.Option(False, "--json", help="Emit raw JSON"),
) -> None:
    """Put a computer back as a snapshot had it; it is left asleep."""
    if not yes and not typer.confirm(f"Restore {snapshot} on computer {computer_id}? Changes since then are lost."):
        raise typer.Exit(1)
    resp = api_post(f"{_base(computer_id)}/snapshots/{encode_segment(snapshot)}/restore", timeout=360.0)
    if resp.status_code != 200:
        _fail(resp)
    row = resp.json()
    _emit(row, json, f"Restored {snapshot}. Start the computer to use it.\n{_line(row)}")
