from __future__ import annotations

from src.corporate_memory.scope import MemoryReader

import copy
import hashlib
from datetime import UTC, datetime

import pytest
import yaml

from tests.test_semantic_addresses import DOC

pytestmark = pytest.mark.pg

MODEL_ID = "git/repo-a/retail"
_ROW_KEYS = (
    "id",
    "slug",
    "name",
    "description",
    "document",
    "spec_version",
    "content_hash",
    "source",
    "source_ref",
    "status",
    "validation_errors",
    "validated_at",
)


def _setup(tmp_path, monkeypatch, pg_engine):
    from tests.db_pg._parity_sweep_util import build_seeded_client

    client, token = build_seeded_client("pg", tmp_path, monkeypatch, pg_engine)
    monkeypatch.setattr("src.semantic.effective.annotations_enabled", lambda: True)
    monkeypatch.setattr("src.semantic.scope_projection.annotations_enabled", lambda: True)
    monkeypatch.setattr("src.semantic.annotation_review.annotations_enabled", lambda: True)
    from src.repositories import semantic_model_repo
    from src.semantic.document_validation import SPEC_VERSION

    text = yaml.safe_dump(DOC, sort_keys=False)
    semantic_model_repo().upsert(
        id=MODEL_ID,
        slug="retail",
        name="retail",
        description=None,
        document=text,
        document_json=DOC,
        spec_version=SPEC_VERSION,
        content_hash=hashlib.sha256(text.encode()).hexdigest(),
        source="git",
        source_ref="repo-a",
        status="valid",
        validation_errors=None,
        validated_at=datetime.now(UTC),
    )
    return client, token


def _submit(**overrides):
    from src.semantic.annotation_review import submit_finding

    args = {
        "actor_id": "admin",
        "address": f"{MODEL_ID}#dataset:orders/ai_context",
        "action": "create",
        "op": "append_caveat",
        "new_text": "Sentinel 'N/A' stands in for null.",
        "statement": "Text columns use a sentinel instead of null.",
        "annotation_id": None,
        "supersedes_memory_item_ids": [],
    }
    args.update(overrides)
    return submit_finding(**args)


def _decide(proposal_id, **kw):
    from src.corporate_memory.review import decide

    return decide(proposal_id, actor_id="admin", **kw)


def _rewrite_upstream(mutate):
    from src.repositories import semantic_model_repo

    changed = copy.deepcopy(DOC)
    mutate(changed)
    row = semantic_model_repo().get(MODEL_ID)
    semantic_model_repo().upsert(**{**{k: row[k] for k in _ROW_KEYS}, "document_json": changed})


def test_finding_opens_a_semantic_proposal(tmp_path, monkeypatch, pg_engine):
    _setup(tmp_path, monkeypatch, pg_engine)
    proposal = _submit()
    assert proposal["target_kind"] == "semantic_model"
    assert proposal["status"] == "unverified"
    assert proposal["payload"]["base_text"] == "Use for sales."
    assert proposal["payload"]["probe_verdict"] == "not_runnable"
    assert proposal["payload"]["domain_ids"] == []
    assert proposal["evidence"][0]["evidence_kind"] == "reviewer"


def test_approval_needs_a_verification_note(tmp_path, monkeypatch, pg_engine):
    from src.corporate_memory.review import ReviewError

    _setup(tmp_path, monkeypatch, pg_engine)
    proposal = _submit()
    with pytest.raises(ReviewError) as exc:
        _decide(proposal["id"], decision="approve", note="  ")
    assert (exc.value.code, exc.value.status) == ("verification_note_required", 422)


def test_approval_writes_an_annotation_readers_see(tmp_path, monkeypatch, pg_engine):
    from src.repositories import semantic_model_repo
    from src.semantic.effective import caveats_of, effective_row

    _setup(tmp_path, monkeypatch, pg_engine)
    proposal = _submit()
    result = _decide(proposal["id"], decision="approve", note="Checked: 4 columns hold 'N/A', none hold NULL.")
    assert result["annotation"]["status"] == "active"
    assert result["proposal"]["status"] == "applied"
    assert result["item"] is None
    row = effective_row(semantic_model_repo().get(MODEL_ID))
    assert caveats_of(row["document_json"]["semantic_model"][0]["datasets"][0], row["annotation_ids"]) == [
        "Sentinel 'N/A' stands in for null."
    ]


