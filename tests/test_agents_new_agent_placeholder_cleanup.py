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


def _node(script: str) -> dict:
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    out = subprocess.run([node, "-e", script], capture_output=True, text=True, check=False)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


_STORAGE_FUNCTIONS = (
    "markCreatePending",
    "clearCreatePending",
    "readCreatePending",
    "readAnsweredCreates",
    "markCreateAnswered",
    "isCreateAnswered",
    "orphanedDrafts",
    "discardAbandonedCreate",
)


def _storage_stub(name: str) -> str:
    return (
        f"const {name}Store = new Map();\n"
        f"const {name} = {{\n"
        f"  getItem: (k) => ({name}Store.has(k) ? {name}Store.get(k) : null),\n"
        f"  setItem: (k, v) => {name}Store.set(k, String(v)),\n"
        f"  removeItem: (k) => {name}Store.delete(k),\n"
        "};\n"
    )


def _constants(markup: str, *names: str) -> str:
    return "".join(re.search(rf"  var {name} = [^;]+;\n", markup).group(0) for name in names)


def _sweep(
    markup: str,
    rows: list[dict],
    pending: dict | None,
    delete_status: int = 200,
    answered: tuple[str, ...] = (),
) -> dict:
    constants = _constants(markup, "CREATE_PENDING_KEY", "CREATE_ANSWERED_KEY", "CREATE_ANSWERED_KEEP")
    functions = "".join(_function_source(markup, name) for name in _STORAGE_FUNCTIONS)
    script = (
        _storage_stub("sessionStorage")
        + _storage_stub("localStorage")
        + "const deleted = [];\n"
        + f"const fetch = (url, opts) => {{ deleted.push([opts.method, url]); return Promise.resolve({{ ok: {delete_status} < 400, status: {delete_status} }}); }};\n"
        + f"let agents = {json.dumps(rows)};\n"
        + constants
        + functions
        + (
            f"sessionStorage.setItem(CREATE_PENDING_KEY, {json.dumps(json.dumps(pending))});\n"
            if pending is not None
            else ""
        )
        + "".join(f"markCreateAnswered({json.dumps(slug)});\n" for slug in answered)
        + "discardAbandonedCreate().then(() => {\n"
        + "  process.stdout.write(JSON.stringify({ deleted, remaining: agents.map((a) => a.id), marker: sessionStorage.getItem(CREATE_PENDING_KEY) }));\n"
        + "});\n"
    )
    return _node(script)


def _row(agent_id: str, **overrides) -> dict:
    row = {
        "id": agent_id,
        "mine": True,
        "status": "draft",
        "name": "Untitled",
        "slug": "untitled-1",
        "created_at": "2026-10-01 12:00:00.250000+00:00",
        "updated_at": "2026-10-01 12:00:00.250000+00:00",
    }
    row.update(overrides)
    return row


PENDING = {"slug": "untitled-4027851193285"}


def test_a_create_cut_off_by_a_reload_is_discarded_on_the_next_load(markup):
    result = _sweep(markup, [_row("orphan", slug=PENDING["slug"])], PENDING)
    assert result["deleted"] == [["DELETE", "/api/v1/agents/orphan"]]
    assert result["remaining"] == []
    assert result["marker"] is None


def test_another_tabs_untitled_draft_from_the_same_instant_is_kept(markup):
    rows = [_row("other-tab", slug="untitled-99001122334455"), _row("orphan", slug=PENDING["slug"])]
    result = _sweep(markup, rows, PENDING)
    assert result["deleted"] == [["DELETE", "/api/v1/agents/orphan"]]
    assert result["remaining"] == ["other-tab"]


@pytest.mark.parametrize(
    "overrides",
    [
        {"name": "Revenue analyst", "slug": "revenue-analyst"},
        {"status": "ready"},
        {"updated_at": "2026-10-01 12:00:03.000000+00:00"},
        {"mine": False},
    ],
    ids=["renamed", "published", "edited-since-created", "shared-not-owned"],
)
def test_a_draft_the_owner_has_touched_is_never_discarded(markup, overrides):
    result = _sweep(markup, [_row("keep", **{"slug": PENDING["slug"], **overrides})], PENDING)
    assert result["deleted"] == []
    assert result["remaining"] == ["keep"]


def test_a_create_that_has_not_landed_yet_keeps_its_marker_for_the_next_load(markup):
    result = _sweep(markup, [_row("unrelated", slug="untitled-5")], PENDING)
    assert result["deleted"] == []
    assert json.loads(result["marker"]) == PENDING


def test_a_refused_delete_keeps_the_marker_and_the_row(markup):
    result = _sweep(markup, [_row("orphan", slug=PENDING["slug"])], PENDING, delete_status=500)
    assert result["deleted"] == [["DELETE", "/api/v1/agents/orphan"]]
    assert result["remaining"] == ["orphan"]
    assert json.loads(result["marker"]) == PENDING


