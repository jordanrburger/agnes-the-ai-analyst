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


CHECK = {
    "id": "mchk_1",
    "title": "bench check",
    "question": "Who counts as on bench?",
    "expectations": {"must_contain": ["is_bench"]},
    "origin": "from_proposal",
    "proposal_id": "prop_1",
    "item_id": None,
    "status": "active",
    "runs_per_check": 3,
    "created_at": "2026-10-09T10:00:00+00:00",
}

RUN = {
    "arm": "candidate",
    "role": "proposal",
    "verdict": "pass",
    "passes": 3,
    "attempts": 3,
    "detail": {},
    "cost_usd": 0.05,
    "created_at": "2026-10-09T10:05:00+00:00",
    "evaluation_id": "meval_1",
    "label": "With the change",
    "outcome": "3 of 3 answers were right.",
}


def test_checks_list_json_passes_every_filter(monkeypatch):
    from cli.commands import memory_admin

    calls = []
    monkeypatch.setattr(
        memory_admin,
        "api_get",
        lambda path, params=None: calls.append((path, params)) or _Resp(200, {"checks": [CHECK]}),
    )
    result = CliRunner().invoke(
        memory_admin.memory_admin_app,
        [
            "checks",
            "list",
            "--proposal",
            "prop_1",
            "--item",
            "mem_1",
            "--status",
            "retired",
            "--limit",
            "5",
            "--json",
        ],
    )
    assert result.exit_code == 0, result.output
    assert calls == [
        ("/api/memory/checks", {"limit": 5, "status": "retired", "proposal_id": "prop_1", "item_id": "mem_1"})
    ]
    assert json.loads(result.output) == [CHECK]


def test_checks_list_defaults_to_active_checks_in_plain_text(monkeypatch):
    from cli.commands import memory_admin

    calls = []
    monkeypatch.setattr(
        memory_admin,
        "api_get",
        lambda path, params=None: calls.append((path, params)) or _Resp(200, {"checks": [CHECK]}),
    )
    result = CliRunner().invoke(memory_admin.memory_admin_app, ["checks", "list"])
    assert result.exit_code == 0, result.output
    assert calls == [("/api/memory/checks", {"limit": 50, "status": "active"})]
    assert "mchk_1" in result.output and "bench check" in result.output and "prop_1" in result.output


def test_checks_show_prints_the_question_and_each_run(monkeypatch):
    from cli.commands import memory_admin

    calls = []
    monkeypatch.setattr(
        memory_admin,
        "api_get",
        lambda path, params=None: calls.append(path) or _Resp(200, {**CHECK, "runs": [RUN]}),
    )
    result = CliRunner().invoke(memory_admin.memory_admin_app, ["checks", "show", "mchk_1"])
    assert result.exit_code == 0, result.output
    assert calls == ["/api/memory/checks/mchk_1"]
    assert "Who counts as on bench?" in result.output
    assert RUN["label"] in result.output and RUN["outcome"] in result.output
    assert "meval_1" in result.output


def test_checks_show_json(monkeypatch):
    from cli.commands import memory_admin

    monkeypatch.setattr(memory_admin, "api_get", lambda path, params=None: _Resp(200, {**CHECK, "runs": [RUN]}))
    result = CliRunner().invoke(memory_admin.memory_admin_app, ["checks", "show", "mchk_1", "--json"])
    assert result.exit_code == 0, result.output
    assert json.loads(result.output)["runs"] == [RUN]


def test_checks_run_requeues_the_proposal(monkeypatch):
    from cli.commands import memory_admin

    sent = []
    monkeypatch.setattr(
        memory_admin,
        "api_post",
        lambda path, json=None: sent.append((path, json)) or _Resp(202, {"proposal_id": "prop_1", "status": "drafted"}),
    )
    result = CliRunner().invoke(memory_admin.memory_admin_app, ["checks", "run", "--proposal", "prop_1"])
    assert result.exit_code == 0, result.output
    assert sent == [("/api/memory/proposals/prop_1/evaluations", None)]
    assert "queued; the next check tick (within 10 minutes) evaluates it" in result.output


def test_checks_run_reports_a_proposal_that_cannot_be_requeued(monkeypatch):
    from cli.commands import memory_admin

    monkeypatch.setattr(
        memory_admin, "api_post", lambda *_a, **_k: _Resp(409, {"detail": {"error": "proposal_not_reevaluable"}})
    )
    result = CliRunner().invoke(memory_admin.memory_admin_app, ["checks", "run", "--proposal", "prop_1"])
    assert result.exit_code != 0
    assert "proposal_not_reevaluable" in result.output


def test_an_unknown_check_points_at_the_list(monkeypatch):
    from cli.commands import memory_admin
    from cli.query_hints import memory_check_not_found_hint

    monkeypatch.setattr(memory_admin, "api_get", lambda *_a, **_k: _Resp(404, {"detail": {"error": "check_not_found"}}))
    result = CliRunner().invoke(memory_admin.memory_admin_app, ["checks", "show", "mchk_missing"])
    assert result.exit_code == 1
    assert memory_check_not_found_hint() in result.output
    assert "agnes admin memory checks list" in memory_check_not_found_hint()


def test_an_unknown_proposal_points_at_the_proposal_list(monkeypatch):
    from cli.commands import memory_admin
    from cli.query_hints import memory_proposal_not_found_hint

    monkeypatch.setattr(
        memory_admin, "api_post", lambda *_a, **_k: _Resp(404, {"detail": {"error": "proposal_not_found"}})
    )
    result = CliRunner().invoke(memory_admin.memory_admin_app, ["checks", "run", "--proposal", "prop_missing"])
    assert result.exit_code == 1
    assert memory_proposal_not_found_hint() in result.output
    assert "agnes admin memory proposals list" in memory_proposal_not_found_hint()
