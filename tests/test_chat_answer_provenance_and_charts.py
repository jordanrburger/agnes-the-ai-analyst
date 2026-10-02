"""The onboarding tour's two promises, and the mechanics that have to back them.

The newcomer walkthrough tells a first-time user, on the very first card, that
Agnes "always shows where the answer came from", and on the upload card that
she will "cite it in my answers". Neither was true: the chat agent's system
prompt is the `claude_code` preset plus the workspace ``CLAUDE.md``, and that
file said nothing about naming a source. The only provenance on screen was the
raw inline tool-call blocks — a log, not a citation.

The chart half is the same shape of gap seen from the other side. Asked for a
trend, the agent reached for matplotlib, could not install it (the sandbox has
no route to PyPI), improvised an SVG written to ``/tmp``, and told the user to
open a path that does not exist on their machine. Two separate holes: the
library was absent, and there is no file-delivery channel out of a chat session
at all (``app/chat/artifact_harvest.py`` is deliberately wired only into the
one-shot agent API, not into interactive chat).

The one channel that does work is inline ``<svg>`` in the reply. That is not a
feature anyone built — it is a property of two existing decisions (marked passes
raw HTML through; ``svg`` is not in the sanitizer's blocklist) that nothing
records. So the tests below pin it: the day someone adds ``svg`` to
``_DANGEROUS_TAGS`` for a good security reason, this file tells them they are
also removing the only way an answer can show a chart.

Layers, in the house style:

1. Contract — the prompt rules exist and name the mechanism, the sandbox images
   carry matplotlib, the renderer keeps the channel open.
2. Executable — the markdown parser and the URL-scheme allowlist run under
   ``node``, because "inline SVG renders and a data: URI does not" is a claim
   about code, not about a comment.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import tomllib
from pathlib import Path

import pytest

WORKSPACE_CLAUDE_MD = Path("app/initial_workspace_default/CLAUDE.md")
SERVER_DEFAULT_TEMPLATE = Path("config/claude_md_template.txt")
DOCKER_SANDBOX = Path("app/initial_workspace_default/docker-sandbox/Dockerfile")
BUILTIN_ANALYST_SKILL = Path("src/_builtin_marketplace/plugins/agnes-analyst/skills/agnes-analyst/SKILL.md")
CLOUD_CHAT_DOC = Path("docs/cloud-chat.md")
TOUR_JS = Path("app/web/static/js/tour.js")
CHAT_JS = Path("app/web/static/js/chat.js")
CHAT_CSS = Path("app/web/static/css/chat.css")
CHAT_HTML = Path("app/web/templates/chat.html")
MARKED_JS = Path("app/web/static/vendor/marked.min.js")
# The sanitizer every rendered answer goes through (moved out of chat.js, ADR-PV-1).
MARKDOWN_SAFE_JS = Path("app/web/static/js/components/markdown_safe.js")


def _read(p: Path) -> str:
    return p.read_text(encoding="utf-8")


def _collapse_ws(text: str) -> str:
    """Text with runs of whitespace collapsed — prose assertions must not
    break because a sentence got re-wrapped at 79 columns."""
    return re.sub(r"\s+", " ", text)


def _prose(p: Path) -> str:
    return _collapse_ws(_read(p))


def _rendered_server_default_claude_md(*, is_sandbox: bool = False) -> str:
    """Render config/claude_md_template.txt the same way production does.

    ``config/claude_md_template.txt`` is shared by two different production
    call sites, and they are NOT the same content: WorkdirManager.run_init's
    ``_render_workspace_prompt`` callable (app/main.py) renders it for the
    ephemeral chat sandbox (``is_sandbox=True``); a laptop's ``agnes init``
    fetches it via ``GET /api/welcome`` (``is_sandbox=False``, the default
    here). The bundled ``WORKSPACE_CLAUDE_MD`` file only stands in for the
    former — the sandbox overwrites it with this render, but a laptop
    workspace never has that bundled file to begin with. Pass
    ``is_sandbox=True`` to reproduce what the chat sandbox actually renders.
    """
    from unittest.mock import patch

    import duckdb

    from src.claude_md import compute_default_claude_md
    from src.db import _ensure_schema

    conn = duckdb.connect(":memory:")
    try:
        _ensure_schema(conn)
        # RBAC reads inside compute_default_claude_md go through the repo
        # factory (e.g. get_accessible_tables -> data_packages_repo()), which
        # resolves its connection via src.repositories.get_system_db — not the
        # conn passed to compute_default_claude_md directly. Redirect that
        # name to this connection, same as tests/test_claude_md_renderer.py's
        # fixture, or the factory opens (and may not find) the real system DB.
        with patch("src.repositories.get_system_db", lambda: conn):
            user = {
                "id": "u1",
                "email": "alice@example.com",
                "name": "Alice",
                "is_admin": False,
                "groups": ["Everyone"],
            }
            return compute_default_claude_md(conn, user=user, server_url="https://example.com", is_sandbox=is_sandbox)
    finally:
        conn.close()


def _section(text: str, heading: str) -> str:
    """Body of a ``## <heading>`` markdown section, up to the next ``## ``
    heading or end of file."""
    m = re.search(rf"^## {re.escape(heading)}\n(.*?)(?=\n## |\Z)", text, re.DOTALL | re.MULTILINE)
    assert m, f"section {heading!r} not found"
    return m.group(1).strip()


# ── 1. Contract ─────────────────────────────────────────────────────────────


def test_the_tour_still_promises_provenance():
    """The premise of every assertion below. If this copy is ever softened,
    the prompt rule it justifies should be revisited rather than silently kept."""
    tour = _read(TOUR_JS)
    assert "always show where the answer came from" in tour
    assert "cite it in my answers" in tour


def _assert_promises_provenance(md: str) -> None:
    """The rule started life as a prose `Sources:` line. That was the right
    first move and the wrong final shape: prose cannot be checked, so a wrong
    claim and a missing one both looked like an ordinary answer. It is now a
    fenced block the server parses and verifies against the turn's own tool
    calls — see `tests/test_chat_sources_ui.py` for the contract and
    `tests/test_chat_sources_verdict.py` for the verification.

    What this keeps guarding is what did not change: that the prompt asks at
    all — in BOTH of its homes, per the two callers below — and that it draws
    the hard edge rather than only describing the happy path.
    """
    assert "```sources" in md, "the prompt must ask for a sources block"
    assert re.search(
        r"never report a (number|figure) whose origin you cannot name",
        md,
        re.IGNORECASE,
    ), "the rule needs the hard edge, not just the happy path"
    assert "metric" in md.lower(), "a canonical metric must be citable alongside the table"
    assert re.search(
        r"cannot fill (in )?the `?sources`? block.{0,120}say so",
        md,
        re.IGNORECASE | re.DOTALL,
    ), (
        "the silent failure has to be closed too: an answer that simply omits the block "
        "is indistinguishable from one that forgot it, so the prompt must require the "
        "agent to admit an unfillable block in the answer text"
    )


def test_the_workspace_prompt_makes_the_promise_true():
    """The gap Petr reported: the tour promised provenance and nothing in the
    agent's instructions asked for it. This pins the bundled fallback file —
    see the sibling test below for the content that actually reaches the
    sandbox on the common path."""
    _assert_promises_provenance(_prose(WORKSPACE_CLAUDE_MD))


def test_the_server_rendered_default_makes_the_promise_true():
    """The bundled ``CLAUDE.md`` above is only the initial file dropped into a
    fresh workspace — in DEFAULT mode (no admin override, no Initial Workspace
    Template) ``WorkdirManager.run_init`` immediately overwrites it with the
    server-rendered default (``config/claude_md_template.txt``), and that is
    also what a laptop's ``agnes init`` writes. A prompt rule that lives only
    in the bundled file never reaches an agent on that — the common — path."""
    _assert_promises_provenance(_collapse_ws(_rendered_server_default_claude_md()))


def _assert_names_chart_channel(md: str) -> None:
    assert "inline SVG" in md
    assert "svg.fonttype" in md, "without this matplotlib emits glyph outlines and the SVG is huge"
    # Was "Never tell the user to open a file path. They cannot reach it."
    # That stopped being true when the session-files panel shipped: a file
    # under `outputs/` IS reachable. The rule the agent still needs is the
    # narrower one — a *chart* belongs in the reply, never handed over as a
    # file — so the refusal is pinned in its current, honest form rather than
    # dropped. See "## Files you produce" for the half that is now allowed.
    assert "Never send a chart as a file." in md
    assert "data:" in md, "the failing alternative has to be named to be refused"
    assert "broken image" in md, "say what the user sees, not just that it is forbidden"


def _assert_charting_is_not_promised_as_certain(md: str) -> None:
    """The sandbox prompt must not state matplotlib as a fact.

    It is baked into the two sandbox images THIS repo builds (docker, e2b),
    and that made "You have `matplotlib` … preinstalled" read as universally
    true. It is not: the default provider is ``kai-agent`` (app/chat/config.py),
    whose image is engine-side and outside this repo, and observed on a live
    instance the import fails there. The prompt was instructing the agent into
    a guaranteed failed step on every chart-worthy question — a red card the
    user reads as a broken system, on a turn that was going fine.

    The fix is not to name providers in the prompt (it cannot know which one it
    is running on); it is to make the failure cost nothing: guard the import
    and fall back inside the same script, so an absent library produces a table
    instead of a traceback.
    """
    assert "You have `matplotlib`, `pandas` and `numpy` preinstalled." not in md, (
        "asserted as fact, but false on the default kai-agent sandbox — every chart "
        "request then burns a visible failed step before degrading to a table"
    )
    assert "except ImportError" in md, "the fallback has to be IN the sample, or it won't be written"
    assert "markdown table" in md, "say what to do instead, not just that it may be missing"
    assert "pip install" in md, "the plausible-looking recovery has to be named to be refused"


def test_the_sandbox_prompt_does_not_promise_a_library_it_cannot_guarantee():
    """Pins the bundled fallback file — sibling below pins the render."""
    _assert_charting_is_not_promised_as_certain(_prose(WORKSPACE_CLAUDE_MD))


def test_the_server_rendered_sandbox_default_does_not_promise_matplotlib():
    """And what the chat sandbox actually receives (``is_sandbox=True``)."""
    _assert_charting_is_not_promised_as_certain(_collapse_ws(_rendered_server_default_claude_md(is_sandbox=True)))


def test_the_workspace_prompt_names_the_only_chart_channel():
    """Inline SVG is the delivery mechanism; a file path and a data: URI are the
    two plausible-looking things that silently fail. All three must be stated —
    the agent reached for exactly the failing ones. Pins the bundled fallback
    file — see the sibling test below for the server-rendered default."""
    _assert_names_chart_channel(_prose(WORKSPACE_CLAUDE_MD))


def test_the_server_rendered_default_names_the_only_chart_channel():
    """Same gap as the provenance rule, for the chart rule, on the sandbox
    surface specifically: the bundled file is not what the chat sandbox sees
    once ``render_workspace_prompt`` succeeds (app/main.py passes
    ``is_sandbox=True``) — this is what actually reaches it. The channel rules
    pinned here (no file path, no data: URI, chat renders inline SVG) are only
    true for the sandbox; see the sibling test below for what a laptop
    workspace is told instead."""
    _assert_names_chart_channel(_collapse_ws(_rendered_server_default_claude_md(is_sandbox=True)))


def _assert_laptop_chart_guidance(md: str) -> None:
    assert "inline SVG" in md
    assert "svg.fonttype" in md, "without this matplotlib emits glyph outlines and the SVG is huge"
    assert "data:" in md, "the failing alternative has to be named to be refused"
    assert "broken image" in md, "say what a chat surface shows for a data: URI"
    assert "this filesystem really is the user's own computer" in md, (
        "a laptop workspace's filesystem really is the analyst's machine — the sandbox's "
        "'not their computer' framing must not leak here"
    )
    assert "tell them the path" in md, "a file path IS reachable outside a chat surface — say so"
    assert "Never tell the user to open a file path." not in md, (
        "that blanket ban is sandbox-only; on a laptop terminal a file path is the right answer"
    )
    assert "You have `matplotlib`, `pandas` and `numpy` preinstalled." not in md, (
        "false on a laptop workspace unless the analyst installed them themselves — must be "
        "conditional ('if installed'), not asserted as fact"
    )


def test_the_server_rendered_default_gives_true_chart_guidance_on_a_laptop():
    """The gap this test guards: ``config/claude_md_template.txt`` is also what
    ``agnes init`` writes to a laptop workspace via ``GET /api/welcome``
    (``is_sandbox=False``, the default) — and there, 'matplotlib preinstalled'
    and 'this sandbox's filesystem is not their computer' are simply false,
    and 'never tell the user to open a file path' is wrong advice: on their
    own machine a file path is the natural way to deliver a chart. The rule
    that must survive on both surfaces — never use a ``data:`` URI, inline SVG
    is what a *chat* surface renders — still has to be stated; only the
    file-path / preinstalled claims differ."""
    _assert_laptop_chart_guidance(_collapse_ws(_rendered_server_default_claude_md(is_sandbox=False)))


def test_the_say_where_it_came_from_section_does_not_drift():
    """The bundled ``CLAUDE.md`` and ``config/claude_md_template.txt`` are two
    independent files with no shared source for this prose — copy-pasted
    rather than factored out, because one is a static file and the other a
    Jinja2 template with a very different overall shape (see CONTRIBUTING.md's
    sync-map row for this pair). That makes them free to drift silently: an
    edit to one rule's wording in one file, forgotten in the other, would
    leave the sandbox and the laptop CLI disagreeing about the rules with no
    test failure anywhere — exactly how the section went missing from this
    file the first time. This section never varies by surface, so pin it
    equal verbatim — a future edit is forced to touch both or explain why
    not. (The 'Charts' section is the sibling case that DOES vary by
    surface — see test_the_charts_sandbox_wording_does_not_drift below.)"""
    heading = "Say where every number came from"
    bundled = _section(_read(WORKSPACE_CLAUDE_MD), heading)
    server_default = _section(_read(SERVER_DEFAULT_TEMPLATE), heading)
    assert bundled == server_default, (
        f"the {heading!r} section text differs between {WORKSPACE_CLAUDE_MD} and "
        f"{SERVER_DEFAULT_TEMPLATE} — keep them byte-identical or this guard will always fail"
    )


def test_the_section_now_teaches_a_documents_only_worked_example_too():
    """#2590: the section had exactly one worked example, and it was shaped
    like a computed figure — `table:`, `metric:`, an `assumption:` line in
    numeric-analysis language (date range, proxy column), a headcount number
    in the prose above it. Two acceptance-run answers built entirely out of
    documents — one naming five files, one quoting a contract's fee and term
    out of one — still rendered "Sources — none declared": the only example
    on offer taught the model what this block looks like FOR A FIGURE, and
    nothing told it the same block is also the complete answer for a prose
    reply with no figure in it, reached through search or the fact graph
    rather than an explicit read. This is not the #2495 parser bug (fixed in
    #2507) — both answers' `assumption:` lines parsed and rendered fine; the
    model simply never wrote a `document:` line to parse.

    The fix pinned here is the second worked example alone (a prompt cannot
    be proven by a unit test) — it must have no `table:`, no `metric:`, no
    `assumption:`, exactly three `document:` lines, and it must actually
    parse, or it teaches a shape that renders as nothing."""
    from app.chat.sources import parse_claims

    heading = "Say where every number came from"
    section = _section(_read(WORKSPACE_CLAUDE_MD), heading)
    fences = re.findall(r"```sources\n(.*?)```", section, re.DOTALL)
    assert len(fences) == 2, "expected the original figure example plus one new documents-only example"
    original, documentary = fences

    assert "document:" in original, "the original example must still show the document kind (unchanged)"

    for word in ("table:", "metric:", "assumption:"):
        assert word not in documentary, f"the documents-only example must carry no {word!r} — that's the point"
    doc_lines = [line for line in documentary.splitlines() if line.strip()]
    assert len(doc_lines) == 3, "the issue asks for three document: lines, no more, no fewer"
    claims = parse_claims(documentary)
    assert [c.kind for c in claims] == ["document", "document", "document"], (
        "every line must actually parse as a document: claim, or the example teaches a dead shape"
    )
    # Vendor-neutral, invented filenames only (this is the public distribution) —
    # never the customer filenames the bug was originally observed against.
    for ref in (c.ref for c in claims):
        assert "AIVB" not in ref and "Cuesta" not in ref, "use invented filenames, not the observed corpus"

    checked = _collapse_ws(section)
    assert re.search(
        r"[Aa]ny file you name or quote in the prose must appear here as a `document:` line, "
        r"however you reached it",
        checked,
    ), "the section must say plainly that a file the prose names is a document: claim regardless of how it was found"
    assert "graph_search" not in section, (
        "facts is off by default (app/instance_config.py) — naming the specific tool here would "
        "steer every default instance at a tool call that does not exist for it"
    )


def test_the_persona_rail_teaches_the_documentary_case_too():
    """The third carrier, and the one the fix above cannot reach.

    A persona REPLACES the workspace prompt (``build_profile``), and appends
    its own condensed copy of this contract — ``PROVENANCE_RAILS`` — so a
    change to the two prompt FILES leaves every persona-backed agent on the
    old wording. Review on #2590's first pass caught exactly that, and
    the rail's own trigger sentence made it worse than a missing example: it
    said the block belongs on "an answer that reports a figure", which by its
    own terms excludes the documentary answer this whole issue is about.

    Pinned here rather than in the sibling above because the rail is
    deliberately condensed — it carries a two-line example, not the
    three-line one the files teach — so the assertion is about the CONTRACT
    reaching all three carriers, never about them being byte-identical.
    """
    from app.chat.agent_profile import PROVENANCE_RAILS
    from app.chat.sources import parse_claims

    rail = _collapse_ws(PROVENANCE_RAILS)
    assert "reports a figure ends with" not in rail, (
        "the rail's trigger must not scope the block to answers carrying a figure — "
        "a documentary answer has none, and that is the case #2590 is about"
    )
    assert "not only for a computed number" in rail, (
        "the rail must say the block covers a prose answer with no figure in it"
    )

    fences = re.findall(r"```sources\n(.*?)```", PROVENANCE_RAILS, re.DOTALL)
    assert len(fences) == 2, "the rail needs its figure example plus a documents-only one"
    documentary = fences[1]
    for word in ("table:", "metric:", "assumption:"):
        assert word not in documentary, f"the documents-only example must carry no {word!r} — that's the point"
    claims = parse_claims(documentary)
    assert claims and all(c.kind == "document" for c in claims), (
        "every line must parse as a document: claim, or the example teaches a dead shape"
    )
    for ref in (c.ref for c in claims):
        assert "AIVB" not in ref and "Cuesta" not in ref, "use invented filenames, not the observed corpus"


def test_the_dashboard_figure_section_does_not_drift():
    """Same pairing and same reason as
    ``test_the_say_where_it_came_from_section_does_not_drift``: the bundled
    file is only the chat sandbox's fallback, and ``WorkdirManager.run_init``
    overwrites it with this template's render on the common path — so a rule
    that lives in the bundled file alone never reaches the agent at all. This
    section carries no sandbox-specific claim (both surfaces reach the same
    ``agnes app`` / ``agnes catalog`` CLI), so pin it equal verbatim against
    the template's raw source rather than a render."""
    heading = "Numbers that come from a dashboard or an app"
    bundled = _section(_read(WORKSPACE_CLAUDE_MD), heading)
    server_default = _section(_read(SERVER_DEFAULT_TEMPLATE), heading)
    assert bundled == server_default, (
        f"the {heading!r} section text differs between {WORKSPACE_CLAUDE_MD} and "
        f"{SERVER_DEFAULT_TEMPLATE} — keep them byte-identical or this guard will always fail"
    )


