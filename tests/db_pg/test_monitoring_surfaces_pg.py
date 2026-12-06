from __future__ import annotations

import pytest
from fastapi import HTTPException

pytestmark = pytest.mark.pg_only
BASE = "/api/v1/monitoring"


@pytest.fixture
def world(state_backend, seeded_app_both):
    if state_backend != "pg":
        pytest.skip("Indicator monitoring requires Postgres.")
    from app.instance_config import reset_cache

    path = seeded_app_both["data_dir"] / "state" / "instance.yaml"
    path.write_text("features:\n  monitored_indicators: true\n  home_semantic_metric_numbers: true\n")
    reset_cache()
    yield seeded_app_both
    reset_cache()


def _auth(token):
    return {"Authorization": f"Bearer {token}"}


def test_personal_set_management_selection_and_stale_revision(world):
    client = world["client"]
    owner = _auth(world["admin_token"])
    reader = _auth(world["analyst_token"])
    created = client.post(f"{BASE}/sets", json={"name": "Important numbers"}, headers=owner)
    assert created.status_code == 201, created.text
    row = created.json()
    assert row["next_due_at"] and row["scope"] == "personal"
    assert client.get(f"{BASE}/sets/{row['id']}", headers=reader).status_code == 404
    follow = client.put(f"{BASE}/selection", json={"set_id": row["id"], "selected": True}, headers=owner)
    assert follow.status_code == 200
    assert follow.json()["set_ids"] == [row["id"]]
    assert client.get(f"{BASE}/selection", headers=reader).json()["set_ids"] == []
    brief = client.get(f"{BASE}/brief", headers=owner)
    assert brief.status_code == 200
    assert brief.json()["data"][0]["evaluation"] is None
    assert brief.json()["new_count"] == 0
    from src.repositories import monitoring_repo

    repo = monitoring_repo()
    pending = repo.begin_evaluation(row["id"], row["config_revision"])
    queued = client.get(f"{BASE}/sets/{row['id']}", headers=owner).json()
    assert queued["evaluation"] is None
    assert queued["latest_evaluation"]["id"] == pending["id"]
    assert queued["latest_evaluation"]["status"] == "queued"
    repo.claim_evaluation(pending["id"], "attempt")
    repo.update_evaluation_context(pending["id"], "attempt", {"observed_at": pending["created_at"].isoformat()})
    repo.fail_evaluation(pending["id"], "attempt", "model_unavailable")
    terminal = client.get(f"{BASE}/sets/{row['id']}", headers=owner).json()
    assert terminal["evaluation"] is None
    assert terminal["latest_evaluation"]["status"] == "failed"
    failed = client.get(f"{BASE}/evaluations/{pending['id']}", headers=owner)
    assert failed.status_code == 200, failed.text
    failed_view = failed.json()
    assert (
        failed_view["status"],
        failed_view["error_code"],
        failed_view["result"],
        failed_view["outdated"],
    ) == ("failed", "model_unavailable", None, False)
    assert client.get(f"{BASE}/evaluations/{pending['id']}", headers=reader).status_code == 404
    failed_brief = client.get(f"{BASE}/brief", headers=owner).json()
    assert failed_brief["data"][0]["latest_evaluation"]["id"] == pending["id"]
    assert failed_brief["data"][0]["latest_evaluation"]["result"] is None
    settings = {"name": "Renamed", "revision": row["config_revision"]}
    assert client.put(f"{BASE}/sets/{row['id']}", json=settings, headers=owner).status_code == 200
    assert client.put(f"{BASE}/sets/{row['id']}", json=settings, headers=owner).status_code == 409
    refused = client.post(
        f"{BASE}/sets/{row['id']}/indicators",
        json={"name": "Unknown source", "source": {"kind": "metric", "metric_id": "missing-metric"}},
        headers=owner,
    )
    assert refused.status_code in (403, 404)
    deleted = client.delete(f"{BASE}/sets/{row['id']}", headers=owner)
    assert deleted.status_code == 204 and deleted.content == b""
    assert client.get(f"{BASE}/sets/{row['id']}", headers=owner).status_code == 404


