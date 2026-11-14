from __future__ import annotations

import json
import re
import shlex
from urllib.parse import quote

import typer

from cli.client import api_delete, api_get, api_post, api_put
from cli.error_render import render_error

knowledge_repo_app = typer.Typer(
    help="Your Personal Knowledge Repository, the private copy of your Scout vault.\n\n"
    "Agnes hosts it for you alone: only you fetch and push it.",
    no_args_is_help=True,
)
local_only_app = typer.Typer(
    help="Folders and files of your vault that never leave your computer.", no_args_is_help=True
)
knowledge_repo_app.add_typer(local_only_app, name="local-only")

_PATH = "/api/me/knowledge-repository"


def _fail(resp) -> None:
    if resp.status_code == 501:
        typer.echo(
            "This command needs the Postgres app-state backend — this instance still runs the frozen DuckDB backend.",
            err=True,
        )
        raise typer.Exit(1)
    try:
        body = resp.json()
    except Exception:  # noqa: BLE001
        body = resp.text
    typer.echo(render_error(resp.status_code, body), err=True)
    raise typer.Exit(1)


def _megabytes(size: int) -> str:
    return f"{size / (1024 * 1024):.1f} MB"


def _print_status(data: dict) -> None:
    if not data["exists"]:
        hint = "create it with `agnes knowledge-repo create`" if data["can_create"] else "it is not offered to you"
        typer.echo(f"You have no Personal Knowledge Repository; {hint}.")
        return
    typer.echo(f"Clone: git clone {data['clone_url']}")
    typer.echo("       (git asks for a password: use your Agnes personal access token)")
    typer.echo(f"Size: {_megabytes(data['size_bytes'])}; last push {data.get('last_push_at') or 'never'}")
    typer.echo(f"Head: {data.get('head_sha') or 'empty'}")
    typer.echo("Local-Only Paths: " + (", ".join(data["local_only_paths"]) or "none"))
    if data.get("pending_server_commits"):
        typer.echo(f"{data['pending_server_commits']} Agnes commit(s) on top of your last push: pull before you write.")


def _status() -> dict:
    resp = api_get(_PATH)
    if resp.status_code != 200:
        _fail(resp)
    return resp.json()


@knowledge_repo_app.command("status")
def status(as_json: bool = typer.Option(False, "--json", help="Emit raw JSON")):
    """Show your repository: its clone address, size, last push and Local-Only Paths."""
    data = _status()
    if as_json:
        typer.echo(json.dumps(data, indent=2))
        return
    _print_status(data)


@knowledge_repo_app.command("search")
def search(
    query: str = typer.Argument(..., help="Words to look for"),
    path_prefix: str | None = typer.Option(None, "--path-prefix", help="Only notes under this folder"),
    note_type: str | None = typer.Option(None, "--type", help="Only notes whose frontmatter type is this"),
    limit: int = typer.Option(10, "--limit", min=1, max=25, help="How many hits to return"),
    as_json: bool = typer.Option(False, "--json", help="Emit raw JSON"),
):
    """Search your own repository by content.

    Server-only: it searches the index Agnes keeps of your repository, not your laptop vault.
    Every hit is from your repository; private notes are included because they are yours.
    """
    params: dict = {"q": query, "k": limit}
    if path_prefix:
        params["path_prefix"] = path_prefix
    if note_type:
        params["type"] = note_type
    resp = api_get(f"{_PATH}/search", params=params)
    if resp.status_code != 200:
        _fail(resp)
    data = resp.json()
    from src.mcp_tooling import fence_knowledge_text, mark_knowledge_json

    if as_json:
        typer.echo(json.dumps(mark_knowledge_json(data), indent=2))
        return
    if not data["results"]:
        typer.echo("Nothing in your repository matched. Matching is on whole words; try other words.")
    lines = []
    for hit in data["results"]:
        section = f" > {hit['section']}" if hit.get("section") else ""
        private = " [private]" if hit.get("visibility") == "private" else ""
        lines.append(f"{hit['path']}{section}{private}  ({hit['origin_label']})")
        if hit.get("title"):
            lines.append(f"  {hit['title']}")
        lines.append(f"  {hit['snippet']}")
    if lines:
        typer.echo(fence_knowledge_text("\n".join(lines)))
    typer.echo(f"source: server ({data['retrieval_mode']})")


