"""The workspace prompt must tell the sandbox agent the truth about its runtime.

Before this guard existed, ``config/claude_md_template.txt`` gave the chat
sandbox laptop-workspace advice — "Sync data regularly with `agnes pull`",
"run `agnes pull` first", a Directory Structure of paths that don't exist
there — and said nothing about how the sandbox authenticates. Observed on a
live instance: the in-chat agent concluded auth was broken (`agnes auth
whoami` → "Not logged in"), reported `Tables: 0` as a problem to fix, and
recommended `agnes pull`. These tests pin the split: the ``is_sandbox=True``
render explains the brokered-identity model and forbids the laptop-only
commands; the laptop render keeps them.

Render helper cloned from tests/test_chat_answer_provenance_and_charts.py
(same production path: ``compute_default_claude_md``), parametrized by
``is_admin`` because the sandbox admin guidance branches on ``user.is_admin``.
"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

BUNDLED_FALLBACK = Path("app/initial_workspace_default/CLAUDE.md")


def _render(*, is_sandbox: bool, is_admin: bool = False, has_cli: bool = True) -> str:
    import duckdb

    from src.claude_md import compute_default_claude_md
    from src.db import _ensure_schema

    conn = duckdb.connect(":memory:")
    try:
        _ensure_schema(conn)
        with patch("src.repositories.get_system_db", lambda: conn):
            user = {
                "id": "u1",
                "email": "alice@example.com",
                "name": "Alice",
                "is_admin": is_admin,
                "groups": ["Everyone"] + (["Admin"] if is_admin else []),
            }
            return compute_default_claude_md(
                conn,
                user=user,
                server_url="https://example.com",
                is_sandbox=is_sandbox,
                has_cli=has_cli,
            )
    finally:
        conn.close()


class TestSandboxRender:
    def test_explains_brokered_auth(self):
        md = _render(is_sandbox=True)
        assert "This sandbox — how you run and authenticate" in md
        assert "secret broker" in md
        assert "alice@example.com" in md
        assert "brokered identity" in md or "brokered" in md

    def test_normalizes_the_empty_local_state(self):
        """`Tables: 0` / server-side fallback must be framed as the NORMAL
        state, and the laptop-only commands must be explicitly off the table."""
        md = _render(is_sandbox=True)
        assert "Tables: 0" in md
        assert "running server-side" in md
        assert "Do NOT run `agnes pull`" in md

    def test_drops_laptop_only_advice(self):
        md = _render(is_sandbox=True)
        assert "Sync data regularly with `agnes pull`" not in md
        assert "## Private sessions" not in md
        assert "## Corporate Memory" not in md
        assert "server/parquet/*.parquet" not in md
        assert "(if missing locally, run `agnes pull` first)" not in md

    def test_admin_section_is_unbranched_and_true_for_both_roles(self):
        """The section must render IDENTICALLY for an admin and a non-admin.

        It used to branch on ``user.is_admin`` and state, as fact, which group
        the reader was in. That flag was always falsy (see
        ``TestAdminAuthorityIsResolvedNotGuessed``), so the branch printed a
        confident lie to every admin. Prose that makes no claim about the
        reader's identity cannot be wrong about it, whatever a future bug does
        to the flag — which is why this asserts sameness, not wording.
        """
        assert _render(is_sandbox=True, is_admin=True) == _render(is_sandbox=True, is_admin=False)

    def test_admin_section_points_at_the_tool_that_can_actually_answer(self):
        """P4/P5 — point at authority the agent can look up, not at a claim.

        The tool named has to be one that answers the question. ``server_info``
        does not: it returns health and an ``is_admin`` flag, and has never
        carried group names. ``effective_access`` mirrors
        ``GET /api/me/effective-access``, whose ``is_admin`` is resolved
        through the choke point every admin gate is built on.
        """
        md = _render(is_sandbox=True, is_admin=False)
        assert "effective_access" in md
        assert "https://example.com/admin" in md
        assert "not in the Admin group" not in md
        # The old pointer promised group names no surface exposes.
        assert "the groups it belongs to" not in md

    def test_the_cli_claim_follows_has_cli_rather_than_being_absolute(self):
        """P3 — "there is no `agnes` binary" is true for a CLI-less sandbox
        image and FALSE for the default one, which stages the CLI wheel per
        spawn (``app/initial_workspace_default/docker-sandbox/Dockerfile``).
        Stating it unconditionally contradicted the same document's own
        ``agnes catalog`` / ``agnes query`` workflow, and only the
        ``has_cli=False`` render (`app/api/kai.py`) may say it.
        """
        without_cli = _render(is_sandbox=True, has_cli=False)
        assert "no `agnes` binary" in without_cli
        assert "127" in without_cli

        with_cli = _render(is_sandbox=True, has_cli=True)
        assert "no `agnes` binary" not in with_cli
        assert "exits 127" not in with_cli
        # …and the framing defect it was introduced to fix must not come back:
        # a missing install explained as a permissions answer.
        assert "read-only admin commands work" not in with_cli
        assert "commands will\n   return 403" not in with_cli
        # A CLI render still has to say what mutations do, since they are the
        # one admin call that is refused for an admin too.
        assert "admin_mutations_require_interactive_auth" in with_cli


class TestLaptopRender:
    def test_keeps_the_sync_workflow(self):
        md = _render(is_sandbox=False)
        assert "Sync data regularly with `agnes pull`" in md
        assert "## Private sessions" in md
        assert "## Corporate Memory" in md
        assert "server/parquet/*.parquet" in md

    def test_has_no_sandbox_framing(self):
        md = _render(is_sandbox=False)
        assert "This sandbox — how you run and authenticate" not in md
        assert "brokered" not in md


class TestBundledFallback:
    """`app/initial_workspace_default/CLAUDE.md` is the static fallback the
    sandbox gets when the server render fails — it must carry the same truths
    (it cannot branch, so it states them unconditionally)."""

    def test_explains_auth_and_forbids_laptop_commands(self):
        md = BUNDLED_FALLBACK.read_text(encoding="utf-8")
        assert "## How you are authenticated" in md
        assert "no local token" in md.lower() or "holds no credential" in md
        assert "admin_mutations_require_interactive_auth" in md

    def test_no_stale_local_synced_copy_claim(self):
        md = BUNDLED_FALLBACK.read_text(encoding="utf-8")
        assert "runs against your local synced copy" not in md
        assert "`agnes pull` — download the newly-subscribed tables" not in md


class TestAdminAuthorityIsResolvedNotGuessed:
    """P1/P2 — the sandbox prompt must never tell a real admin they are not one.

    The bug these pin: ``src/claude_md.py`` builds the template's
    ``user.is_admin`` as ``bool(user.get("is_admin"))`` off the row
    ``app/chat/workspace_prompt.py`` hands it, which is a
    ``users_repo().get_by_email()`` row — and ``users`` has **no ``is_admin``
    column**. Admin is membership of the ``Admin`` system group. So the flag was
    always falsy, the template's admin branch was unreachable in production, and
    every admin was told "This account is not in the Admin group" while
    ``admin_*`` tools worked in the same session.

    ``_render`` above could not catch it: it hand-builds a user dict carrying
    the key. These drive the REAL entry point instead, which is the whole point.
    """

    def test_seeded_admin_resolves_as_admin(self, seeded_app):
        from app.chat.workspace_prompt import resolve_prompt_user

        u = resolve_prompt_user("admin@test.com")
        assert u is not None
        assert u["is_admin"] is True, "Admin-group member must resolve as admin"
        assert "Admin" in u["groups"]

    def test_seeded_non_admin_resolves_as_non_admin(self, seeded_app):
        from app.chat.workspace_prompt import resolve_prompt_user

        u = resolve_prompt_user("analyst@test.com")
        assert u is not None
        assert u["is_admin"] is False
        assert "Admin" not in u["groups"]

    def test_unknown_user_resolves_to_none(self, seeded_app):
        from app.chat.workspace_prompt import resolve_prompt_user

        assert resolve_prompt_user("nobody@test.com") is None

    def test_sandbox_prose_never_claims_the_reader_is_not_an_admin(self, seeded_app):
        """P2 — the section is unbranched, so no upstream bug can print a lie.

        A claim about *who the reader is* cannot be made safely from a template
        whose input a bug can flip. Prose true for every caller can.
        """
        from app.chat.workspace_prompt import render_sandbox_workspace_prompt

        for email in ("admin@test.com", "analyst@test.com"):
            md = render_sandbox_workspace_prompt(email, server_url="https://example.com")
            assert md is not None
            assert "not in the Admin group" not in md, f"{email}: prose asserts the reader's identity"

    def test_sandbox_prose_separates_a_refusal_from_a_missing_install(self, seeded_app):
        """P3, through the real entry point. The original defect was explaining
        a missing install as a permissions answer, which sent the agent hunting
        for a way around it. The default sandbox stages the `agnes` wheel, so
        the honest version names the call that really is refused for everyone
        (an admin mutation) rather than declaring the binary absent."""
        from app.chat.workspace_prompt import render_sandbox_workspace_prompt

        md = render_sandbox_workspace_prompt("admin@test.com", server_url="https://example.com")
        assert md is not None
        # Default sandbox: the CLI IS staged, so the absolute "no binary"
        # claim must not appear — what must appear is the 403-vs-127
        # distinction applied to the surface that really is refused.
        assert "no `agnes` binary" not in md
        assert "read-only admin commands work" not in md
        assert "admin_mutations_require_interactive_auth" in md

    def test_sandbox_prose_tells_the_agent_to_look_its_authority_up(self, seeded_app):
        """P4/P5 — instead of asserting authority, point at the tool that knows,
        and separate "no such tool here" from "you lack permission"."""
        from app.chat.workspace_prompt import render_sandbox_workspace_prompt

        md = render_sandbox_workspace_prompt("admin@test.com", server_url="https://example.com")
        assert md is not None
        assert "effective_access" in md
        # Normalized: the template hard-wraps this sentence, so the phrase
        # spans a newline in the rendered output.
        assert "not available as a tool here" in " ".join(md.split())