def test_brief_reads_a_stored_result_written_by_a_newer_build(world):
    from datetime import UTC, datetime

    from src.monitoring.authority import provision_default_evaluator, resolve_authority
    from src.repositories import metric_repo, monitoring_repo

    provision_default_evaluator("admin1")
    metric_repo().create(
        id="margin",
        name="margin",
        display_name="Margin",
        category="Finance",
        sql="SELECT 38.4 AS value",
        grain="current",
    )
    repo = monitoring_repo()
    row = repo.save_set("admin1", {"name": "Rolled back", "scope": "personal"})
    indicator = repo.save_indicator(row["id"], {"name": "Margin", "source": {"kind": "metric", "metric_id": "margin"}})
    repo.select("admin1", set_id=row["id"])
    row = repo.get_set(row["id"])
    _principal, proof, _agent = resolve_authority(row)
    assessment = {
        "indicator_id": indicator["id"],
        "status": "attention",
        "headline": "Margin fell",
        "explanation": "Costs rose.",
        "evidence": ["metric:margin"],
        "field_from_newer_build": "Ask finance",
    }
    run = repo.begin_evaluation(row["id"], row["config_revision"], idempotency_key="newer-build")
    repo.claim_evaluation(run["id"], "newer-build")
    repo.update_evaluation_context(run["id"], "newer-build", proof)
    assert repo.publish_evaluation(
        run["id"],
        "newer-build",
        row["config_revision"],
        proof,
        {
            "summary": "Margin fell",
            "observations": [],
            "assessments": [assessment],
            "evidence": [],
            "evaluated_at": datetime.now(UTC).isoformat(),
            "agent_id": "monitor",
        },
        [{**assessment, "status": "open"}],
    )
    client = world["client"]
    owner = _auth(world["admin_token"])
    brief = client.get(f"{BASE}/brief", headers=owner)
    assert brief.status_code == 200, brief.text
    [shown] = [item for item in brief.json()["data"] if item["id"] == row["id"]]
    read = shown["evaluation"]["result"]["assessments"][0]
    assert read["headline"] == "Margin fell"
    assert "field_from_newer_build" not in read
    single = client.get(f"{BASE}/evaluations/{run['id']}", headers=owner)
    assert single.status_code == 200, single.text


def test_scoped_agent_cannot_read_owner_monitoring_outside_its_source_scope(world):
    from app.auth.session_principal import AgentPrincipal
    from app.services import monitoring
    from src.repositories import monitoring_repo

    repo = monitoring_repo()
    row = repo.save_set(
        "admin1",
        {"name": "Private context", "scope": "personal", "context": {"collection_ids": ["private-collection"]}},
    )
    repo.select("admin1", set_id=row["id"])
    principal = AgentPrincipal(
        session_id="restricted",
        agent_id="restricted-agent",
        owner_user_id="admin1",
        owner_email="admin@test.com",
        caller_user_id="admin1",
        intersection={},
    )
    indicator = repo.save_indicator(
        row["id"], {"name": "Private indicator", "source": {"kind": "metric", "metric_id": "private-metric"}}
    )
    parent = repo.get_set(row["id"])
    run = repo.begin_evaluation(row["id"], parent["config_revision"])
    repo.claim_evaluation(run["id"], "private-attempt")
    proof = {"digest": "private-proof"}
    repo.update_evaluation_context(run["id"], "private-attempt", proof)
    repo.publish_evaluation(
        run["id"],
        "private-attempt",
        parent["config_revision"],
        proof,
        {"observations": []},
        [
            {
                "indicator_id": indicator["id"],
                "status": "open",
                "headline": "Private situation",
                "explanation": "Private context",
            }
        ],
    )
    finding = repo.list_findings(row["id"])[0]
    assert monitoring.list_findings(principal)["data"] == []
    with pytest.raises(HTTPException) as direct_refused:
        monitoring.list_findings(principal, finding_id=finding["id"])
    assert direct_refused.value.detail["error"] == "monitoring_personal_credential_required"
    assert monitoring.list_sets(principal)["data"] == []
    assert monitoring.brief(principal)["data"] == []
    with pytest.raises(HTTPException) as raised:
        monitoring.get_set(row["id"], principal)
    assert raised.value.status_code == 403
    assert raised.value.detail["error"] == "monitoring_personal_credential_required"
    with pytest.raises(HTTPException) as create_refused:
        monitoring.save_set({"name": "Personal", "scope": "personal"}, principal)
    assert create_refused.value.detail["error"] == "monitoring_personal_credential_required"