def test_the_charts_sandbox_wording_does_not_drift():
    """The bundled ``CLAUDE.md`` is chat-sandbox-only (never written to a
    laptop workspace), so its 'Charts' section is no longer meant to be
    byte-identical to ``config/claude_md_template.txt``'s raw *source* — that
    template also renders for a laptop workspace, where the sandbox-specific
    claims are false, so it now branches on ``is_sandbox`` (see the docstring
    at the top of that file). What is still genuinely shared between the two
    files is the sandbox's wording in full: comparing the bundled file
    against the template's ``is_sandbox=True`` *rendered* output (rather than
    its raw source) still pins that shared text equal verbatim, so an edit to
    the sandbox branch in one file, forgotten in the other, still fails this
    test — same guarantee as before, applied to the render instead of the
    source. See CONTRIBUTING.md's sync-map row for this pair."""
    bundled = _section(_read(WORKSPACE_CLAUDE_MD), "Charts")
    server_default = _section(_rendered_server_default_claude_md(is_sandbox=True), "Charts")
    assert bundled == server_default, (
        f"the sandbox-facing 'Charts' wording differs between {WORKSPACE_CLAUDE_MD} and "
        f"{SERVER_DEFAULT_TEMPLATE}'s is_sandbox=True branch — keep them identical or this "
        "guard will always fail"
    )


