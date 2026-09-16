"""Postgres-only repo for knowledge_item_follow_ups (spec 2026-09-16 §2.1).
Tables come from Base.metadata for the models under test (the
session_facets precedent); tests/db_pg/test_alembic_roundtrip.py owns
"the migration and the model agree"."""

from __future__ import annotations

import sqlalchemy as sa


def _make_repo(pg_engine, monkeypatch):
    monkeypatch.setenv("AGNES_DB_URL", str(pg_engine.url))
    from src import db_pg
    from src.models.knowledge import KnowledgeItem, KnowledgeItemDomain, KnowledgeItemFollowUp, MemoryDomain

    db_pg.dispose()
    engine = db_pg.get_engine()
    db_pg.Base.metadata.create_all(
        engine,
        tables=[
            KnowledgeItem.__table__,
            MemoryDomain.__table__,
            KnowledgeItemDomain.__table__,
            KnowledgeItemFollowUp.__table__,
        ],
    )
    with engine.begin() as conn:
        conn.execute(sa.text("DELETE FROM knowledge_item_follow_ups"))
        conn.execute(sa.text("DELETE FROM knowledge_item_domains"))
        conn.execute(sa.text("DELETE FROM knowledge_items"))
        conn.execute(sa.text("DELETE FROM memory_domains"))
    from src.repositories.knowledge_follow_ups_pg import KnowledgeFollowUpsPgRepository

    return KnowledgeFollowUpsPgRepository(engine), engine


def _item(
    engine,
    item_id,
    *,
    status="approved",
    audience=None,
    confidence=0.5,
    personal=False,
    required=False,
    domain_id=None,
):
    with engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO knowledge_items (id, title, content, category, status, audience, confidence, "
                "is_personal, is_required, source_type, created_at, updated_at) "
                "VALUES (:id, :title, 'c', 'workflow', :status, :audience, :conf, :personal, :required, "
                "'admin_mandate', now(), now())"
            ),
            {
                "id": item_id,
                "title": f"Item {item_id}",
                "status": status,
                "audience": audience,
                "conf": confidence,
                "personal": personal,
                "required": required,
            },
        )
        if domain_id:
            conn.execute(
                sa.text(
                    "INSERT INTO memory_domains (id, slug, name) VALUES (:id, :id, :name) ON CONFLICT (id) DO NOTHING"
                ),
                {"id": domain_id, "name": domain_id.title()},
            )
            conn.execute(
                sa.text("INSERT INTO knowledge_item_domains (item_id, domain_id) VALUES (:i, :d)"),
                {"i": item_id, "d": domain_id},
            )


def test_replace_and_list_round_trip(pg_engine, monkeypatch):
    repo, engine = _make_repo(pg_engine, monkeypatch)
    _item(engine, "km_a")
    n = repo.replace_for_item(
        "km_a",
        [{"text": "Compare margin", "applies_to": ["table:fin_revenue"]}, {"text": "Trend", "applies_to": []}],
        created_by="admin@x",
    )
    assert n == 2
    rows = repo.list_for_items(["km_a", "km_missing"])
    assert [r["text"] for r in rows["km_a"]] == ["Compare margin", "Trend"]
    assert rows["km_a"][0]["applies_to"] == ["table:fin_revenue"]
    assert rows["km_a"][0]["source"] == "authored" and rows["km_a"][0]["created_by"] == "admin@x"
    assert "km_missing" not in rows
    assert repo.replace_for_item("km_a", [], created_by="admin@x") == 0
    assert repo.list_for_items(["km_a"]) == {}


