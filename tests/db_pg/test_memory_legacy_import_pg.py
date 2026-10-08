from __future__ import annotations

import pytest

pytestmark = pytest.mark.pg


@pytest.fixture
def store(pg_engine_with_schema, monkeypatch, tmp_path):
    monkeypatch.setenv("AGNES_DB_URL", str(pg_engine_with_schema.url))
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    from src import db_pg

    db_pg.dispose()
    db_pg.get_engine()
    from src.repositories import knowledge_repo, memory_domains_repo, memory_items_repo

    memory_domains_repo().ensure_seed(domain_id="md_finance", slug="finance", name="Finance")
    return knowledge_repo(), memory_items_repo()


def _legacy(
    knowledge,
    item_id,
    *,
    status="approved",
    personal=False,
    required=False,
    domain="finance",
    title="Fiscal year",
    content="The fiscal year starts in July.",
):
    knowledge.create(
        id=item_id,
        title=title,
        content=content,
        category="business_logic",
        source_user="u1@example.com",
        status=status,
        domain=domain,
        is_personal=personal,
        is_required=required,
    )


def _result(**counts):
    base = {
        "imported": 0,
        "skipped_existing": 0,
        "skipped_personal": 0,
        "skipped_unknown_audience": 0,
        "retired_out_of_sync": 0,
    }
    base.update(counts)
    return base


def _set(engine, item_id, **columns):
    import sqlalchemy as sa

    assignments = ", ".join(f"{name} = :{name}" for name in columns)
    with engine.begin() as conn:
        conn.execute(sa.text(f"UPDATE knowledge_items SET {assignments} WHERE id = :id"), {"id": item_id, **columns})


def test_approved_items_are_imported_with_their_ids_and_domains(store):
    from src.corporate_memory.legacy_import import import_legacy_items

    knowledge, items = store
    _legacy(knowledge, "km_aaa111", required=True)
    result = import_legacy_items()
    assert result == _result(imported=1)
    item = items.get("km_aaa111")
    assert item["provenance"] == "legacy"
    assert item["verification"] == "unverified"
    assert item["legacy_required"] is True
    assert item["title"] == "Fiscal year"
    assert item["statement"] == "The fiscal year starts in July."
    assert item["domain_ids"] == ["md_finance"]
    assert item["audience"] == "all"


def test_pending_rejected_and_personal_items_are_never_imported(store):
    from src.corporate_memory.legacy_import import import_legacy_items

    knowledge, items = store
    _legacy(knowledge, "km_pending", status="pending")
    _legacy(knowledge, "km_rejected", status="rejected")
    _legacy(knowledge, "km_personal", personal=True)
    result = import_legacy_items()
    assert result["imported"] == 0
    assert result["skipped_personal"] == 1
    assert items.count() == 0


def test_running_twice_imports_nothing_new(store):
    from src.corporate_memory.legacy_import import import_legacy_items

    knowledge, items = store
    _legacy(knowledge, "km_aaa111")
    import_legacy_items()
    assert import_legacy_items() == _result(skipped_existing=1)
    assert items.count() == 1


def test_an_item_without_content_uses_its_title_as_the_statement(store):
    from src.corporate_memory.legacy_import import import_legacy_items

    knowledge, items = store
    _legacy(knowledge, "km_title_only", content="")
    import_legacy_items()
    assert items.get("km_title_only")["statement"] == "Fiscal year"


def test_a_group_audience_is_kept(store, pg_engine_with_schema):
    import sqlalchemy as sa

    from src.corporate_memory.legacy_import import import_legacy_items

    knowledge, items = store
    _legacy(knowledge, "km_group")
    with pg_engine_with_schema.begin() as conn:
        conn.execute(sa.text("UPDATE knowledge_items SET audience = 'group:Finance' WHERE id = 'km_group'"))
    import_legacy_items()
    assert items.get("km_group")["audience"] == "group:Finance"


def test_a_link_to_a_soft_deleted_domain_is_dropped_not_fatal(store, pg_engine_with_schema):
    import sqlalchemy as sa

    from src.corporate_memory.legacy_import import import_legacy_items
    from src.repositories import memory_domains_repo

    knowledge, items = store
    memory_domains_repo().ensure_seed(domain_id="md_gone", slug="gone", name="Gone")
    _legacy(knowledge, "km_stale_domain", domain="gone")
    with pg_engine_with_schema.begin() as conn:
        conn.execute(sa.text("UPDATE memory_domains SET deleted_at = now() WHERE id = 'md_gone'"))
    result = import_legacy_items()
    assert result == _result(imported=1)
    assert items.get("km_stale_domain")["domain_ids"] == []