def _assert_names_the_file_handover_channel(md: str) -> None:
    assert "outputs/" in md, "the one directory every surface collects from has to be named"
    assert ".claude/" in md, (
        "the failing location has to be named to be refused — a deliverable left under "
        ".claude/ is filtered out of the engine's file browser and never reaches the user"
    )
    assert "download button" in md, (
        "the agent must be told NOT to promise a download control — whether the surface "
        "shows one is provider- and deployment-dependent, and it cannot see that from inside"
    )
    # The overclaim above is one of two symmetric failures, and only the
    # second one has actually been observed in a real conversation: asked for
    # a deck, the agent opened with "this sandbox's filesystem isn't your
    # local machine, so I can't hand you a downloadable file directly", built
    # the .pptx anyway, and closed by telling the reader to pull it with the
    # Agnes CLI. Every clause of that was false — the drawer had the file.
    # A prompt that forbids promising a button while staying silent on
    # denying the handover leaves the model's "sandboxes are isolated" prior
    # to fill the gap, which is exactly what happened.
    assert "Never disclaim the handover" in md, (
        "the agent must be told the handover is REAL — writing to outputs/ IS the delivery, "
        "and it must not claim the sandbox prevents it or send the reader to the CLI"
    )


def test_the_workspace_prompt_names_the_file_handover_channel():
    """A chart is *shown* in the reply; a document is *handed over* as a file,
    and where the agent writes it decides whether it can reach the user at all.
    `outputs/` is the intersection of all three collectors (the agent-API
    harvest scans ``/work/outputs``, the engine's sandbox browser lists the
    workspace tree, the host walk lists the session dir), while ``.claude/``
    is filtered out by the engine browser — which is exactly where the skill
    in #1611 wrote its SOW and deck, so they were invisible. Pins the bundled
    fallback file; see the sibling below for the server-rendered default."""
    _assert_names_the_file_handover_channel(_prose(WORKSPACE_CLAUDE_MD))


def test_the_server_rendered_default_names_the_file_handover_channel():
    """Same gap as the chart rule: in DEFAULT mode the bundled file above is
    immediately overwritten by this render, so a handover rule that lives only
    in the bundled file never reaches an agent on the common path."""
    _assert_names_the_file_handover_channel(_collapse_ws(_rendered_server_default_claude_md(is_sandbox=True)))


def test_a_laptop_workspace_is_not_told_to_write_into_outputs():
    """The mirror of ``test_the_server_rendered_default_gives_true_chart_guidance_on_a_laptop``:
    `outputs/` is a *sandbox* collection point. On a laptop workspace the
    filesystem really is the analyst's own machine, nothing harvests
    ``outputs/``, and the right answer is the path itself — so this section
    must stay inside the ``is_sandbox`` branch."""
    laptop = _collapse_ws(_rendered_server_default_claude_md(is_sandbox=False))
    assert "Files you produce" not in laptop, (
        "the outputs/ handover rule is sandbox-only — on a laptop there is no collector "
        "and naming the path IS the delivery"
    )
    assert "outputs/" not in laptop, (
        "assert on the directory too, not just the heading: a rename of the section would "
        "otherwise let the sandbox-only rule leak into the laptop render unnoticed"
    )


def test_the_file_handover_wording_does_not_drift():
    """Same pairing as ``test_the_charts_sandbox_wording_does_not_drift``: two
    independent files carry this sandbox prose with no shared source, so pin
    the bundled file equal to the template's ``is_sandbox=True`` render or an
    edit to one will silently leave the other behind."""
    heading = "Files you produce"
    bundled = _section(_read(WORKSPACE_CLAUDE_MD), heading)
    server_default = _section(_rendered_server_default_claude_md(is_sandbox=True), heading)
    assert bundled == server_default, (
        f"the sandbox-facing {heading!r} wording differs between {WORKSPACE_CLAUDE_MD} and "
        f"{SERVER_DEFAULT_TEMPLATE}'s is_sandbox=True branch — keep them identical or this "
        "guard will always fail"
    )


def test_the_prompt_no_longer_claims_files_cannot_be_delivered():
    """The sentence this replaced ('What you do not have is any way to hand the
    user a file') was true when the only channel out was inline SVG, and false
    from #1613 on — while still actively steering the agent away from writing
    the deliverable the user asked for. Pin the retraction: a future edit that
    reinstates the blanket claim has to fail here first."""
    for md in (
        _prose(WORKSPACE_CLAUDE_MD),
        _collapse_ws(_rendered_server_default_claude_md(is_sandbox=True)),
    ):
        assert "any way to hand the user a file" not in md, (
            "the blanket 'no file channel' claim is false since #1613 — say where to write the deliverable instead"
        )


def test_the_sandbox_image_carries_matplotlib():
    """`pip install matplotlib` inside the sandbox cannot reach PyPI, so the
    prompt rule above is unfulfillable unless the image ships it."""
    body = _read(DOCKER_SANDBOX)
    assert "matplotlib>=" in body, f"{DOCKER_SANDBOX} must bake matplotlib in"


def test_the_sandbox_image_carries_the_curated_office_package_allowlist():
    """A curated skill that authors a deck/document/workbook has the same
    problem matplotlib had: under `docker_egress_mode: none` nothing can
    install its `requirements.txt` at runtime (#1977), so the three packages
    must be baked into the image instead."""
    body = _read(DOCKER_SANDBOX)
    for pkg in ("python-pptx>=", "python-docx>=", "openpyxl>="):
        assert pkg in body, f"{DOCKER_SANDBOX} must bake {pkg.rstrip('>=')} in"


def test_the_sandbox_image_carries_jq_because_the_catalog_rails_pipe_through_it():
    """Third one of these, with an apt package instead of a pip one (#2691).

    The catalog-discovery rails the sandbox agent is handed are pipes —
    ``agnes catalog --json | jq '.tables[] | select(.id=="<id>")'`` — and the
    image shipped no ``jq``, so the turn died at ``jq: command not found``.
    Nothing in the sandbox could fix that: no root, and under
    ``chat.docker_egress_mode: none`` no route to the apt mirrors either, so
    the agent silently degraded to a worse discovery path.

    Every half is asserted, and none by substring. ``"jq" in body`` would be
    satisfied by the *comment* above the install line explaining why jq is
    there, so deleting the package would leave this green — hence the match on
    the install instruction itself. And phrasing this as "IF a prompt asks for
    jq THEN the image must ship it" would pass the day a render stops
    producing the rail for an unrelated reason, which is exactly when a
    vacuous guard is worth nothing: so the rails are pinned too. Dropping one
    therefore fails here, which is the point — whoever removes it has to see
    the package and the other rail and decide about them deliberately.

    There are two rails, not one, and both reach the same sandbox: the
    rendered workspace ``CLAUDE.md``, and the built-in ``agnes-analyst``
    marketplace skill, which ``seed_builtin_marketplace`` publishes and
    ``WorkdirManager``'s convergence lays into the workspace as a plugin tree
    (``_reconcile_marketplace_tree``). The first guard written here covered
    only the prompt, which would have let someone retire that one rail and
    delete a package the skill still needs.
    """
    md = _rendered_server_default_claude_md(is_sandbox=True)
    assert "| jq " in md, (
        "the sandbox prompt no longer pipes a command through jq — if that is deliberate, "
        f"check {BUILTIN_ANALYST_SKILL} too and, if neither rail is left, drop jq from "
        f"{DOCKER_SANDBOX} and delete this guard in the same change"
    )
    assert "| jq " in _read(BUILTIN_ANALYST_SKILL), (
        f"the built-in agnes-analyst skill no longer pipes through jq — same call as above, "
        f"the other rail is the rendered {SERVER_DEFAULT_TEMPLATE}"
    )
    body = _read(DOCKER_SANDBOX)
    assert re.search(r"apt-get install[^\n]*\bjq\b", body), (
        f"{DOCKER_SANDBOX} must install jq: the workspace CLAUDE.md pipes "
        "`agnes catalog --json` through it and a sandbox can neither install nor "
        "download it at runtime"
    )


