"""Fixes from the first Devin review of #3065, pinned where they live."""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_the_chat_header_is_resynced_once_the_list_loads():
    js = (ROOT / "app/web/static/js/chat.js").read_text(encoding="utf-8")
    body = js[js.index("function _resyncOpenSessionMeta()") :]
    body = body[: body.index("\n}\n")]
    assert "if (meta.agent_id && !_currentAgentId) _currentAgentId = meta.agent_id;" in body
    assert body.count("_syncAgentIdentity();") == 1