def test_the_job_skips_when_memory_is_off(monkeypatch):
    import app.worker.kinds_corporate_memory as mod

    monkeypatch.setattr(mod, "get_memory_config", lambda: None)
    assert mod.run_corporate_memory_import({}) == {"status": "skipped", "reason": "corporate_memory_v2 disabled"}


@pytest.mark.parametrize("audience", [None, "all"])
def test_no_audience_or_all_is_imported_as_all(store, pg_engine_with_schema, audience):
    from src.corporate_memory.legacy_import import import_legacy_items

    knowledge, items = store
    _legacy(knowledge, "km_all")
    _set(pg_engine_with_schema, "km_all", audience=audience)
    assert import_legacy_items()["imported"] == 1
    assert items.get("km_all")["audience"] == "all"


@pytest.mark.parametrize("audience", ["group:", "team:Finance", "Finance", "", "  "])
def test_an_unknown_audience_is_skipped_never_widened(store, pg_engine_with_schema, audience):
    from src.corporate_memory.legacy_import import import_legacy_items

    knowledge, items = store
    _legacy(knowledge, "km_odd")
    _set(pg_engine_with_schema, "km_odd", audience=audience)
    assert import_legacy_items() == _result(skipped_unknown_audience=1)
    assert items.get("km_odd") is None


def test_a_multi_line_statement_is_kept_verbatim(store):
    from src.corporate_memory.legacy_import import import_legacy_items

    knowledge, items = store
    content = "Revenue rules:\n\n- net of refunds\n- in EUR\n\n```sql\nSELECT SUM(amount)\n  FROM orders\n```"
    _legacy(knowledge, "km_multi", title="  Revenue   rules ", content=f"  {content}\n")
    import_legacy_items()
    item = items.get("km_multi")
    assert item["statement"] == content
    assert item["title"] == "Revenue rules"


@pytest.mark.parametrize(
    "change",
    [
        {"status": "pending"},
        {"status": "rejected"},
        {"is_personal": True},
    ],
)
def test_an_unrevised_item_whose_legacy_source_changed_status_is_retired(store, pg_engine_with_schema, change):
    from src.corporate_memory.legacy_import import import_legacy_items

    knowledge, items = store
    _legacy(knowledge, "km_gone")
    import_legacy_items()
    _set(pg_engine_with_schema, "km_gone", **change)
    assert import_legacy_items()["retired_out_of_sync"] == 1
    assert items.get("km_gone")["status"] == "retired"
    assert import_legacy_items()["retired_out_of_sync"] == 0


def test_an_unrevised_item_whose_legacy_source_was_deleted_is_retired(store, pg_engine_with_schema):
    import sqlalchemy as sa

    from src.corporate_memory.legacy_import import import_legacy_items

    knowledge, items = store
    _legacy(knowledge, "km_deleted")
    import_legacy_items()
    with pg_engine_with_schema.begin() as conn:
        conn.execute(sa.text("DELETE FROM knowledge_item_domains WHERE item_id = 'km_deleted'"))
        conn.execute(sa.text("DELETE FROM knowledge_items WHERE id = 'km_deleted'"))
    assert import_legacy_items() == _result(retired_out_of_sync=1)
    assert items.get("km_deleted")["status"] == "retired"
    assert import_legacy_items() == _result()


def test_a_revised_or_non_legacy_item_is_never_retired_by_the_import(store, pg_engine_with_schema):
    from src.corporate_memory.legacy_import import import_legacy_items

    knowledge, items = store
    _legacy(knowledge, "km_revised")
    import_legacy_items()
    items.add_revision(
        "km_revised",
        title="Fiscal year",
        statement="The fiscal year starts in July, in every region.",
        entities=[],
        audience="all",
        domain_ids=["md_finance"],
        proposal_id=None,
        created_by="admin1",
    )
    items.create_item(
        item_id="mem_from_proposal",
        title="Bench",
        statement="Bench means the is_bench flag.",
        entities=[],
        audience="all",
        domain_ids=[],
        provenance="proposal",
        proposal_id=None,
        created_by="admin1",
    )
    _set(pg_engine_with_schema, "km_revised", status="rejected")
    assert import_legacy_items()["retired_out_of_sync"] == 0
    assert items.get("km_revised")["status"] == "active"
    assert items.get("mem_from_proposal")["status"] == "active"