def test_the_sandbox_image_carries_slide_rendering_tools():
    """TEAG-26: an agent authors a deck with `python-pptx` (baked in above) but
    has no way to look at what it built — a slide can parse as valid OOXML and
    still render with overlapping text boxes or a stretched image. Same trap as
    matplotlib and jq: under `chat.docker_egress_mode: none` the sandbox has no
    route to apt mirrors once it is running, so this has to be baked into the
    image or the self-review loop can never work.

    Asserted on the install instruction itself, not just anywhere in the file,
    for the same reason as the jq guard above: a comment naming the packages
    would otherwise satisfy a substring check even after the packages were
    dropped from the actual `apt-get install` line.
    """
    body = _read(DOCKER_SANDBOX)
    assert re.search(r"apt-get install[^\n]*\blibreoffice-impress\b", body), (
        f"{DOCKER_SANDBOX} must install libreoffice-impress: it converts an agent's own "
        "`.pptx` to PDF so it can be rendered to PNG for self-review before delivery (TEAG-26)"
    )
    assert re.search(r"apt-get install[^\n]*\bpoppler-utils\b", body), (
        f"{DOCKER_SANDBOX} must install poppler-utils: `pdftoppm` rasterizes the converted "
        "PDF to PNG so the agent can look at its own slides (TEAG-26)"
    )
    assert re.search(r"apt-get install[^\n]*\bfonts-liberation\b", body), (
        f"{DOCKER_SANDBOX} must install fonts-liberation: without it "
        "--no-install-recommends leaves only DejaVu/OpenSymbol, so LibreOffice substitutes "
        "a font for python-pptx's default Calibri theme on every conversion. Substituted "
        "glyphs have different widths, so the preview can wrap or overflow differently than "
        "the delivered deck actually will in Office, defeating the review it exists for "
        "(Devin review on PR #2740)"
    )


def test_the_sandbox_image_carries_document_conversion_tools():
    """TEAG-220: the image installed `libreoffice-impress` for the slide
    self-review loop (TEAG-26) but never `libreoffice-writer`/
    `libreoffice-calc` — so an agent authoring a `.docx`/`.xlsx` has no
    `soffice` component able to convert it and silently skips the same
    visual self-check a `.pptx` gets, even though the packages are cheap
    additions to an image that already carries the LibreOffice apt
    dependencies.

    Asserted on the install instruction itself, same reason as the
    `libreoffice-impress` guard above: a comment naming the packages would
    otherwise satisfy a substring check even after they were dropped from
    the actual `apt-get install` line.
    """
    body = _read(DOCKER_SANDBOX)
    assert re.search(r"apt-get install[^\n]*\blibreoffice-writer\b", body), (
        f"{DOCKER_SANDBOX} must install libreoffice-writer: it converts an agent's own "
        "`.docx` to PDF so it can be rendered to PNG for self-review before delivery (TEAG-220)"
    )
    assert re.search(r"apt-get install[^\n]*\blibreoffice-calc\b", body), (
        f"{DOCKER_SANDBOX} must install libreoffice-calc: it converts an agent's own "
        "`.xlsx` to PDF so it can be rendered to PNG for self-review before delivery (TEAG-220)"
    )


def test_the_workspace_prompt_teaches_the_slide_render_review_workflow():
    """Pre-installing the packages (test above) is necessary but not
    sufficient — an agent that doesn't know `soffice`/`pdftoppm` exist, or
    when to reach for them, never uses them. Pins the bundled fallback file;
    see the sibling below for the server-rendered default."""
    md = _prose(WORKSPACE_CLAUDE_MD)
    assert "soffice --headless" in md, (
        "the workspace prompt must teach the pptx-to-pdf conversion step, or the packages "
        "baked into the sandbox image (TEAG-26) go unused"
    )
    assert "pdftoppm" in md, (
        "the workspace prompt must teach the pdf-to-png step, or the agent has no way to "
        "actually look at its own slides"
    )
    assert "outputs/" in _section(_read(WORKSPACE_CLAUDE_MD), "Slides"), (
        "the Slides section must say review renders are scratch, not delivery — only the "
        "final .pptx belongs in outputs/, same rule as Files you produce"
    )


def test_the_server_rendered_default_teaches_the_slide_render_review_workflow():
    """Same gap as the chart and file-handover rules above: in DEFAULT mode the
    bundled file is immediately overwritten by this render, so a rule that
    lives only in the bundled file never reaches an agent on the common
    path."""
    md = _collapse_ws(_rendered_server_default_claude_md(is_sandbox=True))
    assert "soffice --headless" in md
    assert "pdftoppm" in md


def test_a_laptop_workspace_is_not_taught_the_slide_workflow():
    """The sandbox-only packages (libreoffice-impress, poppler-utils) are not
    on an analyst's own laptop, so the render-review workflow must stay inside
    the `is_sandbox` branch — same shape as the outputs/ handover rule."""
    laptop = _collapse_ws(_rendered_server_default_claude_md(is_sandbox=False))
    assert "soffice" not in laptop, (
        "the slide render-review workflow is sandbox-only — a laptop workspace has neither "
        "libreoffice-impress nor poppler-utils installed"
    )


def test_the_slide_workflow_clears_the_preview_directory_first():
    """Devin review on PR #2740: `pdftoppm` overwrites each page number it
    renders but never deletes one, so reviewing a shorter deck after a longer
    one in the same scratch directory leaves the old deck's trailing slides
    behind — the agent can mistake a stale PNG for current output and edit the
    wrong thing. The fix has to run before the FIRST convert of a session too,
    not just repeats, so it must precede the `soffice` line, not merely follow
    it."""
    for md in (_prose(WORKSPACE_CLAUDE_MD), _collapse_ws(_rendered_server_default_claude_md(is_sandbox=True))):
        assert re.search(r"rm -rf /tmp/slide-preview.*?soffice --headless", md, re.DOTALL), (
            "the Slides section must clear (or recreate) the scratch preview directory "
            "before every soffice conversion, or a shorter re-render can leave stale slide "
            "PNGs from a longer previous deck for the agent to mistakenly review"
        )


def test_the_slide_wording_does_not_drift():
    """Same pairing as the Charts / Files-you-produce drift guards: two
    independent files carry this sandbox prose with no shared source, so pin
    the bundled file equal to the template's `is_sandbox=True` render or an
    edit to one will silently leave the other behind."""
    heading = "Slides"
    bundled = _section(_read(WORKSPACE_CLAUDE_MD), heading)
    server_default = _section(_rendered_server_default_claude_md(is_sandbox=True), heading)
    assert bundled == server_default, (
        f"the sandbox-facing {heading!r} wording differs between {WORKSPACE_CLAUDE_MD} and "
        f"{SERVER_DEFAULT_TEMPLATE}'s is_sandbox=True branch — keep them identical or this "
        "guard will always fail"
    )


def test_the_contract_label_matches_what_the_docs_tell_operators_to_expect():
    """The operator note in docs/cloud-chat.md tells the reader to rebuild the
    sandbox image after upgrading Agnes and confirm the new contract with
    `docker inspect … agnes.chat-sandbox.contract`. That check is worthless if
    the label never moves: this PR added `matplotlib` to the image's pip
    install block (a real contract change — a pre-upgrade image cannot draw a
    chart) without bumping `LABEL agnes.chat-sandbox.contract`, so a stale and
    a current image reported the identical value — exactly the case the
    paragraph exists to catch. Pins the two sides of that check to each other
    so they can't drift apart silently again."""
    label = re.search(r'LABEL agnes\.chat-sandbox\.contract="(\d+)"', _read(DOCKER_SANDBOX))
    assert label, "the contract LABEL moved — re-point this guard"
    doc = re.search(r"confirm the contract label reads `(\d+)`", _read(CLOUD_CHAT_DOC))
    assert doc, "docs/cloud-chat.md no longer states the expected contract label value"
    assert label.group(1) == doc.group(1), (
        f"Dockerfile LABEL is {label.group(1)!r} but the docs tell the operator to expect "
        f"{doc.group(1)!r} — bump whichever one is stale"
    )


def _dangerous_tags() -> set[str]:
    block = re.search(r"_DANGEROUS_TAGS = new Set\(\[(.*?)\]\)", _read(MARKDOWN_SAFE_JS), re.DOTALL)
    assert block, "_DANGEROUS_TAGS moved — re-point this guard"
    return set(re.findall(r'"([a-z]+)"', block.group(1)))


