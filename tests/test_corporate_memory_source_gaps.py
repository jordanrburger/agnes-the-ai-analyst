import json

from src.corporate_memory.source_gaps import belongs_to_semantic_layer, semantic_layer_names


def _row(status="valid"):
    model = {
        "name": "shop",
        "datasets": [{"name": "orders", "source": "in.c-shop.orders", "fields": [{"name": "status"}]}],
        "metrics": [{"name": "return_rate"}],
        "custom_extensions": [
            {"vendor_name": "AGNES", "data": json.dumps({"glossary": [{"term": "Active member", "definition": "x"}]})}
        ],
    }
    return {"status": status, "document_json": {"semantic_model": [model]}}


def _gap(*entities, kind="source_gap"):
    return {"signal_kind": kind, "entities": list(entities)}


def test_a_source_gap_naming_a_modelled_object_is_held_for_the_semantic_layer():
    names = semantic_layer_names([_row()])
    assert belongs_to_semantic_layer(_gap("`orders`.status"), names)
    assert belongs_to_semantic_layer(_gap("return rate"), names)
    assert belongs_to_semantic_layer(_gap("active members"), names)
    assert belongs_to_semantic_layer(_gap("in.c-shop.orders table"), names)


def test_an_unmodelled_table_or_another_signal_kind_stays_a_memory_signal():
    names = semantic_layer_names([_row()])
    assert not belongs_to_semantic_layer(_gap("payroll", "department_code"), names)
    assert not belongs_to_semantic_layer(_gap("orders", kind="user_taught"), names)


def test_an_invalid_model_covers_nothing():
    names = semantic_layer_names([_row(status="invalid")])
    assert not belongs_to_semantic_layer(_gap("orders"), names)