def test_approval_is_audited(tmp_path, monkeypatch, pg_engine):
    from src.repositories import audit_repo

    _setup(tmp_path, monkeypatch, pg_engine)
    proposal = _submit()
    annotation = _decide(proposal["id"], decision="approve", note="checked")["annotation"]
    rows, _ = audit_repo().query(action="semantic_annotation.apply", limit=10)
    assert [r["resource"] for r in rows] == [f"semantic_annotation:{annotation['id']}"]


def test_a_rejection_writes_nothing(tmp_path, monkeypatch, pg_engine):
    from src.repositories import semantic_annotations_repo

    _setup(tmp_path, monkeypatch, pg_engine)
    proposal = _submit()
    result = _decide(proposal["id"], decision="reject", note=None)
    assert result["proposal"]["status"] == "rejected"
    assert result["annotation"] is None
    assert semantic_annotations_repo().list(model_id=MODEL_ID) == []


def test_edit_then_approve_uses_the_edited_text(tmp_path, monkeypatch, pg_engine):
    _setup(tmp_path, monkeypatch, pg_engine)
    proposal = _submit()
    result = _decide(proposal["id"], decision="approve", note="checked", edits={"new_text": "Edited caveat."})
    assert result["annotation"]["text"] == "Edited caveat."
    assert result["proposal"]["payload"]["new_text"] == "Edited caveat."


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
def test_paragraphs_survive_submit_approve_and_read(tmp_path, monkeypatch, pg_engine, newline):
    from src.repositories import semantic_model_repo
    from src.semantic.effective import caveats_of, effective_row

    _setup(tmp_path, monkeypatch, pg_engine)
    text = f"  First paragraph.{newline}{newline}Second paragraph.{newline}"
    proposal = _submit(new_text=text)
    assert proposal["payload"]["new_text"] == "First paragraph.\n\nSecond paragraph."
    result = _decide(proposal["id"], decision="approve", note="checked")
    assert result["annotation"]["text"] == "First paragraph.\n\nSecond paragraph."
    row = effective_row(semantic_model_repo().get(MODEL_ID))
    assert caveats_of(row["document_json"]["semantic_model"][0]["datasets"][0], row["annotation_ids"]) == [
        "First paragraph.\n\nSecond paragraph."
    ]


def test_memory_fields_cannot_edit_a_semantic_proposal(tmp_path, monkeypatch, pg_engine):
    from src.corporate_memory.review import ReviewError

    _setup(tmp_path, monkeypatch, pg_engine)
    proposal = _submit()
    with pytest.raises(ReviewError) as exc:
        _decide(proposal["id"], decision="approve", note="checked", edits={"statement": "x"})
    assert exc.value.code == "fields_not_editable"


def test_volatile_counts_are_refused_at_submit_and_at_edit(tmp_path, monkeypatch, pg_engine):
    from src.semantic.annotation_review import AnnotationReviewError

    from src.corporate_memory.review import ReviewError

    _setup(tmp_path, monkeypatch, pg_engine)
    with pytest.raises(AnnotationReviewError) as exc:
        _submit(new_text="There are 62 current orders.")
    assert exc.value.code == "volatile_count"
    assert exc.value.detail["counts"][0]["number"] == "62"
    proposal = _submit()
    with pytest.raises(ReviewError) as exc2:
        _decide(proposal["id"], decision="approve", note="checked", edits={"new_text": "Only 62 orders."})
    assert exc2.value.code == "volatile_count"


