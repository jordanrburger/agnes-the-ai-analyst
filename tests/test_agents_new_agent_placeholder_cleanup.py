"""`+ New agent` mints a placeholder row server-side (the builder conversation
and preview address the agent by id). "← All agents" deletes it again, but a
rail click, a reload or a closed tab left it behind as an "Untitled" draft —
a browse QA walk of a live instance found two in /admin/agents. And a failed
create only reached the console.

Markup-level contracts on ``agents.html``'s inline script, as the page's other
suites assume.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from datetime import UTC, datetime
from pathlib import Path

import pytest

TEMPLATE = Path(__file__).resolve().parents[1] / "app" / "web" / "templates" / "agents.html"


@pytest.fixture(scope="module")
def markup() -> str:
    return TEMPLATE.read_text(encoding="utf-8")


def _listener(markup: str, event: str) -> str:
    m = re.search(rf"window\.addEventListener\('{event}', function \([^)]*\) \{{(.*?)\n  \}}\);", markup, re.DOTALL)
    assert m, f"no {event} listener"
    return m.group(1)


def test_leaving_the_page_discards_an_unsaved_placeholder(markup):
    body = _listener(markup, "pagehide")
    assert "isNewAgent" in body, "only a never-saved placeholder may be discarded on leave"
    assert "|| saving) return;" in body, "a DELETE must never race a save in flight"
    assert "method: 'DELETE'" in body
    assert "keepalive: true" in body, "without keepalive the DELETE dies with the page"
    assert "'/api/v1/agents/' + encodeURIComponent(id)" in body


def test_bfcache_restore_does_not_show_a_deleted_placeholder(markup):
    body = _listener(markup, "pageshow")
    assert "e.persisted" in body
    assert "closeBuilder(" in body
    # Only a delete the server confirmed removes the agent from the page.
    assert "if (!confirmed) return;" in body
    assert body.index("if (!confirmed) return;") < body.index("closeBuilder(")


def test_create_failure_names_the_server_reason_and_stays_on_screen(markup):
    fn = re.search(r"function createAgent\(btn, templateId\) \{(.*?)\n  \}\n", markup, re.DOTALL)
    assert fn
    body = fn.group(1)
    assert "body.detail" in body, "the toast must carry the server's detail, not only the status"
    toast = body.split("console.error('agents: create failed'", 1)[1]
    assert "timeout: 0" in toast.split("renderList()", 1)[0]


def _function_source(markup: str, name: str) -> str:
    m = re.search(rf"  function {name}\(.*?\n  \}}\n", markup, re.DOTALL)
    assert m, f"no function {name}"
    return m.group(0)


def _orphaned(markup: str, rows: list[dict], started_at: int, server_now: int, client_now: int) -> list[str]:
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    constants = "\n".join(
        re.search(rf"  var {name} = [^;]+;", markup).group(0)
        for name in ("CREATE_ORPHAN_WINDOW_MS", "CLOCK_TOLERANCE_MS")
    )
    script = (
        constants
        + _function_source(markup, "parseServerTime")
        + _function_source(markup, "orphanedDrafts")
        + f"const rows = {json.dumps(rows)};"
        + f"const found = orphanedDrafts(rows, {{ startedAt: {started_at} }}, {server_now}, {client_now});"
        + "console.log(JSON.stringify(found.map(function (a) { return a.id; })));"
    )
    out = subprocess.run([node, "-e", script], capture_output=True, text=True, check=False)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def _row(agent_id: str, created_at: str, **overrides) -> dict:
    row = {
        "id": agent_id,
        "mine": True,
        "status": "draft",
        "name": "Untitled",
        "created_at": created_at,
        "updated_at": created_at,
    }
    row.update(overrides)
    return row


SERVER_NOW = int(datetime(2026, 10, 1, 12, 0, 5, tzinfo=UTC).timestamp() * 1000)
CLIENT_NOW = 5_000_000
CLICKED_AT = CLIENT_NOW - 5_000
CREATED_AT = "2026-10-01 12:00:00.250000+00:00"


def test_a_create_cut_off_by_a_reload_is_discarded_on_the_next_load(markup):
    found = _orphaned(markup, [_row("orphan", CREATED_AT)], CLICKED_AT, SERVER_NOW, CLIENT_NOW)
    assert found == ["orphan"]


def test_a_naive_server_timestamp_is_read_as_utc(markup):
    found = _orphaned(markup, [_row("orphan", "2026-10-01 12:00:00.250000")], CLICKED_AT, SERVER_NOW, CLIENT_NOW)
    assert found == ["orphan"]


@pytest.mark.parametrize(
    "overrides",
    [
        {"name": "Revenue analyst"},
        {"status": "ready"},
        {"updated_at": "2026-10-01 12:00:03.000000+00:00"},
        {"mine": False},
    ],
    ids=["renamed", "published", "edited-since-created", "shared-not-owned"],
)
def test_a_draft_the_owner_has_touched_is_never_discarded(markup, overrides):
    rows = [_row("keep", CREATED_AT, **overrides)]
    assert _orphaned(markup, rows, CLICKED_AT, SERVER_NOW, CLIENT_NOW) == []


def test_a_draft_another_tab_created_outside_the_click_window_is_kept(markup):
    clicked_at = CLIENT_NOW - 20_000
    before_click = _row("opened-earlier", "2026-09-30 09:00:00.000000+00:00")
    after_window = _row("opened-later", "2026-10-01 11:59:53.000000+00:00")
    found = _orphaned(markup, [before_click, after_window], clicked_at, SERVER_NOW, CLIENT_NOW)
    assert found == []


def test_only_the_draft_created_by_the_cut_off_click_is_discarded(markup):
    rows = [
        _row("other-tab", "2026-10-01 11:59:30.000000+00:00"),
        _row("orphan", CREATED_AT),
    ]
    assert _orphaned(markup, rows, CLICKED_AT, SERVER_NOW, CLIENT_NOW) == ["orphan"]


def test_the_pending_create_is_recorded_before_the_post_and_cleared_once_answered(markup):
    body = re.search(r"function createAgent\(btn, templateId\) \{(.*?)\n  \}\n", markup, re.DOTALL).group(1)
    assert body.index("markCreatePending();") < body.index("fetch('/api/v1/agents'")
    refused = body.split("if (!r.ok) {", 1)[1].split("throw new Error(why)", 1)[0]
    assert "clearCreatePending();" in refused
    opened = body.split("openBuilder(created.id, { isNew: true });", 1)[1].split("})", 1)[0]
    assert "clearCreatePending();" in opened
    network_failure = body.split(".catch(function (err) {", 1)[1]
    assert "clearCreatePending" not in network_failure, "a request cut off by the unload must stay recorded"


def test_the_list_load_sweeps_the_abandoned_create_before_rendering(markup):
    boot = markup.split("fetch('/api/v1/agents', { credentials: 'same-origin' })", 1)[1]
    assert "r.headers.get('Date')" in boot
    assert boot.index("discardAbandonedCreate(") < boot.index("renderList()")