def test_automatic_pin_tracking_uses_same_selection_and_owned_removal(world):
    from src.monitoring.home_pins import home_pin_set_id, sync_existing_home_pins
    from src.repositories import home_pins_repo, metric_repo, monitoring_repo

    client = world["client"]
    owner = _auth(world["admin_token"])
    pins = home_pins_repo()
    pin, _created = pins.add("admin1", "", "unavailable-metric", limit=8, kind="metric")
    assert sync_existing_home_pins("admin1")["added"] == 1
    set_id = home_pin_set_id("admin1")
    view = client.get(f"{BASE}/sets/{set_id}", headers=owner)
    assert view.status_code == 200, view.text
    indicator = view.json()["indicators"][0]
    assert indicator["source"]["home_pin_id"] == pin["id"]
    assert "_home_pin_id" not in indicator["source"]
    assert client.get(f"{BASE}/selection", headers=owner).json()["set_ids"] == [set_id]
    renamed = client.put(
        f"{BASE}/sets/{set_id}/indicators/{indicator['id']}",
        json={"name": "My number", "revision": view.json()["config_revision"]},
        headers=owner,
    )
    assert renamed.status_code == 200, renamed.text
    assert renamed.json()["source"]["home_pin_id"] == pin["id"]
    parent = monitoring_repo().get_set(set_id)
    replaced = client.put(
        f"{BASE}/sets/{set_id}/indicators/{indicator['id']}",
        json={
            "name": "Different",
            "revision": parent["config_revision"],
            "source": {"kind": "metric", "metric_id": "different"},
        },
        headers=owner,
    )
    assert replaced.status_code == 409
    stale = client.delete(
        f"{BASE}/indicators/{indicator['id']}", params={"revision": parent["config_revision"] - 1}, headers=owner
    )
    assert stale.status_code == 409
    assert pins.list_for_user("admin1")[0]["id"] == pin["id"]
    removed = client.delete(
        f"{BASE}/indicators/{indicator['id']}", params={"revision": parent["config_revision"]}, headers=owner
    )
    assert removed.status_code == 204 and removed.content == b""
    assert pins.list_for_user("admin1") == []
    assert monitoring_repo().list_indicators(set_id) == []
    pins.add("admin1", "", "second-metric", limit=8, kind="metric")
    sync_existing_home_pins("admin1")
    stopped = client.put(f"{BASE}/selection", json={"set_id": set_id, "selected": False}, headers=owner)
    assert stopped.status_code == 200, stopped.text
    assert pins.list_for_user("admin1") == []
    sync_existing_home_pins("admin1")
    assert client.get(f"{BASE}/selection", headers=owner).json()["set_ids"] == []
    metric_repo().create(
        id="numeric-home-source",
        name="numeric-home-source",
        display_name="Known number",
        category="Operations",
        sql="SELECT 42 AS value",
        grain="current",
    )
    added = client.post(
        f"{BASE}/sets/{set_id}/indicators",
        json={"name": "Known number", "source": {"kind": "metric", "metric_id": "numeric-home-source"}},
        headers=owner,
    )
    assert added.status_code == 201, added.text
    assert added.json()["source"]["home_pin_id"] == pins.list_for_user("admin1")[0]["id"]
    refused_origin = client.post(
        f"{BASE}/sets/{set_id}/indicators",
        json={
            "name": "Forged",
            "source": {"kind": "metric", "metric_id": "numeric-home-source", "home_pin_id": "forged"},
        },
        headers=owner,
    )
    assert refused_origin.status_code == 422
    assert client.delete(f"{BASE}/sets/{set_id}", headers=owner).status_code == 204
    assert pins.list_for_user("admin1") == []
    sync_existing_home_pins("admin1")
    assert monitoring_repo().get_set(set_id) is None


