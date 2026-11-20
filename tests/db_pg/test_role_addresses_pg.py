from __future__ import annotations

import pytest

from app.auth.jwt import create_access_token

from .test_people_api_pg import _auth, _client, _import, _seed_directory, _set_switches

pytestmark = pytest.mark.pg_only


def _resolve(client, token, address):
    return client.get("/api/directory/resolve", params={"address": address}, headers=_auth(token))


def test_lead_manager_and_responsible_resolve_to_the_current_person(tmp_path, monkeypatch, pg_engine):
    client, admin_token = _client(tmp_path, monkeypatch, pg_engine)
    _seed_directory(client, admin_token)
    analyst = create_access_token("analyst1", "analyst@test.com")
    assert (
        client.put(
            "/api/directory/me/job-description",
            json={"text": "x", "responsibilities": [{"text": "Stripe reconciliation"}]},
            headers=_auth(analyst),
        ).status_code
        == 200
    )

    lead = _resolve(client, analyst, "lead:Finance / Treasury").json()
    assert (lead["kind"], lead["person"]["email"]) == ("lead", "petra@test.com")
    assert lead["since"] and lead["why"]
    assert _resolve(client, analyst, "lead:Finance/Treasury").json()["person"]["email"] == "petra@test.com"
    boss = _resolve(client, analyst, "manager:Analyst@test.com").json()
    assert (boss["kind"], boss["person"]["email"]) == ("manager", "admin@test.com")
    who = _resolve(client, analyst, "responsible:stripe").json()
    assert (who["kind"], who["person"]["email"]) == ("responsible", "analyst@test.com")
    assert who["why"] == "Responsibility: Stripe reconciliation"


def test_refusals_name_the_reason_and_a_hidden_person_is_never_returned(tmp_path, monkeypatch, pg_engine):
    from src.repositories import user_group_members_repo, user_groups_repo

    client, admin_token = _client(tmp_path, monkeypatch, pg_engine)
    _seed_directory(client, admin_token)
    analyst = create_access_token("analyst1", "analyst@test.com")

    bad = _resolve(client, analyst, "boss:Finance")
    assert (bad.status_code, bad.json()["detail"]["error"]) == (400, "role_unknown")
    none = _resolve(client, analyst, "lead:Nowhere")
    assert (none.status_code, none.json()["detail"]["error"]) == (404, "role_unresolved")
    nobody = _resolve(client, analyst, "manager:admin@test.com")
    assert (nobody.status_code, nobody.json()["detail"]["error"]) == (404, "role_unresolved")

    r = _import(
        client,
        admin_token,
        [
            {"email": "admin@test.com", "unit_path": ["Finance"], "title": "CFO"},
            {"email": "analyst@test.com", "unit_path": ["Finance", "Treasury"], "manager_email": "admin@test.com"},
            {"email": "petra@test.com", "unit_path": ["Finance", "Treasury"], "manager_email": "admin@test.com"},
        ],
    )
    assert r.status_code == 200, r.text
    many = _resolve(client, analyst, "lead:Finance / Treasury")
    assert (many.status_code, many.json()["detail"]["error"]) == (409, "role_ambiguous")
    assert {c["email"] for c in many.json()["detail"]["candidates"]} == {"analyst@test.com", "petra@test.com"}

    group = user_groups_repo().create("Guests", "guests", created_by="test")
    user_group_members_repo().add_member("admin1", group["id"], source="admin")
    _set_switches(tmp_path, sections={"people": {"hidden_groups": ["Guests"]}})
    hidden = _resolve(client, analyst, "manager:analyst@test.com")
    assert (hidden.status_code, hidden.json()["detail"]["error"]) == (404, "role_unresolved")


def test_the_manager_of_a_hidden_person_is_not_revealed(tmp_path, monkeypatch, pg_engine):
    from src.repositories import user_group_members_repo, user_groups_repo

    client, admin_token = _client(tmp_path, monkeypatch, pg_engine)
    _seed_directory(client, admin_token)
    analyst = create_access_token("analyst1", "analyst@test.com")
    assert _resolve(client, analyst, "manager:petra@test.com").status_code == 200

    group = user_groups_repo().create("Guests", "guests", created_by="test")
    user_group_members_repo().add_member("petra1", group["id"], source="admin")
    _set_switches(tmp_path, sections={"people": {"hidden_groups": ["Guests"]}})
    hidden = _resolve(client, analyst, "manager:petra@test.com")
    assert (hidden.status_code, hidden.json()["detail"]["error"]) == (404, "role_unresolved")