def test_the_sanitizer_keeps_the_chart_channel_open():
    """`svg` in `_DANGEROUS_TAGS` would close the only route a chart has to the
    user — silently, since the answer would still 'render'."""
    tags = _dangerous_tags()
    assert "svg" not in tags, "blocking <svg> removes the only chart channel — see this test's docstring"
    # The blocklist is still doing its job; this is not an argument for a laxer one.
    assert {"script", "iframe", "style", "object"} <= tags
    # …and the attribute pass is what makes an <svg> from an untrusted turn safe.
    assert 'name.startsWith("on")' in _read(MARKDOWN_SAFE_JS), "inline handlers must still be stripped"


def test_smil_and_foreignobject_stay_blocked():
    """Admitting `<svg>` while stripping `on*` handlers and unsafe URL schemes
    is not sufficient on its own, because SMIL defers both checks to runtime:
    they inspect the attributes an element HAS, and SMIL sets one it does not.

    Measured against this sanitizer before these five names were added, all
    three of these survived it completely intact — element, `attributeName`
    and payload:

        <a href="#x"><animate attributeName="href" values="javascript:…"></a>
        <a><animate attributeName="xlink:href" to="javascript:…"></a>
        <set attributeName="onload" to="…">

    The scheme allowlist never sees the first two (`values`/`to` are not
    URL-bearing attribute *names*) and the `on*` strip never sees the third
    (there the handler name is an attribute *value*). `foreignObject` is
    HTML-in-SVG and the usual container in these chains.

    The threat model is NOT the chart author. A co-presence peer's message
    renders through the same `renderMarkdownSafe`, and no prompt rule binds
    them — which is also why "matplotlib never emits SMIL" is not a defence.
    It is, however, why this costs nothing: measured on real matplotlib
    output, a figure contains zero SMIL elements and no foreignObject.
    """
    tags = _dangerous_tags()
    missing = {"animate", "animatetransform", "animatemotion", "set", "foreignobject"} - tags
    assert not missing, (
        f"{sorted(missing)} dropped from _DANGEROUS_TAGS — a chat message can set an "
        "href or an event handler at runtime, which the attribute pass cannot see"
    )


def test_a_chart_svg_is_contained_by_the_bubble():
    """matplotlib stamps an absolute pt width on the root element; unconstrained
    it takes the page's horizontal scroll with it."""
    css = _read(CHAT_CSS)
    assert ".msg-body > svg" in css
    assert ".msg-body > p > svg" in css, "a one-line SVG comes through wrapped in <p>"


def test_the_thread_title_reserves_room_for_the_header_action():
    """Measured on the rendered page: without this cap a title long enough to
    fill the row keeps its full width and the action is painted over its last
    ~109px, hiding the ellipsis. The title is the header's only flexible item
    and the action's `margin-left:auto` consumes the free space before flex
    shrinking runs, so neither `min-width:0` nor dropping the auto margin fixes
    it — see the rationale in chat.css."""
    css = _read(CHAT_CSS)
    assert "max-width: calc(100% - 130px)" in css, (
        "the thread title's reserve for .cloud-chat-thread-action is gone — a long title "
        "will render its ellipsis underneath the button"
    )


def test_copy_transcript_is_wired():
    """The answer to 'can I report this session?' — sessions are owner-only, so
    the clipboard is the only way a conversation leaves Agnes."""
    assert 'id="chat-copy-transcript"' in _read(CHAT_HTML)
    chat = _read(CHAT_JS)
    assert "wireCopyTranscript()" in chat, "the button must be wired at boot, not just declared"
    assert "/api/chat/sessions/${encodeURIComponent(chatId)}/messages" in chat
    assert "tool: ${call.label}" in chat, "tool calls are the provenance — a transcript without them is undiagnosable"


def test_the_clipboard_write_is_issued_synchronously_from_the_click():
    """`navigator.clipboard.writeText`/`.write` need an unbroken chain of
    synchronous calls back to the user gesture on WebKit; an `await` before
    the call — such as `await fetchTranscriptMarkdown(...)`, a real network
    round-trip — drops that transient activation, and the button reports
    "Couldn't copy to clipboard" even though the fetch and the write would
    both have succeeded. A promise-based `ClipboardItem` is the fix: the
    *value* can resolve after the fetch, but `navigator.clipboard.write(...)`
    itself must be *called* with nothing awaited first."""
    chat = _read(CHAT_JS)
    fn = re.search(r"function wireCopyTranscript\(\) \{.*?\n\}\n", chat, re.DOTALL)
    assert fn, "wireCopyTranscript moved — re-point this guard"
    body = fn.group(0)
    assert "ClipboardItem" in body, "the standards-track fix (a promise-based ClipboardItem) is gone"
    before_write, _, after = body.partition("await navigator.clipboard.write(")
    assert after, "navigator.clipboard.write(...) call not found in wireCopyTranscript"
    assert "const md = fetchTranscriptMarkdown(chatId, title);" in before_write, (
        "the transcript fetch must be a promise handed to ClipboardItem, not awaited first"
    )
    assert "await fetchTranscriptMarkdown" not in before_write, (
        "an `await` before the clipboard write drops the click's user-activation on WebKit"
    )


# ── 2. Executable ───────────────────────────────────────────────────────────


def _node() -> str:
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available — the rendering-path tests need a runtime")
    return node


def test_marked_passes_a_matplotlib_shaped_svg_through_intact():
    """Half one of 'inline SVG renders': the markdown parser must not mangle a
    multi-line figure. Shaped like real matplotlib output — pt dimensions, a
    <defs><style> block, <g>/<path>/<text> — because a single-line <svg> would
    take a different path through marked (inline, wrapped in <p>)."""
    node = _node()
    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" width="460pt" height="200pt" viewBox="0 0 460 200">\n'
        " <defs>\n"
        '  <style type="text/css">*{stroke-linecap:butt;}</style>\n'
        " </defs>\n"
        ' <g id="figure_1">\n'
        '  <path d="M 10 10 L 50 90" style="stroke:#1f77b4;"/>\n'
        '  <text x="20" y="30">Q1</text>\n'
        " </g>\n"
        "</svg>"
    )
    md = f"Headcount over time:\n\n{svg}\n\nSources: hr_headcount\n"
    script = (
        f"const m = require({json.dumps(str(MARKED_JS.resolve()))});\n"
        "const parse = m.parse || m.marked.parse;\n"
        f"process.stdout.write(parse({json.dumps(md)}));\n"
    )
    out = subprocess.run([node, "-e", script], capture_output=True, text=True)
    assert out.returncode == 0, f"node failed:\n{out.stderr}"
    html = out.stdout
    assert '<text x="20" y="30">Q1</text>' in html, "the figure body was mangled"
    assert '<path d="M 10 10 L 50 90"' in html
    # Top-level block, not swallowed into a paragraph — which is why the CSS
    # containment rule above targets `.msg-body > svg`.
    assert "<p><svg" not in html


def test_the_scheme_allowlist_rejects_a_data_uri_image():
    """Half two: the obvious alternative (`![](data:image/png;base64,…)`) is
    stripped to a broken image, which is why the prompt rule forbids it. Runs
    the real regex out of markdown_safe.js, not a copy of it."""
    node = _node()
    decl = re.search(r"const _SAFE_URL_SCHEME_RE = .*?;", _read(MARKDOWN_SAFE_JS))
    assert decl, "_SAFE_URL_SCHEME_RE moved — re-point this guard"
    cases = [
        "data:image/png;base64,AAA",
        "https://example.com/chart.png",
        "/static/img/chart.png",
        "javascript:alert(1)",
    ]
    script = (
        decl.group(0)
        + "\n"
        + f"process.stdout.write(JSON.stringify({json.dumps(cases)}.map(v => _SAFE_URL_SCHEME_RE.test(v))));\n"
    )
    out = subprocess.run([node, "-e", script], capture_output=True, text=True)
    assert out.returncode == 0, f"node failed:\n{out.stderr}"
    data_ok, https_ok, relative_ok, js_ok = json.loads(out.stdout)
    assert data_ok is False, "a data: image would render — the prompt rule could be relaxed"
    assert js_ok is False, "javascript: must stay refused"
    assert https_ok is True and relative_ok is True, "ordinary image sources must still work"


# A hand-written chart the way a live answer carried it: fenced as ```svg, so
# the reader saw its markup instead of the chart. The asterisks matter — as a
# markdown paragraph, "zář*" … "* září" would turn into emphasis.
_FENCED_CHART = (
    '<svg viewBox="0 0 960 300" width="960" height="300" xmlns="http://www.w3.org/2000/svg">\n'
    '<text x="20" y="24" font-weight="bold">Revenue per open day</text>\n'
    '<polyline points="70,179 172,106 275,104" fill="none" stroke="#8a5a2b"/>\n'
    '<text x="890" y="260">zář*</text>\n'
    '<text x="60" y="285" fill="#777">* září jen do 26. 9.</text>\n'
    "</svg>"
)


def _svg_fence_helpers() -> str:
    block = re.search(r"// ── svg fence helpers ──.*?// ── end svg fence helpers ──", _read(CHAT_JS), re.DOTALL)
    assert block, "the svg fence helper block moved — re-point this guard"
    return block.group(0)


def _render_answer(md: str, *, answer: bool = True) -> str:
    """Parse ``md`` the way ``renderAnswerMarkdown`` hands it to marked (or,
    with ``answer=False``, the way every other ``renderMarkdownSafe`` caller
    does), running the shipped helper block — not a copy of it."""
    node = _node()
    opts = "answerParseOptions()" if answer else "undefined"
    script = (
        f"const marked = require({json.dumps(str(MARKED_JS.resolve()))});\n"
        + _svg_fence_helpers()
        + f"\nprocess.stdout.write(marked.parse({json.dumps(md)}, {opts}));\n"
    )
    # A bounded run: a helper that backtracks on hostile input fails the test
    # instead of hanging the suite.
    out = subprocess.run([node, "-e", script], capture_output=True, text=True, check=False, timeout=20)
    assert out.returncode == 0, f"node failed:\n{out.stderr}"
    return out.stdout


