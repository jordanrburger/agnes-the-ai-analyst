from __future__ import annotations

import pytest
import sqlalchemy as sa

pytestmark = pytest.mark.pg


@pytest.fixture
def repo(pg_engine_with_schema, monkeypatch, tmp_path):
    monkeypatch.setenv("AGNES_DB_URL", str(pg_engine_with_schema.url))
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    from src import db_pg

    db_pg.dispose()
    db_pg.get_engine()
    from src.repositories import brain_pages_repo

    return brain_pages_repo(), pg_engine_with_schema


def test_assign_is_idempotent(repo):
    brain, engine = repo
    area = brain.upsert_area(slug="finance", title="Finance", audience_key="all")
    topic = brain.upsert_topic(area_slug=area["slug"], slug="pricing", title="Pricing")
    brain.assign("mem_a", topic["id"], "rules")
    brain.assign("mem_a", topic["id"], "rules")
    with engine.connect() as conn:
        assert conn.execute(sa.text("select count(*) from brain_assignments")).scalar() == 1
    assert [(a["item_id"], a["topic_id"]) for a in brain.assignments()] == [("mem_a", topic["id"])]
    assert [a["item_id"] for a in brain.assignments_for_topic(topic["id"])] == ["mem_a"]


def test_link_comment_once(repo):
    brain, _ = repo
    kwargs = {"artifact_id": "art1", "page_id": "p1", "kind": "correction", "item_id": "mem_a"}
    assert brain.link_comment(thread_id="t1", **kwargs) is True
    assert brain.link_comment(thread_id="t1", **kwargs) is False
    assert [link["thread_id"] for link in brain.links_to_settle(10)] == ["t1"]
    brain.mark_link("t1", signal_id="sig1", state="replied")
    assert brain.links_to_settle(10) == []


def test_topic_unique_per_area(repo):
    brain, engine = repo
    brain.upsert_area(slug="finance", title="Finance", audience_key="all")
    first = brain.upsert_topic(area_slug="finance", slug="pricing", title="Pricing")
    second = brain.upsert_topic(area_slug="finance", slug="pricing", title="Pricing v2")
    assert first["id"] == second["id"]
    assert second["title"] == "Pricing v2"
    assert len(brain.topics("finance")) == 1
    with engine.connect() as conn:
        assert conn.execute(sa.text("select count(*) from brain_topics")).scalar() == 1


def test_page_state_roundtrip(repo):
    brain, _ = repo
    assert brain.page_state("p1") is None
    brain.save_page_state("p1", statements_hash="h1", published_revision=1)
    brain.save_page_state("p1", statements_hash="h2", published_revision=2)
    assert brain.page_state("p1") == {
        "page_id": "p1",
        "statements_hash": "h2",
        "published_revision": 2,
        "sentences": {},
    }


def test_restructure_and_area_artifact(repo):
    brain, _ = repo
    area = brain.upsert_area(slug="hr", title="HR", audience_key="all")
    brain.set_area_artifact(area["id"], "art9")
    topic = brain.upsert_topic(area_slug="hr", slug="leave", title="Leave")
    assert brain.areas()[0]["artifact_id"] == "art9"
    assert "page_id" not in brain.topics()[0]
    row = brain.record_restructure(kind="rename", from_ids=[topic["id"]], to_ids=[topic["id"]], reason="clearer")
    assert row["kind"] == "rename"
    assert row["from_ids"] == [topic["id"]]


def test_topic_intended_area_and_move(repo):
    brain, _ = repo
    parked = brain.upsert_topic(area_slug="general~everyone", slug="pricing", title="Pricing", intended_area="finance")
    assert parked["intended_area"] == "finance"
    target = brain.upsert_topic(area_slug="finance~everyone", slug="pricing", title="Pricing")
    brain.set_topic_moved(parked["id"], target["id"])
    assert {t["id"]: t["moved_to_topic_id"] for t in brain.topics()}[parked["id"]] == target["id"]
    brain.set_topic_moved(parked["id"], None)
    assert {t["id"]: t["moved_to_topic_id"] for t in brain.topics()}[parked["id"]] is None


