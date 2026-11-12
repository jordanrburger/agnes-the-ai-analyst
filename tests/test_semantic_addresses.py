import copy
import json

import pytest

from src.semantic.addresses import (
    AddressError,
    canonical,
    check_op,
    parse_address,
    provenance_owner,
    read_text,
    select_model,
    text_hash,
    write_text,
)
from src.semantic.document_validation import SPEC_VERSION

DOC = {
    "version": SPEC_VERSION,
    "semantic_model": [
        {
            "name": "retail",
            "description": "Retail model",
            "custom_extensions": [
                {"vendor_name": "AGNES", "data": json.dumps({"glossary": [{"term": "Order", "definition": "Old"}]})}
            ],
            "datasets": [
                {
                    "name": "orders",
                    "source": "db.public.orders",
                    "description": "Orders",
                    "ai_context": "Use for sales.",
                    "fields": [
                        {
                            "name": "status",
                            "description": "Order status",
                            "ai_context": {"instructions": "Codes", "synonyms": ["state"]},
                            "expression": {"dialects": [{"dialect": "ANSI_SQL", "expression": "status"}]},
                        },
                        {
                            "name": "close date",
                            "expression": {"dialects": [{"dialect": "ANSI_SQL", "expression": "close_date"}]},
                        },
                    ],
                }
            ],
            "metrics": [
                {"name": "revenue", "expression": {"dialects": [{"dialect": "ANSI_SQL", "expression": "SUM(x)"}]}}
            ],
            "relationships": [],
        }
    ],
}

MODEL_ID = "git/repo-a/retail"


def test_parse_round_trips_and_encodes_names():
    address = parse_address(f"{MODEL_ID}#dataset:orders/field:close%20date/ai_context")
    assert address.model_id == MODEL_ID
    assert address.segments == (("dataset", "orders"), ("field", "close date"))
    assert address.attribute == "ai_context"
    assert address.model_slug == "retail"
    assert str(address) == f"{MODEL_ID}#dataset:orders/field:close%20date/ai_context"


@pytest.mark.parametrize(
    "text",
    [
        "no-hash",
        f"{MODEL_ID}#",
        f"{MODEL_ID}#field:x/ai_context",
        f"{MODEL_ID}#dataset:orders/metric:x/ai_context",
        f"{MODEL_ID}#dataset:/ai_context",
        f"{MODEL_ID}#dataset:orders/colour",
        f"{MODEL_ID}#glossary:Order/description",
        f"{MODEL_ID}#dataset:orders/definition",
        f"{MODEL_ID}#relationship:a_b/description",
        f"{MODEL_ID}#description",
        f"{MODEL_ID}#ai_context",
        f"{MODEL_ID}#model/definition",
        f"{MODEL_ID}#model:x/description",
        f"{MODEL_ID}#model/dataset:orders/description",
        f"{MODEL_ID}#dataset:orders/model/description",
    ],
)
def test_invalid_addresses_are_refused(text):
    with pytest.raises(AddressError) as exc:
        parse_address(text)
    assert exc.value.code == "invalid_address"


def test_model_level_attributes_use_the_explicit_model_segment():
    address = parse_address(f"{MODEL_ID}#model/description")
    assert address.segments == (("model", ""),)
    assert address.attribute == "description"
    assert str(address) == f"{MODEL_ID}#model/description"
    assert parse_address(f"{MODEL_ID}#model/ai_context").attribute == "ai_context"


def test_append_is_only_for_ai_context():
    with pytest.raises(AddressError) as exc:
        check_op(parse_address(f"{MODEL_ID}#dataset:orders/description"), "append_caveat")
    assert exc.value.code == "op_not_allowed_for_attribute"
    check_op(parse_address(f"{MODEL_ID}#dataset:orders/ai_context"), "append_caveat")
    check_op(parse_address(f"{MODEL_ID}#glossary:Order/definition"), "replace_text")


def test_read_text_covers_every_attribute_shape():
    doc = copy.deepcopy(DOC)
    assert read_text(doc, parse_address(f"{MODEL_ID}#model/description")) == "Retail model"
    assert read_text(doc, parse_address(f"{MODEL_ID}#dataset:orders/ai_context")) == "Use for sales."
    assert read_text(doc, parse_address(f"{MODEL_ID}#dataset:orders/field:status/ai_context")) == "Codes"
    assert read_text(doc, parse_address(f"{MODEL_ID}#dataset:orders/field:close%20date/ai_context")) == ""
    assert read_text(doc, parse_address(f"{MODEL_ID}#glossary:order/definition")) == "Old"


def test_missing_objects_raise_address_not_found():
    with pytest.raises(AddressError) as exc:
        read_text(copy.deepcopy(DOC), parse_address(f"{MODEL_ID}#dataset:nope/description"))
    assert exc.value.code == "address_not_found"


