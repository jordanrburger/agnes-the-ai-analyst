from __future__ import annotations

import os
import uuid
from pathlib import Path

import pytest

from src import source_anchors
from tests.db_pg.test_leak_matrix_facts_pg import _Adapter, _bearer, _persona

LIST = "crm_accounts"
ON = (
    "graph:\n  enabled: true\n  source_anchors: true\n  record_route: true\n  record_organisations: true\n"
    f"  organisation_list_table: {LIST}\n  organisation_list_id_column: account_id\n"
    "  organisation_list_name_column: account_name\n"
)


@pytest.fixture
def org_matrix(state_backend, seeded_app_both):
    if state_backend != "pg":
        pytest.skip("PG-only")
    from app.instance_config import reset_cache
    from src.db import close_analytics_db, get_analytics_db
    from src.record_route import run_reconcile
    from src.repositories import table_registry_repo

    overlay = Path(os.environ["DATA_DIR"]) / "state" / "instance.yaml"
    overlay.parent.mkdir(parents=True, exist_ok=True)
    original = overlay.read_text() if overlay.exists() else None
    overlay.write_text(ON)
    reset_cache()
    table_registry_repo().register(id=LIST, name=LIST, source_type="local", query_mode="local")
    conn = get_analytics_db()
    conn.execute(f"CREATE OR REPLACE TABLE {LIST} (account_id VARCHAR, account_name VARCHAR, revenue INTEGER)")
    conn.executemany(
        f"INSERT INTO {LIST} VALUES (?, ?, ?)",
        [("acct-0001", "Acme Ltd", 91000), ("acct-0002", "Acme Ltd", 4700), ("acct-0003", "Corundum Foods", 1)],
    )
    close_analytics_db()
    run_reconcile(kinds=("organisation",))
    yield {
        "client": _Adapter(seeded_app_both["client"]),
        "http": seeded_app_both["client"],
        "admin_token": seeded_app_both["admin_token"],
        "analyst_token": seeded_app_both["analyst_token"],
    }
    if original is None:
        overlay.unlink()
    else:
        overlay.write_text(original)
    reset_cache()


def _subject(row_id: str) -> str | None:
    import sqlalchemy as sa

    from src.db_pg import get_engine

    with get_engine().connect() as conn:
        return conn.execute(
            sa.text("SELECT fact_id FROM node_aliases WHERE natural_key = :key"), {"key": f"organisation:id:{row_id}"}
        ).scalar()


def _organisation_names() -> list[str]:
    import sqlalchemy as sa

    from src.db_pg import get_engine

    with get_engine().connect() as conn:
        keys = conn.execute(sa.text("SELECT natural_key FROM node_aliases WHERE type = 'organisation'")).scalars()
        return [key for key in keys if not key.startswith("organisation:id:")]


def _grant_list_to_analyst() -> None:
    from src.repositories import data_packages_repo, resource_grants_repo, user_group_members_repo, user_groups_repo

    slug = f"p-{uuid.uuid4().hex[:6]}"
    package = data_packages_repo().create(name=slug, slug=slug, description=None, icon=None, color=None, created_by="t")
    data_packages_repo().add_table(package, LIST, added_by="t")
    group = user_groups_repo().create(name=f"g-{uuid.uuid4().hex[:6]}", description="t", created_by="t")
    user_group_members_repo().add_member("analyst1", group["id"], source="admin", added_by="t")
    resource_grants_repo().create(group["id"], "data_package", package, "t", "required")


def _attach_policy() -> None:
    from src.repositories import table_registry_repo

    table_registry_repo().set_access_policy(LIST, f"SELECT * FROM {LIST} WHERE account_id = 'acct-0003'", None, "t")


def _sweep(om, subjects: list[str], *, visible_to=()) -> list:
    from leak_matrix import sweep_persona

    findings: list = []
    entries = [
        {"id": s, "visible_to": list(visible_to), "source": {"kind": "organisation", "id": LIST, "name": LIST}}
        for s in subjects
    ]
    sweep_persona(om["client"], _persona("analyst", om["analyst_token"]), [], findings, fact_subjects=entries)
    return [f for f in findings if "source parity" in f.surface]


def _claims_status(om, subject: str) -> int:
    return om["http"].get(f"/api/graph/{subject}/claims", headers=_bearer(om["analyst_token"])).status_code


def test_parity_holds_for_a_real_non_admin_before_a_grant_after_it_and_after_a_policy(org_matrix):
    from src.record_route import run_reconcile

    om = org_matrix
    subjects = [_subject("acct-0001"), _subject("acct-0002"), _subject("acct-0003")]
    assert len(set(subjects)) == 3

    assert _sweep(om, subjects) == []
    assert {_claims_status(om, s) for s in subjects} == {404}

    _grant_list_to_analyst()
    assert _sweep(om, subjects, visible_to=["analyst"]) == []
    assert {_claims_status(om, s) for s in subjects} == {200}
    body = om["http"].get(f"/api/graph/{subjects[0]}/claims", headers=_bearer(om["analyst_token"])).json()
    assert "acct-" not in str(body) and "91000" not in str(body)

    _attach_policy()
    assert _sweep(om, subjects) == []
    assert {_claims_status(om, s) for s in subjects} == {404}

    assert run_reconcile(kinds=("organisation",))["kinds"][0]["status"] == "list_refused"
    assert _sweep(om, subjects) == []
    assert _organisation_names() == []


def test_the_probe_reports_a_leak_when_the_reader_ignores_an_attached_policy(org_matrix, monkeypatch):
    from leak_matrix import LEAK

    om = org_matrix
    subject = _subject("acct-0003")
    _grant_list_to_analyst()
    _attach_policy()
    monkeypatch.setitem(source_anchors._READERS, "organisation", lambda _principal: None)
    assert [f.severity for f in _sweep(om, [subject])] == [LEAK]


def test_the_parity_config_picks_closed_then_open_sources_and_its_redacted_report_names_nothing(org_matrix):
    from leak_matrix import Redactor, render, sweep_persona
    from leak_matrix_source_parity import pick_subjects

    om = org_matrix
    analyst = _persona("analyst", om["analyst_token"])

    picked, report = pick_subjects(om["client"], om["admin_token"], analyst, per_kind=1, list_table=LIST)
    assert (report["organisation"]["open"], report["organisation"]["closed"]) == (0, 1)
    assert report["artifact"]["not_testable"]

    _grant_list_to_analyst()
    picked, report = pick_subjects(om["client"], om["admin_token"], analyst, per_kind=1, list_table=LIST)
    assert (report["organisation"]["open"], report["organisation"]["closed"]) == (1, 0)

    findings: list = []
    sweep_persona(om["client"], analyst, [], findings, fact_subjects=picked)
    assert [f for f in findings if "source parity" in f.surface] == []
    text = render([analyst], findings, Redactor(picked))
    assert "organisation-open-1" in text
    for secret in [entry["id"] for entry in picked] + [LIST, "Acme"]:
        assert secret not in text
