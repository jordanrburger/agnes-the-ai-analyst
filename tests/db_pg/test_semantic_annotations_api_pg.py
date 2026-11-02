from __future__ import annotations

from src.corporate_memory.scope import MemoryReader

import json

import pytest
import yaml

from tests.db_pg.test_semantic_annotation_review_pg import MODEL_ID, _rewrite_upstream
from tests.db_pg.test_semantic_annotation_review_pg import _setup as _seed

pytestmark = [pytest.mark.pg, pytest.mark.usefixtures("corporate_memory_on")]


def _setup(tmp_path, monkeypatch, pg_engine):
    client, token = _seed(tmp_path, monkeypatch, pg_engine)
    monkeypatch.setattr("app.api.semantic_annotations.annotations_enabled", lambda: True)
    return client, token


def _auth(token):
    return {"Authorization": f"Bearer {token}"}


def _analyst():
    from app.auth.jwt import create_access_token

    return create_access_token("analyst1", "analyst@test.com")


def _grant_model_to_analyst():
    from src.repositories import resource_grants_repo, user_group_members_repo, user_groups_repo

    group = user_groups_repo().create("Retail readers", created_by="admin1")
    user_group_members_repo().add_member("analyst1", group["id"], "admin", "admin1")
    resource_grants_repo().create(group["id"], "semantic_model", MODEL_ID, assigned_by="admin1")


def _finding(client, token, **overrides):
    body = {
        "address": f"{MODEL_ID}#dataset:orders/ai_context",
        "op": "append_caveat",
        "new_text": "Sentinel 'N/A' stands in for null.",
        "statement": "Text columns use a sentinel instead of null.",
    }
    body.update(overrides)
    return client.post("/api/admin/semantic-findings", json=body, headers=_auth(token))


def _approve(client, token, proposal_id, **body):
    return client.patch(
        f"/api/memory/proposals/{proposal_id}",
        json={"decision": "approve", "note": "checked against the data", **body},
        headers=_auth(token),
    )


def _audit_actions(resource):
    from src.repositories import audit_repo

    rows, _ = audit_repo().query(limit=200)
    return sorted(r["action"] for r in rows if r.get("resource") == resource)


def test_finding_to_annotation_to_reader(tmp_path, monkeypatch, pg_engine):
    client, token = _setup(tmp_path, monkeypatch, pg_engine)
    created = _finding(client, token)
    assert created.status_code == 201, created.text
    proposal_id = created.json()["proposal_id"]
    listed = client.get("/api/memory/proposals", params={"target_kind": "semantic_model"}, headers=_auth(token))
    assert [p["id"] for p in listed.json()["proposals"]] == [proposal_id]
    semantic = listed.json()["proposals"][0]["semantic"]
    assert semantic["address"].endswith("dataset:orders/ai_context")
    assert semantic["base_text"] == "Use for sales."
    assert semantic["current_text"] == "Use for sales."
    assert semantic["new_text"] == "Sentinel 'N/A' stands in for null."
    memory_only = client.get("/api/memory/proposals", headers=_auth(token)).json()["proposals"]
    assert proposal_id not in [p["id"] for p in memory_only]
    decided = _approve(client, token, proposal_id)
    assert decided.status_code == 200, decided.text
    assert decided.json()["annotation"]["status"] == "active"
    assert decided.json()["item"] is None
    context = client.get(
        "/api/semantic-models/context",
        params={"selections": json.dumps([{"semantic_type": "dataset"}])},
        headers=_auth(token),
    )
    assert context.status_code == 200, context.text
    assert "Sentinel 'N/A' stands in for null." in str(context.json())
    reader = client.get("/api/semantic-models/retail/annotations", headers=_auth(token))
    assert reader.status_code == 200
    assert "base_text" not in reader.json()["annotations"][0]
    from src.repositories import audit_repo

    read_rows, _ = audit_repo().query(action="semantic_model.annotations_read", limit=50)
    assert len(read_rows) == 1


def test_a_semantic_decision_is_audited_as_semantic(tmp_path, monkeypatch, pg_engine):
    client, token = _setup(tmp_path, monkeypatch, pg_engine)
    proposal_id = _finding(client, token).json()["proposal_id"]
    annotation = _approve(client, token, proposal_id).json()["annotation"]
    assert _audit_actions(f"semantic_annotation:{annotation['id']}") == ["semantic_annotation.apply"]
    assert _audit_actions(f"improvement_proposal:{proposal_id}") == ["semantic_finding.submit"]
    rejected_id = _finding(client, token, new_text="Another caveat.").json()["proposal_id"]
    rejected = client.patch(
        f"/api/memory/proposals/{rejected_id}", json={"decision": "reject", "note": "no"}, headers=_auth(token)
    )
    assert rejected.status_code == 200, rejected.text
    assert rejected.json()["annotation"] is None
    assert _audit_actions(f"improvement_proposal:{rejected_id}") == [
        "semantic_finding.reject",
        "semantic_finding.submit",
    ]


