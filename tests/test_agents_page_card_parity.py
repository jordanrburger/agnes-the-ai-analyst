"""The `agents.html` list card, rendered from `card`, matches its recorded
render in `tests/fixtures/agents_page/before.json` — a snapshot of the REAL
`agentCard`/`agentCounts`/`statusPill`/`ownedByHtml` run under node against
the fixed row set in `agent_rows.py`.

The snapshot was first recorded at the card-projection switch-over (commit
`676b375ef`, via `render_fixture.py`) to prove the new card-driven code
reproduced the old render, with the ONE deliberate fix (review Important 1):
a shared **default** agent keeps its owner label. It was RE-RECORDED on
2026-09-24 when the card was redesigned — status pill out of the header, a
meta line under the name, a three-slot icon-and-number footer, Delete behind the row menu — so
from that point it pins the redesigned card, and a6's "Owned by Dana" remains
the case it guards. Re-record deliberately (the `rendered` fixture below is
the recorder). Re-recorded again for the one-line footer: sharing status on the
left, a real Chat / Continue button on the right, the counters moved to a muted
line above the divider and hidden when all zero, never to clear a red run you did not mean.
Re-recorded again when the counters moved back INTO the footer as icon slots,
after the sharing slot, each shown only when non-zero.

This test extracts the CURRENT versions of the same functions (plus
`cardOf`/`metaLineHtml`/`trailingControlHtml`), attaches each row's `card`
via `app.agents_model.build_agent_card` exactly as `_serialize` does, and
renders them the SAME way. Asserting on source text (as
`tests/test_agents_page_governance.py` and
`tests/test_agents_index_ready_vs_draft.py` do for OTHER properties) would
prove the code mentions the right field name, not that a real JS engine
renders the same page — this is the review's Important 3 fix.
"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
TEMPLATE = ROOT / "app" / "web" / "templates" / "agents.html"
BUILDER_SHELL = ROOT / "app" / "web" / "static" / "js" / "components" / "builder_shell.js"
RUN_STATUS = ROOT / "app" / "web" / "static" / "js" / "components" / "run_status.js"
FIXTURE_DIR = ROOT / "tests" / "fixtures" / "agents_page"

sys.path.insert(0, str(FIXTURE_DIR))
from agent_rows import ROWS
from js_extract import extract_function, extract_var

from app.agents_model import build_agent_card
from app.auth_context import CREDENTIAL_SESSION, AuthContext


def _auth(uid: str = "caller1") -> AuthContext:
    return AuthContext(
        user={"id": uid},
        account_id=uid,
        email="caller@example.com",
        credential=CREDENTIAL_SESSION,
        is_admin=False,
        admin_elevated=False,
        features={},
    )


def _rows_with_card() -> list[dict]:
    """`ROWS`, each carrying a `card` exactly as `_serialize` attaches one —
    computed from `mine`/`owner_user_id`/`is_default`/etc. `_ownership`
    keys its ownership check on `mine` (mirroring `_serialize`'s own
    `owner_user_id == uid` derivation), so the caller's uid only needs to
    match rows the fixture marks `mine: True`."""
    out = []
    for row in ROWS:
        uid = "caller1" if row.get("mine") else "someone-else"
        out.append({**row, "card": build_agent_card(row, _auth(uid))})
    return out


@pytest.fixture(scope="module")
def rendered() -> dict:
    template_src = TEMPLATE.read_text(encoding="utf-8")
    builder_shell_src = BUILDER_SHELL.read_text(encoding="utf-8")

    harness = "\n".join(
        [
            "var window = globalThis;",
            RUN_STATUS.read_text(encoding="utf-8"),
            extract_function(builder_shell_src, "esc"),
            extract_var(template_src, "SURFACE_DEFS"),
            extract_var(template_src, "AVA_SVG"),
            # `FACT_ICONS` is rendered by the `ico` macro at template time, so
            # the raw source holds Jinja, not JavaScript; the snapshot records
            # the slots with empty icons and pins everything around them.
            "var FACT_ICONS = { knowledge: '', tools: '', schedules: '', planned: '', sharing: '', lock: '', waiting: '', warning: '', declined: '', chat: '', phone: '' };",
            "var CHAT_ENABLED = true, CAN_CHAT = true;",
            extract_function(template_src, "cardOf"),
            extract_function(template_src, "mayEdit"),
            extract_function(template_src, "isRecipient"),
            extract_function(template_src, "isPaused"),
            extract_function(template_src, "ownerLabel"),
            extract_function(template_src, "viaGroupsText"),
            extract_function(template_src, "viaEveryone"),
            extract_function(template_src, "viaCardText"),
            extract_function(template_src, "sharedMetaHtml"),
            extract_function(template_src, "canChatWith"),
            extract_function(template_src, "callButtonHtml"),
            extract_function(template_src, "plannedSurfaces"),
            extract_function(template_src, "agentCounts"),
            extract_function(template_src, "statusPill"),
            extract_function(template_src, "ownedByHtml"),
            extract_function(template_src, "sharingSummary"),
            extract_function(template_src, "sharingTip"),
            extract_function(template_src, "isSharedOrWaiting"),
            extract_function(template_src, "sharingStatusHtml"),
            extract_function(template_src, "metaLineHtml"),
            extract_function(template_src, "trailingControlHtml"),
            extract_function(template_src, "agentMarkHtml"),
            extract_function(template_src, "agentName"),
            extract_function(template_src, "attentionLineHtml"),
            extract_function(template_src, "withheldCardLine"),
            extract_function(template_src, "agentCard"),
            "",
            "const rows = JSON.parse(require('fs').readFileSync(process.argv[2], 'utf8'));",
            "const out = {};",
            "for (const row of rows) {",
            "  out[row.id] = {",
            "    agentCard: agentCard(row),",
            "    agentCounts: agentCounts(row),",
            "    statusPill: statusPill(row),",
            "    ownedByHtml: ownedByHtml(row),",
            "    readyBand: cardOf(row).status === 'ready' ? 'ready' : 'drafts',",
            "  };",
            "}",
            "process.stdout.write(JSON.stringify(out, null, 2));",
        ]
    )

    # A directory of this process's own, not a fixed name under FIXTURE_DIR:
    # the fixture is module-scoped, so under xdist every worker built and
    # deleted the SAME two files and one worker's node ran against another's
    # `os.remove` ("Cannot find module _after_harness.js").
    with tempfile.TemporaryDirectory(prefix="agents_page_parity_") as tmp:
        tmp_harness = Path(tmp) / "after_harness.js"
        tmp_rows = Path(tmp) / "after_rows.json"
        tmp_harness.write_text(harness, encoding="utf-8")
        tmp_rows.write_text(json.dumps(_rows_with_card()), encoding="utf-8")
        result = subprocess.run(
            ["node", str(tmp_harness), str(tmp_rows)],
            capture_output=True,
            text=True,
            check=True,
        )
    return json.loads(result.stdout)


@pytest.fixture(scope="module")
def before() -> dict:
    with open(FIXTURE_DIR / "before.json", encoding="utf-8") as f:
        return json.load(f)


@pytest.mark.parametrize("row_id", [r["id"] for r in ROWS])
def test_the_switched_functions_render_the_same_html_as_before_the_card(rendered, before, row_id):
    """Every row renders IDENTICALLY to the recorded capture — including a6,
    the shared-default-agent regression case (Important 1): a shared agent
    that happens to be its owner's default reads "Owned by Dana", never
    "Default agent"."""
    row = next(r for r in ROWS if r["id"] == row_id)
    if row.get("mine") is False:
        # A row shared INTO the caller renders its own recipient card since
        # TEAG-292 PR 2 (tests/test_agents_recipient_ui.py pins that). The
        # helpers it still shares with the owner's card must not drift.
        for key in ("agentCounts", "statusPill", "ownedByHtml", "readyBand"):
            assert rendered[row_id][key] == before[row_id][key]
        return
    assert rendered[row_id] == before[row_id]


def test_the_shared_default_agent_case_is_exercised_and_says_owned_by_dana(before):
    """Guard the guard: if `agent_rows.py` ever drops the a6 scenario, the
    parametrized test above would silently stop covering Important 1."""
    assert before["a6"]["ownedByHtml"] == (
        '<span class="ag-card-metaitem" title="Shared with you — only the owner can edit or delete it">'
        "Owned by Dana</span>"
    )
    assert "Owned by Dana" in before["a6"]["agentCard"]
    # a6's NAME is legitimately "Default" (`<h3>Default</h3>`) — it's the
    # trailing "Every chat is attributed to this agent" locked tag that must
    # be ABSENT for a row that isn't the caller's own.
    assert "Every chat is attributed to this agent" not in before["a6"]["agentCard"]