def test_an_already_gone_orphan_clears_the_marker(markup):
    result = _sweep(markup, [_row("orphan", slug=PENDING["slug"])], PENDING, delete_status=404)
    assert result["remaining"] == []
    assert result["marker"] is None


def test_a_create_another_copy_of_this_tab_saw_answered_is_left_alone(markup):
    row = _row("open-in-other-tab", slug=PENDING["slug"])
    result = _sweep(markup, [row], PENDING, answered=(PENDING["slug"],))
    assert result["deleted"] == []
    assert result["remaining"] == ["open-in-other-tab"]
    assert result["marker"] is None


def test_the_answered_record_keeps_only_the_most_recent_creates(markup):
    script = (
        _storage_stub("localStorage")
        + "let tick = 0; Date.now = () => ++tick;\n"
        + _constants(markup, "CREATE_ANSWERED_KEY", "CREATE_ANSWERED_KEEP")
        + _function_source(markup, "readAnsweredCreates")
        + _function_source(markup, "markCreateAnswered")
        + _function_source(markup, "isCreateAnswered")
        + "for (let i = 0; i < 60; i++) markCreateAnswered('untitled-' + i);\n"
        + "process.stdout.write(JSON.stringify({ count: Object.keys(readAnsweredCreates()).length,"
        + " oldest: isCreateAnswered('untitled-0'), newest: isCreateAnswered('untitled-59') }));"
    )
    assert _node(script) == {"count": 50, "oldest": False, "newest": True}


def test_a_marker_without_a_slug_is_dropped_rather_than_matched(markup):
    result = _sweep(markup, [_row("row")], {"startedAt": 5_000_000})
    assert result["deleted"] == []
    assert result["marker"] is None


def test_no_marker_means_no_request(markup):
    result = _sweep(markup, [_row("row")], None)
    assert result["deleted"] == []


def test_the_draft_slug_is_a_numbered_untitled_address(markup):
    script = (
        "const window = { crypto: globalThis.crypto };\n"
        + _function_source(markup, "draftSlug")
        + "process.stdout.write(JSON.stringify([draftSlug(), draftSlug()]));"
    )
    first, second = _node(script)
    assert re.fullmatch(r"untitled-\d+", first) and re.fullmatch(r"untitled-\d+", second)
    assert first != second
    assert len(first) <= 64


def test_the_pending_create_carries_the_slug_the_post_sends(markup):
    body = re.search(r"function createAgent\(btn, templateId\) \{(.*?)\n  \}\n", markup, re.DOTALL).group(1)
    assert (
        body.index("payload.slug = draftSlug();")
        < body.index("markCreatePending(payload.slug);")
        < body.index("fetch('/api/v1/agents'")
    )
    assert "markCreateAnswered" not in body.split("if (!r.ok) {", 1)[0].split("fetch('/api/v1/agents'", 1)[1]
    refused = body.split("if (!r.ok) {", 1)[1].split("throw new Error(why)", 1)[0]
    assert (
        refused.index("r.json()")
        < refused.index("markCreateAnswered(payload.slug);")
        < refused.index("clearCreatePending();")
    )
    opened = body.split("openBuilder(created.id, { isNew: true });", 1)[1].split("})", 1)[0]
    assert opened.index("markCreateAnswered(payload.slug);") < opened.index("clearCreatePending();")
    network_failure = body.split(".catch(function (err) {", 1)[1]
    assert "clearCreatePending" not in network_failure, "a request cut off by the unload must stay recorded"
    assert "markCreateAnswered" not in network_failure


def test_the_list_load_sweeps_the_abandoned_create_before_rendering(markup):
    boot = markup.split("fetch('/api/v1/agents', { credentials: 'same-origin' })", 1)[1]
    assert boot.index("discardAbandonedCreate()") < boot.index("renderList()")


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def test_the_server_accepts_the_numbered_draft_slug_and_renames_it_away(seeded_app):
    client = seeded_app["client"]
    token = seeded_app["analyst_token"]
    created = client.post(
        "/api/v1/agents",
        json={"name": "Untitled", "status": "draft", "slug": "untitled-4027851193285"},
        headers=_auth(token),
    )
    assert created.status_code == 201, created.text
    row = created.json()
    assert row["slug"] == "untitled-4027851193285"
    assert row["status"] == "draft"
    assert row["created_at"] == row["updated_at"]

    renamed = client.put(f"/api/v1/agents/{row['id']}", json={"name": "Revenue analyst"}, headers=_auth(token))
    assert renamed.status_code == 200, renamed.text
    assert renamed.json()["slug"] == "revenue-analyst"
