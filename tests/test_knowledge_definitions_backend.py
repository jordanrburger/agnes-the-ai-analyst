from __future__ import annotations

import pytest

from app import library_definitions as defs
from tests.test_api_stack_views import (
    _auth,
    _create_group_with_analyst,
    _create_package,
    _grant,
    _telemetry_count,
)


from tests._page_refusal import refused_with


def _metric(**over):
    return {"id": "m/x", "name": "x", "display_name": "X", **over}


def _term(text, term_id="g/t"):
    return {"id": term_id, "term": text, "definition": "d"}


def _matches(metric, term):
    return bool(defs._term_keys(term) & defs._metric_keys(metric))


def test_a_short_acronym_does_not_swallow_a_term_with_that_alias():
    assert not _matches(_metric(display_name="Gross Margin"), _term("GM (General Manager)"))


def test_a_long_acronym_still_matches_the_term_that_spells_it():
    assert _matches(_metric(display_name="Annual Recurring Revenue"), _term("ARR"))


def test_an_id_tail_alone_does_not_match():
    assert not _matches(_metric(id="m/total", name="total", display_name="Total Revenue"), _term("Total", "total"))


def test_a_synonym_and_an_explicit_alias_match():
    assert _matches(_metric(display_name="Net Revenue", synonyms=["NR"]), _term("NR"))
    assert _matches(_metric(display_name="Customer Churn"), _term("Attrition (Customer Churn)"))


class _Metrics:
    def list(self):
        return [_metric(id="m/win", display_name="Win Rate", table_name="Orders EU")]


class _Glossary:
    def list(self, limit=0):
        return [_term("Win Rate", "g/open"), _term("Win Rate (Hidden)", "g/hidden")]


@pytest.fixture
def patched(monkeypatch):
    monkeypatch.setattr(defs, "get_accessible_tables", lambda user, conn: None)
    monkeypatch.setattr(defs, "metric_repo", lambda: _Metrics())
    monkeypatch.setattr(defs, "glossary_repo", lambda: _Glossary())
    monkeypatch.setattr(defs, "approved_metric_ids", lambda ids: set())
    monkeypatch.setattr("app.api.metrics._first_inaccessible_table", lambda metric, allowed: None)


def test_a_term_of_a_hidden_model_is_not_returned(patched, monkeypatch):
    monkeypatch.setattr("app.api.glossary.glossary_term_filter", lambda user: lambda t: t["id"] != "g/hidden")
    out = defs.package_definitions(["Orders EU"], {"id": "u"}, None)
    assert [(d["kind"], d["id"]) for d in out] == [("metric", "m/win"), ("term", "g/open")]


def _register_table(table_id, name):
    from src.repositories import table_registry_repo

    table_registry_repo().register(id=table_id, name=name, source_type="local", query_mode="local")


def _add(pkg_id, table_id):
    from src.db import get_system_db
    from src.repositories.data_packages import DataPackagesRepository

    conn = get_system_db()
    DataPackagesRepository(conn).add_table(pkg_id, table_id, added_by="test")
    conn.close()


def test_package_detail_matches_metrics_on_the_table_name_not_its_id(seeded_app, monkeypatch):
    from src.repositories import metric_repo

    monkeypatch.setattr("app.instance_config.get_knowledge_enabled", lambda: True)
    _register_table("orders_eu", "Orders EU")
    metric_repo().create(
        id="m/orders_by_region",
        name="orders_by_region",
        display_name="Orders By Region",
        category="core",
        sql="SELECT 1",
        table_name="Orders EU",
    )
    pkg_id = _create_package("name-vs-id")
    _add(pkg_id, "orders_eu")
    resp = seeded_app["client"].get("/api/data-packages/name-vs-id/detail", headers=_auth(seeded_app["admin_token"]))
    assert resp.status_code == 200, resp.text
    assert [d["id"] for d in resp.json()["definitions"]] == ["m/orders_by_region"]


def test_package_detail_survives_a_failing_definitions_lookup(seeded_app, monkeypatch):
    monkeypatch.setattr("app.instance_config.get_knowledge_enabled", lambda: True)

    def boom(*args, **kwargs):
        raise RuntimeError("down")

    monkeypatch.setattr("app.library_definitions.package_definitions", boom)
    _create_package("failing-defs")
    resp = seeded_app["client"].get("/api/data-packages/failing-defs/detail", headers=_auth(seeded_app["admin_token"]))
    assert resp.status_code == 200
    assert resp.json()["definitions"] == []


def test_usage_is_off_when_knowledge_is_off(seeded_app, monkeypatch):
    monkeypatch.setattr("app.instance_config.get_knowledge_enabled", lambda: False)
    resp = seeded_app["client"].get("/api/knowledge/definition-usage", headers=_auth(seeded_app["admin_token"]))
    assert resp.status_code == 404


def test_usage_lists_only_readable_packages_and_emits_no_view_event(seeded_app, monkeypatch):
    from src.repositories import glossary_repo, metric_repo

    monkeypatch.setattr("app.instance_config.get_knowledge_enabled", lambda: True)
    _register_table("usage_tbl", "Usage Tbl")
    metric_repo().create(
        id="m/u",
        name="usage_revenue",
        display_name="Usage Revenue",
        category="core",
        sql="SELECT 1",
        table_name="Usage Tbl",
        synonyms=["Usage ARR"],
    )
    glossary_repo().create(id="usage-term", term="Usage ARR", definition="Revenue from usage")
    glossary_repo().create(id="unused-term", term="Other revenue", definition="Unrelated")
    gid = _create_group_with_analyst("UsageG")
    shown = _create_package("usage-shown")
    hidden = _create_package("usage-hidden")
    _add(shown, "usage_tbl")
    _add(hidden, "usage_tbl")
    _grant(gid, "data_package", shown)
    before = _telemetry_count("data_package.view", "analyst1", "usage-shown")
    resp = seeded_app["client"].get("/api/knowledge/definition-usage", headers=_auth(seeded_app["analyst_token"]))
    assert resp.status_code == 200, resp.text
    assert resp.json()["usage"] == {
        "def:metric:m/u": [{"slug": "usage-shown", "name": "ViewPkg"}],
        "def:term:usage-term": [{"slug": "usage-shown", "name": "ViewPkg"}],
    }
    assert _telemetry_count("data_package.view", "analyst1", "usage-shown") == before


def test_term_pages_resolve_literal_percent_and_hide_filtered_terms(seeded_app, monkeypatch):
    from src.repositories import glossary_repo

    monkeypatch.setattr("app.web.spa.get_knowledge_enabled", lambda: True)
    glossary_repo().create(id="odd%20id", term="Odd", definition="d")
    client, headers = seeded_app["client"], _auth(seeded_app["admin_token"])
    literal = "/knowledge/definitions/term/odd%20id"
    assert refused_with(client, literal, headers=headers) is None
    assert refused_with(client, "/knowledge/definitions/term/odd id", headers=headers) == 404
    monkeypatch.setattr("app.api.glossary.glossary_term_filter", lambda user: lambda t: False)
    assert refused_with(client, literal, headers=headers) == 404
