from __future__ import annotations

import pytest

from tests.db_pg.test_semantic_annotation_review_pg import MODEL_ID
from tests.db_pg.test_semantic_annotation_review_pg import _setup as _seed

pytestmark = pytest.mark.pg

URL = "/api/admin/semantic-dataset-links"


def _switch(monkeypatch, on: bool) -> None:
    monkeypatch.setattr("src.semantic.projection.dataset_links_enabled", lambda: on)
    monkeypatch.setattr("src.semantic.dataset_links.dataset_links_enabled", lambda: on)


def _auth(token):
    return {"Authorization": f"Bearer {token}"}


def _register(name: str) -> str:
    from src.repositories import table_registry_repo

    table_registry_repo().register(
        id=name, name=name, source_type="snowflake", bucket="ANALYTICS", source_table=name.upper()
    )
    return name


def _status(client, token):
    body = client.get(URL, params={"model_id": MODEL_ID}, headers=_auth(token))
    assert body.status_code == 200, body.text
    return {d["dataset"]: d for d in body.json()["datasets"]}


def test_a_link_resolves_the_dataset_and_survives_removal_of_the_link(tmp_path, monkeypatch, pg_engine):
    client, token = _seed(tmp_path, monkeypatch, pg_engine)
    _switch(monkeypatch, True)
    assert _status(client, token)["orders"]["reason"] == "no_registered_table"

    table_id = _register("orders_fact")
    put = client.put(
        URL, params={"model_id": MODEL_ID, "dataset": "orders"}, json={"table_id": table_id}, headers=_auth(token)
    )
    assert put.status_code == 200, put.text
    assert put.json()["via"] == "manual"
    assert _status(client, token)["orders"]["table_id"] == table_id

    from src.semantic_coverage import tables_without_semantic_coverage

    assert table_id not in [t["id"] for t in tables_without_semantic_coverage()]

    unmapped = client.get(f"{URL}/unmapped", headers=_auth(token)).json()
    assert [u["dataset"] for u in unmapped["unmapped"]] == []

    gone = client.delete(URL, params={"model_id": MODEL_ID, "dataset": "orders"}, headers=_auth(token))
    assert gone.status_code == 204, gone.text
    assert _status(client, token)["orders"]["status"] == "unmapped"
    assert table_id in [t["id"] for t in tables_without_semantic_coverage()]


def test_unregistered_tables_and_a_switched_off_feature_are_refused(tmp_path, monkeypatch, pg_engine):
    client, token = _seed(tmp_path, monkeypatch, pg_engine)
    _switch(monkeypatch, False)
    off = client.get(URL, params={"model_id": MODEL_ID}, headers=_auth(token))
    assert off.status_code == 409
    assert off.json()["detail"]["error"] == "feature_disabled"

    _switch(monkeypatch, True)
    refused = client.put(
        URL, params={"model_id": MODEL_ID, "dataset": "orders"}, json={"table_id": "nope"}, headers=_auth(token)
    )
    assert refused.status_code == 422
    assert refused.json()["detail"]["error"] == "table_not_registered"
    missing = client.put(
        URL, params={"model_id": MODEL_ID, "dataset": "nothing"}, json={"table_id": "nope"}, headers=_auth(token)
    )
    assert missing.status_code == 404


def test_changing_a_link_moves_the_columns_and_an_orphaned_link_can_be_cleared(tmp_path, monkeypatch, pg_engine):
    from src.repositories import column_metadata_repo

    client, token = _seed(tmp_path, monkeypatch, pg_engine)
    _switch(monkeypatch, True)
    first, second = _register("orders_a"), _register("orders_b")
    params = {"model_id": MODEL_ID, "dataset": "orders"}

    assert client.put(URL, params=params, json={"table_id": first}, headers=_auth(token)).status_code == 200
    assert {c["column_name"] for c in column_metadata_repo().list_for_table(first)} >= {"status"}

    assert client.put(URL, params=params, json={"table_id": second}, headers=_auth(token)).status_code == 200
    assert {c["column_name"] for c in column_metadata_repo().list_for_table(second)} >= {"status"}
    assert column_metadata_repo().list_for_table(first) == []

    from tests.db_pg.test_semantic_annotation_review_pg import _rewrite_upstream

    _rewrite_upstream(lambda doc: doc["semantic_model"][0].update(datasets=[]))
    orphans = client.get(f"{URL}/unmapped", headers=_auth(token)).json()["orphaned_links"]
    assert [o["dataset"] for o in orphans] == ["orders"]
    assert client.delete(URL, params=params, headers=_auth(token)).status_code == 204
    assert client.get(f"{URL}/unmapped", headers=_auth(token)).json()["orphaned_links"] == []