def test_a_fenced_svg_chart_renders_as_the_chart():
    """The chart channel is raw inline ``<svg>``, but a model that wrote the SVG
    by hand reads it as code and fences it. The fence must not cost the reader
    the chart: the document comes out verbatim, top-level (which is what the
    ``.msg-body > svg`` containment rule targets), and the rest of the answer
    still renders as markdown."""
    html = _render_answer(f"```svg\n{_FENCED_CHART}\n```\n\n## Závěr\n\nSíť roste.\n")
    assert "<pre>" not in html and "language-svg" not in html, "the chart still renders as a code block"
    assert html.startswith('<svg viewBox="0 0 960 300"'), "the chart must be a top-level block"
    assert '<text x="60" y="285" fill="#777">* září jen do 26. 9.</text>' in html, (
        "the chart's text must come through untouched — no markdown emphasis inside it"
    )
    assert "<h2>Závěr</h2>" in html, "the answer after the chart must still render"


@pytest.mark.parametrize("close", ["</svg >", "</svg\n>", "</SVG>"])
def test_any_valid_spelling_of_the_root_end_tag_renders(close):
    """XML allows whitespace between an end tag's name and its ``>``, and the
    HTML parser that finally reads the chart ignores case — a hand-written
    chart ending in any of these is still one complete document."""
    html = _render_answer(f'```svg\n<svg viewBox="0 0 10 10"><circle r="5"/>{close}\n```\n')
    assert html.startswith('<svg viewBox="0 0 10 10">'), f"expected the chart, got:\n{html}"


@pytest.mark.parametrize(
    "inner",
    [
        pytest.param("<!-- example: </svg > -->", id="in-a-comment"),
        pytest.param("<text><![CDATA[a </svg> b]]></text>", id="in-cdata"),
        pytest.param("<?label <!-- </svg> ?>", id="in-a-processing-instruction"),
    ],
)
def test_an_end_tag_inside_a_comment_or_cdata_does_not_close_the_root(inner):
    """A literal ``</svg>`` inside a comment, a CDATA section or a processing
    instruction closes nothing — to the HTML parser that reads the chart, a
    ``<?…`` runs to its first ``>``, which here is the one ending ``</svg>``
    itself. The root's own end tag is the first one OUTSIDE them."""
    html = _render_answer(f'```svg\n<svg viewBox="0 0 10 10">{inner}<circle r="5"/></svg>\n```\n')
    assert html.startswith('<svg viewBox="0 0 10 10">'), f"expected the chart, got:\n{html}"


def test_a_label_whose_lowercase_is_longer_still_renders():
    """``"İ".toLowerCase()`` is two code units, so offsets found in a
    lowercased copy of the fence stop pointing into the fence itself — an
    Istanbul label must not turn the chart back into code."""
    html = _render_answer('```svg\n<!-- İ -->\n<svg viewBox="0 0 10 10"><text>İstanbul</text></svg>\n```\n')
    assert html.startswith('<svg viewBox="0 0 10 10"><text>İstanbul</text></svg>'), html


def test_a_matplotlib_file_fenced_as_xml_renders_without_its_prolog():
    """matplotlib's file opens with an XML prolog, a doctype and a comment —
    which is what makes a model fence it as ``xml``. Only the ``<svg>`` goes
    into the page."""
    svg_file = (
        '<?xml version="1.0" encoding="utf-8" standalone="no"?>\n'
        '<!DOCTYPE svg PUBLIC "-//W3C//DTD SVG 1.1//EN"\n'
        '  "http://www.w3.org/Graphics/SVG/1.1/DTD/svg11.dtd">\n'
        "<!-- Created with matplotlib -->\n"
        '<svg xmlns="http://www.w3.org/2000/svg" width="460pt" height="200pt" viewBox="0 0 460 200">\n'
        ' <g id="figure_1"><text x="20" y="30">Q1</text></g>\n'
        "</svg>\n"
    )
    html = _render_answer(f"```xml\n{svg_file}```\n")
    assert "<pre>" not in html
    assert html.startswith('<svg xmlns="http://www.w3.org/2000/svg"'), "the prolog must not reach the page"
    assert '<text x="20" y="30">Q1</text>' in html


@pytest.mark.parametrize(
    "fence",
    [
        pytest.param("```python\nprint('<svg></svg>')\n```\n", id="another-language"),
        pytest.param('```svg\n<svg viewBox="0 0 10 10">\n<text>half</text>\n', id="still-streaming"),
        pytest.param('```svg\n<svg viewBox="0 0 10 10"></svg>\nand a note\n```\n', id="prose-after-the-document"),
        pytest.param('```html\n<div><svg viewBox="0 0 10 10"></svg></div>\n```\n', id="markup-around-it"),
        pytest.param(
            '```svg\n<svg viewBox="0 0 10 10"></svg>\nExplanation\n<svg viewBox="0 0 10 10"></svg>\n```\n',
            id="two-documents-with-prose-between",
        ),
        pytest.param(
            '```svg\n<svg viewBox="0 0 10 10"></svg><svg viewBox="0 0 10 10"></svg>\n```\n',
            id="two-documents-back-to-back",
        ),
        pytest.param('```svg\n<!-- a note\n<svg viewBox="0 0 10 10"></svg>\n```\n', id="unterminated-comment"),
        # The HTML parser, not an XML one, reads the chart — each of these ends
        # the root early there, so the fence is not one document to it.
        pytest.param(
            '```svg\n<svg viewBox="0 0 10 10"><?pi a > </svg> ?><circle r="5"/></svg>\n```\n',
            id="pi-ended-by-its-first-bracket",
        ),
        pytest.param(
            '```svg\n<svg viewBox="0 0 10 10"><!-- a --!> </svg> <circle r="5"/> --></svg>\n```\n',
            id="comment-ended-by-bang-bracket",
        ),
        pytest.param(
            '```svg\n<svg viewBox="0 0 10 10"><!--></svg><circle r="5"/><!-- --></svg>\n```\n',
            id="abruptly-closed-comment",
        ),
        pytest.param(
            '```svg\n<svg viewBox="0 0 10 10"></svg x><circle r="5"/></svg>\n```\n',
            id="end-tag-with-junk-attribute",
        ),
        pytest.param('```svg\n<svg-chart viewBox="0 0 10 10"></svg>\n```\n', id="root-is-another-element"),
        # Only the XML spelling of the root's end tag ends a chart. HTML would
        # tokenize a quoted attribute here, but a chart never needs one, and
        # declining it keeps every mistake on the "shows as code" side.
        pytest.param(
            '```svg\n<svg viewBox="0 0 10 10"><circle r="5"/></svg x=">">\n```\n', id="end-tag-quoted-bracket"
        ),
        pytest.param('```svg\n<svg viewBox="0 0 10 10"><circle r="5"/></svg x=">\n```\n', id="end-tag-open-quote"),
    ],
)
def test_a_fence_that_is_not_one_svg_document_stays_code(fence):
    """Only a body that IS one SVG document renders. A half-streamed one stays
    code until its ``</svg>`` arrives; anything else is code the author meant
    to show."""
    html = _render_answer(fence)
    assert html.startswith("<pre><code"), f"expected a code block, got:\n{html}"


def test_a_run_of_comments_before_no_svg_is_rejected_in_linear_time():
    """An answer streams through this check on every render tick, so it must
    stay linear on hostile input. The first version was a regex whose repeated
    lazy comment group backtracked across every way of splitting a comment
    run: measured, 22 comments took 17 ms and each two more roughly tripled
    it, so this 60-comment fence would have frozen the tab for hours."""
    html = _render_answer("```svg\n" + "<!-- a -->" * 60 + "x\n```\n")
    assert html.startswith("<pre><code"), "comments with no document after them are code"


def test_many_unfinished_end_tags_are_rejected_in_linear_time():
    """Each unfinished ``</svg `` used to cost a scan to the end of the fence
    (``[^>]*`` looking for a ``>`` that never comes), and the stream re-runs
    the check on every tick. The first unfinished end tag now ends the scan.
    Sized so the quadratic version blows the subprocess timeout (measured:
    5.5 s at a quarter of this) while the linear one takes milliseconds."""
    node = _node()
    # Built inside node: at 1.2 MB the markdown would not fit on an argv.
    script = (
        f"const marked = require({json.dumps(str(MARKED_JS.resolve()))});\n"
        + _svg_fence_helpers()
        + '\nconst md = "```svg\\n<svg>" + "</svg ".repeat(200000) + "\\n```\\n";'
        + "\nprocess.stdout.write(marked.parse(md, answerParseOptions()).slice(0, 40));\n"
    )
    out = subprocess.run([node, "-"], input=script, capture_output=True, text=True, check=False, timeout=20)
    assert out.returncode == 0, f"node failed:\n{out.stderr}"
    assert out.stdout.startswith("<pre><code"), "an end tag with no closing bracket is not a document yet"


def test_only_answers_render_svg_fences():
    """Plans, tool results and quotes go through ``renderMarkdownSafe`` with no
    parse options, and keep showing a fence as code — the chart rule is about
    what an answer means, not a global change to marked."""
    html = _render_answer(f"```svg\n{_FENCED_CHART}\n```\n", answer=False)
    assert 'class="language-svg"' in html
    chat = _read(CHAT_JS)
    assert "marked.use(" not in chat and "marked.setOptions(" not in chat, (
        "the svg fence renderer must be per call — a global one reaches every renderMarkdownSafe caller"
    )


