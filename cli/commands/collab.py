from __future__ import annotations

from pathlib import Path
from typing import Any

import typer

from cli.api_paths import encode_segment
from cli.commands.channel import _show
from cli.commands.chat import _mutate, _typed_error
from cli.v2_client import api_delete, api_get_json, api_patch_json, api_post_json, api_put_json

collab_app = typer.Typer(
    help=(
        "Work in one session with several people, each lending their own harness.\n\n"
        "A Collaborative Session is a conversation of yours promoted into a session other people join. Everyone who "
        "accepts lends their whole harness (connections, data, Store skills, memory notes, standing instructions); "
        "every use runs as that person and is checked against their guard rails. Each member "
        "gets a member session beside the main session; read and post with `agnes channel messages|post "
        "<thread id>`. Where Collaborative Sessions are off the server answers `collaborative_sessions_disabled`."
    ),
)
_SECTION_SESSIONS = "Sessions"
_SECTION_INVITATIONS = "Invitations"
_SECTION_GUARD_RAILS = "Guard rails"

_BASE = "/api/v1/collaborative-sessions"


def _session_path(session_id: str) -> str:
    return f"{_BASE}/{encode_segment(session_id)}"


def _invitation_path(session_id: str, invitation_id: str) -> str:
    return f"{_session_path(session_id)}/invitations/{encode_segment(invitation_id)}"


def _who(person: dict | None) -> str:
    person = person or {}
    name = person.get("name")
    email = person.get("email")
    if name and email:
        return f"{name} <{email}>"
    return name or email or person.get("user_id") or "?"


def _guard_rails_input(text: str | None, file: Path | None, *, required: bool, as_json: bool) -> str | None:
    if text is not None and file is not None:
        typer.echo("Error: give --guard-rails or --guard-rails-file, not both.", err=True)
        raise typer.Exit(2)
    if file is not None:
        try:
            return file.read_text(encoding="utf-8")
        except (OSError, UnicodeError) as exc:
            _typed_error(
                "guard_rails_file_unreadable",
                f"Could not read {file} as UTF-8 text: {exc.__class__.__name__}",
                as_json=as_json,
            )
    if text is None and required:
        typer.echo("Error: give your guard rails with --guard-rails or --guard-rails-file.", err=True)
        raise typer.Exit(2)
    return text


def _require_consent(consent: bool, hint: str, *, as_json: bool) -> None:
    if not consent:
        _typed_error(
            "contribution_consent_required",
            f"Pass --consent to confirm you lend your whole harness under your guard rails; {hint}.",
            as_json=as_json,
        )


def _harness_counts(harness: dict) -> str:
    parts: list[str] = []
    connections = harness.get("connections") or []
    if connections:
        parts.append(f"{len(connections)} connection(s): " + ", ".join(c.get("name", "") for c in connections))
    if harness.get("tables") or harness.get("collections"):
        parts.append(f"{harness.get('tables', 0)} table(s), {harness.get('collections', 0)} collection(s)")
    for key, word in (("skills", "skill(s)"), ("memory_notes", "memory note(s)"), ("instructions", "instruction(s)")):
        if harness.get(key):
            parts.append(f"{harness[key]} {word}")
    return "; ".join(parts) or "nothing usable right now"


def _session_heading(body: dict) -> str:
    state = " (archived)" if body.get("archived") else ""
    return f"{body.get('id', '')}  {body.get('title', '')}{state}"


def _scope(connections: list[str] | None, data: bool, skills: bool) -> dict:
    return {"connections": list(connections or []), "data": data, "skills": skills}


