from __future__ import annotations

import json

import pytest

from tests._cli import CliRunner

ADDRESS = "git/repo-a/retail#dataset:orders/field:status/ai_context"

ANNOTATION = {
    "id": "ann_1",
    "model_id": "git/repo-a/retail",
    "address": ADDRESS,
    "op": "append_caveat",
    "text": "Sentinel rows.",
    "base_text": "Order status.",
    "status": "active",
    "status_reason": None,
    "proposal_id": "prop_1",
    "supersedes_id": None,
    "created_by": "u1",
    "created_at": "2026-10-08T10:00:00+00:00",
    "status_changed_at": "2026-10-08T10:00:00+00:00",
}

SEMANTIC_PROPOSAL = {
    "id": "prop_1",
    "target_kind": "semantic_model",
    "action": "create",
    "target_id": None,
    "status": "unverified",
    "subject": ADDRESS,
    "title": ADDRESS,
    "statement": "Sentinel instead of null.",
    "audience": "all",
    "domain_ids": [],
    "conflict_item_ids": [],
    "support_distinct_users": 0,
    "directive_findings": [],
    "policy_decision": None,
    "decided_by": None,
    "decided_at": None,
    "decision_note": None,
    "created_at": "2026-10-08T10:00:00+00:00",
    "evidence": [],
    "semantic": {
        "model_id": "git/repo-a/retail",
        "address": ADDRESS,
        "op": "append_caveat",
        "base_text": "Order status.",
        "current_text": "Order status. Existing caveat.",
        "new_text": "Sentinel rows.",
        "probe_verdict": "pass",
        "probe_reason": None,
        "supersedes_memory_item_ids": [],
    },
}


class FakeResponse:
    def __init__(self, status_code, payload):
        self.status_code = status_code
        self._payload = payload
        self.text = payload if isinstance(payload, str) else json.dumps(payload)

    def json(self):
        if isinstance(self._payload, str):
            raise ValueError("not json")
        return self._payload


_MODULES = {
    "admin_semantic": "admin_semantic_app",
    "semantic_model": "semantic_model_app",
    "memory_admin": "memory_admin_app",
}

SUBMIT = ["findings", "submit", ADDRESS, "--op", "append_caveat", "--text", "t", "--statement", "s"]
SUBMITTED = {"proposal_id": "prop_1", "status": "unverified", "action": "create", "address": ADDRESS, "directive_findings": []}
APPROVED = {"proposal": {**SEMANTIC_PROPOSAL, "status": "applied"}, "item": None, "annotation": ANNOTATION}
VOLATILE = {"detail": {"error": "volatile_count", "counts": [{"number": "62", "noun": "orders", "excerpt": "62 orders"}]}}


def _invoke(monkeypatch, module_name, method, args, status, payload):
    import importlib

    module = importlib.import_module(f"cli.commands.{module_name}")
    calls = []

    def fake(path, *rest, **kw):
        calls.append((path, kw))
        return FakeResponse(status, payload)

    monkeypatch.setattr(module, method, fake)
    result = CliRunner().invoke(getattr(module, _MODULES[module_name]), args)
    return result, calls