def test_a_changed_base_makes_the_proposal_stale(tmp_path, monkeypatch, pg_engine):
    from src.corporate_memory.review import ReviewError

    _setup(tmp_path, monkeypatch, pg_engine)
    proposal = _submit()
    _rewrite_upstream(lambda doc: doc["semantic_model"][0]["datasets"][0].update(ai_context="Rewritten upstream."))
    with pytest.raises(ReviewError) as exc:
        _decide(proposal["id"], decision="approve", note="checked")
    assert exc.value.code == "base_changed"


def test_the_base_hash_is_the_stored_text_not_the_effective_text(tmp_path, monkeypatch, pg_engine):
    from src.semantic.addresses import text_hash

    _setup(tmp_path, monkeypatch, pg_engine)
    _decide(_submit()["id"], decision="approve", note="checked")
    second = _submit(new_text="Dates are UTC.")
    assert second["payload"]["base_hash"] == text_hash("Use for sales.")
    assert second["payload"]["base_text"] == "Use for sales."
    assert "Sentinel 'N/A' stands in for null." in second["payload"]["current_text"]
    result = _decide(second["id"], decision="approve", note="checked")
    assert result["annotation"]["base_hash"] == text_hash("Use for sales.")
    assert result["annotation"]["base_text"] == "Use for sales."


def test_two_spellings_of_one_object_are_one_address(tmp_path, monkeypatch, pg_engine):
    from src.semantic.annotation_review import AnnotationReviewError

    _setup(tmp_path, monkeypatch, pg_engine)
    first = _submit(address=f"{MODEL_ID}#dataset:orders/description", op="replace_text", new_text="A")
    assert first["payload"]["address"] == f"{MODEL_ID}#dataset:orders/description"
    with pytest.raises(AnnotationReviewError) as exc:
        _submit(address=f"{MODEL_ID}#dataset:ORDERS/description", op="replace_text", new_text="B")
    assert exc.value.code == "duplicate_open_proposal"


def test_a_model_level_attribute_uses_the_model_segment(tmp_path, monkeypatch, pg_engine):
    from src.repositories import semantic_model_repo
    from src.semantic.effective import effective_row

    _setup(tmp_path, monkeypatch, pg_engine)
    proposal = _submit(address=f"{MODEL_ID}#model/description", op="replace_text", new_text="Retail, all regions")
    assert proposal["payload"]["address"] == f"{MODEL_ID}#model/description"
    _decide(proposal["id"], decision="approve", note="checked")
    row = effective_row(semantic_model_repo().get(MODEL_ID))
    assert row["document_json"]["semantic_model"][0]["description"] == "Retail, all regions"


def test_replace_on_a_structured_ai_context_is_refused_at_submit(tmp_path, monkeypatch, pg_engine):
    from src.semantic.annotation_review import AnnotationReviewError

    _setup(tmp_path, monkeypatch, pg_engine)
    with pytest.raises(AnnotationReviewError) as exc:
        _submit(address=f"{MODEL_ID}#dataset:orders/field:status/ai_context", op="replace_text", new_text="x")
    assert exc.value.code == "op_not_allowed_for_attribute"


def test_a_second_live_replace_on_one_address_is_refused(tmp_path, monkeypatch, pg_engine):
    from src.semantic.annotation_review import AnnotationReviewError

    from src.corporate_memory.review import ReviewError

    _setup(tmp_path, monkeypatch, pg_engine)
    address = f"{MODEL_ID}#dataset:orders/description"
    first = _submit(address=address, op="replace_text", new_text="Orders, all channels")
    with pytest.raises(AnnotationReviewError) as exc:
        _submit(address=address, op="replace_text", new_text="Other")
    assert exc.value.code == "duplicate_open_proposal"
    _decide(first["id"], decision="approve", note="checked")
    second = _submit(address=address, op="replace_text", new_text="Other")
    with pytest.raises(ReviewError) as exc2:
        _decide(second["id"], decision="approve", note="checked")
    assert (exc2.value.code, exc2.value.status) == ("duplicate_live_annotation", 409)


