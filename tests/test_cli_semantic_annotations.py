from __future__ import annotations

import json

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


def _admin(args):
    from cli.commands import admin_semantic

    return CliRunner().invoke(admin_semantic.admin_semantic_app, args)


def test_findings_submit_posts_the_body(monkeypatch):
    from cli.commands import admin_semantic

    sent = {}

    def fake_post(path, json=None, **kw):
        sent.update(path=path, body=json)
        return FakeResponse(
            201,
            {
                "proposal_id": "prop_1",
                "status": "unverified",
                "action": "create",
                "address": json["address"],
                "directive_findings": [],
            },
        )

    monkeypatch.setattr(admin_semantic, "api_post", fake_post)
    result = _admin(
        ["findings", "submit", ADDRESS, "--op", "append_caveat", "--text", "Sentinel rows.", "--statement", "Sentinel instead of null."]
    )
    assert result.exit_code == 0, result.output
    assert sent["path"] == "/api/admin/semantic-findings"
    assert sent["body"] == {
        "address": ADDRESS,
        "statement": "Sentinel instead of null.",
        "action": "create",
        "new_text": "Sentinel rows.",
        "op": "append_caveat",
        "supersedes_memory_item_ids": [],
    }
    assert "prop_1" in result.output
    assert "agnes admin memory proposals show prop_1" in result.output


def test_findings_submit_sends_update_fields(monkeypatch):
    from cli.commands import admin_semantic

    sent = {}

    def fake_post(path, json=None, **kw):
        sent.update(body=json)
        return FakeResponse(201, {"proposal_id": "prop_2", "status": "unverified", "action": "update", "address": ADDRESS, "directive_findings": []})

    monkeypatch.setattr(admin_semantic, "api_post", fake_post)
    result = _admin(
        [
            "findings", "submit", ADDRESS, "--action", "update", "--annotation", "ann_1",
            "--op", "replace_text", "--text", "New.", "--statement", "s", "--supersedes", "m1", "--supersedes", "m2",
        ]
    )
    assert result.exit_code == 0, result.output
    assert sent["body"]["annotation_id"] == "ann_1"
    assert sent["body"]["action"] == "update"
    assert sent["body"]["supersedes_memory_item_ids"] == ["m1", "m2"]


def test_findings_submit_json(monkeypatch):
    from cli.commands import admin_semantic

    payload = {"proposal_id": "prop_1", "status": "unverified", "action": "create", "address": ADDRESS, "directive_findings": []}
    monkeypatch.setattr(admin_semantic, "api_post", lambda *a, **k: FakeResponse(201, payload))
    result = _admin(["findings", "submit", ADDRESS, "--op", "append_caveat", "--text", "t", "--statement", "s", "--json"])
    assert result.exit_code == 0, result.output
    assert json.loads(result.output) == payload


def test_findings_submit_shows_volatile_counts(monkeypatch):
    from cli.commands import admin_semantic

    monkeypatch.setattr(
        admin_semantic,
        "api_post",
        lambda *a, **k: FakeResponse(
            422,
            {"detail": {"error": "volatile_count", "counts": [{"number": "62", "noun": "orders", "excerpt": "62 orders"}]}},
        ),
    )
    result = _admin(["findings", "submit", ADDRESS, "--op", "append_caveat", "--text", "62 orders.", "--statement", "s"])
    assert result.exit_code == 1
    assert "62 orders" in result.output


def test_findings_submit_surfaces_the_error_code(monkeypatch):
    from cli.commands import admin_semantic

    monkeypatch.setattr(
        admin_semantic, "api_post", lambda *a, **k: FakeResponse(409, {"detail": {"error": "duplicate_open_proposal"}})
    )
    result = _admin(["findings", "submit", ADDRESS, "--op", "append_caveat", "--text", "t", "--statement", "s"])
    assert result.exit_code == 1
    assert "duplicate_open_proposal" in result.output


def test_findings_submit_postgres_only(monkeypatch):
    from cli.commands import admin_semantic

    monkeypatch.setattr(admin_semantic, "api_post", lambda *a, **k: FakeResponse(501, {"error": "requires_postgres_backend"}))
    result = _admin(["findings", "submit", ADDRESS, "--op", "append_caveat", "--text", "t", "--statement", "s"])
    assert result.exit_code == 1
    assert "Postgres" in result.output


def test_annotations_list_as_json(monkeypatch):
    from cli.commands import admin_semantic

    monkeypatch.setattr(admin_semantic, "api_get", lambda *a, **k: FakeResponse(200, {"annotations": []}))
    result = _admin(["annotations", "list", "--json"])
    assert result.exit_code == 0
    assert json.loads(result.output) == {"annotations": []}