@pytest.mark.parametrize(
    "module_name, method, args, status, payload, call, shown",
    [
        pytest.param(
            "admin_semantic",
            "api_post",
            ["findings", "submit", ADDRESS, "--op", "append_caveat", "--text", "Sentinel rows.", "--statement", "Sentinel instead of null."],
            201,
            SUBMITTED,
            (
                "/api/admin/semantic-findings",
                {
                    "json": {
                        "address": ADDRESS,
                        "statement": "Sentinel instead of null.",
                        "action": "create",
                        "new_text": "Sentinel rows.",
                        "op": "append_caveat",
                        "supersedes_memory_item_ids": [],
                    }
                },
            ),
            ["prop_1"],
            id="findings-submit-create",
        ),
        pytest.param(
            "admin_semantic",
            "api_post",
            [
                "findings", "submit", ADDRESS, "--action", "update", "--annotation", "ann_1",
                "--op", "replace_text", "--text", "New.", "--statement", "s", "--supersedes", "m1", "--supersedes", "m2",
            ],
            201,
            {**SUBMITTED, "action": "update"},
            (
                "/api/admin/semantic-findings",
                {
                    "json": {
                        "address": ADDRESS,
                        "statement": "s",
                        "action": "update",
                        "new_text": "New.",
                        "op": "replace_text",
                        "annotation_id": "ann_1",
                        "supersedes_memory_item_ids": ["m1", "m2"],
                    }
                },
            ),
            ["prop_1"],
            id="findings-submit-update",
        ),
        pytest.param(
            "admin_semantic",
            "api_get",
            ["annotations", "list", "--model", "git/repo-a/retail", "--status", "active", "--limit", "5"],
            200,
            {"annotations": [ANNOTATION]},
            (
                "/api/admin/semantic-annotations",
                {"params": {"model_id": "git/repo-a/retail", "status": "active", "limit": 5}},
            ),
            ["ann_1", ADDRESS],
            id="annotations-list",
        ),
        pytest.param(
            "admin_semantic",
            "api_get",
            ["annotations", "show", "ann_1"],
            200,
            ANNOTATION,
            ("/api/admin/semantic-annotations/ann_1", {}),
            ["Order status.", "Sentinel rows."],
            id="annotations-show",
        ),
        pytest.param(
            "semantic_model",
            "api_get",
            ["annotations", "retail"],
            200,
            {"annotations": [{"address": ADDRESS, "op": "append_caveat", "text": "Sentinel rows.", "proposal_id": "prop_1"}]},
            ("/api/semantic-models/retail/annotations", {}),
            ["dataset:orders/field:status/ai_context: Sentinel rows."],
            id="semantic-model-annotations",
        ),
        pytest.param(
            "semantic_model",
            "api_get",
            ["export", "retail"],
            200,
            "doc: 1\n",
            ("/api/semantic-models/retail.yaml", {"params": {"layer": "effective"}}),
            ["doc: 1"],
            id="export-default-effective",
        ),
        pytest.param(
            "semantic_model",
            "api_get",
            ["export", "retail", "--layer", "source"],
            200,
            "doc: 1\n",
            ("/api/semantic-models/retail.yaml", {"params": {"layer": "source"}}),
            ["doc: 1"],
            id="export-source",
        ),
        pytest.param(
            "memory_admin",
            "api_get",
            ["proposals", "list", "--target", "semantic_model"],
            200,
            {"proposals": [SEMANTIC_PROPOSAL]},
            ("/api/memory/proposals", {"params": {"limit": 50, "target_kind": "semantic_model"}}),
            [ADDRESS],
            id="proposals-list-target",
        ),
        pytest.param(
            "memory_admin",
            "api_patch",
            ["proposals", "approve", "prop_1", "--text", "Edited.", "--yes"],
            200,
            APPROVED,
            ("/api/memory/proposals/prop_1", {"json": {"decision": "approve", "new_text": "Edited."}}),
            ["applied", "ann_1"],
            id="proposals-approve-text",
        ),
    ],
)
def test_each_command_sends_its_request_and_prints_the_result(
    monkeypatch, module_name, method, args, status, payload, call, shown
):
    result, calls = _invoke(monkeypatch, module_name, method, args, status, payload)
    assert result.exit_code == 0, result.output
    assert calls == [call]
    for value in shown:
        assert value in result.output


@pytest.mark.parametrize(
    "module_name, method, args, payload",
    [
        pytest.param("admin_semantic", "api_post", [*SUBMIT, "--json"], SUBMITTED, id="findings-submit"),
        pytest.param("admin_semantic", "api_get", ["annotations", "list", "--json"], {"annotations": [ANNOTATION]}, id="annotations-list"),
        pytest.param("admin_semantic", "api_get", ["annotations", "show", "ann_1", "--json"], ANNOTATION, id="annotations-show"),
        pytest.param("semantic_model", "api_get", ["annotations", "retail", "--json"], {"annotations": []}, id="semantic-model-annotations"),
    ],
)
def test_json_flag_emits_the_server_payload(monkeypatch, module_name, method, args, payload):
    result, _ = _invoke(monkeypatch, module_name, method, args, 201 if method == "api_post" else 200, payload)
    assert result.exit_code == 0, result.output
    assert json.loads(result.output) == payload