@collab_app.command("list", rich_help_panel=_SECTION_SESSIONS)
def collab_list(
    conversation: str | None = typer.Option(
        None, "--conversation", help="Only the sessions promoted from this conversation id"
    ),
    as_json: bool = typer.Option(False, "--json", help="Emit the server body verbatim"),
) -> None:
    """List your Collaborative Sessions and the invitations waiting for you.

    Sessions come newest first, each with your role, its members, its unread messages across the main session and
    every member session, and its pending invitations.

    Collaborative Sessions live on the server only and are never pulled locally, so there is no --scope; the text
    output ends with source: server.
    """

    def render(body: dict) -> None:
        sessions = body.get("sessions") or []
        invitations = body.get("invitations") or []
        if conversation:
            typer.echo(f"Sessions promoted from conversation {conversation}:")
        if not sessions and not invitations:
            typer.echo(
                "No Collaborative Sessions yet. Promote a conversation: agnes collab promote --conversation <id> "
                "--title <title> --guard-rails <text> --consent"
            )
        for row in sessions:
            state = " (archived)" if row.get("archived") else ""
            typer.echo(
                f"{row.get('id', '')}  {row.get('my_role') or '':<8}  {row.get('title', '')}  "
                f"{row.get('member_count', 0)} member(s)  {row.get('unread', 0)} unread  "
                f"{row.get('pending_invitations', 0)} invited{state}"
            )
        if invitations:
            typer.echo("Invitations waiting for you:")
            for inv in invitations:
                typer.echo(
                    f"  {inv.get('id', '')}  session {inv.get('session_id', '')}  {inv.get('title', '')}  "
                    f"from {_who(inv.get('invited_by'))}"
                )
                if inv.get("message"):
                    typer.echo(f"    «{inv['message']}»")
            typer.echo("Accept one with: agnes collab accept <session id> <invitation id> --consent")
        typer.echo("source: server")

    params = {"conversation_id": conversation} if conversation else {}
    _show(as_json, lambda: api_get_json(_BASE, **params), render)


@collab_app.command("show", rich_help_panel=_SECTION_SESSIONS)
def collab_show(
    session_id: str = typer.Argument(..., help="Session id from agnes collab list"),
    as_json: bool = typer.Option(False, "--json", help="Emit the server body verbatim"),
) -> None:
    """Show one Collaborative Session with its members, harnesses and guard rails.

    Members only: an invitation you have not accepted yet is in agnes collab list. Each member's harness is resolved
    now, so it says whether it works and what it holds.

    Collaborative Sessions live on the server only and are never pulled locally, so there is no --scope; the text
    output ends with source: server.
    """

    def render(body: dict) -> None:
        agent = body.get("agent") or {}
        typer.echo(_session_heading(body))
        typer.echo(f"goal: {body.get('goal') or ''}")
        typer.echo(f"agent: {agent.get('name') or agent.get('slug') or agent.get('id')} ({agent.get('id')})")
        typer.echo(f"your role: {body.get('my_role') or ''}")
        typer.echo(f"main session: {body.get('main_thread_id') or '-'} (agents only)")
        typer.echo(f"your member session: {body.get('my_member_session_thread_id') or '-'}")
        if body.get("artifact_id"):
            typer.echo(f"artifact: {body['artifact_id']}")
        typer.echo("members:")
        for member in body.get("members") or []:
            typer.echo(
                f"  {_who(member)}  {member.get('role') or '':<8}  "
                f"member session {member.get('member_session_thread_id') or '-'}"
            )
            harness = member.get("harness")
            if harness:
                state = "usable" if harness.get("usable") else f"unusable: {harness.get('unusable_reason')}"
                what = harness.get("summary") or _harness_counts(harness)
                typer.echo(f"    harness {harness.get('contribution_id', '')}: {state}; {what}")
            else:
                typer.echo("    harness: none")
            rails = (member.get("guard_rails") or {}).get("markdown")
            if rails:
                typer.echo("    guard rails:")
                for line in rails.splitlines():
                    typer.echo(f"      {line}")
        invitations = body.get("invitations") or []
        if invitations:
            typer.echo("invitations:")
            for inv in invitations:
                by = inv.get("invited_by") or {"user_id": inv.get("invited_by_user_id")}
                typer.echo(f"  {inv.get('id', '')}  {_who(inv)}  {inv.get('status', '')}  invited by {_who(by)}")
        typer.echo("source: server")

    _show(as_json, lambda: api_get_json(_session_path(session_id)), render)