def test_volatile_count_is_a_typed_422(tmp_path, monkeypatch, pg_engine):
    client, token = _setup(tmp_path, monkeypatch, pg_engine)
    resp = _finding(client, token, new_text="There are 62 current orders.")
    assert resp.status_code == 422
    assert resp.json()["detail"]["error"] == "volatile_count"
    assert resp.json()["detail"]["counts"][0]["number"] == "62"


def test_an_edited_volatile_count_is_a_typed_422_at_approval(tmp_path, monkeypatch, pg_engine):
    client, token = _setup(tmp_path, monkeypatch, pg_engine)
    proposal_id = _finding(client, token).json()["proposal_id"]
    resp = _approve(client, token, proposal_id, new_text="There are 62 current orders.")
    assert resp.status_code == 422
    assert resp.json()["detail"]["error"] == "volatile_count"
    assert resp.json()["detail"]["counts"][0]["number"] == "62"


def test_an_edited_text_is_what_gets_applied(tmp_path, monkeypatch, pg_engine):
    client, token = _setup(tmp_path, monkeypatch, pg_engine)
    proposal_id = _finding(client, token).json()["proposal_id"]
    decided = _approve(client, token, proposal_id, new_text="Sentinel 'NA' stands in for null.")
    assert decided.status_code == 200, decided.text
    assert decided.json()["annotation"]["text"] == "Sentinel 'NA' stands in for null."
    assert decided.json()["proposal"]["semantic"]["new_text"] == "Sentinel 'NA' stands in for null."


def test_approval_without_note_is_refused(tmp_path, monkeypatch, pg_engine):
    client, token = _setup(tmp_path, monkeypatch, pg_engine)
    proposal_id = _finding(client, token).json()["proposal_id"]
    resp = client.patch(f"/api/memory/proposals/{proposal_id}", json={"decision": "approve"}, headers=_auth(token))
    assert resp.status_code == 422
    assert resp.json()["detail"]["error"] == "verification_note_required"


def test_export_serves_effective_yaml_for_an_annotated_model(tmp_path, monkeypatch, pg_engine):
    client, token = _setup(tmp_path, monkeypatch, pg_engine)
    before = client.get("/api/semantic-models/retail.yaml", headers=_auth(token))
    text = 'Key: "value" # é'
    decided = _approve(client, token, _finding(client, token, new_text=text).json()["proposal_id"])
    assert decided.status_code == 200, decided.text
    after = client.get("/api/semantic-models/retail.yaml", headers=_auth(token))
    assert after.headers["ETag"] != before.headers["ETag"]
    doc = yaml.safe_load(after.text)
    assert text in doc["semantic_model"][0]["datasets"][0]["ai_context"]
    assert doc["semantic_model"][0]["datasets"][0]["ai_context"].startswith("Use for sales.")
    source = client.get("/api/semantic-models/retail.yaml", params={"layer": "source"}, headers=_auth(token))
    assert source.text == before.text


def test_search_never_returns_replaced_source_text(tmp_path, monkeypatch, pg_engine):
    client, token = _setup(tmp_path, monkeypatch, pg_engine)
    proposal_id = _finding(
        client,
        token,
        address=f"{MODEL_ID}#dataset:orders/description",
        op="replace_text",
        new_text="Orders, all channels",
    ).json()["proposal_id"]
    assert _approve(client, token, proposal_id).status_code == 200
    [model] = client.get("/api/semantic-models/search", params={"q": "retail"}, headers=_auth(token)).json()["models"]
    assert "Orders, all channels" in model["document"]
    assert "description: Orders\n" not in model["document"]


def test_switch_off_hides_annotations_from_readers(tmp_path, monkeypatch, pg_engine):
    client, token = _setup(tmp_path, monkeypatch, pg_engine)
    before = client.get("/api/semantic-models/retail.yaml", headers=_auth(token))
    assert _approve(client, token, _finding(client, token).json()["proposal_id"]).status_code == 200
    monkeypatch.setattr("src.semantic.effective.annotations_enabled", lambda: False)
    monkeypatch.setattr("app.api.semantic_annotations.annotations_enabled", lambda: False)
    off = client.get("/api/semantic-models/retail.yaml", headers=_auth(token))
    assert off.text == before.text
    assert off.headers["ETag"] == before.headers["ETag"]
    hidden = client.get("/api/semantic-models/retail/annotations", headers=_auth(token))
    assert hidden.status_code == 200
    assert hidden.json() == {"annotations": []}
    monkeypatch.setattr("src.semantic.effective.annotations_enabled", lambda: True)
    monkeypatch.setattr("app.api.semantic_annotations.annotations_enabled", lambda: True)
    on = yaml.safe_load(client.get("/api/semantic-models/retail.yaml", headers=_auth(token)).text)
    assert "Sentinel 'N/A' stands in for null." in on["semantic_model"][0]["datasets"][0]["ai_context"]
    restored = client.get("/api/semantic-models/retail/annotations", headers=_auth(token)).json()["annotations"]
    assert [a["text"] for a in restored] == ["Sentinel 'N/A' stands in for null."]


