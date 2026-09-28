"""`+ New agent` mints a placeholder row server-side (the builder conversation
and preview address the agent by id). "← All agents" deletes it again, but a
rail click, a reload or a closed tab left it behind as an "Untitled" draft —
a browse QA walk of a live instance found two in /admin/agents. And a failed
create only reached the console.

Markup-level contracts on ``agents.html``'s inline script, as the page's other
suites assume.
"""

from __future__ import annotations

import re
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
