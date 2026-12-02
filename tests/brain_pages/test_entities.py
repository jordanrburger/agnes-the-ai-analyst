from __future__ import annotations

from typing import Any

import pytest

from src.brain_pages import entities
from src.brain_pages.audience import Audience
from src.brain_pages.entities import MAX_ENTITIES, Entity, find_entities, readable_at

ORIGIN = "https://agnes.example"


@pytest.fixture
def known(monkeypatch):
    rows: list[tuple[str, str, str, str]] = []
    monkeypatch.setattr(entities, "_origin", lambda: ORIGIN)
    monkeypatch.setattr(entities, "_known", lambda: list(rows))
    return rows


def test_find_entities_whole_word_only(known):
    known.append(("finance.mrr_monthly", "table", "t:finance.mrr_monthly", "/catalog/t/finance.mrr_monthly"))
    known.append(("mrr", "table", "t:mrr", "/catalog/t/mrr"))
    found = find_entities(["Revenue is read from Finance.MRR_monthly.", "The mrrx table is old."])
    assert found == [Entity("e1", "Finance.MRR_monthly", "table", f"{ORIGIN}/catalog/t/finance.mrr_monthly")]


def test_standalone_short_name_found(known):
    known.append(("mrr", "table", "t:mrr", "/catalog/t/mrr"))
    assert [e.name for e in find_entities(["Use MRR, not ARR."])] == ["MRR"]


def test_part_of_dotted_or_hyphenated_word_not_found(known):
    known.append(("orders", "table", "t:orders", "/catalog/t/orders"))
    assert find_entities(["See sales.orders and orders-v2 and pre-orders."]) == []


def test_longest_name_wins_and_one_entity_per_target(known):
    known.append(("Revenue dashboard", "artifact", "a:1", "/artifacts/1"))
    known.append(("a1", "artifact", "a:1", "/artifacts/1"))
    known.append(("revenue", "skill", "s:rev", "/marketplace/curated/m/revenue"))
    found = find_entities(
        ["Open the revenue dashboard.", "The Revenue Dashboard (a1) is weekly."],
        readers={"a:1": frozenset({"everyone"})},
    )
    assert [(e.key, e.name, e.kind) for e in found] == [("e1", "revenue dashboard", "artifact")]


def test_ambiguous_name_stays_plain(known):
    known.append(("Sales", "data_source", "c:1", "/connections/1"))
    known.append(("sales", "skill", "s:sales", "/marketplace/curated/m/sales"))
    assert find_entities(["Sales data arrives daily."]) == []


def test_order_of_first_appearance_and_cap(known):
    for n in range(MAX_ENTITIES + 5):
        known.append((f"table_{n:02d}", "table", f"t:{n}", f"/catalog/t/table_{n:02d}"))
    statement = " ".join(f"table_{n:02d}" for n in reversed(range(MAX_ENTITIES + 5)))
    found = find_entities([statement])
    assert len(found) == MAX_ENTITIES == 20
    assert found[0] == Entity("e1", "table_24", "table", f"{ORIGIN}/catalog/t/table_24")
    assert [e.key for e in found] == [f"e{n}" for n in range(1, 21)]


def test_no_origin_no_entities(monkeypatch):
    monkeypatch.setattr(entities, "_origin", lambda: None)
    monkeypatch.setattr(entities, "_known", lambda: [("mrr", "table", "t:mrr", "/catalog/t/mrr")])
    assert find_entities(["MRR"]) == []


def test_no_statements_reads_nothing(monkeypatch):
    def boom() -> list:
        raise AssertionError("read")

    monkeypatch.setattr(entities, "_known", boom)
    assert find_entities([]) == []


class _Repo:
    def __init__(self, **methods: Any) -> None:
        for name, value in methods.items():
            setattr(self, name, value)