def test_annotations_list_sends_filters_and_prints_rows(monkeypatch):
    from cli.commands import admin_semantic

    calls = []
    monkeypatch.setattr(
        admin_semantic,
        "api_get",
        lambda path, params=None: calls.append((path, params)) or FakeResponse(200, {"annotations": [ANNOTATION]}),
    )
    result = _admin(["annotations", "list", "--model", "git/repo-a/retail", "--status", "active", "--limit", "5"])
    assert result.exit_code == 0, result.output
    assert calls == [
        ("/api/admin/semantic-annotations", {"model_id": "git/repo-a/retail", "status": "active", "limit": 5})
    ]
    assert "ann_1" in result.output and ADDRESS in result.output


def test_annotations_list_empty(monkeypatch):
    from cli.commands import admin_semantic

    monkeypatch.setattr(admin_semantic, "api_get", lambda *a, **k: FakeResponse(200, {"annotations": []}))
    result = _admin(["annotations", "list"])
    assert result.exit_code == 0
    assert "No semantic annotations" in result.output


def test_annotations_postgres_only_message_on_501(monkeypatch):
    from cli.commands import admin_semantic

    monkeypatch.setattr(admin_semantic, "api_get", lambda *a, **k: FakeResponse(501, {"error": "requires_postgres_backend"}))
    result = _admin(["annotations", "list"])
    assert result.exit_code == 1
    assert "Postgres" in result.output


def test_annotations_feature_disabled_names_the_switch(monkeypatch):
    from cli.commands import admin_semantic

    monkeypatch.setattr(admin_semantic, "api_get", lambda *a, **k: FakeResponse(409, {"detail": {"error": "feature_disabled"}}))
    result = _admin(["annotations", "list"])
    assert result.exit_code == 1
    assert "feature_disabled" in result.output


def test_annotations_show_prints_both_texts(monkeypatch):
    from cli.commands import admin_semantic

    calls = []
    monkeypatch.setattr(
        admin_semantic,
        "api_get",
        lambda path, params=None: calls.append(path) or FakeResponse(200, ANNOTATION),
    )
    result = _admin(["annotations", "show", "ann_1"])
    assert result.exit_code == 0, result.output
    assert calls == ["/api/admin/semantic-annotations/ann_1"]
    assert "Order status." in result.output and "Sentinel rows." in result.output


def test_annotations_show_not_found_hints_the_list(monkeypatch):
    from cli.commands import admin_semantic

    monkeypatch.setattr(admin_semantic, "api_get", lambda *a, **k: FakeResponse(404, {"detail": {"error": "annotation_not_found"}}))
    result = _admin(["annotations", "show", "ann_x"])
    assert result.exit_code == 1
    assert "agnes admin semantic annotations list" in result.output


def test_semantic_model_annotations_lists_attribute_and_text(monkeypatch):
    from cli.commands import semantic_model

    calls = []
    monkeypatch.setattr(
        semantic_model,
        "api_get",
        lambda path, params=None: calls.append(path)
        or FakeResponse(200, {"annotations": [{"address": ADDRESS, "op": "append_caveat", "text": "Sentinel rows.", "proposal_id": "prop_1"}]}),
    )
    result = CliRunner().invoke(semantic_model.semantic_model_app, ["annotations", "retail"])
    assert result.exit_code == 0, result.output
    assert calls == ["/api/semantic-models/retail/annotations"]
    assert "dataset:orders/field:status/ai_context: Sentinel rows." in result.output


def test_semantic_model_annotations_json_and_empty(monkeypatch):
    from cli.commands import semantic_model

    monkeypatch.setattr(semantic_model, "api_get", lambda *a, **k: FakeResponse(200, {"annotations": []}))
    as_json = CliRunner().invoke(semantic_model.semantic_model_app, ["annotations", "retail", "--json"])
    assert json.loads(as_json.output) == {"annotations": []}
    plain = CliRunner().invoke(semantic_model.semantic_model_app, ["annotations", "retail"])
    assert plain.exit_code == 0
    assert "No annotations" in plain.output


def test_semantic_model_annotations_not_found_hints_search(monkeypatch):
    from cli.commands import semantic_model

    monkeypatch.setattr(semantic_model, "api_get", lambda *a, **k: FakeResponse(404, {"detail": "Semantic model 'x' not found"}))
    result = CliRunner().invoke(semantic_model.semantic_model_app, ["annotations", "x"])
    assert result.exit_code == 1
    assert "agnes semantic-model search" in result.output


def test_export_sends_the_layer(monkeypatch):
    from cli.commands import semantic_model

    calls = []
    monkeypatch.setattr(
        semantic_model,
        "api_get",
        lambda path, params=None: calls.append((path, params)) or FakeResponse(200, "doc: 1\n"),
    )
    default = CliRunner().invoke(semantic_model.semantic_model_app, ["export", "retail"])
    source = CliRunner().invoke(semantic_model.semantic_model_app, ["export", "retail", "--layer", "source"])
    assert default.exit_code == 0 and source.exit_code == 0
    assert calls == [
        ("/api/semantic-models/retail.yaml", {"layer": "effective"}),
        ("/api/semantic-models/retail.yaml", {"layer": "source"}),
    ]