def _promoted(body: dict) -> str:
    agent = body.get("agent") or {}
    lines = [f"Created Collaborative Session {body.get('id')}: {body.get('title')}"]
    allowed = " (now allowed in channels)" if body.get("agent_allowed_in_channels") else ""
    lines.append(f"Agent: {agent.get('name') or agent.get('slug') or agent.get('id')}{allowed}")
    imported = body.get("imported_messages")
    count = f", starting with {imported} imported message(s)" if imported else ""
    lines.append(f"Main session: {body.get('main_thread_id')}{count} (agents only)")
    own = body.get("my_member_session_thread_id")
    if own:
        lines.append(f'Your member session: {own}; write there with: agnes channel post {own} "<text>"')
    invited = [_who(inv) for inv in body.get("invitations") or [] if inv.get("status") == "pending"]
    if invited:
        lines.append(f"Invited: {', '.join(invited)}")
    return "\n".join(lines)


def _local_session(session: str, *, as_json: bool) -> Any:
    from cli.lib.private_list import is_private
    from cli.lib.session_promote import SessionNotFound, read_session
    from cli.lib.workspace_resolve import resolve_data_workspace

    try:
        local = read_session(session)
    except SessionNotFound as exc:
        _typed_error(exc.code, str(exc), as_json=as_json)
    workspace = resolve_data_workspace() or Path.cwd().resolve()
    if is_private(workspace, local.session_id):
        _typed_error(
            "session_private",
            f"Session {local.session_id} is marked private (`agnes mark-private`); it is not shared.",
            as_json=as_json,
        )
    if not as_json:
        typer.echo(f"Read {len(local.messages)} message(s) of {local.tool} session {local.session_id}.", err=True)
    return local


