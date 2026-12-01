from __future__ import annotations

from src.repositories.app_menu_sections_pg import AppMenuSectionsPgRepository


def test_upsert_list_and_delete(pg_engine_at_head):
    repo = AppMenuSectionsPgRepository(pg_engine_at_head)
    repo.upsert("cfo", label="Financial", tab_ids=["income-statement", "cash-flow"], position=1, updated_by="u1")
    repo.upsert("ops", label="Operations", tab_ids=["queue"], position=0, updated_by="u1")
    assert [row["app_slug"] for row in repo.list_all()] == ["ops", "cfo"]
    changed = repo.upsert("cfo", label="Finance", tab_ids=["cash-flow"], position=1, updated_by="u2")
    assert changed["label"] == "Finance" and changed["tab_ids"] == ["cash-flow"]
    assert repo.get("cfo")["updated_by"] == "u2"
    assert repo.delete("cfo") is True
    assert repo.delete("cfo") is False
    assert repo.delete_for_app("ops") == 1
    assert repo.list_all() == []