def test_all_assignments_and_restructure_revert(repo):
    brain, _ = repo
    brain.upsert_area(slug="hr~everyone", title="HR", audience_key="everyone")
    old = brain.upsert_topic(area_slug="hr~everyone", slug="leave", title="Leave")
    new = brain.upsert_topic(area_slug="hr~everyone", slug="time-off", title="Time off")
    brain.assign("mem_a", old["id"], "mem_a")
    brain.assign("mem_b", new["id"], "mem_b")
    assert sorted((a["item_id"], a["topic_id"]) for a in brain.assignments()) == [
        ("mem_a", old["id"]),
        ("mem_b", new["id"]),
    ]
    row = brain.record_restructure(
        kind="rename", from_ids=[old["id"]], to_ids=[new["id"]], reason="clearer", previous={"mem_a": old["id"]}
    )
    assert brain.restructure(row["id"])["previous"] == {"mem_a": old["id"]}
    assert [r["id"] for r in brain.restructures()] == [row["id"]]
    assert brain.mark_reverted(row["id"]) is True
    assert brain.mark_reverted(row["id"]) is False
    assert brain.restructure(row["id"])["reverted_at"] is not None
    assert brain.restructure("missing") is None


def test_unassign_and_topic_lookup(repo):
    brain, _ = repo
    brain.upsert_area(slug="hr~everyone", title="HR", audience_key="everyone")
    topic = brain.upsert_topic(area_slug="hr~everyone", slug="leave", title="Leave")
    brain.assign("mem_a", topic["id"], "mem_a")
    assert brain.topic(topic["id"])["slug"] == "leave"
    assert brain.topic("missing") is None
    brain.unassign("mem_a", "everyone")
    assert brain.assignments() == []


@pytest.mark.parametrize(
    ("table", "column"),
    [("brain_comment_links", "page_id"), ("brain_topics", "artifact_id"), ("brain_areas", "artifact_id")],
)
def test_lookup_columns_are_indexed(repo, table, column):
    _, engine = repo
    indexed = [index["column_names"] for index in sa.inspect(engine).get_indexes(table)]
    assert [column] in indexed


def test_page_record_kept_per_revision(repo):
    brain, _ = repo
    r1 = {
        "order": ["bs_a"],
        "sentences": {"bs_a": {"text": "A.", "item_ids": ["i1"]}},
        "items": {"i1": 1},
        "layout": "prose",
    }
    brain.save_page_state("art1", statements_hash="h1", published_revision=1, record=r1)
    brain.save_page_state("art1", statements_hash="h2", published_revision=2, record={**r1, "items": {"i1": 2}})
    assert brain.page_record("art1", 1)["items"] == {"i1": 1}
    assert brain.page_record("art1", 2)["items"] == {"i1": 2}
    assert brain.page_record("art1", 3) is None
    assert brain.page_record("missing", 1) is None


def test_link_items_idempotent(repo):
    brain, _ = repo
    brain.link_comment(thread_id="t1", artifact_id="a", page_id="p")
    assert brain.add_link_items("t1", ["i1", "i2"]) == 2
    assert brain.add_link_items("t1", ["i1", "i2"]) == 0
    assert {r["item_id"] for r in brain.link_items("t1")} == {"i1", "i2"}
    brain.set_link_item("t1", "i1", signal_id="s1", outcome="applied")
    by_item = {r["item_id"]: r for r in brain.link_items("t1")}
    assert by_item["i1"]["signal_id"] == "s1"
    assert by_item["i1"]["outcome"] == "applied"
    assert by_item["i2"]["signal_id"] is None


def test_new_kinds_and_pending_default(repo):
    brain, _ = repo
    brain.link_comment(thread_id="t2", artifact_id="a", page_id="p")
    assert brain.comment_link("t2")["kind"] == "pending"
    assert [link["thread_id"] for link in brain.pending_links(10)] == ["t2"]
    brain.set_link_kind("t2", "none", state="replied")
    assert brain.pending_links(10) == []
    assert brain.comment_link("t2")["state"] == "replied"