@knowledge_repo_app.command("read")
def read(
    path: str = typer.Argument(..., help="The file's path, as search shows it"),
    offset: int = typer.Option(0, "--offset", min=0, help="Character offset to start from"),
    as_json: bool = typer.Option(False, "--json", help="Emit raw JSON"),
    raw: bool = typer.Option(False, "--raw", help="Print only the text, byte-exact, with no notice or fence"),
):
    """Read one file of your own repository at its latest commit.

    Server-only: it reads the copy in Agnes, 20,000 characters at a time; --offset continues.
    The text is printed between untrusted-content fence lines after a notice; --raw prints it alone.
    """
    from src.mcp_tooling import fence_knowledge_text, mark_knowledge_json

    resp = api_get(f"{_PATH}/files/{quote(path.lstrip('/'), safe='/')}", params={"offset": offset})
    if resp.status_code != 200:
        _fail(resp)
    data = resp.json()
    if as_json:
        typer.echo(json.dumps(mark_knowledge_json(data), indent=2))
        return
    if raw:
        typer.echo(data["text"], nl=False)
        if data.get("next_offset") is not None:
            typer.echo(f"\n... continue with --offset {data['next_offset']} of {data['total_chars']} characters", err=True)
        return
    typer.echo(f"{data['path']} ({data['origin_label']}, {data.get('visibility') or 'normal'}, commit {data['commit'][:12]})")
    typer.echo(fence_knowledge_text(data["text"]))
    if data.get("next_offset") is not None:
        typer.echo(f"... continue with --offset {data['next_offset']} of {data['total_chars']} characters")
    typer.echo("source: server")


@knowledge_repo_app.command("links")
def links(
    path: str = typer.Argument(..., help="The note, as a path or a link target"),
    as_json: bool = typer.Option(False, "--json", help="Emit raw JSON"),
):
    """Show the links one note of your repository makes, and its backlinks.

    Server-only: it reads the index Agnes keeps of your repository.
    """
    resp = api_get(f"{_PATH}/links", params={"path": path})
    if resp.status_code != 200:
        _fail(resp)
    data = resp.json()
    from src.mcp_tooling import fence_knowledge_text, mark_knowledge_json

    if as_json:
        typer.echo(json.dumps(mark_knowledge_json(data), indent=2))
        return
    typer.echo(f"{data['path']} ({data['origin_label']})")
    lines = ["Links to:"]
    lines += [f"  [[{link['link_text']}]] -> {link['path'] or 'unresolved'}" for link in data["outgoing"] or []]
    if not data["outgoing"]:
        lines.append("  none")
    lines.append("Linked from:")
    lines += [
        f"  {link['path']}" + (f" ({link['title']})" if link.get("title") else "") for link in data["incoming"] or []
    ]
    if not data["incoming"]:
        lines.append("  none")
    typer.echo(fence_knowledge_text("\n".join(lines)))
    typer.echo("source: server")


@knowledge_repo_app.command("create")
def create(as_json: bool = typer.Option(False, "--json", help="Emit raw JSON")):
    """Create your Personal Knowledge Repository.

    It starts as an empty git repository that only you can fetch and push.
    """
    resp = api_post(_PATH)
    if resp.status_code != 201:
        _fail(resp)
    data = resp.json()
    if as_json:
        typer.echo(json.dumps(data, indent=2))
        return
    typer.echo("Created your Personal Knowledge Repository.")
    _print_status(data)


@knowledge_repo_app.command("delete")
def delete(yes: bool = typer.Option(False, "--yes", help="Confirm the delete; it cannot be undone")):
    """Delete your repository in Agnes for good.

    The vault on your computer is not touched.
    """
    if not yes:
        typer.echo("Deleting your repository in Agnes cannot be undone; pass --yes to confirm.", err=True)
        raise typer.Exit(2)
    resp = api_delete(_PATH)
    if resp.status_code != 204:
        _fail(resp)
    typer.echo("Your Personal Knowledge Repository in Agnes is deleted.")


