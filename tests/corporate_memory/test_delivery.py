from __future__ import annotations

from src.corporate_memory.scope import MemoryReader

from datetime import UTC, datetime

import pytest

from src.corporate_memory.delivery import (
    DEFINITIONS_COME_FIRST,
    DeliveryAudience,
    admits,
    bundle_item,
    core_set,
    domain_bundle_md5,
    render_domain_bundle,
    token_estimate,
)

FINANCE_USER = DeliveryAudience(reader=MemoryReader.member({"g_finance"}), domain_ids=frozenset({"md_finance", "md_company"}))
ADMIN = DeliveryAudience(reader=MemoryReader.member({"g_admin"}), domain_ids=None)
SCOPED_AGENT = DeliveryAudience(reader=MemoryReader.member({"g_finance"}), domain_ids=frozenset({"md_finance"}), restricted=True)


def _item(item_id="mem_a", *, audience="all", domains=("md_finance",), status="active", statement="Bench is is_bench."):
    return {
        "id": item_id,
        "revision": 1,
        "status": status,
        "title": f"title {item_id}",
        "statement": statement,
        "scope": audience,
        "domain_ids": list(domains),
        "updated_at": datetime(2026, 10, 1, tzinfo=UTC),
    }


@pytest.mark.parametrize(
    ("audience", "item", "expected"),
    [
        (FINANCE_USER, _item(), True),
        (FINANCE_USER, _item(status="retired"), False),
        (FINANCE_USER, _item(domains=("md_sales",)), False),
        (FINANCE_USER, _item(domains=("md_sales", "md_finance")), True),
        (FINANCE_USER, _item(audience="group:g_finance"), True),
        (FINANCE_USER, _item(audience="group:g_sales"), False),
        (FINANCE_USER, _item(audience="group:"), False),
        (FINANCE_USER, _item(audience="everyone"), False),
        (FINANCE_USER, _item(audience=""), False),
        (FINANCE_USER, _item(domains=()), True),
        (ADMIN, _item(domains=("md_sales",)), True),
        (ADMIN, _item(audience="group:g_sales"), False),
        (SCOPED_AGENT, _item(), True),
        (SCOPED_AGENT, _item(domains=("md_company",)), False),
        (SCOPED_AGENT, _item(domains=()), False),
    ],
)
def test_admits(audience, item, expected):
    assert admits(audience, item) is expected


def test_a_per_domain_bundle_admits_only_that_domain_when_granted():
    assert admits(FINANCE_USER, _item(domains=("md_finance", "md_sales")), domain_id="md_finance") is True
    assert admits(FINANCE_USER, _item(domains=("md_finance",)), domain_id="md_company") is False
    assert admits(FINANCE_USER, _item(domains=("md_sales",)), domain_id="md_sales") is False
    assert admits(ADMIN, _item(domains=("md_sales",)), domain_id="md_sales") is True
    assert admits(FINANCE_USER, _item(domains=()), domain_id="md_finance") is False


def test_a_restricted_principal_never_gets_a_domainless_item():
    assert admits(SCOPED_AGENT, _item(domains=(), audience="all")) is False


def test_the_core_set_ranks_by_support_then_recent_use_then_freshness():
    items = [_item("mem_a"), _item("mem_b"), _item("mem_c"), _item("mem_d")]
    items[3]["updated_at"] = datetime(2026, 10, 5, tzinfo=UTC)
    chosen = core_set(
        items,
        support={"mem_b": 3, "mem_c": 3},
        recent_use={"mem_c": 5},
        budget_tokens=10_000,
    )
    assert [i["id"] for i in chosen] == ["mem_c", "mem_b", "mem_d", "mem_a"]


def test_the_core_set_stays_inside_the_budget_and_skips_what_does_not_fit():
    big = _item("mem_big", statement="x" * 4000)
    small = _item("mem_small", statement="short")
    chosen = core_set([big, small], support={"mem_big": 9}, recent_use={}, budget_tokens=500)
    assert [i["id"] for i in chosen] == ["mem_small"]
    assert sum(token_estimate(i) for i in chosen) <= 500
    assert core_set([], support={}, recent_use={}, budget_tokens=500) == []


def test_a_bundle_item_carries_identity_and_the_statement_as_content():
    assert bundle_item(_item()) == {
        "id": "mem_a",
        "revision": 1,
        "title": "title mem_a",
        "content": "Bench is is_bench.",
        "scope": "all",
        "audience": "all",
        "domain_ids": ["md_finance"],
        "updated_at": "2026-10-01T00:00:00+00:00",
    }


def test_the_domain_bundle_is_deterministic_and_names_each_revision():
    domain = {"id": "md_finance", "slug": "finance", "name": "Finance", "description": "Money."}
    body = render_domain_bundle(domain, [_item("mem_b"), _item("mem_a")])
    assert body == render_domain_bundle(domain, [_item("mem_a"), _item("mem_b")])
    assert body.startswith(f"# Finance\n\nMoney.\n\n{DEFINITIONS_COME_FIRST}\n\n## Approved\n")
    assert body.index("_Memory item mem_a, revision 1_") < body.index("_Memory item mem_b, revision 1_")
    assert body.endswith("Bench is is_bench.\n")
    assert domain_bundle_md5(body) == domain_bundle_md5(render_domain_bundle(domain, [_item("mem_a"), _item("mem_b")]))


def test_an_empty_domain_bundle_says_so():
    assert render_domain_bundle({"id": "md_x", "slug": "x", "name": "X"}, []) == "# X\n\n_No items in this domain yet._\n"


def test_a_new_revision_changes_the_domain_hash():
    domain = {"id": "md_finance", "slug": "finance", "name": "Finance"}
    revised = dict(_item(), revision=2)
    assert domain_bundle_md5(render_domain_bundle(domain, [_item()])) != domain_bundle_md5(
        render_domain_bundle(domain, [revised])
    )


def test_delivery_is_off_without_the_switch_or_on_duckdb(monkeypatch):
    import src.corporate_memory.delivery as delivery

    monkeypatch.setattr(delivery, "get_memory_config", lambda: None)
    monkeypatch.setattr(delivery, "use_pg", lambda: True)
    assert delivery.delivery_enabled() is False
    monkeypatch.setattr(delivery, "get_memory_config", lambda: {"enabled": True})
    assert delivery.delivery_enabled() is True
    monkeypatch.setattr(delivery, "use_pg", lambda: False)
    assert delivery.delivery_enabled() is False


def test_every_item_costs_at_least_its_rendered_heading_and_identity():
    empty = _item("mem_e", statement="")
    empty["title"] = ""
    assert token_estimate(empty) >= len("_Memory item mem_e, revision 1_") // 4
    tiny = [dict(_item(f"mem_{n:04d}", statement="x"), title="") for n in range(1000)]
    chosen = core_set(tiny, support={}, recent_use={}, budget_tokens=500)
    assert 0 < len(chosen) < 1000
    assert sum(token_estimate(i) for i in chosen) <= 500
