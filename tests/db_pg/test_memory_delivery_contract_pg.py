from __future__ import annotations

import pytest

from tests.db_pg._memory_delivery_util import consumer_texts, manifest_hashes_match, memory_world

pytestmark = pytest.mark.pg

STATEMENT = "Bench means the is_bench flag on the assignments table."
OTHER = "Sales discounts above eighteen percent need regional approval."


@pytest.fixture
def world(pg_engine_with_schema, monkeypatch, tmp_path):
    w = memory_world(pg_engine_with_schema, monkeypatch, tmp_path)
    w.add_domain("md_finance", "finance", "Finance")
    w.add_domain("md_sales", "sales", "Sales")
    w.add_group("Finance", ["fin1"], ["md_finance"])
    w.add_group("Sales", ["sales1"], ["md_sales"])
    return w


def test_an_approved_item_reaches_every_consumer_with_no_vote_and_no_required_flag(world):
    item_id = world.approve(STATEMENT, domains=["md_finance"], audience=f"group:{world.groups['Finance']}")
    texts = consumer_texts(world, "fin1")
    for consumer, text in texts.items():
        assert STATEMENT in text, consumer
    assert f"_Memory item {item_id}, revision 1_" in texts["sandbox"]
    assert f"_Memory item {item_id}, revision 1_" in texts["engine"]
    assert f"_Memory item {item_id}, revision 1_" in texts["domains"]
    bundle = world.client.get("/api/memory/bundle", headers=world.headers("fin1")).json()
    assert bundle["mandatory"] == []
    assert [i["id"] for i in bundle["approved"]] == [item_id]


def test_the_manifest_hash_is_the_hash_of_the_bundle_agnes_pull_receives(world):
    world.approve(STATEMENT, domains=["md_finance"])
    assert manifest_hashes_match(world, "fin1")
    entry = world.client.get("/api/sync/manifest", headers=world.headers("fin1")).json()["memory_domains"]
    assert [(e["slug"], e["items_count"], e["required_count"]) for e in entry] == [("finance", 1, 0)]


def test_an_item_outside_the_audience_reaches_no_consumer(world):
    world.approve(OTHER, domains=["md_sales"])
    for consumer, text in consumer_texts(world, "fin1").items():
        assert OTHER not in text, consumer


def test_an_update_and_a_retirement_move_every_consumer_and_the_hash(world):
    item_id = world.approve(STATEMENT, domains=["md_finance"])
    before = world.client.get("/api/sync/manifest", headers=world.headers("fin1")).json()["memory_domains"][0]["md5"]
    revised = "Bench means is_bench is true on the current assignment."
    world.approve(revised, domains=["md_finance"], action="update", target_id=item_id)
    after = world.client.get("/api/sync/manifest", headers=world.headers("fin1")).json()["memory_domains"][0]["md5"]
    assert after != before
    assert manifest_hashes_match(world, "fin1")
    texts = consumer_texts(world, "fin1")
    for consumer, text in texts.items():
        assert revised in text and STATEMENT not in text, consumer
    assert f"_Memory item {item_id}, revision 2_" in texts["sandbox"]
    world.retire(item_id)
    for consumer, text in consumer_texts(world, "fin1").items():
        assert revised not in text, consumer
    assert manifest_hashes_match(world, "fin1")


def test_with_the_switch_off_the_legacy_path_answers(world, monkeypatch):
    world.approve(STATEMENT, domains=["md_finance"])
    import src.corporate_memory.delivery as delivery

    monkeypatch.setattr(delivery, "get_memory_config", lambda: None)
    for consumer, text in consumer_texts(world, "fin1").items():
        assert STATEMENT not in text, consumer