def _save(paths: list[str], as_json: bool) -> None:
    resp = api_put(f"{_PATH}/local-only-paths", json={"paths": paths})
    if resp.status_code != 200:
        _fail(resp)
    data = resp.json()
    if as_json:
        typer.echo(json.dumps(data, indent=2))
        return
    typer.echo("Local-Only Paths: " + (", ".join(data["local_only_paths"]) or "none"))
    if data["removed_from_head"]:
        typer.echo(
            f"Removed {len(data['removed_from_head'])} file(s) from the repository's main branch. Older commits "
            "still hold them; delete and re-create the repository to drop them from its history."
        )


@local_only_app.command("list")
def local_only_list(as_json: bool = typer.Option(False, "--json", help="Emit raw JSON")):
    """List your Local-Only Paths and the ones that are always local."""
    data = _status()
    if as_json:
        typer.echo(
            json.dumps(
                {"local_only_paths": data["local_only_paths"], "always_local_paths": data["always_local_paths"]},
                indent=2,
            )
        )
        return
    if not data["exists"]:
        _print_status(data)
        return
    for path in data["local_only_paths"]:
        typer.echo(path)
    typer.echo("Always local: " + ", ".join(data["always_local_paths"]))


@local_only_app.command("add")
def local_only_add(
    path: str = typer.Argument(..., help="A folder ending in / or a file, relative to the vault root"),
    as_json: bool = typer.Option(False, "--json", help="Emit raw JSON"),
):
    """Keep a folder or file on your computer.

    Files already in the repository under it are removed from its main branch.
    """
    current = _status()
    if not current["exists"]:
        _print_status(current)
        raise typer.Exit(1)
    _save([*current["local_only_paths"], path], as_json)


@local_only_app.command("remove")
def local_only_remove(
    path: str = typer.Argument(..., help="An entry exactly as `agnes knowledge-repo local-only list` shows it"),
    as_json: bool = typer.Option(False, "--json", help="Emit raw JSON"),
):
    """Let a folder or file reach Agnes again."""
    current = _status()
    if path not in current["local_only_paths"]:
        typer.echo(f"{path} is not one of your Local-Only Paths.", err=True)
        raise typer.Exit(1)
    _save([entry for entry in current["local_only_paths"] if entry != path], as_json)


lease_app = typer.Typer(
    help="The writer lease: one place at a time may push to your repository.\n\n"
    "Its holder is your laptop or a run in Agnes.",
    no_args_is_help=True,
)
knowledge_repo_app.add_typer(lease_app, name="lease")

_LEASE_PATH = f"{_PATH}/lease"
_TOKEN_HEADER = "X-Agnes-Lease-Token"


def _print_lease(data: dict) -> None:
    if data.get("held"):
        typer.echo(
            f"Held by {data['holder_kind']} {data.get('holder_label') or data.get('holder_ref')} "
            f"until {data['expires_at']} (generation {data['generation']})"
        )
    elif data.get("expired"):
        typer.echo(f"Free: the lease of {data.get('holder_label') or data.get('holder_ref')} expired")
    else:
        typer.echo(f"Free (generation {data['generation']})")
    if data.get("enforced"):
        typer.echo("Every push needs the current lease.")
    else:
        typer.echo("No lease yet: pushes are accepted without one until the first lease is taken.")


@lease_app.command("status")
def lease_status(as_json: bool = typer.Option(False, "--json", help="Emit raw JSON")):
    """Show who holds the writer lease and until when."""
    resp = api_get(_LEASE_PATH)
    if resp.status_code != 200:
        _fail(resp)
    data = resp.json()
    if as_json:
        typer.echo(json.dumps(data, indent=2))
        return
    _print_lease(data)