def test_structure_links_wait_for_arrangement(repo):
    brain, _ = repo
    brain.link_comment(thread_id="t3", artifact_id="a", page_id="p")
    brain.set_link_kind("t3", "structure")
    assert [link["thread_id"] for link in brain.structure_links()] == ["t3"]
    brain.mark_arranged(["t3"])
    assert brain.structure_links() == []


def test_topic_artifact_roundtrip(repo):
    brain, _ = repo
    brain.upsert_area(slug="hr~everyone", title="HR", audience_key="everyone")
    topic = brain.upsert_topic(area_slug="hr~everyone", slug="leave", title="Leave")
    assert brain.topic_by_artifact("art7") is None
    brain.set_topic_artifact(topic["id"], "art7")
    assert brain.topic_by_artifact("art7")["id"] == topic["id"]
    brain.set_topic_artifact(topic["id"], None)
    assert brain.topic_by_artifact("art7") is None


def test_item_pages_lists_one_page_per_brain(repo):
    brain, _ = repo
    brain.upsert_area(slug="hr~sales", title="HR", audience_key="domain:sales")
    brain.upsert_area(slug="hr~fin", title="HR", audience_key="domain:finance")
    sales = brain.upsert_topic(area_slug="hr~sales", slug="leave", title="Leave")
    finance = brain.upsert_topic(area_slug="hr~fin", slug="leave", title="Leave")
    brain.set_topic_artifact(sales["id"], "art7")
    brain.set_topic_artifact(finance["id"], "art8")
    brain.assign("mem_a", sales["id"], "mem_a")
    brain.assign("mem_a", finance["id"], "mem_a")
    found = brain.item_pages(["mem_a", "mem_b"])
    assert set(found) == {"mem_a"}
    assert [(p["audience_key"], p["artifact_id"]) for p in found["mem_a"]] == [
        ("domain:finance", "art8"),
        ("domain:sales", "art7"),
    ]
    brain.unassign("mem_a", "domain:sales")
    assert [p["artifact_id"] for p in brain.item_pages(["mem_a"])["mem_a"]] == ["art8"]


def test_forget_all_empties_brain_state_and_keeps_audit_history(repo):
    brain, engine = repo
    brain.upsert_area(slug="hr~everyone", title="HR", audience_key="all")
    topic = brain.upsert_topic(area_slug="hr~everyone", slug="leave", title="Leave")
    brain.assign("mem_a", topic["id"], "mem_a")
    brain.record_restructure(kind="rename", from_ids=[topic["id"]], to_ids=[topic["id"]], reason="r")
    brain.link_comment(thread_id="t1", artifact_id="a", page_id="p")
    brain.add_link_items("t1", ["i1"])
    brain.save_page_state("art1", statements_hash="h", published_revision=1, record={"order": []})
    with engine.begin() as conn:
        conn.execute(sa.text("insert into brain_audit_runs (id, model) values ('r1', 'm')"))
        conn.execute(
            sa.text(
                "insert into brain_page_audits (id, run_id, artifact_id, revision, findings, claims, problems) "
                "values ('a1', 'r1', 'art1', 1, '[]'::jsonb, 1, 0)"
            )
        )
    brain.add_conflict_comment(proposal_id="p1", thread_id="th-c", artifact_id="art1", item_id="i1")
    counts = brain.forget_all()
    tables = [
        "brain_page_audits",
        "brain_conflict_comments",
        "brain_comment_link_items",
        "brain_comment_links",
        "brain_page_state",
        "brain_assignments",
        "brain_restructures",
        "brain_topics",
        "brain_areas",
    ]
    assert set(counts) == set(tables)
    assert all(counts[t] > 0 for t in tables)
    with engine.connect() as conn:
        for table in tables:
            assert conn.execute(sa.text(f"select count(*) from {table}")).scalar() == 0
        assert conn.execute(sa.text("select count(*) from brain_audit_runs")).scalar() == 1
    assert "brain_audit_runs" not in counts