def test_a_racing_live_replace_is_a_conflict_not_a_crash(tmp_path, monkeypatch, pg_engine):
    from src.corporate_memory.review import ReviewError
    from src.repositories import semantic_annotations_repo

    _setup(tmp_path, monkeypatch, pg_engine)
    address = f"{MODEL_ID}#dataset:orders/description"
    first = _submit(address=address, op="replace_text", new_text="Orders, all channels")
    _decide(first["id"], decision="approve", note="checked")
    second = _submit(address=address, op="replace_text", new_text="Other")
    repo_class = type(semantic_annotations_repo())
    monkeypatch.setattr(repo_class, "has_live_replace", lambda self, address, conn=None: False)
    with pytest.raises(ReviewError) as exc:
        _decide(second["id"], decision="approve", note="checked")
    assert (exc.value.code, exc.value.status) == ("duplicate_live_annotation", 409)
    assert len(semantic_annotations_repo().list(model_id=MODEL_ID)) == 1


def test_update_supersedes_and_retire_retires(tmp_path, monkeypatch, pg_engine):
    from src.repositories import semantic_annotations_repo

    _setup(tmp_path, monkeypatch, pg_engine)
    created = _decide(_submit()["id"], decision="approve", note="checked")["annotation"]
    update = _submit(action="update", annotation_id=created["id"], new_text="Sentinel 'N/A' or '-' means null.")
    updated = _decide(update["id"], decision="approve", note="checked")["annotation"]
    assert updated["supersedes_id"] == created["id"]
    assert semantic_annotations_repo().get(created["id"])["status"] == "superseded"
    retire = _submit(action="retire", annotation_id=updated["id"], op=None, new_text=None)
    _decide(retire["id"], decision="approve", note="source fixed upstream")
    assert semantic_annotations_repo().get(updated["id"])["status"] == "retired"


def _rename_orders(doc):
    doc["semantic_model"][0]["datasets"][0]["name"] = "Orders"


def test_a_case_only_rename_keeps_update_and_retire_working(tmp_path, monkeypatch, pg_engine):
    from src.repositories import semantic_annotations_repo

    _setup(tmp_path, monkeypatch, pg_engine)
    caveat = _decide(_submit()["id"], decision="approve", note="checked")["annotation"]
    replaced = _decide(
        _submit(address=f"{MODEL_ID}#dataset:orders/description", op="replace_text", new_text="Orders, all channels")[
            "id"
        ],
        decision="approve",
        note="checked",
    )["annotation"]
    _rewrite_upstream(_rename_orders)
    update = _submit(
        action="update",
        annotation_id=caveat["id"],
        address=f"{MODEL_ID}#dataset:Orders/ai_context",
        new_text="Sentinel 'N/A' or '-' means null.",
    )
    updated = _decide(update["id"], decision="approve", note="checked")["annotation"]
    assert updated["supersedes_id"] == caveat["id"]
    assert semantic_annotations_repo().get(caveat["id"])["status"] == "superseded"
    retire = _submit(
        action="retire",
        annotation_id=replaced["id"],
        address=f"{MODEL_ID}#dataset:Orders/description",
        op=None,
        new_text=None,
    )
    _decide(retire["id"], decision="approve", note="source fixed upstream")
    assert semantic_annotations_repo().get(replaced["id"])["status"] == "retired"


def test_an_update_naming_another_object_is_still_a_mismatch(tmp_path, monkeypatch, pg_engine):
    from src.semantic.annotation_review import AnnotationReviewError

    _setup(tmp_path, monkeypatch, pg_engine)
    caveat = _decide(_submit()["id"], decision="approve", note="checked")["annotation"]
    with pytest.raises(AnnotationReviewError) as exc:
        _submit(
            action="update",
            annotation_id=caveat["id"],
            address=f"{MODEL_ID}#metric:revenue/ai_context",
            new_text="Gross only.",
        )
    assert (exc.value.code, exc.value.status) == ("address_mismatch", 422)