@collab_app.command("promote", rich_help_panel=_SECTION_SESSIONS)
def collab_promote(
    conversation: str | None = typer.Option(None, "--conversation", help="Id of your Agnes conversation to promote"),
    session: str | None = typer.Option(
        None,
        "--session",
        help="A Claude Code or Codex session to promote: its id, or 'current' for the session this command runs in",
    ),
    title: str = typer.Option(..., "--title", help="Title of the session"),
    goal: str | None = typer.Option(None, "--goal", help="What the session is for (default: the title)"),
    invite: list[str] | None = typer.Option(
        None, "--invite", help="A person to invite, by email or user id (repeat, at most 20)"
    ),
    message: str | None = typer.Option(None, "--message", help="A note for the people you invite"),
    guard_rails: str | None = typer.Option(None, "--guard-rails", help="Your guard rails as Markdown text"),
    guard_rails_file: Path | None = typer.Option(
        None, "--guard-rails-file", exists=True, dir_okay=False, help="Read your guard rails from this UTF-8 file"
    ),
    artifact: str | None = typer.Option(
        None, "--artifact", help="Id of an artifact the conversation wrote, to share with the session"
    ),
    lend_connection: list[str] | None = typer.Option(
        None, "--lend-connection", help="Id of a connection to lend, read-only (repeat; see agnes collab options)"
    ),
    lend_data: bool = typer.Option(False, "--lend-data", help="Lend the tables and collections you can read"),
    lend_skills: bool = typer.Option(False, "--lend-skills", help="Lend your Store skills"),
    consent: bool = typer.Option(
        False, "--consent", help="Agree to lend what you pick to the session under your guard rails"
    ),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """Promote an Agnes conversation, or a Claude Code or Codex session, into a Collaborative Session.

    Give --conversation for an Agnes conversation or --session for a Claude Code or Codex session on this machine
    (`--session current` inside one); with neither the main session starts empty. The source stays as it is; the
    main session starts with its user and assistant messages (tool calls and their output are left out, secrets
    are redacted). You become the owner and lend your whole harness under your own guard rails (give exactly one
    of --guard-rails and --guard-rails-file), and every person in --invite gets an invitation. --consent is
    required.
    """
    if conversation and session:
        _typed_error("promote_source_ambiguous", "Give --conversation or --session, not both.", as_json=as_json)
    rails = _guard_rails_input(guard_rails, guard_rails_file, required=True, as_json=as_json)
    _require_consent(consent, "see `agnes collab show` for the consent text", as_json=as_json)
    local = _local_session(session, as_json=as_json) if session else None
    payload: dict[str, Any] = {
        "conversation_id": conversation,
        "session": local.payload() if local else None,
        "title": title,
        "goal": goal,
        "invitees": invite or [],
        "message": message,
        "guard_rails": rails,
        "artifact_id": artifact,
        "consent": True,
        "scope": _scope(lend_connection, lend_data, lend_skills),
    }
    _mutate(as_json, lambda: api_post_json(_BASE, payload), _promoted)


@collab_app.command("invite", rich_help_panel=_SECTION_INVITATIONS)
def collab_invite(
    session_id: str = typer.Argument(..., help="Session id"),
    invite: list[str] | None = typer.Option(
        None, "--invite", help="A person to invite, by email or user id (repeat, at most 20)"
    ),
    message: str | None = typer.Option(None, "--message", help="A note for the people you invite"),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """Invite more people to a Collaborative Session.

    Owners and managers only. Each person gets an invitation in their inbox, and by Slack or Telegram where linked.
    """
    if not invite:
        typer.echo("Error: give at least one --invite <email or user id>.", err=True)
        raise typer.Exit(2)

    def summary(body: dict) -> str:
        invited = [_who(inv) for inv in body.get("invitations") or []]
        return f"Invited {', '.join(invited) or 'nobody'} to {session_id}."

    _mutate(
        as_json,
        lambda: api_post_json(f"{_session_path(session_id)}/invitations", {"invitees": invite, "message": message}),
        summary,
    )


@collab_app.command("accept", rich_help_panel=_SECTION_INVITATIONS)
def collab_accept(
    session_id: str = typer.Argument(..., help="Session id from agnes collab list"),
    invitation_id: str = typer.Argument(..., help="Invitation id from agnes collab list"),
    guard_rails: str | None = typer.Option(
        None, "--guard-rails", help="Your guard rails as Markdown text (default: the drafted text)"
    ),
    guard_rails_file: Path | None = typer.Option(
        None, "--guard-rails-file", exists=True, dir_okay=False, help="Read your guard rails from this UTF-8 file"
    ),
    lend_connection: list[str] | None = typer.Option(
        None, "--lend-connection", help="Id of a connection to lend, read-only (repeat; see agnes collab options)"
    ),
    lend_data: bool = typer.Option(False, "--lend-data", help="Lend the tables and collections you can read"),
    lend_skills: bool = typer.Option(False, "--lend-skills", help="Lend your Store skills"),
    consent: bool = typer.Option(
        False, "--consent", help="Agree to lend what you pick to the session under your guard rails"
    ),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """Accept an invitation: join the session and lend your harness.

    Without --guard-rails or --guard-rails-file you accept the drafted guard rails as they are. You get your own
    member session. --consent is required.
    """
    rails = _guard_rails_input(guard_rails, guard_rails_file, required=False, as_json=as_json)
    _require_consent(consent, "`agnes collab list` shows the consent text with the invitation", as_json=as_json)
    payload: dict[str, Any] = {"consent": True, "scope": _scope(lend_connection, lend_data, lend_skills)}
    if rails is not None:
        payload["guard_rails"] = rails

    def summary(body: dict) -> str:
        return (
            f"Joined {body.get('title')} ({body.get('id')}) and lent your harness under your guard rails.\n"
            f"Main session: {body.get('main_thread_id')}"
        )

    _mutate(as_json, lambda: api_post_json(f"{_invitation_path(session_id, invitation_id)}/accept", payload), summary)


@collab_app.command("decline", rich_help_panel=_SECTION_INVITATIONS)
def collab_decline(
    session_id: str = typer.Argument(..., help="Session id from agnes collab list"),
    invitation_id: str = typer.Argument(..., help="Invitation id from agnes collab list"),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """Decline an invitation to a Collaborative Session."""
    _mutate(
        as_json,
        lambda: api_post_json(f"{_invitation_path(session_id, invitation_id)}/decline", {}),
        lambda body: f"Declined {body.get('id', invitation_id)}.",
    )


@collab_app.command("cancel-invitation", rich_help_panel=_SECTION_INVITATIONS)
def collab_cancel_invitation(
    session_id: str = typer.Argument(..., help="Session id"),
    invitation_id: str = typer.Argument(..., help="Invitation id from agnes collab show"),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """Cancel a pending invitation.

    The person who sent it, owners and managers may cancel it.
    """
    _mutate(
        as_json,
        lambda: api_delete(_invitation_path(session_id, invitation_id)),
        lambda _body: f"Cancelled invitation {invitation_id}.",
    )


@collab_app.command("archive", rich_help_panel=_SECTION_SESSIONS)
def collab_archive(
    session_id: str = typer.Argument(..., help="Session id from agnes collab list"),
    yes: bool = typer.Option(False, "--yes", help="Skip the confirmation prompt"),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """Archive a Collaborative Session (owners and managers).

    A running answer ends and nobody can write in the session or use anyone's harness through it again. It leaves the
    Sessions page; members can still read it here. Archiving cannot be undone.
    """
    if not yes and not typer.confirm(f"Archive Collaborative Session {session_id}? This cannot be undone."):
        raise typer.Exit(1)
    _mutate(
        as_json,
        lambda: api_patch_json(f"/api/v1/chat-channels/{encode_segment(session_id)}", {"archived": True}),
        lambda body: f'Archived "{body.get("name") or session_id}".',
    )


@collab_app.command("guard-rails", rich_help_panel=_SECTION_GUARD_RAILS)
def collab_guard_rails(
    session_id: str = typer.Argument(..., help="Session id"),
    set_text: str | None = typer.Option(None, "--set", help="Replace your guard rails with this Markdown text"),
    file: Path | None = typer.Option(
        None, "--file", exists=True, dir_okay=False, help="Replace your guard rails with this UTF-8 file"
    ),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """Show or replace your guard rails in a Collaborative Session.

    Without --set or --file it prints your guard rails as Markdown alone, so you can save, edit and put them back
    with --file. A change applies from the next use of your harness.
    """
    path = f"{_session_path(session_id)}/guard-rails/me"
    if set_text is not None and file is not None:
        typer.echo("Error: give --set or --file, not both.", err=True)
        raise typer.Exit(2)
    if set_text is None and file is None:
        _show(as_json, lambda: api_get_json(path), lambda body: typer.echo(body.get("markdown") or ""))
        return
    markdown = set_text
    if file is not None:
        try:
            markdown = file.read_text(encoding="utf-8")
        except (OSError, UnicodeError) as exc:
            _typed_error(
                "guard_rails_file_unreadable",
                f"Could not read {file} as UTF-8 text: {exc.__class__.__name__}",
                as_json=as_json,
            )
    _mutate(
        as_json,
        lambda: api_put_json(path, {"markdown": markdown}),
        lambda body: (
            f"Saved your guard rails in {session_id} ({len(body.get('markdown') or '')} characters); "
            "they apply from the next use of your harness."
        ),
    )


@collab_app.command("options", rich_help_panel=_SECTION_GUARD_RAILS)
def collab_options(as_json: bool = typer.Option(False, "--json")) -> None:
    """Show what you could lend: your connections with their read-only tools, your data and your Store skills."""

    def render(body: dict) -> None:
        for c in body.get("connections") or []:
            typer.echo(f"connection {c.get('id')}  {c.get('name')} ({c.get('tools')} read-only tools)")
        typer.echo(f"data: {body.get('tables')} table(s), {body.get('collections')} collection(s)")
        typer.echo(f"skills: {body.get('skills')}")

    _show(as_json, lambda: api_get_json("/api/v1/me/harness-options"), render)


@collab_app.command("scope", rich_help_panel=_SECTION_GUARD_RAILS)
def collab_scope(
    session_id: str = typer.Argument(..., help="Session id"),
    lend_connection: list[str] | None = typer.Option(
        None, "--lend-connection", help="Id of a connection to lend, read-only (repeat; see agnes collab options)"
    ),
    lend_data: bool = typer.Option(False, "--lend-data", help="Lend the tables and collections you can read"),
    lend_skills: bool = typer.Option(False, "--lend-skills", help="Lend your Store skills"),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """Replace what you lend to a Collaborative Session; nothing you leave out is lent. Applies from the next use."""
    path = f"{_session_path(session_id)}/guard-rails/me"
    current = api_get_json(path)
    _mutate(
        as_json,
        lambda: api_put_json(
            path,
            {"markdown": current.get("markdown") or "", "scope": _scope(lend_connection, lend_data, lend_skills)},
        ),
        lambda body: f"Saved what you lend in {session_id}: {body.get('scope')}.",
    )


@collab_app.command("uses", rich_help_panel=_SECTION_GUARD_RAILS)
def collab_uses(
    session_id: str = typer.Argument(..., help="Session id"),
    limit: int = typer.Option(50, "--limit", min=1, max=200),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """List every use the session made of your lent harness, newest first, with the guard-rail decision."""

    def render(body: dict) -> None:
        rows = body.get("data") or []
        if not rows:
            typer.echo("Nobody has used your harness in this session yet.")
        for row in rows:
            asker = (row.get("asker") or {}).get("name") or "someone"
            decision = row.get("decision") or row.get("status")
            typer.echo(f"{row.get('created_at')}  {decision}  {row.get('request')}  asked by {asker}")
            if row.get("reason"):
                typer.echo(f"    {row['reason']}")

    _show(as_json, lambda: api_get_json(f"{_session_path(session_id)}/harness-uses", limit=limit), render)


@collab_app.command("questions", rich_help_panel=_SECTION_GUARD_RAILS)
def collab_questions(
    session_id: str = typer.Argument(..., help="Session id"),
    status: str | None = typer.Option(None, "--status", help="open, allowed, refused or cancelled"),
    everyone: bool = typer.Option(False, "--everyone", help="Every member's questions, not only yours as a lender"),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """Questions the decision function asked you about your harness.

    Newest first. Each shows who asked, the tool and its arguments, why the decision function asked and the answer it proposes;
    answer one with `agnes collab answer`. --everyone lists every member's questions (every member reads everything).
    """
    params = {"mine": "false" if everyone else "true"}
    if status:
        params["status"] = status

    def render(body: dict) -> None:
        rows = body.get("data") or []
        if not rows:
            typer.echo("No questions.")
        for q in rows:
            asker = (q.get("asker") or {}).get("name") or "the agent"
            lender = (q.get("lender") or {}).get("name") or "?"
            if q.get("overturned"):
                mark = "  (refused by the decision function, overturned by the lender)"
            elif q.get("decided_by") == "classifier":
                mark = "  (refused by the decision function; --allow overturns it)"
            else:
                mark = ""
            typer.echo(
                f"{q['id']}  {q['status']}  {q.get('tool') or ''}  asked by {asker} of {lender}  "
                f"proposal: {q.get('proposal') or '-'}{mark}"
            )
            if q.get("reason"):
                typer.echo(f"    {q['reason']}")
            if q.get("note"):
                typer.echo(f"    note: {q['note']}")
        typer.echo("source: server")

    _show(as_json, lambda: api_get_json(f"{_session_path(session_id)}/guard-rail-questions", **params), render)


@collab_app.command("answer", rich_help_panel=_SECTION_GUARD_RAILS)
def collab_answer(
    session_id: str = typer.Argument(..., help="Session id"),
    question_id: str = typer.Argument(..., help="Question id, from `agnes collab questions`"),
    allow: bool = typer.Option(False, "--allow", help="Allow this use; the agent retries it"),
    refuse: bool = typer.Option(False, "--refuse", help="Refuse this use"),
    note: str | None = typer.Option(None, "--note", help="A note for the agent and the session"),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """Allow or refuse a use of your harness the agent asked you about.

    The answer is kept as a precedent for the same use, the waiting call is closed, and your answer goes into the
    main session from your member session, where the agent retries the use when you allowed it.
    """
    if allow == refuse:
        _typed_error("answer_decision_missing", "Give exactly one of --allow and --refuse.", as_json=as_json)
    path = f"{_session_path(session_id)}/guard-rail-questions/{encode_segment(question_id)}/answer"
    payload = {"decision": "allow" if allow else "refuse", "note": note}

    def done(body: dict) -> str:
        question = body.get("question") or {}
        turn = body.get("retry_turn") or {}
        if turn.get("id"):
            tail = f"; the agent retries in turn {turn['id']}"
        elif body.get("retry_refusal"):
            tail = f"; no retry: {body['retry_refusal']}"
        else:
            tail = ""
        return f"{question.get('status', '?')}: {question.get('tool') or 'the use'}{tail}"

    _mutate(as_json, lambda: api_post_json(path, payload), done)