@lease_app.command("acquire")
def lease_acquire(
    holder_ref: str = typer.Option(
        None, "--holder-ref", help="Who holds it, stable across runs; defaults to this computer"
    ),
    label: str = typer.Option(None, "--label", help="A name you recognise, shown to you when the lease is held"),
    holder_kind: str = typer.Option("laptop", "--holder-kind", help="laptop or agnes"),
    as_json: bool = typer.Option(False, "--json", help="Emit raw JSON"),
):
    """Take the writer lease.

    Prints the token and generation to send with every push, for example
    git -c http.extraHeader="X-Agnes-Lease-Token: <token>" -c
    http.extraHeader="X-Agnes-Lease-Generation: <generation>" push.
    From the first lease on, a push without the current lease is refused.
    """
    import socket

    host = socket.gethostname() or "laptop"
    body = {"holder_kind": holder_kind, "holder_ref": holder_ref or f"laptop:{host}", "holder_label": label or host}
    resp = api_post(_LEASE_PATH, json=body)
    if resp.status_code not in (200, 201):
        _fail(resp)
    data = resp.json()
    if as_json:
        typer.echo(json.dumps(data, indent=2))
        return
    typer.echo(f"Token: {data['token']}")
    typer.echo(f"Generation: {data['generation']}")
    typer.echo(f"Expires: {data['expires_at']}; renew with `agnes knowledge-repo lease renew --token <token>`")


@lease_app.command("renew")
def lease_renew(
    token: str = typer.Option(..., "--token", help="The token that lease acquire printed"),
    as_json: bool = typer.Option(False, "--json", help="Emit raw JSON"),
):
    """Extend the lease you hold."""
    resp = api_post(f"{_LEASE_PATH}/renew", headers={_TOKEN_HEADER: token})
    if resp.status_code != 200:
        _fail(resp)
    data = resp.json()
    if as_json:
        typer.echo(json.dumps(data, indent=2))
        return
    _print_lease(data)


@lease_app.command("release")
def lease_release(
    token: str = typer.Option(None, "--token", help="The token that lease acquire printed"),
    force: bool = typer.Option(
        False, "--force", help="Free a wedged lease without its token; its old holder can never push again"
    ),
):
    """Give the writer lease back."""
    if not token and not force:
        typer.echo("Pass the lease --token, or --force to free a lease you no longer have the token of.", err=True)
        raise typer.Exit(2)
    resp = api_delete(
        _LEASE_PATH, headers={_TOKEN_HEADER: token} if token else None, params={"force": force} if force else None
    )
    if resp.status_code != 204:
        _fail(resp)
    typer.echo("The writer lease is free." if not force else "The writer lease is free; its old holder is fenced.")


capture_app = typer.Typer(
    help="Personal notes drawn from the pages of your repository.\n\n"
    "Agnes reads your entity, topic, project and source pages, never your daily action items.",
    no_args_is_help=True,
)
knowledge_repo_app.add_typer(capture_app, name="capture")


def _print_capture(data: dict) -> None:
    if not data["enabled"]:
        typer.echo("Memory about you is off, so nothing is read from your repository.")
    typer.echo(
        f"Read: {data['captured_files']} of {data['eligible_files']} pages; {data['remaining_files']} still to read"
    )
    typer.echo(f"Notes from your repository: {data['active_notes']} saved, {data['waiting_notes']} waiting for you")


@capture_app.command("status")
def capture_status(as_json: bool = typer.Option(False, "--json", help="Emit raw JSON")):
    """Show how far your repository has been read into your personal notes."""
    resp = api_get(f"{_PATH}/capture")
    if resp.status_code != 200:
        _fail(resp)
    data = resp.json()
    if as_json:
        typer.echo(json.dumps(data, indent=2))
        return
    _print_capture(data)


@capture_app.command("backfill")
def capture_backfill(as_json: bool = typer.Option(False, "--json", help="Emit raw JSON")):
    """Read the unread pages of your repository into your personal notes.

    It reads ten pages at a time until none is left. Follow it with `agnes knowledge-repo capture status`.
    """
    resp = api_post(f"{_PATH}/capture/backfill")
    if resp.status_code != 202:
        _fail(resp)
    data = resp.json()
    if as_json:
        typer.echo(json.dumps(data, indent=2))
        return
    typer.echo("Started reading your repository into your personal notes.")
    _print_capture(data)