def test_a_fenced_chart_goes_through_the_same_sanitizer_as_an_unfenced_one():
    """The document leaves marked as raw markup, so the answer's parse options
    must reach the ONE shared renderer, which parses into its inert template
    BEFORE the sanitizer walks it — a fenced chart gets no trust an unfenced
    one does not have. The executable half (an `onload` the options emit is
    stripped) lives in tests/test_markdown_safe_shared.py."""
    chat = _read(CHAT_JS)
    fn = re.search(r"function renderMarkdownSafe\(text, parseOptions\) \{.*?\n\}\n", chat, re.DOTALL)
    assert fn, "renderMarkdownSafe no longer takes parse options — re-point this guard"
    assert "return window.AgnesMarkdown.render(text, _markdownDecorator(), parseOptions);" in fn.group(0), (
        "the answer's parse options must reach the shared sanitizing renderer"
    )
    shared = _read(MARKDOWN_SAFE_JS)
    parse_at = shared.find('tpl.innerHTML = window.marked.parse(text || "", parseOptions);')
    sanitize_at = shared.find("_sanitizeFragment(tpl.content);")
    assert 0 <= parse_at < sanitize_at, "what the parse options emit must be sanitized after marked emits it"
    answer = re.search(r"function renderAnswerMarkdown\(content\) \{.*?\n\}\n", chat, re.DOTALL)
    assert answer and "answerParseOptions()" in answer.group(0), "answers must render svg fences"


def test_a_tool_call_row_with_no_tool_name_is_skipped_not_rendered_as_undefined():
    """The only `tool_calls` a persisted message ever actually carries on the
    live agent path are manager.py's cancelled/interrupted markers
    (`{"cancelled": true}`, `{"interrupted": true, "reason": …}`) — real tool
    calls are never re-attached to the stored assistant message. Before
    `formatToolCall()` existed, both the transcript export and the live
    renderer built `tool: ${tc.tool}` unconditionally: `tc.tool` is
    `undefined` for a marker, and `JSON.stringify(undefined, …)` is also
    `undefined`, so the row rendered as the literal text "tool: undefined"
    with an empty ```json``` fence. Runs the real function out of chat.js."""
    node = _node()
    chat = _read(CHAT_JS)
    decl = re.search(r"function formatToolCall\(tc\) \{.*?\n\}\n", chat, re.DOTALL)
    assert decl, "formatToolCall moved — re-point this guard"
    # formatToolCall now routes the label through _toolLabel (human labels,
    # tests/test_chat_tool_rendering_ui.py) — ship its registry block too so
    # the shipped function runs unmodified.
    labels = chat[chat.index("const _TOOL_LABELS") : chat.index("function renderApprovalRequest")]
    cases = [
        {"tool": "agnes_query", "args": {"sql": "SELECT 1"}},
        {"cancelled": True},
        {"interrupted": True, "reason": "kicked"},
        {},
    ]
    script = (
        labels
        + "\n"
        + decl.group(0)
        + "\n"
        + f"process.stdout.write(JSON.stringify({json.dumps(cases)}.map(formatToolCall)));\n"
    )
    out = subprocess.run([node, "-e", script], capture_output=True, text=True)
    assert out.returncode == 0, f"node failed:\n{out.stderr}"
    real_call, cancelled, interrupted, empty = json.loads(out.stdout)
    assert real_call == {
        "label": "Agnes query",
        "tool": "agnes_query",
        "argsJson": json.dumps({"sql": "SELECT 1"}, indent=2),
    }, "a real tool call carries its humanized label AND the raw id (the export has no tooltip)"
    assert cancelled is None, "a cancelled marker has no `tool` name and must be skipped, not stringified"
    assert interrupted is None, "an interrupted marker has no `tool` name and must be skipped, not stringified"
    assert empty is None


def _wire_copy_transcript_source() -> str:
    chat = _read(CHAT_JS)
    fn = re.search(r"function wireCopyTranscript\(\) \{.*?\n\}\n", chat, re.DOTALL)
    assert fn, "wireCopyTranscript moved — re-point this guard"
    return fn.group(0)


def _run_clipboard_scenarios(scenarios: dict) -> dict:
    """Drive the real ``wireCopyTranscript`` (extracted verbatim from
    chat.js) through a simulated click for each named scenario, with
    ``fetchTranscriptMarkdown``/``copyTextToClipboard``/``showToast``/``$``
    stubbed so the test controls exactly which step fails. Returns
    ``{scenario_name: {toasts, copyTextToClipboard_calls, unhandled_rejections}}``.
    """
    node = _node()
    harness = f"""
"use strict";
let unhandledCount = 0;
process.on("unhandledRejection", () => {{ unhandledCount++; }});

async function runScenario(opts) {{
  const calls = {{ copyTextToClipboard: [], showToast: [] }};
  let currentChatId = "chat-1";

  async function fetchTranscriptMarkdown(chatId) {{
    if (opts.fetchFails) throw new Error("network down");
    return "# transcript";
  }}
  async function copyTextToClipboard(text) {{
    calls.copyTextToClipboard.push(text);
    return opts.fallbackSucceeds !== false;
  }}
  function showToast(text, kind) {{
    calls.showToast.push({{ text, kind }});
  }}

  const _btn = {{
    disabled: false,
    addEventListener(evt, fn) {{
      if (evt === "click") this._handler = fn;
    }},
  }};
  function $(id) {{
    return id === "chat-copy-transcript" ? _btn : null;
  }}

  class FakeClipboardItem {{
    constructor(data) {{
      // Some implementations refuse a promise-valued entry synchronously —
      // the constructor throws before ever consuming `data`.
      if (opts.ctorThrows) throw new Error("refuses a promise-valued entry");
      this._data = data;
    }}
  }}
  async function fakeWrite(items) {{
    if (opts.writeDeniedEarly) {{
      const e = new Error("Write permission denied.");
      e.name = "NotAllowedError";
      throw e;
    }}
    // Spec behaviour: write() rejects if any item's data promise rejects.
    for (const item of items) {{
      for (const type of Object.keys(item._data)) {{
        await item._data[type];
      }}
    }}
  }}

  // Node 21+ predefines a read-only global `navigator` (and some versions a
  // `window`) — plain assignment throws "has only a getter"; redefine
  // instead so each scenario gets a fresh, writable stand-in.
  Object.defineProperty(global, "window", {{
    configurable: true,
    value: {{
      isSecureContext: true,
      ClipboardItem: opts.hasClipboardItem !== false ? FakeClipboardItem : undefined,
    }},
  }});
  global.ClipboardItem = global.window.ClipboardItem;
  Object.defineProperty(global, "navigator", {{
    configurable: true,
    value: {{ clipboard: {{ write: fakeWrite }} }},
  }});

{_wire_copy_transcript_source()}

  wireCopyTranscript();
  await _btn._handler();
  // Let any orphaned promise settle so a real unhandled rejection has a
  // chance to fire before we check the counter.
  await new Promise((resolve) => setTimeout(resolve, 20));

  return calls;
}}

(async () => {{
  const scenarios = {json.dumps(scenarios)};
  const results = {{}};
  for (const name of Object.keys(scenarios)) {{
    const before = unhandledCount;
    results[name] = await runScenario(scenarios[name]);
    results[name].unhandledRejections = unhandledCount - before;
  }}
  process.stdout.write(JSON.stringify(results));
}})().catch((err) => {{
  console.error("harness error:", err);
  process.exitCode = 1;
}});
"""
    out = subprocess.run([node, "-e", harness], capture_output=True, text=True)
    assert out.returncode == 0, f"node failed:\n{out.stderr}"
    return json.loads(out.stdout)


def test_a_rejected_clipboard_write_falls_back_and_the_toast_names_which_step_failed():
    """Before this fix, any rejection inside the `ClipboardItem` branch — a
    `NotAllowedError` from the permission gate, or an implementation that
    refuses a promise-valued entry — escaped straight to the outer `catch`,
    which unconditionally showed "Couldn't read this conversation" even
    though the transcript fetch had succeeded and the `copyTextToClipboard`
    fallback (which itself degrades to `execCommand`) was never tried."""
    results = _run_clipboard_scenarios(
        {
            # Write is denied (fetch succeeds, fallback works) — must retry
            # via copyTextToClipboard with the already-resolved markdown and
            # report success, not "couldn't read".
            "write_denied_fallback_succeeds": {
                "hasClipboardItem": True,
                "writeDeniedEarly": True,
                "fetchFails": False,
                "fallbackSucceeds": True,
            },
            # Write is denied AND the fallback itself fails — still a write
            # failure, not a fetch failure, so the toast must say so.
            "write_denied_fallback_fails": {
                "hasClipboardItem": True,
                "writeDeniedEarly": True,
                "fetchFails": False,
                "fallbackSucceeds": False,
            },
            # The transcript fetch itself fails — nothing to fall back to.
            "fetch_fails": {
                "hasClipboardItem": True,
                "writeDeniedEarly": False,
                "fetchFails": True,
            },
        }
    )

    write_ok = results["write_denied_fallback_succeeds"]
    assert write_ok["copyTextToClipboard"] == ["# transcript"], (
        "a rejected ClipboardItem write must retry via copyTextToClipboard with the "
        "already-resolved markdown, not give up"
    )
    assert write_ok["showToast"][-1] == {"text": "Transcript copied", "kind": "ok"}

    write_fail = results["write_denied_fallback_fails"]
    assert write_fail["copyTextToClipboard"] == ["# transcript"], "the fallback must still be attempted"
    assert write_fail["showToast"][-1]["text"] == "Couldn't copy to clipboard", (
        "a write failure must not be reported as a fetch failure"
    )

    fetch_fail = results["fetch_fails"]
    assert fetch_fail["copyTextToClipboard"] == [], "nothing to copy when the fetch itself failed"
    assert fetch_fail["showToast"][-1]["text"] == "Couldn't read this conversation"

    # The toast text must actually distinguish the two failure modes — this
    # is the bug: both used to say the same (wrong, for a write failure) thing.
    assert write_fail["showToast"][-1]["text"] != fetch_fail["showToast"][-1]["text"]


