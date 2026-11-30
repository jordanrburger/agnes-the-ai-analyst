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
    marks = " (dismissed)" if item.get("dismissed") else ""
    marks += " (disputed: a newer statement contradicts it, waiting for a decision)" if item.get("disputed") else ""
    count = int(item.get("evidence_count") or 0)
    taught = f"taught in {count} conversation{'' if count == 1 else 's'}"
    return (
        f"{_plain(item.get('id'))}{marks}  {_plain(item.get('title'))} [{domains}; {taught}]\n"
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


notes_app = typer.Typer(help="Your own Memory Notes: what Agnes remembers about you", no_args_is_help=True)
memory_app.add_typer(notes_app, name="notes")

_NOTES_PATH = "/api/me/memory/notes"


def _fail_note(resp, what: str) -> None:
    typer.echo(f"Failed to {what}: {error_detail(resp)}", err=True)
    raise typer.Exit(1)


def _note_line(note: dict) -> str:
    source = f"  [{_plain(note['client'])}]" if note.get("client") else ""
    return f"{_plain(note.get('status')):9} {_plain(note.get('id'))}  {_plain(note.get('content'))}{source}"


def _source(session: str | None, client: str | None) -> dict:
    from cli.lib.client_session import (
        CLAUDE_CODE,
        CLIENT_FLAGS,
        current_client_session,
        is_session_id,
        workspace_for_session_lookup,
    )

    if client is not None and client not in CLIENT_FLAGS:
        typer.echo("Error: --client must be claude-code or codex.", err=True)
        raise typer.Exit(2)
    if session:
        if not is_session_id(session):
            typer.echo(f"Error: {session!r} is not a session id.", err=True)
            raise typer.Exit(2)
        return {"client": CLIENT_FLAGS[client] if client else CLAUDE_CODE, "client_session_id": session}
    found = current_client_session(workspace_for_session_lookup())
    if found is None:
        return {}
    return {"client": found[0], "client_session_id": found[1]}


def _write_note(content: str, scope: str, extra: dict, as_json: bool) -> dict:
    payload = {k: v for k, v in {"content": content, "scope": scope, **extra}.items() if v is not None}
    resp = api_post(_NOTES_PATH, json=payload)
    if resp.status_code != 201:
        _fail_note(resp, "save the note" if scope == "personal" else "suggest the fact")
    data = resp.json()
    if as_json:
        typer.echo(_json.dumps(data, indent=2))
    return data


@notes_app.command("list")
def notes_list(
    status: str | None = typer.Option(None, "--status", help="pending, active, archived or suggested"),
    as_json: bool = typer.Option(False, "--json"),
):
    """List your own Memory Notes, newest first."""
    resp = api_get(_NOTES_PATH, params={"status": status} if status else None)
    if resp.status_code != 200:
        _fail_note(resp, "list your notes")
    data = resp.json()
    if as_json:
        typer.echo(_json.dumps(data, indent=2))
        return
    notes = data.get("data") or []
    if not notes:
        typer.echo("Agnes remembers nothing about you yet.")
        return
    for note in notes:
        typer.echo(_note_line(note))


@notes_app.command("add")
def notes_add(
    content: str = typer.Argument(..., help="The note: one or two short sentences about the person"),
    observed: bool = typer.Option(
        False, "--observed", help="Noticed over the session rather than stated; needs --reason"
    ),
    reason: str | None = typer.Option(None, "--reason", help="With --observed: one line saying what you saw"),
    replaces: str | None = typer.Option(None, "--replaces", help="Id of the active note this one supersedes"),
    session: str | None = typer.Option(
        None, "--session", help="Client session id to record as the source. Default: the session this runs in"
    ),
    client: str | None = typer.Option(None, "--client", help="claude-code or codex, with --session"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Save a note the person confirmed. It is active at once and applies from their next conversation."""
    extra = {
        "origin": "observed" if observed else "stated",
        "reason": reason,
        "replaces": replaces,
        **_source(session, client),
    }
    data = _write_note(content, "personal", extra, as_json)
    if not as_json:
        typer.echo(f"Saved note {_plain(data['id'])}. It applies from the next conversation.")
        typer.echo(f"Undo: agnes memory notes remove {_plain(data['id'])}")


@notes_app.command("suggest")
def notes_suggest(
    content: str = typer.Argument(..., help="A fact for everyone, as a standalone sentence"),
    session: str | None = typer.Option(
        None, "--session", help="Client session id to record as the source. Default: the session this runs in"
    ),
    client: str | None = typer.Option(None, "--client", help="claude-code or codex, with --session"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Suggest a fact for everyone. It is checked before anyone gets it, by Agnes or by a reviewer."""
    data = _write_note(content, "organization", _source(session, client), as_json)
    if as_json:
        return
    note = _plain(data["id"])
    if data.get("checked_by") == "agnes":
        typer.echo(
            f"Sent to the Brain as note {note}. Agnes checks it within a few minutes and either adds it for "
            "everyone or turns it down; nobody has to approve it. If it disagrees with what the Brain says now, the people behind "
            "each version are asked to pick."
        )
    else:
        typer.echo(f"Suggested for everyone as note {note}. A reviewer decides whether everyone gets it.")


@notes_app.command("remove")
def notes_remove(note_id: str = typer.Argument(..., help="Note id"), as_json: bool = typer.Option(False, "--json")):
    """Take a note out of use. Restore it on your notes page."""
    resp = api_delete(f"{_NOTES_PATH}/{note_id}")
    if resp.status_code != 204:
        _fail_note(resp, "remove the note")
    typer.echo(_json.dumps({"id": note_id, "status": "archived"}) if as_json else f"Removed {_plain(note_id)}.")


asks_app = typer.Typer(help="Open questions you were asked because you may know the answer.", no_args_is_help=True)
memory_app.add_typer(asks_app, name="asks")


def _ask_fail(resp, what: str) -> None:
    typer.echo(f"Failed to {what}: {error_detail(resp)}", err=True)
    raise typer.Exit(1)


def _ask_line(ask: dict) -> str:
    state = ask.get("outcome") or "waiting"
    return f"{_plain(ask.get('ask_id'))}  {state:<9}  {_plain(ask.get('subject'))}"


def _ask_result(resp, what: str, as_json: bool) -> None:
    if resp.status_code != 200:
        _ask_fail(resp, what)
    data = resp.json()
    typer.echo(_json.dumps(data, indent=2) if as_json else _ask_line(data))


@asks_app.command("list")
def asks_list(as_json: bool = typer.Option(False, "--json")):
    """List the questions waiting for your answer."""
    resp = api_get("/api/memory/question-asks")
    if resp.status_code != 200:
        _ask_fail(resp, "list your questions")
    data = resp.json()
    if as_json:
        typer.echo(_json.dumps(data, indent=2))
        return
    asks = data.get("asks") or []
    if not asks:
        typer.echo("No questions are waiting for you.")
        return
    for ask in asks:
        typer.echo(_ask_line(ask))


@asks_app.command("show")
def asks_show(ask_id: str = typer.Argument(..., help="Ask id"), as_json: bool = typer.Option(False, "--json")):
    """Show a question you were asked, with the questions worded like it."""
    resp = api_get(f"/api/memory/question-asks/{ask_id}")
    if resp.status_code != 200:
        _ask_fail(resp, "show the question")
    data = resp.json()
    if as_json:
        typer.echo(_json.dumps(data, indent=2))
        return
    typer.echo(_ask_line(data))
    for other in data.get("lookalikes") or []:
        typer.echo(f"    looks like {_plain(other.get('question_id'))}  {_plain(other.get('subject'))}")


@asks_app.command("answer")
def asks_answer(
    ask_id: str = typer.Argument(..., help="Ask id"),
    answer: str = typer.Option(..., "--answer", help="Your answer"),
    merge: list[str] = typer.Option([], "--merge", help="A look-alike question id that is the same question"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Answer a question you were asked.

    Look-alikes named with --merge are merged into it first, so one answer closes them all.
    """
    resp = api_post(f"/api/memory/question-asks/{ask_id}/answer", json={"answer": answer, "merge_question_ids": merge})
    _ask_result(resp, "answer the question", as_json)


@asks_app.command("not-me")
def asks_not_me(ask_id: str = typer.Argument(..., help="Ask id"), as_json: bool = typer.Option(False, "--json")):
    """Pass a question on to the next person likely to know.

    You are not asked this question again.
    """
    _ask_result(api_post(f"/api/memory/question-asks/{ask_id}/not-me"), "pass the question on", as_json)


@memory_app.command("waiting")
def waiting(as_json: bool = typer.Option(False, "--json")):
    """List what waits on you as a curator or Decision Owner.

    Questions you were asked, proposals you may decide and decision requests for your domains. Server only:
    review assignments live on the server and are never pulled locally, so there is no --scope.
    """
    from cli.config import conversation_link

    resp = api_get("/api/memory/owner-digest")
    if resp.status_code != 200:
        _ask_fail(resp, "list what waits on you")
    data = resp.json()
    if as_json:
        typer.echo(_json.dumps({**data, "origin": "server"}, indent=2))
        return
    items = data.get("data") or []
    if not items:
        typer.echo("Nothing waits on you.")
    for item in items:
        mark = "passed on · " if item.get("passed_on") else ""
        typer.echo(f"{mark}{item['title']} ({item['people']} asked) {conversation_link(item['url'], None) or ''}")
    typer.echo("source: server")


@asks_app.command("ask-owners")
def asks_ask_owners(
    ask_id: str = typer.Argument(..., help="Ask id"),
    reason: str = typer.Option(..., "--reason", help="Why the Decision Owners should decide it (280 characters)"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Ask the Decision Owners of the question's domain to decide it.

    Only a curator of that domain can do this.
    """
    resp = api_post(f"/api/memory/question-asks/{ask_id}/decision-owners", json={"reason": reason})
    _ask_result(resp, "ask the Decision Owners", as_json)


@asks_app.command("dismiss")
def asks_dismiss(
    ask_id: str = typer.Argument(..., help="Ask id"),
    note: str = typer.Option(None, "--note", help="Why it is not worth answering"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Dismiss a question that is not a real question. It closes for everyone."""
    resp = api_post(f"/api/memory/question-asks/{ask_id}/dismissal", json={"note": note} if note else {})
    _ask_result(resp, "dismiss the question", as_json)


@memory_app.command("search-conversations")
def search_conversations(
    query: str = typer.Argument(..., help="Words to look for"),
    limit: int = typer.Option(8, "--limit", min=1, max=25, help="How many turns to show, best match first"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Search your own earlier web chat conversations by keyword."""
    resp = api_get("/api/me/conversations/search", params={"q": query, "k": limit})
    if resp.status_code != 200:
        _fail_note(resp, "search your conversations")
    data = resp.json()
    if as_json:
        typer.echo(_json.dumps(data, indent=2))
        return
    results = data.get("results") or []
    if not results:
        typer.echo(_plain(data.get("hint")) or "Nothing matched.")
        return
    for turn in results:
        title = _plain(turn.get("conversation_title")) or "untitled"
        typer.echo(
            f"{_plain(turn.get('created_at'))[:16]}  {_plain(turn.get('conversation_id'))}  {title}  [{_plain(turn.get('role'))}]"
        )
        typer.echo(f"    {_plain(turn.get('text'))}")
    typer.echo(
        f"[server] searched {int(data.get('searched_turns') or 0)} turns in "
        f"{int(data.get('searched_conversations') or 0)} conversations"
    )


@memory_app.command("page")
def page_read(
    ref: str = typer.Argument("", help="A Brain page id or title; empty lists the pages you may read"),
    as_json: bool = typer.Option(False, "--json"),
):
    """Read a Brain page (company memory written up per subject), or list them."""
    resp = api_get("/api/brain-pages/read", params={"ref": ref})
    if resp.status_code == 404:
        typer.echo("Brain pages are not delivered to conversations on this instance.", err=True)
        raise typer.Exit(1)
    if resp.status_code != 200:
        typer.echo(f"Failed to read the Brain page: {error_detail(resp)}", err=True)
        raise typer.Exit(1)
    data = resp.json()
    if as_json:
        typer.echo(_json.dumps(data, indent=2))
        return
    page = data.get("page")
    if page:
        if page.get("url"):
            typer.echo(_plain(page["url"]))
        typer.echo(str(page.get("text") or ""))
        return
    pages = data.get("pages") or []
    if ref:
        typer.echo(f"No Brain page matches {_plain(ref)!r}.", err=True)
    if not pages:
        typer.echo("You may read no Brain pages.")
        return
    for entry in pages:
        typer.echo(f"{_plain(entry.get('id'))}  {_plain(entry.get('title'))}")