def test_an_already_retired_item_is_left_alone(store, pg_engine_with_schema):
    from src.corporate_memory.legacy_import import import_legacy_items

    knowledge, items = store
    _legacy(knowledge, "km_retired")
    import_legacy_items()
    items.retire("km_retired")
    before = items.get("km_retired")
    _set(pg_engine_with_schema, "km_retired", status="rejected")
    assert import_legacy_items() == _result()
    assert items.get("km_retired") == before


def test_edits_to_the_legacy_source_after_import_are_not_copied(store, pg_engine_with_schema):
    from src.corporate_memory.legacy_import import import_legacy_items

    knowledge, items = store
    _legacy(knowledge, "km_edited")
    import_legacy_items()
    _set(pg_engine_with_schema, "km_edited", content="The fiscal year starts in January.")
    assert import_legacy_items() == _result(skipped_existing=1)
    assert items.get("km_edited")["statement"] == "The fiscal year starts in July."


def test_a_batch_smaller_than_the_store_imports_everything_with_its_domains(store):
    from src.corporate_memory.legacy_import import import_legacy_items
    from src.repositories import memory_domains_repo

    knowledge, items = store
    memory_domains_repo().ensure_seed(domain_id="md_sales", slug="sales", name="Sales")
    for n in range(5):
        _legacy(knowledge, f"km_batch_{n}", domain="finance" if n % 2 else "sales")
    _legacy(knowledge, "km_batch_personal", personal=True)
    _legacy(knowledge, "km_batch_pending", status="pending")
    assert import_legacy_items(batch_size=2) == _result(imported=5, skipped_personal=1)
    for n in range(5):
        assert items.get(f"km_batch_{n}")["domain_ids"] == ["md_finance" if n % 2 else "md_sales"]
    assert [r["domain_ids"] for r in items.list_revisions("km_batch_1")] == [["md_finance"]]
    assert import_legacy_items(batch_size=2) == _result(skipped_existing=5, skipped_personal=1)


def test_reconciliation_across_chunk_boundaries_retires_only_items_no_longer_approved(store, pg_engine_with_schema):
    import sqlalchemy as sa

    from src.corporate_memory.legacy_import import import_legacy_items

    knowledge, items = store
    ids = [f"km_chunk_{n}" for n in range(7)]
    for item_id in ids:
        _legacy(knowledge, item_id)
    import_legacy_items(batch_size=3)
    _set(pg_engine_with_schema, "km_chunk_0", status="rejected")
    _set(pg_engine_with_schema, "km_chunk_3", is_personal=True)
    with pg_engine_with_schema.begin() as conn:
        conn.execute(sa.text("DELETE FROM knowledge_item_domains WHERE item_id = 'km_chunk_6'"))
        conn.execute(sa.text("DELETE FROM knowledge_items WHERE id = 'km_chunk_6'"))
    result = import_legacy_items(batch_size=3)
    assert result == _result(skipped_existing=4, skipped_personal=1, retired_out_of_sync=3)
    statuses = {item_id: items.get(item_id)["status"] for item_id in ids}
    assert {k for k, v in statuses.items() if v == "retired"} == {"km_chunk_0", "km_chunk_3", "km_chunk_6"}


def test_import_completes_on_a_single_connection_pool(store, monkeypatch):
    from src import db_pg
    from src.corporate_memory.legacy_import import import_legacy_items

    knowledge, items = store
    for n in range(5):
        _legacy(knowledge, f"km_pool_{n}")
    monkeypatch.setenv("AGNES_PG_POOL_SIZE", "1")
    monkeypatch.setenv("AGNES_PG_MAX_OVERFLOW", "0")
    monkeypatch.setenv("AGNES_PG_POOL_TIMEOUT_S", "2")
    db_pg.dispose()
    try:
        assert import_legacy_items(batch_size=2) == _result(imported=5)
        assert import_legacy_items(batch_size=2) == _result(skipped_existing=5)
    finally:
        db_pg.dispose()