def test_a_synchronous_clipboard_item_failure_never_leaves_an_unhandled_rejection():
    """`new ClipboardItem({...: md.then(...)})` hands the constructor a
    *derived* promise. If the constructor (or `.write()`) throws
    synchronously before ever consuming that promise, nothing has attached a
    rejection handler to it — if the underlying fetch later fails, that
    orphaned promise becomes an unhandled rejection, independent of whatever
    the click handler's own try/catch reports. The fix must attach a
    no-op handler to it unconditionally."""
    results = _run_clipboard_scenarios(
        {
            # Constructor throws synchronously; the fetch later fails too —
            # the orphaned blob-promise must not surface as an unhandled
            # rejection, and the toast must still name the real cause.
            "ctor_throws_fetch_fails": {
                "hasClipboardItem": True,
                "ctorThrows": True,
                "fetchFails": True,
            },
            # Constructor throws synchronously but the fetch succeeds — must
            # still fall back and report success.
            "ctor_throws_fetch_succeeds": {
                "hasClipboardItem": True,
                "ctorThrows": True,
                "fetchFails": False,
                "fallbackSucceeds": True,
            },
        }
    )

    fails = results["ctor_throws_fetch_fails"]
    assert fails["unhandledRejections"] == 0, (
        "the promise handed to ClipboardItem must never become an unhandled rejection, even "
        "when the constructor throws synchronously and the fetch it wraps later fails"
    )
    assert fails["showToast"][-1]["text"] == "Couldn't read this conversation"

    succeeds = results["ctor_throws_fetch_succeeds"]
    assert succeeds["unhandledRejections"] == 0
    assert succeeds["copyTextToClipboard"] == ["# transcript"], (
        "a synchronous ClipboardItem failure must still fall back once the fetch resolves"
    )
    assert succeeds["showToast"][-1] == {"text": "Transcript copied", "kind": "ok"}


def _fetch_transcript_markdown_source() -> str:
    chat = _read(CHAT_JS)
    fn = re.search(r"async function fetchTranscriptMarkdown\(.*?\n\}\n", chat, re.DOTALL)
    assert fn, "fetchTranscriptMarkdown moved — re-point this guard"
    return fn.group(0)


def test_the_exported_title_survives_a_conversation_switch_mid_export():
    """``wireCopyTranscript`` already snapshots ``chatId`` synchronously at
    click time (see test_the_clipboard_write_is_issued_synchronously_from_
    the_click). The title beside it must be captured at that same instant —
    reading it any later leaves a window, opened by the two real `await`s in
    ``fetchTranscriptMarkdown`` (`fetch(...)` then `res.json()`), during
    which opening another conversation calls `setThreadTitle()` and repaints
    `#chat-thread-title`. Runs the real `wireCopyTranscript` +
    `fetchTranscriptMarkdown` out of chat.js and simulates exactly that race:
    the stubbed `fetch` repaints the title node before resolving, standing in
    for a user switching conversations while the export is in flight."""
    node = _node()
    harness = f"""
"use strict";
const titleNode = {{ textContent: "Old Chat" }};
const _btn = {{
  disabled: false,
  addEventListener(evt, fn) {{ if (evt === "click") this._handler = fn; }},
}};
function $(id) {{
  if (id === "chat-copy-transcript") return _btn;
  if (id === "chat-thread-title") return titleNode;
  return null;
}}
let currentChatId = "chat-old";
const calls = {{ copyTextToClipboard: [] }};
async function copyTextToClipboard(text) {{
  calls.copyTextToClipboard.push(text);
  return true;
}}
function showToast() {{}}

// No ClipboardItem / non-secure context: forces the plain fetch-then-copy
// fallback path, so the title flows straight through fetchTranscriptMarkdown
// with nothing else in between.
Object.defineProperty(global, "window", {{ configurable: true, value: {{ isSecureContext: false }} }});
Object.defineProperty(global, "navigator", {{ configurable: true, value: {{}} }});
Object.defineProperty(global, "fetch", {{
  configurable: true,
  value: async (url) => {{
    // The race: between the click firing (chatId/title captured) and this
    // response arriving, the user opens a different conversation — the real
    // setThreadTitle() repaints #chat-thread-title exactly like this.
    titleNode.textContent = "New Chat";
    return {{ ok: true, json: async () => [] }};
  }},
}});

{_fetch_transcript_markdown_source()}

{_wire_copy_transcript_source()}

(async () => {{
  wireCopyTranscript();
  await _btn._handler();
  process.stdout.write(JSON.stringify({{ md: calls.copyTextToClipboard[0] || null }}));
}})().catch((err) => {{
  console.error("harness error:", err);
  process.exitCode = 1;
}});
"""
    out = subprocess.run([node, "-e", harness], capture_output=True, text=True)
    assert out.returncode == 0, f"node failed:\n{out.stderr}"
    md = json.loads(out.stdout)["md"]
    assert md is not None, "wireCopyTranscript never reached copyTextToClipboard"
    assert md.startswith("# Old Chat\n"), (
        f"exported transcript must keep the title captured at click time, got: {md.splitlines()[0]!r}"
    )
    assert "New Chat" not in md, (
        "the title read mid-flight (after fetch/json awaits) leaked into the export — "
        "capture it synchronously alongside chatId, not off the live DOM inside "
        "fetchTranscriptMarkdown"
    )


# --- The sandbox image's pip block vs. pyproject -----------------------------
#
# The Dockerfile's own comment says "keep in sync with the CLI-relevant entries
# of [project.dependencies]". The half of that which breaks the CLI is the
# UPPER bound: pyproject caps a package (`<`) exactly when a newer major is
# known to break an import, so a sandbox copy of the pin that drops the cap
# (or omits the package and lets a transitive floor-only requirement resolve
# it) re-installs the breakage in every sandbox.


def _split_requirement(req: str) -> tuple[str, str]:
    """``"PyJWT >= 2.13.0"`` → ``("pyjwt", ">=2.13.0")``; markers dropped."""
    m = re.match(r"\s*([A-Za-z0-9][A-Za-z0-9._-]*)\s*(.*)$", req)
    assert m, f"unparseable requirement {req!r}"
    return m.group(1).lower().replace("_", "-"), m.group(2).split(";")[0].replace(" ", "")


def _sandbox_pip_pins() -> dict[str, str]:
    block = re.search(
        r'RUN pip install --no-cache-dir \\\n((?:[ \t]+"[^"]+"(?: \\)?\n)+)',
        _read(DOCKER_SANDBOX),
    )
    assert block, "the sandbox pip install block moved — re-point this guard"
    return dict(_split_requirement(r) for r in re.findall(r'"([^"]+)"', block.group(1)))


def _pyproject_pins() -> dict[str, str]:
    project = tomllib.loads(_read(Path("pyproject.toml")))["project"]
    reqs = list(project["dependencies"])
    for extra in project.get("optional-dependencies", {}).values():
        reqs.extend(extra)
    return dict(_split_requirement(r) for r in reqs)


def test_the_sandbox_image_pins_mcp_exactly_like_pyproject():
    """`agnes mcp` (cli/mcp/server.py) imports `mcp.server.fastmcp`, which the
    2.x SDK removed — that is why pyproject caps `mcp<2`. The sandbox image
    installs `claude-agent-sdk`, whose own requirement on `mcp` is a floor
    only, so an image with no `mcp` pin of its own resolves 2.x and the
    runner's `agnes` stdio MCP server dies at import. Claude Code drops a
    failed server silently: the agent keeps its built-in tools and loses
    every Agnes foundation tool and every Universal-MCP passthrough tool,
    with nothing in the sandbox log (live on a docker-provider instance,
    2026-09-08)."""
    pins = _sandbox_pip_pins()
    assert "mcp" in pins, (
        f"{DOCKER_SANDBOX} must pin mcp itself — claude-agent-sdk's floor-only requirement resolves to 2.x"
    )
    assert pins["mcp"] == _pyproject_pins()["mcp"], (
        f"{DOCKER_SANDBOX} pins mcp{pins['mcp']} but pyproject says mcp{_pyproject_pins()['mcp']} — copy it verbatim"
    )


def test_the_sandbox_image_keeps_every_upper_bound_pyproject_sets():
    """Every package the pip block shares with pyproject that pyproject caps
    must carry the identical specifier in the image — a floor-only copy of a
    capped pin is the mcp hole above, one package over."""
    pyproject = _pyproject_pins()
    for name, spec in _sandbox_pip_pins().items():
        upstream = pyproject.get(name)
        if upstream is None or "<" not in upstream:
            continue
        assert spec == upstream, (
            f"{DOCKER_SANDBOX} pins {name}{spec} but pyproject caps it as {name}{upstream} — copy the specifier verbatim"
        )