@pytest.mark.parametrize(
    "module_name, method, args, status, payload, shown, hidden",
    [
        pytest.param("admin_semantic", "api_post", SUBMIT, 422, VOLATILE, "62 orders", None, id="submit-volatile-count"),
        pytest.param(
            "memory_admin", "api_patch", ["proposals", "approve", "prop_1", "--yes"], 422, VOLATILE, "62 orders", None,
            id="approve-volatile-count",
        ),
        pytest.param(
            "admin_semantic", "api_post", SUBMIT, 409, {"detail": {"error": "duplicate_open_proposal"}},
            "duplicate_open_proposal", None, id="submit-error-code",
        ),
        pytest.param(
            "admin_semantic", "api_get", ["annotations", "list"], 409, {"detail": {"error": "feature_disabled"}},
            "feature_disabled", None, id="feature-disabled",
        ),
        pytest.param(
            "admin_semantic", "api_post", SUBMIT, 501, {"error": "requires_postgres_backend"}, "Postgres", None,
            id="submit-501",
        ),
        pytest.param(
            "admin_semantic", "api_get", ["annotations", "list"], 501, {"error": "requires_postgres_backend"},
            "Postgres", None, id="list-501",
        ),
        pytest.param(
            "admin_semantic", "api_get", ["annotations", "show", "ann_x"], 404, {"detail": {"error": "annotation_not_found"}},
            "agnes admin semantic annotations list", None, id="show-not-found-hint",
        ),
        pytest.param(
            "semantic_model", "api_get", ["annotations", "x"], 404, {"detail": "Semantic model 'x' not found"},
            "agnes semantic-model search x", None, id="model-not-found-hint",
        ),
        pytest.param(
            "semantic_model", "api_get", ["export", "retail", "--layer", "source"], 403,
            {"detail": {"error": "source_layer_restricted"}}, "agnes semantic-model export retail", "Data Package",
            id="source-layer-restricted",
        ),
        pytest.param(
            "semantic_model", "api_get", ["export", "retail", "--layer", "source"], 403,
            {"detail": "You do not have access to semantic model 'retail'."},
            "You do not have access to semantic model 'retail'.", "agnes semantic-model export retail",
            id="source-layer-without-model-grant",
        ),
    ],
)
def test_server_errors_exit_one_and_name_the_cause(monkeypatch, module_name, method, args, status, payload, shown, hidden):
    result, _ = _invoke(monkeypatch, module_name, method, args, status, payload)
    assert result.exit_code == 1
    assert shown in result.output
    if hidden is not None:
        assert hidden not in result.output


@pytest.mark.parametrize(
    "module_name, method, args",
    [
        pytest.param("semantic_model", "api_get", ["export", "retail", "--layer", "bogus"], id="unknown-layer"),
        pytest.param("memory_admin", "api_get", ["proposals", "list", "--target", "bogus"], id="unknown-target"),
    ],
)
def test_an_unknown_choice_is_refused_before_any_call(monkeypatch, module_name, method, args):
    result, calls = _invoke(monkeypatch, module_name, method, args, 200, {})
    assert result.exit_code == 2
    assert calls == []


def test_proposals_show_prints_the_semantic_edit_after_evidence(monkeypatch):
    proposal = {
        **SEMANTIC_PROPOSAL,
        "evidence": [
            {"evidence_kind": "statement", "source": "cli", "thread_id": None, "evidence_quote": "Seen in the orders thread."}
        ],
    }
    result, calls = _invoke(monkeypatch, "memory_admin", "api_get", ["proposals", "show", "prop_1"], 200, proposal)
    assert result.exit_code == 0, result.output
    assert calls == [("/api/memory/proposals/prop_1", {})]
    out = result.output
    assert out.index("Seen in the orders thread.") < out.index(ADDRESS)
    for value in ("Order status. Existing caveat.", "Sentinel rows.", "pass"):
        assert value in out
