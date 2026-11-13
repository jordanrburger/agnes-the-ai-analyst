from __future__ import annotations

import pytest

from tests.db_pg._memory_delivery_util import memory_world

pytestmark = pytest.mark.pg

URL = "/api/knowledge/topics"


@pytest.fixture
def world(pg_engine_with_schema, monkeypatch, tmp_path):
    w = memory_world(pg_engine_with_schema, monkeypatch, tmp_path)
    monkeypatch.setattr("app.instance_config.get_knowledge_enabled", lambda: True)
    w.add_domain("md_company", "company", "Company")
    w.add_domain("md_finance", "finance", "Finance")
    w.add_group("Finance", ["fin1"], ["md_company", "md_finance"])
    w.add_group("Sales", ["sales1"], ["md_company"])
    return w


def _topics(world, user_id=None):
    headers = world.admin_headers if user_id is None else world.headers(user_id)
    response = world.client.get(URL, headers=headers)
    assert response.status_code == 200, response.text
    return {t["id"]: t for t in response.json()["topics"]}


def test_everyone_gets_the_topic_with_only_what_they_may_see(world):
    open_item = world.approve("Payroll runs monthly for everyone.", domains=["md_company"], title="Payroll is monthly")
    finance_only = world.approve(
        "Payroll closes on the 25th.",
        domains=["md_finance"],
        audience=f"group:{world.groups['Finance']}",
        title="Payroll is closed on the 25th",
    )
    admin = _topics(world)
    finance = _topics(world, "fin1")
    sales = _topics(world, "sales1")
    assert "payroll" in admin and "payroll" in finance and "payroll" in sales
    assert admin["payroll"]["name"] == sales["payroll"]["name"] == "Payroll"
    assert sales["payroll"]["area"] == "Company"
    assert set(finance["payroll"]["memory"]) == {open_item, finance_only}
    assert sales["payroll"]["memory"] == [open_item]


def test_a_topic_with_nothing_visible_is_left_out(world):
    world.approve(
        "Bonus pool is set in March.",
        domains=["md_finance"],
        audience=f"group:{world.groups['Finance']}",
        title="Bonus pool timing",
    )
    world.approve(
        "Bonus pool excludes contractors.",
        domains=["md_finance"],
        audience=f"group:{world.groups['Finance']}",
        title="Bonus pool eligibility",
    )
    assert "bonus-pool" in _topics(world, "fin1")
    assert "bonus-pool" not in _topics(world, "sales1")


def test_answers_404_while_knowledge_is_off(world, monkeypatch):
    monkeypatch.setattr("app.instance_config.get_knowledge_enabled", lambda: False)
    assert world.client.get(URL, headers=world.admin_headers).status_code == 404


def test_a_retired_learned_item_leaves_its_topic(world):
    monthly = world.approve("Invoices go out on the 1st.", domains=["md_company"], title="Invoices go out monthly")
    yearly = world.approve("Invoices go out each January.", domains=["md_company"], title="Invoices go out yearly")
    gone = world.approve("Invoices go out on Fridays.", domains=["md_company"], title="Invoices go out weekly")
    world.retire(gone)
    assert set(_topics(world)["invoices-go-out"]["memory"]) == {monthly, yearly}


def test_an_old_learned_item_stays_in_its_topic_past_any_page_size(world, monkeypatch):
    monkeypatch.setattr("app.api.knowledge_memory.MAX_ITEMS", 2)
    monkeypatch.setattr("app.api.knowledge_memory.PAGE_SIZE", 2)
    monkeypatch.setattr("app.api.knowledge_topics.PAGE_SIZE", 2)
    oldest = world.approve("Expenses are filed by the 5th.", domains=["md_company"], title="Expenses are filed monthly")
    older = world.approve(
        "Expenses are filed with a receipt.", domains=["md_company"], title="Expenses are filed with receipts"
    )
    for n in range(4):
        world.approve(f"Rule number {n} for desks.", domains=["md_company"], title=f"Desk rule {n}")
    for user_id in (None, "sales1"):
        assert set(_topics(world, user_id)["expenses"]["memory"]) == {oldest, older}