def test_append_to_string_structured_and_missing_ai_context():
    doc = copy.deepcopy(DOC)
    write_text(
        doc, parse_address(f"{MODEL_ID}#dataset:orders/ai_context"), "append_caveat", "Sentinel 'N/A' means null."
    )
    write_text(doc, parse_address(f"{MODEL_ID}#dataset:orders/field:status/ai_context"), "append_caveat", "Always 0.")
    write_text(
        doc,
        parse_address(f"{MODEL_ID}#dataset:orders/field:close%20date/ai_context"),
        "append_caveat",
        "No signed date.",
    )
    dataset = doc["semantic_model"][0]["datasets"][0]
    assert dataset["ai_context"] == "Use for sales.\nSentinel 'N/A' means null."
    assert dataset["fields"][0]["ai_context"] == {"instructions": "Codes\nAlways 0.", "synonyms": ["state"]}
    assert dataset["fields"][1]["ai_context"] == {"instructions": "No signed date."}


def test_replace_description_and_glossary_definition():
    doc = copy.deepcopy(DOC)
    write_text(doc, parse_address(f"{MODEL_ID}#dataset:orders/description"), "replace_text", "Orders, all channels")
    write_text(doc, parse_address(f"{MODEL_ID}#glossary:Order/definition"), "replace_text", "New")
    assert doc["semantic_model"][0]["datasets"][0]["description"] == "Orders, all channels"
    data = json.loads(doc["semantic_model"][0]["custom_extensions"][0]["data"])
    assert data["glossary"][0]["definition"] == "New"


def test_replace_refuses_a_structured_ai_context():
    with pytest.raises(AddressError) as exc:
        write_text(
            copy.deepcopy(DOC),
            parse_address(f"{MODEL_ID}#dataset:orders/field:status/ai_context"),
            "replace_text",
            "x",
        )
    assert exc.value.code == "op_not_allowed_for_attribute"


def test_glossary_provenance_lives_on_the_model():
    doc = copy.deepcopy(DOC)
    owner = provenance_owner(doc, parse_address(f"{MODEL_ID}#glossary:Order/definition"))
    assert owner is doc["semantic_model"][0]


def test_single_model_document_resolves_whatever_the_slug():
    doc = copy.deepcopy(DOC)
    assert select_model(doc, "retail-1a2b")["name"] == "retail"
    address = parse_address("keboola_metastore/conn-1/retail-1a2b#dataset:orders/description")
    assert read_text(doc, address) == "Orders"


def test_model_level_write_and_canonical():
    doc = copy.deepcopy(DOC)
    address = parse_address(f"{MODEL_ID}#model/ai_context")
    write_text(doc, address, "append_caveat", "Model caveat.")
    assert doc["semantic_model"][0]["ai_context"] == {"instructions": "Model caveat."}
    write_text(doc, parse_address(f"{MODEL_ID}#model/description"), "replace_text", "New desc")
    assert doc["semantic_model"][0]["description"] == "New desc"
    assert provenance_owner(doc, address) is doc["semantic_model"][0]
    assert str(canonical(doc, address)) == f"{MODEL_ID}#model/ai_context"


def test_canonical_uses_the_document_spelling():
    doc = copy.deepcopy(DOC)
    spelled = canonical(doc, parse_address(f"{MODEL_ID}#dataset:ORDERS/field:Status/ai_context"))
    assert str(spelled) == f"{MODEL_ID}#dataset:orders/field:status/ai_context"
    term = canonical(doc, parse_address(f"{MODEL_ID}#glossary:order/definition"))
    assert str(term) == f"{MODEL_ID}#glossary:Order/definition"


def test_unknown_dialect_metric_resolves_and_a_write_persists_in_the_extension():
    doc = copy.deepcopy(DOC)
    model = doc["semantic_model"][0]
    model["custom_extensions"].append(
        {"vendor_name": "AGNES", "data": json.dumps({"unknown_dialect_metrics": [{"name": "ARR", "sql": "X(a)"}]})}
    )
    address = parse_address(f"{MODEL_ID}#metric:arr/ai_context")
    assert read_text(doc, address) == ""
    write_text(doc, address, "append_caveat", "Warehouse only.")
    stored = json.loads(model["custom_extensions"][1]["data"])["unknown_dialect_metrics"][0]
    assert stored["ai_context"] == {"instructions": "Warehouse only."}
    assert read_text(doc, address) == "Warehouse only."
    assert str(canonical(doc, address)) == f"{MODEL_ID}#metric:ARR/ai_context"
    assert provenance_owner(doc, address) is model


def test_text_hash_is_stable():
    assert text_hash("a") == text_hash("a")
    assert text_hash("a") != text_hash("b")