def test_monitoring_credentials_bind_live_owned_full_chat_and_preserve_mcp_surface(world):
    import hashlib

    import jwt

    from starlette.requests import Request

    from app.auth.dependencies import require_person_credential
    from app.auth.jwt import create_access_token, get_signing_secret, verify_token
    from app.auth.pat_resolver import resolve_token_to_user
    from app.chat.types import Surface
    from src.monitoring.credentials import require_monitoring_credential
    from src.monitoring.home_pins import home_pin_set_id, sync_existing_home_pins
    from src.repositories import (
        access_token_repo,
        agents_repo,
        chat_session_repo,
        home_pins_repo,
        metric_repo,
        users_repo,
    )
    from tests.helpers.auth import mint_mcp_oauth_token

    client = world["client"]
    person = _auth(world["admin_token"])
    personal = client.post(f"{BASE}/sets", json={"name": "Private owner context"}, headers=person).json()
    metric_repo().create(
        id="credential-number",
        name="credential-number",
        display_name="Credential number",
        category="Operations",
        sql="SELECT 42.7 AS value",
        grain="current",
    )
    home_pins_repo().add("admin1", "", "credential-number", kind="metric", limit=8)
    sync_existing_home_pins("admin1")
    managed = home_pin_set_id("admin1")
    agents_repo().create(
        id="monitoring-full-chat",
        owner_user_id="admin1",
        name="Owned custom agent",
        slug="owned-full-monitoring-chat",
        status="ready",
        tables_mode="all",
        plugins_mode="all",
        connections_mode="all",
        memory_mode="all",
    )
    session = chat_session_repo().create_session(
        user_email="admin@test.com", surface=Surface.WEB, agent_id="monitoring-full-chat"
    )

    def chat_token(session_id):
        claims = {"scope": "chat"}
        if session_id is not None:
            claims["chat_session_id"] = session_id
        return create_access_token("admin1", "admin@test.com", extra_claims=claims)

    def add_number(token, metric_id):
        metric_repo().create(
            id=metric_id,
            name=metric_id,
            display_name=metric_id,
            category="Operations",
            sql="SELECT 42.7 AS value",
            grain="current",
        )
        return client.post(
            f"{BASE}/sets/{managed}/indicators",
            json={"name": metric_id, "source": {"kind": "metric", "metric_id": metric_id}},
            headers=_auth(token),
        )

    def pat_token(user_id, email, identifier, claims=None):
        token = create_access_token(user_id, email, typ="pat", token_id=identifier, extra_claims=claims)
        access_token_repo().create(
            id=identifier,
            user_id=user_id,
            name="Monitoring personal token",
            token_hash=hashlib.sha256(token.encode()).hexdigest(),
            prefix=token[:12],
            surface="stack",
        )
        return token

    def credential_request(token):
        return Request(
            {
                "type": "http",
                "method": "GET",
                "path": f"{BASE}/sets",
                "headers": [(b"authorization", f"Bearer {token}".encode())],
            }
        )

    connector = mint_mcp_oauth_token("admin1", "admin@test.com")
    request = credential_request(connector)
    authenticated, error = resolve_token_to_user(None, connector, request)
    assert error is None
    assert authenticated["credential_surface"] == "stack"
    assert require_monitoring_credential(request, authenticated) is authenticated
    assert authenticated["credential_surface"] == "stack"
    with pytest.raises(HTTPException) as original_guard:
        require_person_credential(request, authenticated)
    assert original_guard.value.status_code == 403
    connector_add = add_number(connector, "oauth-number")
    assert connector_add.status_code == 201, connector_add.text
    assert connector_add.json()["source"]["home_pin_id"] in {
        pin["id"] for pin in home_pins_repo().list_for_user("admin1")
    }
    pat = pat_token("admin1", "admin@test.com", "monitoring-person-pat")
    assert add_number(pat, "pat-number").status_code == 201
    live_chat = chat_token(session.id)
    chat_request = credential_request(live_chat)
    bound_user, error = resolve_token_to_user(None, live_chat, chat_request)
    assert error is None
    assert bound_user["credential_surface"] == "stack"
    assert require_monitoring_credential(chat_request, bound_user) is bound_user
    assert bound_user["credential_surface"] == "stack"
    assert client.get(f"{BASE}/sets/{personal['id']}", headers=_auth(live_chat)).status_code == 200
    accepted = add_number(live_chat, "chat-number")
    assert accepted.status_code == 201, accepted.text
    legacy_payload = verify_token(live_chat)
    legacy_payload.pop("typ")
    legacy = jwt.encode(legacy_payload, get_signing_secret(), algorithm="HS256")
    assert client.get(f"{BASE}/sets/{personal['id']}", headers=_auth(legacy)).status_code == 200
    assert add_number(legacy, "legacy-chat-number").status_code == 201
    wrong_owner = chat_session_repo().create_session(
        user_email="analyst@test.com", surface=Surface.WEB, agent_id="monitoring-full-chat"
    )
    missing_agent = chat_session_repo().create_session(user_email="admin@test.com", surface=Surface.WEB)
    action = chat_session_repo().create_session(
        user_email="admin@test.com", surface=Surface.WEB, agent_id="monitoring-full-chat", profile="agent-action"
    )

    def refused(token):
        read = client.get(f"{BASE}/sets/{personal['id']}", headers=_auth(token))
        assert read.status_code == 403, read.text
        assert read.json()["detail"]["error"] == "monitoring_credential_required"
        written = add_number(token, "refused-chat-number")
        assert written.status_code == 403, written.text
        assert written.json()["detail"]["error"] == "monitoring_credential_required"
        assert not any(pin["query_name"] == "refused-chat-number" for pin in home_pins_repo().list_for_user("admin1"))

    for invalid_session in (None, "missing-conversation", wrong_owner.id, missing_agent.id, action.id):
        refused(chat_token(invalid_session))
    scoped_pat = pat_token(
        "admin1", "admin@test.com", "monitoring-chat-pat", {"scope": "chat", "chat_session_id": session.id}
    )
    refused(scoped_pat)
    users_repo().create_service_account(
        id="monitoring-service", email="monitoring-service@example.com", name="Monitoring service"
    )
    service = pat_token("monitoring-service", "monitoring-service@example.com", "monitoring-service-pat")
    refused(service)
    for mode in ("tables_mode", "plugins_mode", "connections_mode", "memory_mode"):
        agents_repo().update("monitoring-full-chat", **{mode: "selected"})
        refused(live_chat)
        agents_repo().update("monitoring-full-chat", **{mode: "all"})
    assert client.get(f"{BASE}/sets/{personal['id']}", headers=_auth(live_chat)).status_code == 200


