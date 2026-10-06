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


def test_approved_items_are_imported_with_their_ids_and_domains(store):
    from src.corporate_memory.legacy_import import import_legacy_items

    knowledge, items = store
    _legacy(knowledge, "km_aaa111", required=True)
    result = import_legacy_items()
    assert result == {"imported": 1, "skipped_existing": 0, "skipped_personal": 0}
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
    assert import_legacy_items() == {"imported": 0, "skipped_existing": 1, "skipped_personal": 0}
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
    assert result == {"imported": 1, "skipped_existing": 0, "skipped_personal": 0}
    assert items.get("km_stale_domain")["domain_ids"] == []


def test_the_job_skips_when_memory_is_off(monkeypatch):
    import app.worker.kinds_corporate_memory as mod

    monkeypatch.setattr(mod, "get_memory_config", lambda: None)
    assert mod.run_corporate_memory_import({}) == {"status": "skipped", "reason": "corporate_memory_v2 disabled"}
