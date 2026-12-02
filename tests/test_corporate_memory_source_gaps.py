import json

from src.corporate_memory.source_gaps import belongs_to_semantic_layer, coverage_from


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


def _coverage(status="valid"):
    covered = [{"id": "shop_orders_v2", "name": "web orders"}]
    uncovered = [{"id": "in.c-hr.payroll", "name": "payroll"}, {"id": "legacy_web_orders", "name": "web orders"}]
    return coverage_from([_row(status)], covered if status == "valid" else [], uncovered)


def _gap(*entities, kind="source_gap"):
    return {"signal_kind": kind, "entities": list(entities)}


def test_a_source_gap_naming_a_modelled_object_is_held_for_the_semantic_layer():
    coverage = _coverage()
    assert belongs_to_semantic_layer(_gap("`orders`.status"), coverage)
    assert belongs_to_semantic_layer(_gap("returns/return rate"), coverage)
    assert belongs_to_semantic_layer(_gap("active members"), coverage)
    assert belongs_to_semantic_layer(_gap("in.c-shop.orders table"), coverage)
    assert belongs_to_semantic_layer(_gap("shop_orders_v2", "return_rate"), coverage)


def test_an_unmodelled_table_or_another_signal_kind_stays_a_memory_signal():
    coverage = _coverage()
    assert not belongs_to_semantic_layer(_gap("payroll", "department_code"), coverage)
    assert not belongs_to_semantic_layer(_gap("payroll", "return_rate"), coverage)
    assert not belongs_to_semantic_layer(_gap("web orders", "return_rate"), coverage)
    assert not belongs_to_semantic_layer(_gap("orders", kind="user_taught"), coverage)


def test_an_invalid_model_covers_nothing():
    assert not belongs_to_semantic_layer(_gap("orders"), _coverage(status="invalid"))


def test_a_qualified_field_does_not_count_as_a_metric_named_after_its_table():
    from src.corporate_memory.source_gaps import defined_term_names, defined_terms_named

    terms = defined_term_names([], [{"id": "shop/orders", "name": "orders", "display_name": "Orders"}])
    assert defined_terms_named(["orders.revenue"], terms) == []
    assert defined_terms_named(["Orders metric"], terms) == ["Orders metric"]


def test_a_held_name_says_which_agreed_definition_it_matched():
    from src.corporate_memory.source_gaps import agreed_terms_matched, defined_term_index
    from src.semantic.projection import projected_metric_id

    model = {"name": "m", "metrics": [{"name": "revenue"}]}
    projected = projected_metric_id("upload", None, model, "revenue")
    index = defined_term_index(
        [
            {
                "id": "m1",
                "source": "upload",
                "source_ref": None,
                "status": "valid",
                "document_json": {"semantic_model": [model]},
            }
        ],
        [
            {"id": projected, "name": "revenue", "display_name": "Total Revenue"},
            {"id": "shop/order", "name": "order", "display_name": "Order"},
            {"id": "shop/orders", "name": "orders", "display_name": "Orders"},
        ],
    )
    assert [(t.kind, t.name) for t in agreed_terms_matched("revenue", index)] == [("metric", "Total Revenue")]
    assert [t.name for t in agreed_terms_matched("orders metric", index)] == ["Order", "Orders"]
    assert agreed_terms_matched("VM replacement", index) == []