def test_brief_search_matches_authorized_indicators_before_pagination(world, monkeypatch):
    from src.monitoring import authority
    from src.repositories import monitoring_repo, users_repo

    repo = monitoring_repo()
    for index in range(25):
        row = repo.save_set("admin1", {"name": f"Operations {index}"})
        repo.save_indicator(
            row["id"], {"name": "Ordinary", "source": {"kind": "metric", "metric_id": f"metric-{index}"}}
        )
        repo.select("admin1", set_id=row["id"])
    target = repo.save_set("admin1", {"name": "Finance"})
    matching = repo.save_indicator(
        target["id"], {"name": "Žluťoučký ukazatel", "source": {"kind": "metric", "metric_id": "target"}}
    )
    repo.save_indicator(target["id"], {"name": "Other", "source": {"kind": "metric", "metric_id": "other"}})
    repo.select("admin1", set_id=target["id"])
    unfollowed = repo.save_set("admin1", {"name": "Unselected finance"})
    checked_sets = set()
    may_read_set = authority.may_read_set

    def track_audience(row, user):
        checked_sets.add(row["id"])
        return may_read_set(row, user)

    monkeypatch.setattr(authority, "may_read_set", track_audience)
    client = world["client"]
    owner = _auth(world["admin_token"])
    first = client.get(f"{BASE}/brief", headers=owner).json()
    assert first["has_more"]
    assert target["id"] not in {row["id"] for row in first["data"]}
    assert unfollowed["id"] not in checked_sets
    found = client.get(f"{BASE}/brief", params={"query": "ZLUTOUCKY UKAZATEL", "limit": 1}, headers=owner)
    assert found.status_code == 200, found.text
    assert [row["id"] for row in found.json()["data"]] == [target["id"]]
    assert [row["id"] for row in found.json()["data"][0]["indicators"]] == [matching["id"]]
    assert not found.json()["has_more"]
    by_set = client.get(f"{BASE}/brief", params={"query": "finance"}, headers=owner).json()
    assert {row["id"] for row in by_set["data"][0]["indicators"]} == {
        row["id"] for row in repo.list_indicators(target["id"])
    }
    repo.select("admin1", set_id=target["id"], selected=False)
    repo.select("admin1", indicator_id=matching["id"])
    by_indicator = client.get(f"{BASE}/brief", params={"query": "finance"}, headers=owner).json()
    assert by_indicator["data"][0]["following_set"] is False
    assert [row["id"] for row in by_indicator["data"][0]["indicators"]] == [matching["id"]]
    reader = users_repo().get_by_email("analyst@test.com")
    empty = client.get(f"{BASE}/brief", headers=_auth(world["analyst_token"])).json()
    assert empty["data"] == [] and empty["selected_count"] == 0
    bad_cursor = client.get(f"{BASE}/brief", params={"cursor": "bad"}, headers=_auth(world["analyst_token"]))
    assert bad_cursor.status_code == 422 and bad_cursor.json()["detail"]["error"] == "invalid_cursor"
    repo.select(reader["id"], set_id=target["id"])
    hidden = client.get(f"{BASE}/brief", params={"query": "ZLUTOUCKY"}, headers=_auth(world["analyst_token"])).json()
    assert hidden["data"] == [] and hidden["total"] == 0


