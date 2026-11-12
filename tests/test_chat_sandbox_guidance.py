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
        assert "server/parquet/*.parquet" not in md
        assert "(if missing locally, run `agnes pull` first)" not in md

    def test_keeps_corporate_memory_without_the_pull_wording(self):
        """#2293: the `km_*.md` rules reach this sandbox too — materialized by
        the server at session start rather than fetched by `agnes pull`, which
        the sandbox is told never to run. The section was dropped wholesale
        while that delivery did not exist; keeping it dropped now would leave
        the agent with rule files nothing in its instructions accounts for."""
        md = _render(is_sandbox=True)
        assert "## Corporate Memory" in md
        assert ".claude/rules/km_*.md" in md
        assert "Run `agnes pull` to refresh" not in md
        assert "injected by `agnes pull`" not in md

    def test_says_connected_file_sources_are_collections(self):
        """TEAG-21: the sandbox agent that checked `/mnt` and `rclone` and
        declared it had no SharePoint access. The rule that a connected file
        source is reachable only through its collection must reach the
        sandbox render, where that agent runs."""
        md = _render(is_sandbox=True)
        assert "### Connected file sources ARE collections" in md
        assert "no mount, no connector CLI, no Microsoft 365 MCP server" in md

    def test_admin_section_still_names_the_read_only_boundary(self, monkeypatch):
        """Replaces ``test_admin_variant_names_the_read_only_boundary``, which
        `main` added while this branch was open.

        That test rendered with ``is_admin=True`` and asserted the wording
        "read-only admin commands work" — prose that lived inside the
        ``{% if user.is_admin %}`` branch this PR deletes. It could only ever
        pass because ``_render`` hand-builds a user dict carrying the flag:
        in production ``user.is_admin`` was falsy for every account (the
        `users` row has no such column), so the branch it guarded was
        unreachable and the test was pinning prose nobody was shown.

        The BOUNDARY it was protecting is real and still stated, so it is
        asserted here instead — without the branch, and therefore identically
        for every account.
        """
        monkeypatch.setenv("PUBLIC_URL", "https://example.com")
        md = " ".join(_render(is_sandbox=True, is_admin=True).split())
        assert "admin_mutations_require_interactive_auth" in md
        assert "https://example.com/admin" in md
        # The old branched wording, and the claim that a non-admin's
        # `agnes admin …` returns 403, are both gone.
        assert "read-only admin commands work" not in md
        assert "not in the Admin group" not in md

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

    def test_admin_section_points_at_a_tool_every_sandbox_actually_has(self, monkeypatch):
        """P4/P5 — point at authority the agent can look up, not at a claim.

        The tool has to answer the question AND exist on the surface doing the
        asking. ``server_info`` is the only one that does both: it is in the
        `agnes mcp` stdio server (`cli/mcp/server.py`) that the native Docker
        chat spawns, and this PR gave it an `is_admin` read.
        ``effective_access`` carries a richer payload but lives only in the
        server-side transports (`app/api/mcp/foundation_tools.py`), so naming
        it here would have advertised a tool the default chat does not have —
        the same defect as naming one that cannot answer.
        """
        monkeypatch.setenv("PUBLIC_URL", "https://example.com")
        md = _render(is_sandbox=True, is_admin=False)
        assert "server_info" in md
        assert "effective_access" not in md, "not on the stdio surface the native chat uses"
        assert "https://example.com/admin" in md
        assert "not in the Admin group" not in md
        # The old pointer promised group names no surface exposes.
        assert "the groups it belongs to" not in md

    def test_the_gate_wording_covers_approvals_being_switched_off(self):
        """`chat.approvals_enabled=false` is a supported operator switch, and
        with it off the gate DENIES immediately (`AGNES_APPROVALS=off`,
        `app/chat/runner.py`) rather than raising a card. Prose promising a
        pause is wrong on that deployment, and the prompt carries no switch
        context — so the wording has to cover both outcomes."""
        md = " ".join(_render(is_sandbox=True).split())
        assert "either" in md and "pauses" in md and "refused outright" in md
        assert "each one pauses for the person" not in md

    def test_the_no_tool_claim_is_about_management_not_inspection(self):
        """`admin_access_picture` really does answer group and package-grant
        questions for an admin, so an unconditional "no tool for groups or
        grants" hid a capability. The claim is now scoped to management."""
        md = " ".join(_render(is_sandbox=True).split())
        assert "managing users, group membership or grants" in md
        assert "admin_access_picture" in md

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

    def test_bounds_open_periods_to_today(self):
        """TEAG-221: the same open-period date-bound rule the server-rendered
        template and the persona rails carry (`src/claude_md.py`,
        `app/chat/agent_profile.py`) — this static fallback cannot branch, so
        it states the rule unconditionally, right after the business-metric
        lookup it sits beside in every other carrier."""
        md = BUNDLED_FALLBACK.read_text(encoding="utf-8")
        assert "bound the upper end of the date range to today's actual date" in md
        assert "assumption:" in md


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
        assert "server_info" in md
        # Normalized: the template hard-wraps these sentences, so the phrases
        # span a newline in the rendered output.
        flat = " ".join(md.split())
        assert "not available as a tool here" in flat
        assert "absent, not `false`" in flat