def test_model_annotations_follow_the_model_read_grant(tmp_path, monkeypatch, pg_engine):
    client, token = _setup(tmp_path, monkeypatch, pg_engine)
    created = _finding(client, token).json()
    assert _approve(client, token, created["proposal_id"]).status_code == 200
    analyst = _auth(_analyst())
    export_denied = client.get("/api/semantic-models/retail.yaml", headers=analyst)
    denied = client.get("/api/semantic-models/retail/annotations", headers=analyst)
    assert export_denied.status_code == 403
    assert (denied.status_code, denied.json()) == (403, export_denied.json())
    assert "Sentinel" not in denied.text
    assert "Use for sales." not in denied.text
    _grant_model_to_analyst()
    allowed = client.get("/api/semantic-models/retail/annotations", headers=analyst)
    assert allowed.status_code == 200, allowed.text
    [annotation] = allowed.json()["annotations"]
    assert set(annotation) == {"address", "op", "text", "proposal_id"}
    assert annotation == {
        "address": f"{MODEL_ID}#dataset:orders/ai_context",
        "op": "append_caveat",
        "text": "Sentinel 'N/A' stands in for null.",
        "proposal_id": created["proposal_id"],
    }
    assert "Use for sales." not in allowed.text


def test_an_unknown_model_answers_like_the_export(tmp_path, monkeypatch, pg_engine):
    client, token = _setup(tmp_path, monkeypatch, pg_engine)
    export = client.get("/api/semantic-models/nope.yaml", headers=_auth(token))
    resp = client.get("/api/semantic-models/nope/annotations", headers=_auth(token))
    assert (resp.status_code, resp.json()) == (404, export.json())


def test_admin_routes_refuse_a_non_admin(tmp_path, monkeypatch, pg_engine):
    client, _ = _setup(tmp_path, monkeypatch, pg_engine)
    analyst = _auth(_analyst())
    assert _finding(client, _analyst()).status_code == 403
    assert client.get("/api/admin/semantic-annotations", headers=analyst).status_code == 403
    assert client.get("/api/admin/semantic-annotations/sann_x", headers=analyst).status_code == 403


def test_admin_list_includes_base_text(tmp_path, monkeypatch, pg_engine):
    client, token = _setup(tmp_path, monkeypatch, pg_engine)
    assert _approve(client, token, _finding(client, token).json()["proposal_id"]).status_code == 200
    resp = client.get("/api/admin/semantic-annotations", headers=_auth(token))
    assert resp.status_code == 200
    [annotation] = resp.json()["annotations"]
    assert annotation["base_text"] == "Use for sales."
    one = client.get(f"/api/admin/semantic-annotations/{annotation['id']}", headers=_auth(token))
    assert one.json()["id"] == annotation["id"]
    assert one.json()["base_text"] == "Use for sales."
    filtered = client.get("/api/admin/semantic-annotations", params={"status": "retired"}, headers=_auth(token))
    assert filtered.json() == {"annotations": []}
    missing = client.get("/api/admin/semantic-annotations/sann_missing", headers=_auth(token))
    assert (missing.status_code, missing.json()["detail"]["error"]) == (404, "annotation_not_found")
    from src.repositories import audit_repo

    browsed, _ = audit_repo().query(action="semantic_annotations.browse", limit=50)
    assert len(browsed) >= 3


def test_switch_off_answers_feature_disabled(tmp_path, monkeypatch, pg_engine):
    client, token = _setup(tmp_path, monkeypatch, pg_engine)
    monkeypatch.setattr("src.semantic.annotation_review.annotations_enabled", lambda: False)
    monkeypatch.setattr("app.api.semantic_annotations.annotations_enabled", lambda: False)
    resp = _finding(client, token)
    assert (resp.status_code, resp.json()["detail"]["error"]) == (409, "feature_disabled")
    listed = client.get("/api/admin/semantic-annotations", headers=_auth(token))
    assert (listed.status_code, listed.json()["detail"]["error"]) == (409, "feature_disabled")
    one = client.get("/api/admin/semantic-annotations/sann_x", headers=_auth(token))
    assert (one.status_code, one.json()["detail"]["error"]) == (409, "feature_disabled")


