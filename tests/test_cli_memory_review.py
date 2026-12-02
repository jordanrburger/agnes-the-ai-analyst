from __future__ import annotations

import json

from tests._cli import CliRunner


class _Resp:
    def __init__(self, status_code, body):
        self.status_code = status_code
        self._body = body
        self.text = json.dumps(body)

    def json(self):
        return self._body


PROPOSAL = {
    "id": "prop_1",
    "target_kind": "memory",
    "action": "create",
    "target_id": None,
    "status": "unverified",
    "subject": "definition of bench",
    "title": "definition of bench",
    "statement": "Bench means the is_bench flag.",
    "audience": "all",
    "domain_ids": ["md_finance"],
    "conflict_item_ids": [],
    "support_distinct_users": 2,
    "directive_findings": [],
    "policy_decision": None,
    "decided_by": None,
    "decided_at": None,
    "decision_note": None,
    "created_at": "2026-10-06T10:00:00+00:00",
    "evidence": [],
}


def test_proposals_list_calls_the_api(monkeypatch):
    from cli.commands import memory_admin

    calls = []
    monkeypatch.setattr(
        memory_admin,
        "api_get",
        lambda path, params=None: calls.append((path, params)) or _Resp(200, {"proposals": [PROPOSAL]}),
    )
    result = CliRunner().invoke(memory_admin.memory_admin_app, ["proposals", "list", "--status", "unverified"])
    assert result.exit_code == 0, result.output
    assert calls == [("/api/memory/proposals", {"limit": 50, "status": "unverified"})]
    assert "prop_1" in result.output and "definition of bench" in result.output


def test_proposals_approve_sends_the_decision_and_edits(monkeypatch):
    from cli.commands import memory_admin

    sent = []
    monkeypatch.setattr(
        memory_admin,
        "api_patch",
        lambda path, json=None: (
            sent.append((path, json))
            or _Resp(200, {"proposal": {**PROPOSAL, "status": "applied"}, "item": {"id": "mem_1"}})
        ),
    )
    result = CliRunner().invoke(
        memory_admin.memory_admin_app,
        [
            "proposals",
            "approve",
            "prop_1",
            "--statement",
            "Bench is the is_bench flag.",
            "--domain",
            "md_data",
            "--yes",
        ],
    )
    assert result.exit_code == 0, result.output
    assert sent == [
        (
            "/api/memory/proposals/prop_1",
            {"decision": "approve", "statement": "Bench is the is_bench flag.", "domain_ids": ["md_data"]},
        )
    ]
    assert "mem_1" in result.output


def test_proposals_reject_needs_confirmation(monkeypatch):
    from cli.commands import memory_admin

    monkeypatch.setattr(memory_admin, "api_patch", lambda *_a, **_k: _Resp(200, {"proposal": PROPOSAL, "item": None}))
    result = CliRunner().invoke(memory_admin.memory_admin_app, ["proposals", "reject", "prop_1"], input="n\n")
    assert result.exit_code != 0


def test_a_conflict_is_reported(monkeypatch):
    from cli.commands import memory_admin

    monkeypatch.setattr(
        memory_admin, "api_patch", lambda *_a, **_k: _Resp(409, {"detail": {"error": "proposal_not_open"}})
    )
    result = CliRunner().invoke(memory_admin.memory_admin_app, ["proposals", "approve", "prop_1", "--yes"])
    assert result.exit_code != 0
    assert "proposal_not_open" in result.output


def test_an_approval_without_a_note_names_the_note_option(monkeypatch):
    from cli.commands import memory_admin

    monkeypatch.setattr(
        memory_admin, "api_patch", lambda *_a, **_k: _Resp(422, {"detail": {"error": "verification_note_required"}})
    )
    result = CliRunner().invoke(memory_admin.memory_admin_app, ["proposals", "approve", "prop_1", "--yes"])
    assert result.exit_code == 1
    assert "--note" in result.output


def test_items_retire(monkeypatch):
    from cli.commands import memory_admin

    sent = []
    monkeypatch.setattr(
        memory_admin,
        "api_post",
        lambda path, json=None: sent.append((path, json)) or _Resp(200, {"id": "mem_1", "status": "retired"}),
    )
    result = CliRunner().invoke(
        memory_admin.memory_admin_app, ["items", "retire", "mem_1", "--note", "outdated", "--yes"]
    )
    assert result.exit_code == 0, result.output
    assert sent == [("/api/memory/items/mem_1/retire", {"note": "outdated"})]


def test_proposals_show_strips_control_characters_and_handles_missing_evidence_origin(monkeypatch):
    from cli.commands import memory_admin

    row = {
        **PROPOSAL,
        "audience": "group:\x1b[2JFinance",
        "domain_ids": ["md_\x1b[31mfinance"],
        "evidence": [
            {"source": "chat\x1b[1A", "thread_id": "c1\r", "evidence_quote": "bench is is_bench"},
            {"source": None, "thread_id": None, "evidence_quote": "from the legacy store"},
        ],
    }
    monkeypatch.setattr(memory_admin, "api_get", lambda path, params=None: _Resp(200, row))
    result = CliRunner().invoke(memory_admin.memory_admin_app, ["proposals", "show", "prop_1"])
    assert result.exit_code == 0, result.output
    assert "\x1b" not in result.output and "\r" not in result.output
    assert "Scope: group:[2JFinance" in result.output
    assert "md_[31mfinance" in result.output
    assert "chat[1A/c1:" in result.output
    assert "None" not in result.output
    assert '  - -: "from the legacy store"' in result.output


def test_proposals_show_prints_the_audience_hint_when_there_is_one(monkeypatch):
    from cli.commands import memory_admin

    rows = iter([{**PROPOSAL, "audience_hint": "team\x1b[2J"}, PROPOSAL])
    monkeypatch.setattr(memory_admin, "api_get", lambda path, params=None: _Resp(200, next(rows)))
    hinted = CliRunner().invoke(memory_admin.memory_admin_app, ["proposals", "show", "prop_1"])
    assert hinted.exit_code == 0, hinted.output
    assert "Scope: all (hint: team[2J)" in hinted.output
    plain = CliRunner().invoke(memory_admin.memory_admin_app, ["proposals", "show", "prop_1"])
    assert "Scope: all\n" in plain.output and "hint" not in plain.output


def test_autopilot_run_goes_on_after_newly_held_conflicts_and_stops_without_progress(monkeypatch):
    from cli.commands import memory_admin

    def run(held):
        return {
            "open": 25,
            "remaining": 5,
            "approved": 0,
            "rejected": 0,
            "held": len(held),
            "skipped": 0,
            "error": 0,
            "budget_used": 20,
            "results": [{"proposal_id": p, "outcome": "held", "reason": "x", "item_id": None} for p in held],
        }

    batches = iter([run([f"prop_{i}" for i in range(20)]), run(["prop_0"])])
    sent = []
    monkeypatch.setattr(
        memory_admin,
        "api_post",
        lambda path, json=None, timeout=None: sent.append(json) or _Resp(200, next(batches)),
    )
    result = CliRunner().invoke(memory_admin.memory_admin_app, ["autopilot", "run", "--json"])
    assert result.exit_code == 0, result.output
    assert len(sent) == 2