def test_export_rejects_an_unknown_layer(monkeypatch):
    from cli.commands import semantic_model

    monkeypatch.setattr(semantic_model, "api_get", lambda *a, **k: (_ for _ in ()).throw(AssertionError("no call")))
    result = CliRunner().invoke(semantic_model.semantic_model_app, ["export", "retail", "--layer", "bogus"])
    assert result.exit_code != 0


def test_export_source_layer_denied_to_non_admins(monkeypatch):
    from cli.commands import semantic_model

    monkeypatch.setattr(
        semantic_model, "api_get", lambda *a, **k: FakeResponse(403, {"detail": {"error": "source_layer_restricted"}})
    )
    result = CliRunner().invoke(semantic_model.semantic_model_app, ["export", "retail", "--layer", "source"])
    assert result.exit_code == 1
    assert "The source layer is for admins only." in result.output


def test_export_source_layer_without_a_model_grant_reports_access_denied(monkeypatch):
    from cli.commands import semantic_model

    monkeypatch.setattr(
        semantic_model,
        "api_get",
        lambda *a, **k: FakeResponse(403, {"detail": "You do not have access to semantic model 'retail'."}),
    )
    result = CliRunner().invoke(semantic_model.semantic_model_app, ["export", "retail", "--layer", "source"])
    assert result.exit_code == 1
    assert "Access denied" in result.output
    assert "Data Package" in result.output
    assert "admins only" not in result.output


def test_proposals_list_target_is_sent_only_when_given(monkeypatch):
    from cli.commands import memory_admin

    calls = []
    monkeypatch.setattr(
        memory_admin,
        "api_get",
        lambda path, params=None: calls.append((path, params)) or FakeResponse(200, {"proposals": [SEMANTIC_PROPOSAL]}),
    )
    result = CliRunner().invoke(memory_admin.memory_admin_app, ["proposals", "list", "--target", "semantic_model"])
    assert result.exit_code == 0, result.output
    assert calls == [("/api/memory/proposals", {"limit": 50, "target_kind": "semantic_model"})]
    assert ADDRESS in result.output


def test_proposals_list_rejects_an_unknown_target(monkeypatch):
    from cli.commands import memory_admin

    monkeypatch.setattr(memory_admin, "api_get", lambda *a, **k: (_ for _ in ()).throw(AssertionError("no call")))
    result = CliRunner().invoke(memory_admin.memory_admin_app, ["proposals", "list", "--target", "bogus"])
    assert result.exit_code != 0


def test_proposals_show_prints_the_semantic_edit_after_evidence(monkeypatch):
    from cli.commands import memory_admin

    proposal = {
        **SEMANTIC_PROPOSAL,
        "evidence": [
            {"evidence_kind": "statement", "source": "cli", "thread_id": None, "evidence_quote": "Sentinel instead of null."}
        ],
    }
    monkeypatch.setattr(memory_admin, "api_get", lambda *a, **k: FakeResponse(200, proposal))
    result = CliRunner().invoke(memory_admin.memory_admin_app, ["proposals", "show", "prop_1"])
    assert result.exit_code == 0, result.output
    out = result.output
    assert out.index("Sentinel instead of null.") < out.index("Address:")
    assert ADDRESS in out
    assert "Order status." in out
    assert "Order status. Existing caveat." in out
    assert "Sentinel rows." in out
    assert "pass" in out


def test_proposals_approve_sends_new_text_and_prints_the_annotation(monkeypatch):
    from cli.commands import memory_admin

    sent = []
    monkeypatch.setattr(
        memory_admin,
        "api_patch",
        lambda path, json=None: sent.append((path, json))
        or FakeResponse(200, {"proposal": {**SEMANTIC_PROPOSAL, "status": "applied"}, "item": None, "annotation": ANNOTATION}),
    )
    result = CliRunner().invoke(
        memory_admin.memory_admin_app, ["proposals", "approve", "prop_1", "--text", "Edited.", "--yes"]
    )
    assert result.exit_code == 0, result.output
    assert sent == [("/api/memory/proposals/prop_1", {"decision": "approve", "new_text": "Edited."})]
    assert "applied" in result.output and "ann_1" in result.output


def test_proposals_approve_shows_volatile_counts(monkeypatch):
    from cli.commands import memory_admin

    monkeypatch.setattr(
        memory_admin,
        "api_patch",
        lambda *a, **k: FakeResponse(
            422,
            {"detail": {"error": "volatile_count", "counts": [{"number": "62", "noun": "orders", "excerpt": "62 orders"}]}},
        ),
    )
    result = CliRunner().invoke(memory_admin.memory_admin_app, ["proposals", "approve", "prop_1", "--yes"])
    assert result.exit_code == 1
    assert "62 orders" in result.output