@pytest.mark.parametrize("racing", [False, True])
def test_a_second_replace_on_a_recased_address_is_refused(tmp_path, monkeypatch, pg_engine, racing):
    from src.corporate_memory.review import ReviewError
    from src.repositories import semantic_annotations_repo

    _setup(tmp_path, monkeypatch, pg_engine)
    first = _submit(address=f"{MODEL_ID}#dataset:orders/description", op="replace_text", new_text="All channels")
    _decide(first["id"], decision="approve", note="checked")
    _rewrite_upstream(_rename_orders)
    second = _submit(address=f"{MODEL_ID}#dataset:Orders/description", op="replace_text", new_text="Other")
    assert second["payload"]["address"] == f"{MODEL_ID}#dataset:Orders/description"
    if racing:
        repo_class = type(semantic_annotations_repo())
        monkeypatch.setattr(repo_class, "has_live_replace", lambda self, address, conn=None: False)
    with pytest.raises(ReviewError) as exc:
        _decide(second["id"], decision="approve", note="checked")
    assert (exc.value.code, exc.value.status) == ("duplicate_live_annotation", 409)
    assert len(semantic_annotations_repo().list(model_id=MODEL_ID)) == 1


def test_a_retire_still_applies_after_the_source_text_moved(tmp_path, monkeypatch, pg_engine):
    from src.repositories import semantic_annotations_repo

    _setup(tmp_path, monkeypatch, pg_engine)
    created = _decide(_submit()["id"], decision="approve", note="checked")["annotation"]
    retire = _submit(action="retire", annotation_id=created["id"], op=None, new_text=None)
    _rewrite_upstream(lambda doc: doc["semantic_model"][0]["datasets"][0].update(ai_context="Rewritten upstream."))
    _decide(retire["id"], decision="approve", note="source fixed upstream")
    assert semantic_annotations_repo().get(created["id"])["status"] == "retired"


def test_an_applied_semantic_proposal_cannot_be_applied_again(tmp_path, monkeypatch, pg_engine):
    from src.corporate_memory.review import ReviewError
    from src.repositories import semantic_annotations_repo

    _setup(tmp_path, monkeypatch, pg_engine)
    proposal = _submit()
    _decide(proposal["id"], decision="approve", note="checked")
    with pytest.raises(ReviewError) as exc:
        _decide(proposal["id"], decision="approve", note="checked")
    assert exc.value.code == "proposal_not_open"
    assert len(semantic_annotations_repo().list(model_id=MODEL_ID)) == 1


def test_a_curator_cannot_decide_a_semantic_proposal(tmp_path, monkeypatch, pg_engine):
    from src.corporate_memory.review import ReviewError
    from src.repositories import improvement_proposals_repo

    _setup(tmp_path, monkeypatch, pg_engine)
    proposal = improvement_proposals_repo().create(
        target_kind="semantic_model",
        action="create",
        subject="x",
        payload={"domain_ids": ["md_finance"]},
    )
    with pytest.raises(ReviewError) as exc:
        _decide(proposal["id"], decision="reject", curated={"md_finance"})
    assert exc.value.code == "not_a_curator"


def test_a_malformed_payload_is_a_typed_error(tmp_path, monkeypatch, pg_engine):
    from src.corporate_memory.review import ReviewError
    from src.repositories import improvement_proposals_repo

    _setup(tmp_path, monkeypatch, pg_engine)
    proposal = improvement_proposals_repo().create(
        target_kind="semantic_model", action="create", subject="x", payload={"domain_ids": []}
    )
    with pytest.raises(ReviewError) as exc:
        _decide(proposal["id"], decision="approve", note="checked")
    assert (exc.value.code, exc.value.status) == ("model_not_found", 404)
    broken = improvement_proposals_repo().create(
        target_kind="semantic_model",
        action="create",
        subject="x",
        payload={"model_id": MODEL_ID, "address": "nonsense", "op": "append_caveat"},
    )
    with pytest.raises(ReviewError) as exc2:
        _decide(broken["id"], decision="approve", note="checked")
    assert (exc2.value.code, exc2.value.status) == ("invalid_payload", 422)