def test_monitoring_cli_text_preserves_requested_content_and_json_contract(capsys):
    import json

    import httpx

    from cli.commands.monitoring import _brief_text, _evaluation_text, _output, _selection_text, _set_text

    evaluation = {
        "id": "eval-display",
        "status": "succeeded",
        "outdated": False,
        "result": {
            "summary": "Recorded context explains the change",
            "observations": [
                {
                    "indicator_id": "ind-margin",
                    "name": "Margin",
                    "status": "ready",
                    "value": 38.4,
                    "unit": "%",
                    "target": 41,
                    "previous": 40.5,
                    "source": {"kind": "metric", "metric_id": "finance-margin"},
                    "verification": {"status": "unverified"},
                }
            ],
            "assessments": [
                {
                    "indicator_id": "ind-margin",
                    "status": "attention",
                    "headline": "Unexpected costs",
                    "explanation": "Supplier expenses increased",
                    "evidence": ["metric:finance-margin"],
                }
            ],
        },
    }
    indicator_set = {
        "id": "iset-finance",
        "name": "Finance",
        "scope": "personal",
        "cadence": {"schedule": "daily 07:00", "timezone": "UTC"},
        "indicators": [
            {"id": "ind-margin", "name": "Margin", "source": {"kind": "metric", "metric_id": "finance-margin"}}
        ],
        "evaluation": evaluation,
    }
    selection = {"set_ids": ["iset-finance"], "indicator_ids": ["ind-margin"]}
    brief = {"data": [indicator_set], "findings": [], "has_more": True, "next_cursor": "next-page"}
    for render, payload, expected in [
        (_selection_text, selection, ["iset-finance", "ind-margin"]),
        (
            _set_text,
            indicator_set,
            ["iset-finance", "finance-margin", "daily 07:00", "38.4", "Supplier expenses increased"],
        ),
        (_brief_text, brief, ["iset-finance", "38.4", "41", "40.5", "Unexpected costs", "next-page"]),
        (
            _evaluation_text,
            evaluation,
            ["eval-display", "38.4", "unverified", "attention", "Supplier expenses increased"],
        ),
    ]:
        _output(httpx.Response(200, json=payload), False, render=render)
        output = capsys.readouterr().out
        assert all(value in output for value in expected)
        _output(httpx.Response(200, json=payload), True, render=render)
        assert json.loads(capsys.readouterr().out) == {**payload, "origin": "server"}


