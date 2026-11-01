"""``agnes_issues`` / ``agnes_issue_comments`` end-to-end on a real Postgres
backend.

Companion of the DuckDB-side declaration story covered generically by
``tests/test_internal_table_descriptions.py`` — everything here needs rows
in an actual ``issue_reports``/``issue_comments`` table, so it lives beside
the other backend-parametrized suites, following
``tests/db_pg/test_agnes_turns_internal_table_pg.py``'s shape: both ids are
Postgres-only projections (A3 PG-first ratchet, ``issue_reports`` landed
after the freeze), so the DuckDB half of ``state_backend`` is the negative
control — neither id is registered, neither joins the seeded package.

What this pins:

* the ids are registered and join the seeded ``agnes-usage`` package on
  Postgres — and on Postgres only;
* a reporter sees only their own issues and the comments on them (including
  an admin's reply on THEIR issue); an admin sees every row.
"""

from __future__ import annotations

import pytest

from connectors.internal.registry import (
    USAGE_PACKAGE_SLUG,
    ensure_internal_package_seeded,
    ensure_internal_tables_registered,
)
from src.repositories import (
    data_packages_repo,
    issue_reports_repo,
    resource_grants_repo,
    user_group_members_repo,
    user_groups_repo,
)

ISSUES_ID = "agnes_issues"
COMMENTS_ID = "agnes_issue_comments"
ANALYST_ID = "analyst1"


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _boot() -> None:
    """One startup pass — ``seeded_app_both``'s client never runs the ASGI
    lifespan, so what ``app/main.py`` does at boot is replayed here."""
    ensure_internal_package_seeded(newly_registered=ensure_internal_tables_registered())


def _member_ids(pkg_id: str) -> set[str]:
    return {t["id"] for t in data_packages_repo().list_tables(pkg_id)}


def _grant_usage_package(user_id: str, *, group_name: str = "issues-pkg-testers") -> str:
    """Put the seeded ``agnes-usage`` package in *user_id*'s stack, through
    the repository factory so the helper works on either backend (mirrors
    ``tests/db_pg/test_agnes_turns_internal_table_pg.py``'s helper of the
    same name)."""
    pkg = data_packages_repo().get_by_slug(USAGE_PACKAGE_SLUG)
    assert pkg is not None, "the agnes-usage package must be seeded first"

    groups = user_groups_repo()
    grp = groups.get_by_name(group_name) or groups.create(name=group_name, description="test", created_by="test")
    members = user_group_members_repo()
    if not members.has_membership(user_id, grp["id"]):
        members.add_member(user_id, grp["id"], source="admin", added_by="test")
    grants = resource_grants_repo()
    if not grants.has_grant([grp["id"]], "data_package", pkg["id"]):
        grants.create(
            group_id=grp["id"],
            resource_type="data_package",
            resource_id=pkg["id"],
            assigned_by="test",
            requirement="required",
        )
    return pkg["id"]


def _query(app, token: str, sql: str):
    return app["client"].post("/api/query", json={"sql": sql}, headers=_auth(token))


def test_registered_and_in_usage_package_on_pg_only(seeded_app_both, state_backend):
    _boot()
    pkg = data_packages_repo().get_by_slug(USAGE_PACKAGE_SLUG)
    assert pkg is not None
    members = _member_ids(pkg["id"])
    if state_backend == "pg":
        assert {ISSUES_ID, COMMENTS_ID} <= members
    else:
        assert not ({ISSUES_ID, COMMENTS_ID} & members)