def test_known_reads_each_catalog_with_app_paths(monkeypatch):
    tables = _Repo(list_all=lambda: [{"id": "finance.mrr", "name": "mrr"}])
    sources = _Repo(list=lambda: [{"id": "c 1", "name": "Keboola prod"}])
    plugins = _Repo(list_all=lambda: [{"marketplace_id": "core", "name": "finance-kit"}])
    artifacts = _Repo(
        list_all=lambda **kw: [
            {"id": "art1", "title": "MRR board", "status": "final", "owner_user_id": "u1"},
            {"id": "a2", "title": "Old board", "status": "trashed", "owner_user_id": "u1"},
            {"id": "a3", "title": "Brain page", "status": "final", "owner_user_id": "brain", "origin": "brain"},
        ]
    )
    monkeypatch.setattr("src.repositories.table_registry_repo", lambda: tables)
    monkeypatch.setattr("src.repositories.source_connections_repo", lambda: sources)
    monkeypatch.setattr("src.repositories.marketplace_plugins_repo", lambda: plugins)
    monkeypatch.setattr("src.repositories.artifacts_repo", lambda: artifacts)
    found = {(term, kind, path) for term, kind, _ref, path in entities._known()}
    assert found == {
        ("finance.mrr", "table", "/catalog/t/finance.mrr"),
        ("mrr", "table", "/catalog/t/finance.mrr"),
        ("Keboola prod", "data_source", "/connections/c%201"),
        ("c 1", "data_source", "/connections/c%201"),
        ("finance-kit", "skill", "/marketplace/curated/core/finance-kit"),
        ("MRR board", "artifact", "/artifacts/art1"),
        ("art1", "artifact", "/artifacts/art1"),
    }


def test_known_survives_a_failing_catalog(monkeypatch):
    def boom() -> Any:
        raise RuntimeError("down")

    monkeypatch.setattr("src.repositories.table_registry_repo", boom)
    monkeypatch.setattr(
        "src.repositories.source_connections_repo", lambda: _Repo(list=lambda: [{"id": "c1", "name": "Prod"}])
    )
    monkeypatch.setattr("src.repositories.marketplace_plugins_repo", boom)
    monkeypatch.setattr("src.repositories.artifacts_repo", boom)
    assert {kind for _t, kind, _r, _p in entities._known()} == {"data_source"}


def test_known_skips_too_short_terms(monkeypatch):
    monkeypatch.setattr(
        entities,
        "SOURCES",
        (lambda: [("ab", "table", "t:ab", "/catalog/t/ab"), ("abc", "table", "t:abc", "/catalog/t/abc")],),
    )
    assert [row[0] for row in entities._known()] == ["abc"]


EVERYONE_REACH = Audience("everyone", True, ())
FINANCE = Audience("groups:g1", False, ("g1",))
FINANCE_SALES = Audience("groups:g1,g2", False, ("g1", "g2"))


def test_artifact_linked_only_when_readable_at_the_page_reach(known):
    known.append(("Revenue board", "artifact", "a:open", "/artifacts/open"))
    known.append(("Finance board", "artifact", "a:fin", "/artifacts/fin"))
    known.append(("Private board", "artifact", "a:mine", "/artifacts/mine"))
    readers = {"a:open": frozenset({"everyone"}), "a:fin": frozenset({"g1"}), "a:mine": frozenset()}
    text = ["See the Revenue board, the Finance board and the Private board."]

    def names(reach):
        return [e.name for e in find_entities(text, reach=reach, readers=readers)]

    assert names(EVERYONE_REACH) == ["Revenue board"]
    assert names(FINANCE) == ["Revenue board", "Finance board"]
    assert names(FINANCE_SALES) == ["Revenue board"]
    assert names(None) == ["Revenue board"]


def test_readable_at_rules():
    assert readable_at(frozenset({"everyone"}), EVERYONE_REACH)
    assert not readable_at(frozenset({"g1"}), EVERYONE_REACH)
    assert readable_at(frozenset({"g1", "g2"}), FINANCE_SALES)
    assert not readable_at(frozenset({"g1"}), FINANCE_SALES)
    assert not readable_at(frozenset(), FINANCE)
    assert not readable_at(None, FINANCE)


def test_artifact_readers_marks_everyone_and_group_shares(monkeypatch):
    rows = [
        {"id": "a1", "visibility": "instance", "instance_audience": "everyone"},
        {"id": "a2", "visibility": "instance", "instance_audience": "shared"},
        {"id": "a3", "visibility": "instance", "instance_audience": "shared"},
        {"id": "a4", "visibility": "instance", "instance_audience": "shared"},
    ]
    monkeypatch.setattr("src.repositories.artifacts_repo", lambda: _Repo(list_all=lambda **kw: rows))
    monkeypatch.setattr(
        "app.services.library_sharing.share_group_ids_by_resource",
        lambda kind: {"a2": {"g1"}, "a3": {"everyone"}},
    )
    assert entities.artifact_readers() == {
        "a:a1": frozenset({"everyone"}),
        "a:a2": frozenset({"g1"}),
        "a:a3": frozenset({"everyone"}),
        "a:a4": frozenset(),
    }