def test_out_of_date_check_keeps_its_last_value_only_while_access_holds(world):
    from datetime import UTC, datetime

    from src.monitoring.authority import provision_default_evaluator, resolve_authority
    from src.repositories import metric_repo, monitoring_repo

    provision_default_evaluator("admin1")
    metric_repo().create(
        id="bookings",
        name="bookings",
        display_name="Bookings",
        category="Sales",
        sql="SELECT 12 AS value",
        grain="current",
    )
    repo = monitoring_repo()
    row = repo.save_set("admin1", {"name": "Last known", "scope": "personal"})
    indicator = repo.save_indicator(
        row["id"], {"name": "Bookings", "source": {"kind": "metric", "metric_id": "bookings"}}
    )
    repo.select("admin1", set_id=row["id"])
    row = repo.get_set(row["id"])
    _principal, proof, _agent = resolve_authority(row)
    run = repo.begin_evaluation(row["id"], row["config_revision"], idempotency_key="last-known")
    repo.claim_evaluation(run["id"], "last-known")
    repo.update_evaluation_context(run["id"], "last-known", proof)
    observation = {
        "indicator_id": indicator["id"],
        "name": "Bookings",
        "source": {"kind": "metric", "metric_id": "bookings"},
        "status": "ready",
        "value": 12,
        "refreshed_at": datetime.now(UTC).isoformat(),
    }
    assessment = {"indicator_id": indicator["id"], "status": "okay", "headline": "Steady", "explanation": "Steady."}
    assert repo.publish_evaluation(
        run["id"],
        "last-known",
        row["config_revision"],
        proof,
        {
            "summary": "Steady",
            "observations": [observation],
            "assessments": [assessment],
            "evidence": [],
            "evaluated_at": datetime.now(UTC).isoformat(),
            "agent_id": "monitor",
        },
        [],
    )
    client = world["client"]
    owner = _auth(world["admin_token"])

    def read():
        response = client.get(f"{BASE}/evaluations/{run['id']}", headers=owner)
        assert response.status_code == 200, response.text
        return response.json()

    current = read()
    assert current["outdated"] is False and current["last_known"] is None
    metric_repo().update("bookings", sql="SELECT 13 AS value")
    changed = read()
    assert changed["outdated"] is True and changed["result"] is None
    [kept] = changed["last_known"]["observations"]
    assert (kept["value"], kept["status"]) == (12, "stale")
    repo.save_indicator(row["id"], {"name": "Other", "source": {"kind": "metric", "metric_id": "bookings"}})
    assert [item["indicator_id"] for item in read()["last_known"]["observations"]] == [indicator["id"]]
    metric_repo().delete("bookings")
    gone = read()
    assert gone["outdated"] is True and gone["last_known"] is None
