import json
from unittest.mock import patch

import pytest
import yaml

import src.semantic.document_validation as dv

from src.semantic.dialect import UNKNOWN_DIALECT_METRICS_KEY
from src.semantic.model_filter import describe_document, model_filter, split_documents


def _agnes(payload):
    return [{"vendor_name": "AGNES", "data": json.dumps(payload)}]


def _field(name):
    return {"name": name, "expression": {"dialects": [{"dialect": "ANSI_SQL", "expression": name}]}}


def _orders_model(name="sales", metrics=None, extensions=None):
    model = {
        "name": name,
        "datasets": [
            {"name": "orders", "source": "in.c-shop.orders", "fields": [_field("amount"), _field("status")]},
            {"name": "customers", "source": "in.c-shop.customers", "fields": [_field("country")]},
        ],
        "metrics": metrics or [],
    }
    if extensions:
        model["custom_extensions"] = extensions
    return model


def _metric(name, sql, binding_key="dataset", binding="in.c-shop.orders"):
    return {
        "name": name,
        "expression": {"dialects": [{"dialect": "ANSI_SQL", "expression": sql}]},
        "custom_extensions": _agnes({binding_key: binding}),
    }


def _doc(*models):
    return yaml.safe_dump({"version": "0.2.0.dev0", "semantic_model": list(models)}, sort_keys=False)


def _kept_metric_names(text):
    model = yaml.safe_load(text)["semantic_model"][0]
    names = [m["name"] for m in model.get("metrics") or []]
    for ext in model.get("custom_extensions") or []:
        names += [m["name"] for m in json.loads(ext["data"]).get(UNKNOWN_DIALECT_METRICS_KEY) or []]
    return names


@pytest.mark.parametrize(
    ("metrics", "extensions"),
    [
        pytest.param([_metric("revenue", 'SUM("amount")')], None, id="unqualified-column-of-the-bound-dataset"),
        pytest.param([_metric("revenue", "SUM(amount)", "table")], None, id="snowflake-table-binding"),
        pytest.param(
            [],
            _agnes(
                {
                    UNKNOWN_DIALECT_METRICS_KEY: [
                        {"name": "revenue", "sql": "SUM(amount)", "dataset": "in.c-shop.orders"}
                    ]
                }
            ),
            id="unknown-dialect-extension-metric",
        ),
    ],
)
def test_a_left_out_column_takes_the_metric_that_reads_it(metrics, extensions):
    keep = _metric("buyers", "COUNT(DISTINCT customers.country)", binding="in.c-shop.customers")
    text = _doc(_orders_model(metrics=[*metrics, keep], extensions=extensions))
    flt = model_filter({"exclude_objects": {"sales": {"fields": ["orders.amount"]}}})

    split = split_documents([text], flt)

    assert _kept_metric_names(split.kept[0]) == ["buyers"]
    assert split.definitions_removed is True
    assert "revenue" in describe_document(text, flt)[0]["removed"]["metrics"]


def test_each_model_of_a_multi_model_document_is_chosen_on_its_own_and_keeps_its_identity():
    text = _doc(_orders_model("sales"), _orders_model("finance"))

    split = split_documents([text], model_filter({"exclude_models": ["sales"]}))

    assert split.skipped == ["sales"]
    assert [m["name"] for m in yaml.safe_load(split.kept[0])["semantic_model"]] == ["finance"]
    assert split.identities == ["sales"]
    assert [m["name"] for m in describe_document(text, model_filter(None))] == ["sales", "finance"]


def _root(model):
    return yaml.safe_dump({"version": "0.3.0.dev0", **model}, sort_keys=False)


@pytest.mark.parametrize("switch_on", [True, False])
def test_preview_lists_a_root_level_model_only_when_sync_accepts_it(switch_on):
    with patch.object(dv, "ossie_0_3_enabled", lambda: switch_on):
        described = describe_document(_root(_orders_model("powerbi_model")), model_filter(None))

    assert [m["name"] for m in described] == (["powerbi_model"] if switch_on else [None])


def test_a_0_3_dataset_metric_goes_with_the_bare_column_it_reads():
    model = _orders_model()
    model["datasets"][0]["metrics"] = [
        {"name": "revenue", "expression": {"dialects": [{"dialect": "ANSI_SQL", "expression": "SUM(amount)"}]}}
    ]
    flt = model_filter({"exclude_objects": {"sales": {"fields": ["orders.amount"]}}})

    with patch.object(dv, "ossie_0_3_enabled", lambda: True):
        split = split_documents([_root(model)], flt)

    assert yaml.safe_load(split.kept[0])["datasets"][0]["metrics"] == []


def test_a_term_in_nonportable_extensions_can_be_left_out():
    model = _orders_model()
    model["nonportable_extensions"] = [{"vendor_name": "AGNES", "data": {"glossary": [{"term": "Revenue"}]}}]
    flt = model_filter({"exclude_objects": {"sales": {"glossary": ["Revenue"]}}})

    with patch.object(dv, "ossie_0_3_enabled", lambda: True):
        assert describe_document(_root(model), model_filter(None))[0]["glossary"] == ["Revenue"]
        split = split_documents([_root(model)], flt)

    assert yaml.safe_load(split.kept[0])["nonportable_extensions"][0]["data"]["glossary"] == []
