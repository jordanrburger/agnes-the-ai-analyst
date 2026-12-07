"""Render the RBAC-filtered workspace prompt a sandbox gets as ``CLAUDE.md``.

Agnes's native chat sandbox seeds it through ``WorkdirManager``
(``app/main.py`` injects this as ``render_workspace_prompt``). An admin who edits
the Workspace Prompt in ``/admin`` expects the sandbox to pick it up.

The analyst-facing sibling is ``app/api/claude_md.py`` (``GET /api/welcome``),
which renders the same document with ``is_sandbox=False`` for a real laptop.
"""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Any, Optional

from app.instance_config import get_instance_brand_short

logger = logging.getLogger(__name__)


def resolve_prompt_user(user_email: str, conn: Optional[Any] = None) -> Optional[dict[str, Any]]:
    """The user record the prompt renderer needs, with authority RESOLVED.

    ``users_repo().get_by_email()`` returns a ``users`` row, and that table has
    no ``is_admin`` column — admin is membership of the ``Admin`` system group
    (``docs/RBAC.md``). Handing the bare row to ``src/claude_md.py``, which
    builds the template's ``user.is_admin`` as ``bool(user.get("is_admin"))``,
    therefore yielded **False for everyone**: the shipped template's admin
    branch was unreachable in production and every admin was told "This account
    is not in the Admin group" while ``admin_*`` tools worked in the same
    session. Same for ``user.groups``, which the template documents and which
    was always empty.

    Resolution goes through ``is_user_admin`` rather than a group-name test of
    our own: it is the choke point every admin gate is built out of, and it is
    what suppresses god-mode under an active view-as, so a prompt rendered
    while viewing as someone else describes *that* authority.

    **Fails closed.** A lookup that raises resolves to non-admin with no
    groups. A prompt that under-claims costs the agent a refusal it could have
    avoided; one that over-claims invites it to attempt privileged work and
    narrate authority it does not have.

    Returns ``None`` for an unknown address, matching the caller's contract of
    falling back to the bundled static prompt rather than rendering a
    half-known user.

    **Who consumes these two fields.** The SHIPPED template deliberately does
    not: its admin section is identical for every account, because prose that
    states as fact which group the reader is in is wrong the moment its input
    is, and an agent asking about its own authority should call
    ``effective_access`` instead of reading a snapshot taken at spawn. They
    stay resolved because ``build_claude_md_context``'s ``user`` mapping is a
    documented contract for OPERATOR-AUTHORED templates
    (``/admin/workspace-prompt``), and an operator who branches on
    ``user.is_admin`` must get the real answer rather than the ``users``-row
    ``False`` that made the shipped branch unreachable.

    A template author needs one ordering rule: **``is_admin`` is
    authoritative, ``groups`` is advisory.** The two are independent reads and
    each fails closed on its own, so a group-name lookup that raises pairs a
    true ``is_admin`` with an empty ``groups`` — correct, since Admin is
    god-mode on every authorization check regardless of what the group listing
    could be read back as. Never infer non-admin from an empty ``groups``.
    """
    from src.repositories import user_group_members_repo, users_repo

    u = users_repo().get_by_email(user_email)
    if not u:
        return None
    resolved = dict(u)
    try:
        from app.auth.access import is_user_admin

        resolved["is_admin"] = bool(is_user_admin(str(u.get("id") or ""), conn))
    except Exception:
        logger.exception("resolving admin authority failed for %s; rendering as non-admin", user_email)
        resolved["is_admin"] = False
    try:
        resolved["groups"] = list(user_group_members_repo().list_group_names_for_user(str(u.get("id") or "")))
    except Exception:
        logger.exception("resolving group names failed for %s; rendering with none", user_email)
        resolved["groups"] = []
    return resolved


