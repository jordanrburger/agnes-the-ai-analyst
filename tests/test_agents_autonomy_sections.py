"""The /agents builder's autonomy sections — §H of
`docs/superpowers/specs/2026-09-23-autonomous-coding-agents-design.md`.

The sections render in the React head (`web/src/features/agent-builder/`,
covered by its vitest suites); what the server decides for them is the
inbound-trigger flag and the tools runtime, served by
`GET /api/v1/agent-builder/page-context`.
"""

from __future__ import annotations


def _switches(seeded_app) -> dict:
    resp = seeded_app["client"].get(
        "/api/v1/agent-builder/page-context",
        headers={"Authorization": f"Bearer {seeded_app['analyst_token']}"},
    )
    assert resp.status_code == 200, resp.text
    return resp.json()["switches"]


def test_the_page_context_follows_the_inbound_trigger_flag(seeded_app, monkeypatch):
    monkeypatch.delenv("AGNES_AGENT_INBOUND_TRIGGERS_ENABLED", raising=False)
    off = _switches(seeded_app)
    assert (off["inbound_triggers"], off["tools_runtime"]) == (False, False)
    monkeypatch.setenv("AGNES_AGENT_INBOUND_TRIGGERS_ENABLED", "1")
    assert _switches(seeded_app)["inbound_triggers"] is True