def test_match_applies_visibility_offerability_and_ranking(pg_engine, monkeypatch):
    repo, engine = _make_repo(pg_engine, monkeypatch)
    _item(engine, "km_pub", confidence=0.6)
    _item(engine, "km_grp", audience="group:finance", confidence=0.9)
    _item(engine, "km_dom", audience="group:secret", confidence=0.95, domain_id="finance")
    _item(engine, "km_pending", status="pending")
    _item(engine, "km_personal", personal=True)
    # Required while still pending: the bundle delivers it, so a follow-up on
    # it is offerable. Required but WITHDRAWN (revoked/rejected — the status
    # flips, ``is_required`` stays): never offerable, exactly as the bundle.
    _item(engine, "km_req", status="pending", required=True, confidence=0.7)
    _item(engine, "km_revoked_req", status="revoked", required=True, confidence=0.99)
    _item(engine, "km_rejected_req", status="rejected", required=True, confidence=0.99)
    for iid in (
        "km_pub",
        "km_grp",
        "km_dom",
        "km_pending",
        "km_personal",
        "km_req",
        "km_revoked_req",
        "km_rejected_req",
    ):
        repo.replace_for_item(
            iid, [{"text": f"fu {iid}", "applies_to": ["table:fin_revenue", "metric:revenue/mrr"]}], created_by=None
        )
    repo.replace_for_item(
        "km_pub",
        [{"text": "fu km_pub", "applies_to": ["table:fin_revenue"]}, {"text": "other", "applies_to": ["table:other"]}],
        created_by=None,
    )

    # A caller with no groups and no domains: only audience-less items.
    got = repo.match(["table:fin_revenue"], user_groups=[], granted_domains=[])
    assert [r["item_id"] for r in got] == ["km_req", "km_pub"], (
        "pending, personal, audience-restricted and withdrawn-but-required are out; "
        "required beats approved on confidence"
    )
    # Group membership opens the group item; a domain grant opens the domain item.
    got = repo.match(["table:fin_revenue"], user_groups=["group:finance"], granted_domains=["finance"])
    assert [r["item_id"] for r in got] == ["km_dom", "km_grp", "km_req", "km_pub"]
    assert got[0]["domains"] == ["Finance"] and got[0]["item_title"] == "Item km_dom"
    # Privileged viewer (None/None): no visibility filter at all. km_pub's
    # follow-ups were replaced with table-only refs above, so it does not
    # apply to the metric; the served/required items with that ref do.
    assert {r["item_id"] for r in repo.match(["metric:revenue/mrr"], user_groups=None, granted_domains=None)} == {
        "km_grp",
        "km_dom",
        "km_req",
    }
    # Overlap is counted; no overlap → nothing.
    assert repo.match(["table:nothing"], user_groups=None, granted_domains=None) == []
    two = repo.match(["table:fin_revenue", "metric:revenue/mrr"], user_groups=[], granted_domains=[])
    assert two[0]["overlap"] == 2
    assert repo.match(["table:fin_revenue"], user_groups=None, granted_domains=None, limit=1)[0]["item_id"] == "km_dom"
    # Offset pages the same ranking: page two starts where page one stopped.
    first = repo.match(["table:fin_revenue"], user_groups=None, granted_domains=None, limit=2)
    second = repo.match(["table:fin_revenue"], user_groups=None, granted_domains=None, limit=2, offset=2)
    assert [r["item_id"] for r in first] == ["km_dom", "km_grp"]
    assert [r["item_id"] for r in second] == ["km_req", "km_pub"]
    assert repo.match(["table:fin_revenue"], user_groups=None, granted_domains=None, limit=2, offset=99) == []
    # A withdrawn item is invisible to everyone, privileged viewers included,
    # however high its confidence — the bundle's own rule.
    served = {r["item_id"] for r in repo.match(["table:fin_revenue"], user_groups=None, granted_domains=None)}
    assert not served & {"km_revoked_req", "km_rejected_req"}, served


def test_deleting_the_item_cascades(pg_engine, monkeypatch):
    repo, engine = _make_repo(pg_engine, monkeypatch)
    _item(engine, "km_gone")
    repo.replace_for_item("km_gone", [{"text": "x", "applies_to": []}], created_by=None)
    with engine.begin() as conn:
        conn.execute(sa.text("DELETE FROM knowledge_items WHERE id = 'km_gone'"))
    assert repo.list_for_items(["km_gone"]) == {}


def test_factory_is_postgres_only(monkeypatch):
    import src.repositories as r

    monkeypatch.setattr(r, "use_pg", lambda: False)
    monkeypatch.setattr(r, "_active_backend", lambda: r.DUCKDB)
    try:
        r.knowledge_follow_ups_repo()
    except r.RequiresPostgresBackend as exc:
        assert "follow-up" in str(exc)
    else:
        raise AssertionError("expected RequiresPostgresBackend on DuckDB")
