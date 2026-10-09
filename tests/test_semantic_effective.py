import copy

import yaml

from src.semantic import effective
from src.semantic.addresses import AddressError, parse_address, read_text, text_hash
from src.semantic.document_validation import validate_document
from tests.test_semantic_addresses import DOC, MODEL_ID


def _base_hash(address):
    try:
        return text_hash(read_text(DOC, parse_address(f"{MODEL_ID}#{address}")))
    except AddressError:
        return "h"


def _ann(id_, address, op, text):
    return {
        "id": id_,
        "address": f"{MODEL_ID}#{address}",
        "op": op,
        "text": text,
        "proposal_id": f"p_{id_}",
        "base_hash": _base_hash(address),
    }


ANNOTATIONS = [
    _ann("a1", "dataset:orders/ai_context", "append_caveat", "Sentinel 'N/A' means null."),
    _ann("a2", "dataset:orders/field:status/ai_context", "append_caveat", "Always 0; meaningless."),
    _ann("a3", "dataset:orders/description", "replace_text", "Orders, all channels"),
    _ann("a4", "glossary:Order/definition", "replace_text", "A confirmed order."),
    _ann("a5", "metric:revenue/ai_context", "append_caveat", "Excludes refunds."),
]


def test_apply_merges_every_kind_and_leaves_the_input_untouched():
    original = copy.deepcopy(DOC)
    out = effective.apply_annotations(DOC, ANNOTATIONS)
    assert DOC == original
    dataset = out["semantic_model"][0]["datasets"][0]
    assert dataset["ai_context"].endswith("Sentinel 'N/A' means null.")
    assert dataset["description"] == "Orders, all channels"
    assert effective.caveats_of(dataset) == ["Sentinel 'N/A' means null."]
    assert effective.caveats_of(dataset["fields"][0]) == ["Always 0; meaningless."]
    assert effective.caveats_of(out["semantic_model"][0]["metrics"][0]) == ["Excludes refunds."]
    owners = effective.annotations_of(out["semantic_model"][0])
    assert [a["id"] for a in owners] == ["a4"]


def test_effective_document_still_validates():
    out = effective.apply_annotations(DOC, ANNOTATIONS)
    result = validate_document(yaml.safe_dump(out, sort_keys=False, allow_unicode=True))
    assert result.ok, result.errors


def test_yaml_significant_text_still_validates():
    tricky = [_ann("t1", "dataset:orders/ai_context", "append_caveat", 'Key: "value" # not a comment — é')]
    out = effective.apply_annotations(DOC, tricky)
    dumped = yaml.safe_dump(out, sort_keys=False, allow_unicode=True)
    assert validate_document(dumped).ok
    assert yaml.safe_load(dumped) == out


def test_an_unresolvable_annotation_is_skipped():
    out = effective.apply_annotations(DOC, [_ann("x", "dataset:gone/ai_context", "append_caveat", "lost")])
    assert out == DOC


def test_effective_hash_is_the_stored_hash_without_annotations():
    assert effective.effective_hash("abc", []) == "abc"
    assert effective.effective_hash("abc", ["b", "a"]) == effective.effective_hash("abc", ["a", "b"])
    assert effective.effective_hash("abc", ["a"]) != "abc"


def _row():
    return {"id": MODEL_ID, "content_hash": "h", "document_json": copy.deepcopy(DOC), "status": "valid"}


def test_effective_rows_applies_and_rehashes(monkeypatch):
    monkeypatch.setattr(effective, "annotations_enabled", lambda: True)
    monkeypatch.setattr(effective, "active_annotations_by_model", lambda ids: {MODEL_ID: ANNOTATIONS[:1]})
    [row] = effective.effective_rows([_row()])
    assert row["document_content_hash"] == "h"
    assert row["content_hash"] == effective.effective_hash("h", ["a1"])
    assert row["annotation_ids"] == ["a1"]
    assert effective.caveats_of(row["document_json"]["semantic_model"][0]["datasets"][0])


def test_raw_document_and_model_description_follow_the_annotations(monkeypatch):
    monkeypatch.setattr(effective, "annotations_enabled", lambda: True)
    ann = _ann("d1", "model/description", "replace_text", "Retail, all channels")
    monkeypatch.setattr(effective, "active_annotations_by_model", lambda ids: {MODEL_ID: [ann]})
    row = {**_row(), "slug": "retail", "description": "Retail model", "document": "stored: yaml"}
    [out] = effective.effective_rows([row])
    assert out["description"] == "Retail, all channels"
    assert yaml.safe_load(out["document"])["semantic_model"][0]["description"] == "Retail, all channels"


def test_switch_off_returns_rows_unchanged(monkeypatch):
    monkeypatch.setattr(effective, "annotations_enabled", lambda: False)
    original = _row()
    [row] = effective.effective_rows([copy.deepcopy(original)])
    assert row["document_json"] == original["document_json"]
    assert row["content_hash"] == "h"
    assert row["document_content_hash"] == "h"
    assert row["annotation_ids"] == []


def test_duckdb_backend_returns_rows_unchanged(monkeypatch):
    from src.repositories import RequiresPostgresBackend

    def raising():
        raise RequiresPostgresBackend("semantic_annotations")

    monkeypatch.setattr(effective, "annotations_enabled", lambda: True)
    monkeypatch.setattr("src.repositories.semantic_annotations_repo", raising)
    [row] = effective.effective_rows([_row()])
    assert row["content_hash"] == "h"


def test_an_annotation_whose_base_changed_is_not_applied():
    changed = copy.deepcopy(DOC)
    changed["semantic_model"][0]["datasets"][0]["description"] = "Orders, rewritten upstream"
    kept = _ann("k1", "dataset:orders/ai_context", "append_caveat", "Excludes refunds.")
    stale = _ann("s1", "dataset:orders/description", "replace_text", "Orders, all channels")
    stale["status"] = "active"
    out = effective.apply_annotations(changed, [stale, kept])
    dataset = out["semantic_model"][0]["datasets"][0]
    assert dataset["description"] == "Orders, rewritten upstream"
    assert dataset["ai_context"].endswith("Excludes refunds.")
    assert [a["id"] for a in effective.annotations_of(dataset)] == ["k1"]
    assert stale["status"] == "active"


def test_two_caveats_on_one_attribute_both_apply():
    first = _ann("c1", "dataset:orders/ai_context", "append_caveat", "One.")
    second = _ann("c2", "dataset:orders/ai_context", "append_caveat", "Two.")
    out = effective.apply_annotations(DOC, [first, second])
    assert effective.caveats_of(out["semantic_model"][0]["datasets"][0]) == ["One.", "Two."]
