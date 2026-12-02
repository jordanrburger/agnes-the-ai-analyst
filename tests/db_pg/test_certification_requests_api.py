from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

import pytest

from tests.db_pg._parity_sweep_util import build_seeded_client
from tests.metric_governance_helpers import enable_metric_governance

FILE = "/api/certification-requests"
QUEUE = "/api/admin/certification-requests"


def _h(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def cr_env(tmp_path, monkeypatch, pg_engine):
    client, admin_token = build_seeded_client("pg", tmp_path, monkeypatch, pg_engine)
    enable_metric_governance(monkeypatch)
    from app.auth.jwt import create_access_token
    from src.repositories import metric_repo, profile_repo, table_registry_repo

    table_registry_repo().register(id="subs_tbl", name="subs", source_type="local", query_mode="local")
    profile_repo().save("subs_tbl", {"columns": [{"name": "amount"}]})
    metric_repo().create(
        id="revenue/mrr",
        name="mrr",
        display_name="MRR",
        category="revenue",
        sql="SELECT SUM(amount) FROM subs",
        table_name="subs",
        expression="SUM(amount)",
        source="manual",
    )
    metric_repo().create(
        id="growth/signups",
        name="signups",
        display_name="Signups",
        category="growth",
        sql="SELECT 1",
        source="manual",
    )
    analyst_token = create_access_token("analyst1", "analyst@test.com")
    return client, admin_token, analyst_token


def _file(client, token, **body):
    return client.post(FILE, json={"question": "What is MRR?", **body}, headers=_h(token))


def test_duplicate_filing_becomes_a_vote_transactionally(cr_env):
    client, admin_token, analyst_token = cr_env
    first = _file(
        client,
        admin_token,
        proposed_metric_description="Monthly recurring revenue, net of refunds",
        example_expected_value="123456",
    )
    assert first.status_code == 201
    assert first.json()["outcome"] == "created"

    second = _file(client, analyst_token, proposed_metric_description="  monthly RECURRING revenue -- net of refunds! ")
    assert second.status_code == 200
    assert second.json()["outcome"] == "voted"
    assert second.json()["request"]["id"] == first.json()["request"]["id"]
    assert second.json()["request"]["votes"] == 2
    assert second.json()["request"]["example_expected_value"] is None

    queue = client.get(QUEUE, headers=_h(admin_token)).json()
    assert queue["count"] == 1

    from src.repositories import certification_requests_repo

    repo = certification_requests_repo()
    with ThreadPoolExecutor(8) as pool:
        outcomes = list(
            pool.map(
                lambda _: repo.file(
                    requester_user_id="analyst1", question="Churn?", proposed_metric_description="Logo churn rate"
                ),
                range(8),
            )
        )
    assert sum(o["created"] for o in outcomes) == 1
    assert len({o["request"]["id"] for o in outcomes}) == 1
    assert repo.get(outcomes[0]["request"]["id"])["votes"] == 1


def test_occurrence_needs_a_readable_artifact(cr_env):
    client, _, analyst_token = cr_env
    refused = _file(
        client,
        analyst_token,
        proposed_metric_description="Churn",
        occurrence={"artifact_id": "art_missing", "query_name": "q", "result_id": "r1"},
    )
    assert refused.status_code == 404
    assert refused.json()["detail"]["code"] == "artifact_not_found"


def test_prefill_resolves_hints_and_a_second_report_becomes_a_vote_with_its_occurrence(cr_env):
    client, admin_token, analyst_token = cr_env
    from src.repositories import artifacts_repo, certification_requests_repo

    report = artifacts_repo().create(
        owner_user_id="analyst1",
        title="Quarterly report",
        visibility="instance",
        instance_audience="shared",
        reader_menu=False,
    )
    prefill = "/api/certification-requests/prefill"
    resolved = client.get(
        prefill,
        params={"artifact": report["id"], "version": 7, "query": "nope", "result": "foreign"},
        headers=_h(analyst_token),
    )
    assert resolved.status_code == 200
    body = resolved.json()
    assert body["artifact_title"] == "Quarterly report"
    assert (body["version_number"], body["query_name"], body["result_id"], body["target"]) == (None, None, None, None)

    stranger = client.get(prefill, params={"artifact": "art_missing"}, headers=_h(analyst_token))
    assert stranger.status_code == 404 and stranger.json()["detail"]["code"] == "artifact_not_found"

    first = _file(
        client,
        analyst_token,
        proposed_metric_description="Net revenue",
        occurrence={"artifact_id": report["id"], "query_name": "mrr"},
    )
    second = _file(
        client,
        analyst_token,
        proposed_metric_description="net revenue",
        occurrence={"artifact_id": report["id"], "query_name": "arr"},
    )
    assert (first.json()["outcome"], second.json()["outcome"]) == ("created", "voted")
    request_id = first.json()["request"]["id"]
    assert certification_requests_repo().get(request_id)["occurrence_count"] == 2


def test_suggestions_return_only_accessible_metrics(cr_env):
    client, admin_token, analyst_token = cr_env
    assert _file(client, admin_token, metric_id="revenue/mrr").status_code == 201
    assert _file(client, admin_token, metric_id="growth/signups", question="Signups?").status_code == 201

    analyst = client.get(
        "/api/certification-requests/suggestions", params={"q": "mrr"}, headers=_h(analyst_token)
    ).json()
    assert analyst["metrics"] == []
    assert analyst["requests"] == []
    refused = _file(client, analyst_token, metric_id="revenue/mrr")
    assert refused.status_code == 404

    visible = client.get(
        "/api/certification-requests/suggestions", params={"q": "signups"}, headers=_h(analyst_token)
    ).json()
    assert [m["id"] for m in visible["metrics"]] == ["growth/signups"]
    assert [r["metric_id"] for r in visible["requests"]] == ["growth/signups"]

    admin = client.get("/api/certification-requests/suggestions", params={"q": "mrr"}, headers=_h(admin_token)).json()
    assert [m["id"] for m in admin["metrics"]] == ["revenue/mrr"]


def test_an_agent_can_file_but_not_resolve(cr_env):
    client, _, analyst_token = cr_env
    from app.auth.dependencies import get_current_user
    from app.auth.session_principal import AgentPrincipal

    principal = AgentPrincipal(
        session_id="s1",
        agent_id="a1",
        owner_user_id="analyst1",
        owner_email="analyst@test.com",
        intersection={},
    )
    client.app.dependency_overrides[get_current_user] = lambda: principal
    try:
        filed = _file(client, analyst_token, proposed_metric_description="Active accounts")
        assert filed.status_code == 201
        request_id = filed.json()["request"]["id"]
        resolved = client.post(
            f"/api/admin/certification-requests/{request_id}/resolve",
            json={"resolution_kind": "declined"},
            headers=_h(analyst_token),
        )
        assert resolved.status_code == 403
    finally:
        client.app.dependency_overrides.pop(get_current_user, None)

    analyst_resolve = client.post(
        f"/api/admin/certification-requests/{request_id}/resolve",
        json={"resolution_kind": "declined"},
        headers=_h(analyst_token),
    )
    assert analyst_resolve.status_code == 403
    assert client.get(QUEUE, headers=_h(analyst_token)).status_code == 403


def test_resolving_notifies_requester_and_voters_and_merges_duplicates(cr_env):
    client, admin_token, analyst_token = cr_env
    target = _file(client, admin_token, proposed_metric_description="Net revenue retention").json()["request"]
    other = _file(client, analyst_token, proposed_metric_description="NRR").json()["request"]

    merged = client.post(
        f"/api/admin/certification-requests/{other['id']}/resolve",
        json={"resolution_kind": "duplicate", "resolution_ref": target["id"]},
        headers=_h(admin_token),
    )
    assert merged.status_code == 200
    assert merged.json()["resolution_kind"] == "duplicate"
    assert client.get(QUEUE, headers=_h(admin_token)).json()["items"][0]["votes"] == 2

    again = client.post(
        f"/api/admin/certification-requests/{other['id']}/resolve",
        json={"resolution_kind": "declined"},
        headers=_h(admin_token),
    )
    assert again.status_code == 409

    missing_ref = client.post(
        f"/api/admin/certification-requests/{target['id']}/resolve",
        json={"resolution_kind": "approved_metric"},
        headers=_h(admin_token),
    )
    assert missing_ref.status_code == 422

    unapproved = client.post(
        f"/api/admin/certification-requests/{target['id']}/resolve",
        json={"resolution_kind": "approved_metric", "resolution_ref": "growth/signups"},
        headers=_h(admin_token),
    )
    assert unapproved.status_code == 409
    assert unapproved.json()["detail"]["code"] == "metric_not_approved"

    approved = client.post(
        f"/api/admin/certification-requests/{target['id']}/resolve",
        json={"resolution_kind": "declined"},
        headers=_h(admin_token),
    )
    assert approved.status_code == 200

    closed_target = client.post(
        f"/api/admin/certification-requests/{other['id']}/resolve",
        json={"resolution_kind": "duplicate", "resolution_ref": target["id"]},
        headers=_h(admin_token),
    )
    assert closed_target.status_code == 409

    from src.repositories import notifications_inbox_repo

    inbox = notifications_inbox_repo()
    for user_id in ("admin1", "analyst1"):
        kinds = [row["kind"] for row in inbox.list_for_user(user_id)]
        assert "certification_request_resolved" in kinds


def test_dedup_never_leaks_a_request_that_targets_a_restricted_query(cr_env):
    client, admin_token, analyst_token = cr_env
    created = client.post(
        "/api/certified-queries",
        json={
            "slug": "big-subs",
            "title": "Big subs",
            "question": "Which subs are big?",
            "sql": "SELECT amount FROM subs WHERE amount > $n",
            "parameters": [{"name": "n", "type": "int", "min": 0}],
        },
        headers=_h(admin_token),
    )
    assert created.status_code == 201
    from src.repositories import certification_requests_repo

    repo = certification_requests_repo()
    planted = repo.file(
        requester_user_id="admin1",
        question="Certify signups against the subs query",
        metric_id="growth/signups",
        certified_query_id=created.json()["id"],
    )["request"]

    refused = _file(client, analyst_token, metric_id="growth/signups")
    assert refused.status_code == 404
    assert repo.get(planted["id"])["votes"] == 1

    both = _file(client, analyst_token, metric_id="growth/signups", proposed_metric_description="Signups")
    assert both.status_code == 422
    assert both.json()["detail"]["code"] == "single_target_required"


def test_suggestions_match_requests_by_question_for_readable_metrics(cr_env):
    client, admin_token, analyst_token = cr_env
    assert _file(client, admin_token, metric_id="growth/signups", question="Weekly churn?").status_code == 201
    found = client.get(
        "/api/certification-requests/suggestions", params={"q": "churn"}, headers=_h(analyst_token)
    ).json()
    assert [r["metric_id"] for r in found["requests"]] == ["growth/signups"]


def test_suggestions_match_a_request_by_the_query_it_targets(cr_env):
    client, admin_token, analyst_token = cr_env
    query = client.post(
        "/api/certified-queries",
        json={
            "slug": "arr-by-region",
            "title": "ARR by region",
            "question": "Annual recurring revenue per region?",
            "sql": "SELECT 1 AS x",
            "parameters": [],
        },
        headers=_h(admin_token),
    ).json()
    filed = _file(client, admin_token, question="Please certify", certified_query_id=query["id"])
    assert filed.status_code == 201
    for needle in ("arr-by-region", "ARR by region", "per region", query["id"]):
        found = client.get(
            "/api/certification-requests/suggestions", params={"q": needle}, headers=_h(analyst_token)
        ).json()
        assert [r["id"] for r in found["requests"]] == [filed.json()["request"]["id"]], needle