def test_admin_routes_answer_requires_postgres_on_duckdb(tmp_path, monkeypatch, pg_engine):
    from tests.db_pg._parity_sweep_util import build_seeded_client

    client, token = build_seeded_client("duckdb", tmp_path, monkeypatch, pg_engine)
    monkeypatch.setattr("app.api.semantic_annotations.annotations_enabled", lambda: False)
    for resp in (
        _finding(client, token),
        client.get("/api/admin/semantic-annotations", headers=_auth(token)),
        client.get("/api/admin/semantic-annotations/sann_x", headers=_auth(token)),
    ):
        assert resp.status_code == 501, resp.text
        assert resp.json()["error"] == "requires_postgres_backend"


def test_a_glossary_correction_never_reaches_the_flat_glossary(tmp_path, monkeypatch, pg_engine):
    from src.repositories import glossary_repo
    from src.semantic.addresses import parse_address, read_text

    corrected = "A confirmed and paid customer purchase."
    client, token = _setup(tmp_path, monkeypatch, pg_engine)
    created = _finding(
        client, token, address=f"{MODEL_ID}#glossary:Order/definition", op="replace_text", new_text=corrected
    )
    assert created.status_code == 201, created.text
    assert _approve(client, token, created.json()["proposal_id"]).status_code == 200
    terms = glossary_repo().list(limit=50)
    assert [(t["term"], t["definition"]) for t in terms] == [("Order", "Old")]
    analyst = _auth(_analyst())
    listed = client.get("/api/glossary", headers=analyst)
    assert listed.status_code == 200, listed.text
    assert [t["term"] for t in listed.json()["terms"]] == ["Order"]
    assert corrected not in listed.text
    searched = client.get("/api/glossary/search", params={"q": "confirmed"}, headers=analyst)
    assert corrected not in searched.text
    one = client.get(f"/api/glossary/{terms[0]['id']}", headers=analyst)
    assert corrected not in one.text
    assert client.get("/api/semantic-models/retail.yaml", headers=analyst).status_code == 403
    _grant_model_to_analyst()
    export = client.get("/api/semantic-models/retail.yaml", headers=analyst)
    assert export.status_code == 200, export.text
    glossary = parse_address(f"{MODEL_ID}#glossary:Order/definition")
    assert read_text(yaml.safe_load(export.text), glossary) == corrected
    [annotation] = client.get("/api/semantic-models/retail/annotations", headers=analyst).json()["annotations"]
    assert annotation["text"] == corrected


def test_the_reader_listing_leaves_out_an_annotation_that_no_longer_applies(tmp_path, monkeypatch, pg_engine):
    client, token = _setup(tmp_path, monkeypatch, pg_engine)
    assert _approve(client, token, _finding(client, token).json()["proposal_id"]).status_code == 200
    before = client.get("/api/semantic-models/retail/annotations", headers=_auth(token)).json()["annotations"]
    assert len(before) == 1
    _rewrite_upstream(lambda doc: doc["semantic_model"][0]["datasets"][0].update(ai_context="Rewritten upstream."))
    after = client.get("/api/semantic-models/retail/annotations", headers=_auth(token))
    assert after.json()["annotations"] == []
    model = client.get("/api/semantic-models/retail.yaml", headers=_auth(token))
    assert "Sentinel" not in model.text


def test_a_source_gap_promotes_to_a_semantic_proposal_with_its_evidence(tmp_path, monkeypatch, pg_engine):
    from src.repositories import improvement_proposals_repo

    client, token = _setup(tmp_path, monkeypatch, pg_engine)
    gap = improvement_proposals_repo().create(
        action="create",
        subject="orders sentinel",
        target_kind="source_gap",
        payload={"title": "orders sentinel", "statement": "Treat N/A in orders as null."},
        created_by="improvement-agent",
        evidence=[
            {
                "evidence_kind": "signal",
                "source": "chat",
                "thread_id": "c1",
                "user_id": "u1",
                "signal_kind": "source_gap",
                "statement": "orders uses N/A for missing values",
                "evidence_quote": "quote",
            }
        ],
    )
    response = client.post(
        f"/api/memory/proposals/{gap['id']}/promotion",
        json={
            "to": "semantic_model",
            "address": f"{MODEL_ID}#dataset:orders/ai_context",
            "op": "append_caveat",
            "new_text": "Sentinel 'N/A' stands in for null.",
        },
        headers=_auth(token),
    )
    assert response.status_code == 200, response.text
    promoted = response.json()
    assert promoted["target_kind"] == "semantic_model" and promoted["id"] != gap["id"]
    assert sorted(e["evidence_kind"] for e in promoted["evidence"]) == ["reviewer", "signal"]
    closed = improvement_proposals_repo().get(gap["id"], reader=MemoryReader.organisation())
    assert (closed["status"], closed["policy_decision"]) == ("rejected", "promoted")