@pytest.mark.pg_only
def test_reporter_sees_only_own_rows_and_admin_replies(seeded_app_both, state_backend, monkeypatch):
    from app import switches

    _boot()
    _grant_usage_package(ANALYST_ID)
    repo = issue_reports_repo()
    mine = repo.create(
        title="mine",
        body=None,
        kind="bug",
        created_by=ANALYST_ID,
        created_by_email=None,
        source_surface="web",
        page_url=None,
        context={"k": "v"},
    )
    theirs = repo.create(
        title="theirs",
        body=None,
        kind="bug",
        created_by="someone-else",
        created_by_email=None,
        source_surface="web",
        page_url=None,
        context=None,
    )
    restricted = repo.create(
        title="restricted",
        body=None,
        kind="bug",
        created_by="someone-else",
        created_by_email=None,
        source_surface="web",
        page_url="https://agnes.example/admin/session-analysis/x",
        context=None,
    )
    repo.add_comment(mine["id"], author_id="admin1", author_email="ops@example.com", author_kind="admin", body="on it")
    repo.add_comment(theirs["id"], author_id="someone-else", author_email=None, author_kind="reporter", body="me too")
    repo.add_comment(restricted["id"], author_id="someone-else", author_email=None, author_kind="reporter", body="x")
    for issue in (theirs, restricted):
        repo.add_participant(issue["id"], ANALYST_ID, added_by="someone-else", cap=20)
    token = seeded_app_both["analyst_token"]

    def titles() -> list[str]:
        resp = _query(seeded_app_both, token, f"SELECT number, title FROM {ISSUES_ID} ORDER BY number")
        assert resp.status_code == 200, resp.text
        return [r[1] for r in resp.json()["rows"]]

    def bodies() -> list[str]:
        resp = _query(seeded_app_both, token, f"SELECT body FROM {COMMENTS_ID} ORDER BY body")
        assert resp.status_code == 200, resp.text
        return [r[0] for r in resp.json()["rows"]]

    assert titles() == ["mine"]
    assert bodies() == ["on it"]

    real = switches.switch_value
    monkeypatch.setattr(switches, "switch_value", lambda name: True if name == "issue_participants" else real(name))
    assert titles() == ["mine", "theirs"]
    assert bodies() == ["me too", "on it"]


@pytest.mark.pg_only
def test_admin_sees_every_row(seeded_app_both, state_backend):
    _boot()
    repo = issue_reports_repo()
    repo.create(
        title="a",
        body=None,
        kind="bug",
        created_by="u1",
        created_by_email=None,
        source_surface="web",
        page_url=None,
        context=None,
    )
    repo.create(
        title="b",
        body=None,
        kind="bug",
        created_by="u2",
        created_by_email=None,
        source_surface="web",
        page_url=None,
        context=None,
    )
    resp = _query(seeded_app_both, seeded_app_both["admin_token"], f"SELECT COUNT(*) FROM {ISSUES_ID}")
    assert resp.status_code == 200, resp.text
    assert int(resp.json()["rows"][0][0]) >= 2


@pytest.mark.pg_only
def test_reporter_reads_no_triage_state_or_history(seeded_app_both, state_backend, monkeypatch):
    from app import switches
    from app.worker.kinds_issue_triage import run
    from src.repositories import issue_triage_repo

    real = switches.switch_value
    on = {"issue_triage", "issue_responders"}
    monkeypatch.setattr(switches, "switch_value", lambda name: True if name in on else real(name))
    _boot()
    _grant_usage_package(ANALYST_ID)
    issue_triage_repo().save_rubric(responders=[], coordinators_group_id=None, enabled=True, updated_by="admin1")
    mine = issue_reports_repo().create(
        title="mine",
        body=None,
        kind="bug",
        created_by=ANALYST_ID,
        created_by_email=None,
        source_surface="web",
        page_url=None,
        context=None,
    )
    assert run({"issue_id": mine["id"]})["state"] == "decided"
    token = seeded_app_both["analyst_token"]

    resp = _query(seeded_app_both, token, f"SELECT * FROM {ISSUES_ID}")
    assert resp.status_code == 200, resp.text
    columns = {str(c).lower() for c in resp.json()["columns"]}
    assert not {
        c
        for c in columns
        if "responder" in c
        or "triage" in c
        or "withdraw" in c
        or "relink" in c
        or "duplicate" in c
        or c in {"state", "confidence", "set_by", "version"}
    }
    detail = seeded_app_both["client"].get(f"/api/issues/{mine['id']}", headers={"Authorization": f"Bearer {token}"})
    assert detail.status_code == 200, detail.text
    assert detail.json()["triage"] is None
    for table, key in (
        ("issue_triage", "issue_id"),
        ("issue_responder_moves", "issue_id"),
        ("issue_released_keys", "issue_id"),
        ("issue_relinks", "issue_id"),
        ("issue_duplicates", "issue_id"),
        ("issue_participants", "issue_id"),
        ("issue_participant_events", "issue_id"),
        ("issue_triage_rubric", "id"),
    ):
        sql = f"SELECT i.number FROM {ISSUES_ID} i JOIN {table} t ON t.{key} = i.id"
        refused = _query(seeded_app_both, token, sql)
        assert refused.status_code != 200, sql
        assert table in refused.text, refused.text