shared_app = typer.Typer(
    help="Notes other people share with you from their repositories.\n\n"
    "Only what its owner shared with you, read-only. Which notes you were shown is recorded for the owner.",
    invoke_without_command=True,
)
knowledge_repo_app.add_typer(shared_app, name="shared")

_SHARED_PATH = "/api/v1/me/shared-knowledge"


@shared_app.callback()
def shared_list(
    ctx: typer.Context,
    owner: str | None = typer.Option(None, "--owner", help="Only this person, by email or user id"),
    as_json: bool = typer.Option(False, "--json", help="Emit raw JSON"),
):
    """List who shares notes with you, and the folders and counts.

    Server-only: shared notes live in their owners' repositories in Agnes, never on your computer.
    --json and --owner given here also apply to the search after them.
    """
    if ctx.invoked_subcommand is not None:
        return
    resp = api_get(_SHARED_PATH, params={"owner": owner} if owner else None)
    if resp.status_code != 200:
        _fail(resp)
    data = resp.json()
    from src.mcp_tooling import fence_knowledge_text, mark_knowledge_json

    if as_json:
        typer.echo(json.dumps(mark_knowledge_json(data), indent=2))
        return
    if not data["owners"]:
        typer.echo("Nobody shares notes with you yet.")
    lines = []
    for entry in data["owners"]:
        lines.append(f"{entry['owner_name']} <{entry['owner_email']}>: {entry['notes']} note(s)")
        for folder in entry["folders"]:
            lines.append(f"  {folder['folder'] or '.'}/  {folder['notes']} note(s)  ({folder['origin_label']})")
    if lines:
        typer.echo(fence_knowledge_text("\n".join(lines)))
    typer.echo("source: server")


def _group_options(ctx: typer.Context) -> tuple[str | None, bool]:
    params = ctx.parent.params if ctx.parent is not None else {}
    return params.get("owner"), bool(params.get("as_json"))


@shared_app.command("search")
def shared_search(
    ctx: typer.Context,
    query: str = typer.Argument(..., help="Words to look for"),
    owner: str | None = typer.Option(None, "--owner", help="Only notes this person shares, by email or user id"),
    path_prefix: str | None = typer.Option(None, "--path-prefix", help="Only notes under this folder"),
    limit: int = typer.Option(10, "--limit", min=1, max=25, help="How many hits to return"),
    as_json: bool = typer.Option(False, "--json", help="Emit raw JSON"),
):
    """Search the notes other people share with you.

    Server-only: it searches the notes their owners shared with you in Agnes.
    Every hit names whose repository it is from and who else it is shared with.
    """
    group_owner, group_json = _group_options(ctx)
    if group_owner and owner and group_owner.strip().lower() != owner.strip().lower():
        typer.echo(
            "Two different --owner values; give it once: "
            f"agnes knowledge-repo shared search {shlex.quote(query)} --owner {shlex.quote(owner)}",
            err=True,
        )
        raise typer.Exit(2)
    owner = owner or group_owner
    as_json = as_json or group_json
    params: dict = {"q": query, "k": limit}
    if owner:
        params["owner"] = owner
    if path_prefix:
        params["path_prefix"] = path_prefix
    resp = api_get(f"{_SHARED_PATH}/search", params=params)
    if resp.status_code != 200:
        _fail(resp)
    data = resp.json()
    from src.mcp_tooling import fence_knowledge_text, mark_knowledge_json

    if as_json:
        typer.echo(json.dumps(mark_knowledge_json(data), indent=2))
        return
    if not data["results"]:
        typer.echo("Nothing shared with you matched. Matching is on whole words; try other words.")
    lines = []
    for hit in data["results"]:
        section = f" > {hit['section']}" if hit.get("section") else ""
        lines.append(f"{hit['owner_email']}: {hit['path']}{section}  ({hit['origin_label']})")
        if hit.get("title"):
            lines.append(f"  {hit['title']}")
        lines.append(f"  {hit['snippet']}")
    if lines:
        typer.echo(fence_knowledge_text("\n".join(lines)))
    typer.echo(f"source: server ({data['retrieval_mode']})")


