from __future__ import annotations

import pytest

pytestmark = pytest.mark.pg


def _auth(token):
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def shell(pg_engine_with_schema, monkeypatch, tmp_path):
    from tests.db_pg._parity_sweep_util import build_seeded_client

    client, admin_token = build_seeded_client("pg", tmp_path, monkeypatch, pg_engine_with_schema)
    monkeypatch.setattr("src.corporate_memory.curation.get_memory_config", lambda: {"enabled": True})
    from app.auth.jwt import create_access_token
    from src.repositories import (
        memory_domains_repo,
        resource_grants_repo,
        user_group_members_repo,
        user_groups_repo,
        users_repo,
    )

    memory_domains_repo().ensure_seed(domain_id="md_finance", slug="finance", name="Finance")
    users_repo().create(id="outsider1", email="outsider@test.com", name="Outsider")

    def grant_curation(user_id):
        group = user_groups_repo().create("Finance curators", created_by="admin1")
        user_group_members_repo().add_member(user_id, group["id"], "admin", "admin1")
        resource_grants_repo().create(group["id"], "memory_domain_curation", "md_finance", assigned_by="admin1")

    return {
        "client": client,
        "admin": _auth(admin_token),
        "curator": _auth(create_access_token("analyst1", "analyst@test.com")),
        "outsider": _auth(create_access_token("outsider1", "outsider@test.com")),
        "grant_curation": grant_curation,
    }


def test_a_curator_who_is_not_an_admin_opens_the_review_page(shell):
    shell["grant_curation"]("analyst1")
    response = shell["client"].get("/admin/improvement", headers=shell["curator"], follow_redirects=False)
    assert response.status_code == 200


def test_a_person_with_no_curation_is_refused(shell):
    response = shell["client"].get("/admin/improvement", headers=shell["outsider"], follow_redirects=False)
    assert response.status_code == 403


def test_a_missing_proposal_answers_404(shell):
    response = shell["client"].get(
        "/admin/improvement/proposals/prop_missing", headers=shell["admin"], follow_redirects=False
    )
    assert response.status_code == 404


def test_source_gaps_stay_admin_only(shell):
    shell["grant_curation"]("analyst1")
    response = shell["client"].get("/admin/improvement/source-gaps", headers=shell["curator"], follow_redirects=False)
    assert response.status_code == 403