def computer_rail(
    server_url: str,
    *,
    browser: bool = False,
    computer_id: str | None = None,
    logins: bool = False,
    browser_missing: bool = False,
) -> str:
    rail = (
        "You are working on your owner's Computer: a persistent Linux machine with Docker. "
        "You have sudo without a password there, so install what a task needs with `sudo apt-get update && sudo apt-get install -y <package>`; "
        "if `sudo -n true` fails, the Computer is on an older image: use pip, npm or a container instead. "
        "Files you write there, packages you install and containers you start stay for later conversations. "
        f"From the Computer, the {get_instance_brand_short()} server is at {server_url}; use that address wherever another one is named."
    )
    if browser_missing:
        return rail + (
            " This Computer's image has no browser, so you have no `browser_*` tools here. Do not look for them: "
            "say so if a task needs a website opened, and tell your owner the Computer needs a new image and a restart."
        )
    if not browser:
        return rail
    rail += (
        " The Computer has a desktop (display :99) that your owner can watch, and a browser you drive with the "
        "`browser_*` tools; it keeps its sign-ins between conversations. Use those tools for websites instead of "
        "installing or starting another browser. Opening and reading pages needs no approval; clicking, typing and "
        "submitting may ask your owner first. A site outside the Computer's allowed sites cannot be opened."
    )
    if computer_id:
        rail += (
            " Do the task yourself. Ask your owner only for the one step you cannot do: a captcha you tried and "
            "could not pass, a code sent to their phone, a sign-in, card or payment details. Then call "
            f"`computer_request_person` with computer_id {computer_id} and a reason that names only that step, "
            "leave the page open on it, and end your turn: they take control of the screen right in the "
            "conversation, do that step, and hand it back. When the message that they handed it back arrives, "
            "carry on with the rest of the task yourself from that page. Never hand them the whole task, and never "
            "suggest they do it on their own device instead. While they hold the screen, the browser tools refuse "
            "and tell you to wait."
        )
    if logins and computer_id:
        rail += (
            " Your owner can save logins for sites on the Computer: on a site's sign-in page, call "
            f"`computer_fill_login` with computer_id {computer_id} and the site, and the browser fills the "
            "saved login without you seeing the password; never ask for or type a password yourself."
        )
    return rail


def sandbox_reader(user: dict[str, Any]) -> dict[str, Any]:
    return {**user, "credential_surface": "stack"}


def render_sandbox_workspace_prompt(
    user_email: str,
    *,
    server_url: Optional[str] = None,
    conn: Optional[Any] = None,
    has_cli: bool = True,
    now: Optional[datetime] = None,
    data_overview: bool = False,
    graph_enabled: bool = True,
    access_reader: Any = None,
) -> Optional[str]:
    """Render the analyst CLAUDE.md (admin Workspace Prompt override or shipped
    default), RBAC-filtered for this user — the same content ``agnes init``
    writes on a laptop via ``GET /api/welcome``.

    Returns ``None`` on any failure so a caller falls back to the bundled
    static CLAUDE.md rather than failing to prepare a workspace at all.

    ``server_url`` defaults to ``agnes_server_url()`` with no provider — the
    public-first chain (``SERVER_URL`` → ``AGNES_INTERNAL_URL`` → loopback),
    which the native/docker seed overrides with its own value,
    resolved with ``provider="docker"`` in app/main.py (#2418).

    ``conn`` is optional and stays optional on purpose: this module opens no
    connection of its own. ``resolve_prompt`` binds a supplied DuckDB
    connection so a caller's in-flight read sees its own transaction, and
    resolves through the repository factory when given nothing — which is the
    right default for a fresh read, and the reason this file needs no entry on
    the system-DuckDB grandfather list in
    ``tests/test_backend_split_guard.py``. A caller that already holds a
    request-scoped connection may pass it; on Postgres it must not.

    ``has_cli`` says whether the sandbox this prompt is for actually ships the
    ``agnes`` binary. The native/docker sandbox image does (it stages the wheel
    at build time); an image without it must say so, because telling
    that agent to "run ``agnes catalog``" costs it a Bash call that exits 127
    and a round trip to recover. The same tools are reachable there as MCP tools of the same name,
    which is what the template says instead when this is ``False``.

    ``now`` pins the rendered clock. Leave it unset for a document written once
    at workspace init. Pin it when the SAME bytes must come out for the same
    inputs: the shipped template ends with "generated {{ today }}", so an
    unpinned render changes at every UTC date rollover.
    """
    try:
        from app.chat.manager import agnes_server_url
        from src.claude_md import render_claude_md

        # User read via the factory so it honors use_pg() — a direct
        # UserRepository(conn) read the frozen DuckDB system file on Postgres
        # instances (#518) — and authority RESOLVED rather than read off a
        # column that does not exist; see `resolve_prompt_user`.
        u = resolve_prompt_user(user_email, conn)
        if not u:
            return None
        effective_url = agnes_server_url() if server_url is None else server_url
        # This is a chat sandbox — its filesystem is ephemeral and not the
        # analyst's own machine, so the rendered prompt must use the sandbox
        # wording (e.g. the Charts section's inline-SVG-only rule).
        return render_claude_md(
            conn,
            user=sandbox_reader(u),
            server_url=effective_url,
            is_sandbox=True,
            has_cli=has_cli,
            data_overview=data_overview,
            now=now,
            graph_enabled=graph_enabled,
            access_reader=access_reader,
        )
    except Exception:
        logger.exception("render workspace prompt failed for %s", user_email)
        return None