@shared_app.command("read")
def shared_read(
    ctx: typer.Context,
    owner: str = typer.Argument(..., help="The owner's email or user id"),
    path: str = typer.Argument(..., help="The note's path as search shows it, or a link to it as a note shows it"),
    offset: int = typer.Option(0, "--offset", min=0, help="Character offset to start from"),
    as_json: bool = typer.Option(False, "--json", help="Emit raw JSON"),
):
    """Read one note another person shares with you.

    Server-only: it reads the owner's copy in Agnes, 20,000 characters at a time; --offset continues.
    A link as a note shows it, such as design or sub/notes.md, opens the note it names among those shared
    with you; a name that fits several lists their full paths.
    Links to notes you cannot see show their text only.
    """
    from src.mcp_tooling import fence_knowledge_text, mark_knowledge_json

    group_owner, group_json = _group_options(ctx)
    if group_owner and group_owner.strip().lower() != owner.strip().lower():
        typer.echo(
            "read takes the owner as its first argument; drop --owner: "
            f"agnes knowledge-repo shared read {shlex.quote(owner)} {shlex.quote(path)}",
            err=True,
        )
        raise typer.Exit(2)
    as_json = as_json or group_json

    target = re.sub(r"^(?:\.{1,2}/)+", "", path.strip().lstrip("/"))
    resp = api_get(
        f"{_SHARED_PATH}/{quote(owner.strip(), safe='@')}/files/{quote(target, safe='/')}",
        params={"offset": offset},
    )
    if resp.status_code != 200:
        _fail(resp)
    data = resp.json()
    if as_json:
        typer.echo(json.dumps(mark_knowledge_json(data), indent=2))
        return
    typer.echo(f"{data['path']} ({data['origin_label']})")
    typer.echo(fence_knowledge_text(data["text"]))
    if data.get("next_offset") is not None:
        typer.echo(f"... continue with --offset {data['next_offset']} of {data['total_chars']} characters")
    typer.echo("source: server")


shares_app = typer.Typer(
    help="What you share from your repository, and with whom.\n\n"
    "Agnes can only stop a share; sharing a folder or adding a person is `scoutctl kb share` in your vault.",
    invoke_without_command=True,
)
knowledge_repo_app.add_typer(shares_app, name="shares")

_OWNER_PATH = "/api/v1/me/knowledge-repository"


def _principal_text(entry: dict) -> str:
    name = entry.get("name") or entry.get("email") or entry["principal"]
    if entry["kind"] == "group":
        members = ", ".join(m["name"] or m["email"] for m in entry.get("members") or []) or "no other members"
        return f"group {name} ({members})"
    return name if entry.get("known") else f"{name} (no active account; admits nobody)"


@shares_app.callback()
def shares_list(ctx: typer.Context, as_json: bool = typer.Option(False, "--json", help="Emit raw JSON")):
    """List what you share, with whom, how many notes, and the stops you made in Agnes.

    Server-only: read from your repository's latest commit in Agnes. A stop stays in force until you share
    again with `scoutctl kb share`.
    """
    if ctx.invoked_subcommand is not None:
        return
    resp = api_get(f"{_OWNER_PATH}/shares")
    if resp.status_code != 200:
        _fail(resp)
    data = resp.json()
    if as_json:
        typer.echo(json.dumps(data, indent=2, default=str))
        return
    if not data["federation_enabled"]:
        typer.echo("Sharing is off in your vault (federation.enabled); you share nothing.")
    elif not data["shares"]:
        typer.echo("You share nothing.")
    for share in data["shares"]:
        typer.echo(
            f"{share['glob']}  ({share['kind']}, {share['notes']} note(s), {share['private_excluded']} private left out)"
        )
        for entry in share["principals"]:
            typer.echo(f"  with {_principal_text(entry)}")
        for stop in share["stops"]:
            who = stop["principal"] or "everyone"
            typer.echo(f"  STOPPED for {who} since {stop['created_at']} (write-back: {stop['write_back']})")
    for stop in data.get("stops_not_listed") or []:
        who = stop["principal"] or "everyone"
        typer.echo(f"{stop['glob']}  (no longer listed in your vault)  STOPPED for {who} since {stop['created_at']}")
    for stop in data.get("cleared_stops") or []:
        who = stop["principal"] or "everyone"
        typer.echo(f"{stop['glob']}  stop for {who} cleared {stop['cleared_at']}")
    if data.get("pending_server_commits"):
        typer.echo(f"{data['pending_server_commits']} Agnes commit(s) on top of your last push: pull before you write.")
    typer.echo("source: server")