def test_an_unknown_target_kind_is_never_applied_as_memory(tmp_path, monkeypatch, pg_engine):
    from src.corporate_memory.review import ReviewError
    from src.repositories import improvement_proposals_repo, memory_items_repo

    _setup(tmp_path, monkeypatch, pg_engine)
    proposal = improvement_proposals_repo().create(
        target_kind="dashboard",
        action="create",
        subject="x",
        payload={"title": "t", "statement": "s", "domain_ids": []},
    )
    with pytest.raises(ReviewError) as exc:
        _decide(proposal["id"], decision="approve")
    assert (exc.value.code, exc.value.status) == ("unsupported_target_kind", 422)
    assert memory_items_repo().count(reader=MemoryReader.organisation()) == 0


def test_agnes_owned_models_are_refused(tmp_path, monkeypatch, pg_engine):
    from src.semantic.annotation_review import AnnotationReviewError

    from src.repositories import semantic_model_repo

    _setup(tmp_path, monkeypatch, pg_engine)
    row = semantic_model_repo().get(MODEL_ID)
    keys = [k for k in _ROW_KEYS if k not in ("id", "source", "source_ref")]
    semantic_model_repo().upsert(
        **{k: row[k] for k in keys},
        document_json=row["document_json"],
        id="manual/_/retail",
        source="manual",
        source_ref=None,
    )
    with pytest.raises(AnnotationReviewError) as exc:
        _submit(address="manual/_/retail#dataset:orders/ai_context")
    assert exc.value.code == "model_not_source_owned"


def test_a_disabled_switch_refuses_submission(tmp_path, monkeypatch, pg_engine):
    from src.semantic.annotation_review import AnnotationReviewError

    _setup(tmp_path, monkeypatch, pg_engine)
    monkeypatch.setattr("src.semantic.annotation_review.annotations_enabled", lambda: False)
    with pytest.raises(AnnotationReviewError) as exc:
        _submit()
    assert exc.value.code == "feature_disabled"


def test_semantic_proposals_are_never_auto_applied(tmp_path, monkeypatch, pg_engine):
    from src.corporate_memory.review import ReviewError

    _setup(tmp_path, monkeypatch, pg_engine)
    proposal = _submit()
    with pytest.raises(ReviewError) as exc:
        _decide(proposal["id"], decision="approve", note="checked", policy_decision="auto")
    assert exc.value.code == "policy_declined"


def test_the_memory_queue_stays_memory_only(tmp_path, monkeypatch, pg_engine):
    from src.repositories import improvement_proposals_repo

    _setup(tmp_path, monkeypatch, pg_engine)
    proposal = _submit()
    repo = improvement_proposals_repo()
    assert proposal["id"] not in {p["id"] for p in repo.list(reader=MemoryReader.organisation())}
    assert [p["id"] for p in repo.list(target_kind="semantic_model", reader=MemoryReader.organisation())] == [
        proposal["id"]
    ]


def test_a_decision_reprojects_the_model_source_scope(tmp_path, monkeypatch, pg_engine):
    calls = []
    _setup(tmp_path, monkeypatch, pg_engine)
    monkeypatch.setattr("src.semantic.scope_projection.project_source_scope", lambda *scope: calls.append(scope))
    proposal = _submit()
    _decide(proposal["id"], decision="approve", note="checked")
    assert calls == [("git", "repo-a")]


@pytest.mark.parametrize("decision", ["approve", "reject"])
def test_a_disabled_switch_leaves_a_proposal_pending(tmp_path, monkeypatch, pg_engine, decision):
    from src.corporate_memory.review import ReviewError
    from src.repositories import improvement_proposals_repo, semantic_annotations_repo

    _setup(tmp_path, monkeypatch, pg_engine)
    proposal = _submit()
    monkeypatch.setattr("src.semantic.annotation_review.annotations_enabled", lambda: False)
    with pytest.raises(ReviewError) as exc:
        _decide(proposal["id"], decision=decision, note="checked")
    assert (exc.value.code, exc.value.status) == ("feature_disabled", 409)
    assert (
        improvement_proposals_repo().get(proposal["id"], reader=MemoryReader.organisation())["status"] == "unverified"
    )
    assert semantic_annotations_repo().list(model_id=MODEL_ID) == []