@shares_app.command("stop")
def shares_stop(
    glob: str = typer.Argument(..., help="The share as `agnes knowledge-repo shares` lists it"),
    person: str | None = typer.Option(None, "--person", help="Stop it only for this email or group:<id>"),
    no_write_back: bool = typer.Option(
        False, "--no-write-back", help="Leave your vault's scout-config.yaml to you; stop in Agnes only"
    ),
    as_json: bool = typer.Option(False, "--json", help="Emit raw JSON"),
):
    """Stop a share for everyone, or for one person or group, from the next read on.

    Server-only: the stop is in force in Agnes at once, before any sync. It only narrows; nothing in Agnes
    undoes it. Share again with `scoutctl kb share` in your vault.
    """
    body: dict = {"glob": glob, "write_back": not no_write_back}
    if person:
        body["person"] = person
    resp = api_post(f"{_OWNER_PATH}/shares/stop", json=body)
    if resp.status_code != 201:
        _fail(resp)
    data = resp.json()
    if as_json:
        typer.echo(json.dumps(data, indent=2, default=str))
        return
    stop = data["stop"]
    who = stop["principal"] or "everyone"
    verb = "Stopped" if data["created"] else "Already stopped:"
    typer.echo(f"{verb} {stop['glob']} for {who}. In force from the next read.")
    notes = {
        "pending": "Agnes will write it into your vault's privacy policy; pull before you next write.",
        "written": "Written into your vault's privacy policy; pull before you next write.",
        "not_mirrored": "Your vault does not sync scout-config.yaml, so the stop lives in Agnes only.",
        "not_requested": "Your vault is left to you.",
        "skipped": "Not written into your vault; your vault still lists the share.",
    }
    typer.echo(notes.get(stop["write_back"], ""))
    typer.echo("source: server")


@knowledge_repo_app.command("share-reads")
def share_reads(
    since: str | None = typer.Option(None, "--since", help="Only reads at or after this ISO 8601 time"),
    cursor: str | None = typer.Option(None, "--cursor", help="Page back: the cursor the previous page printed"),
    person: str | None = typer.Option(None, "--person", help="Only this reader, by email or user id"),
    limit: int = typer.Option(100, "--limit", min=1, max=500, help="How many audit rows to read"),
    as_json: bool = typer.Option(False, "--json", help="Emit raw JSON"),
):
    """Who was shown which of your shared notes, when, and through which surface.

    Server-only: from Agnes's audit of shared reads. A note is `read` or `shown in search`; what the reader
    searched for is never shown.
    """
    params: dict = {"limit": limit}
    if since:
        params["since"] = since
    if cursor:
        params["cursor"] = cursor
    if person:
        params["person"] = person
    resp = api_get(f"{_OWNER_PATH}/share-reads", params=params)
    if resp.status_code != 200:
        _fail(resp)
    data = resp.json()
    if as_json:
        typer.echo(json.dumps(data, indent=2, default=str))
        return
    if not data["reads"]:
        typer.echo("Nobody was shown a note you share.")
    for row in data["reads"]:
        how = "read" if row["how"] == "read" else "shown in search"
        flag = "  (joined the group after you shared)" if row["joined_after_share"] else ""
        typer.echo(
            f"{row['at']}  {row['reader_name']} <{row['reader_email']}>  {how}  {row['path']}  via {row['surface']}{flag}"
        )
    if data.get("truncated"):
        typer.echo(f"... more; older ones with --cursor '{data['next_cursor']}', or narrow with --person")
    typer.echo("source: server")
