from __future__ import annotations

import pytest

from tests.metric_governance_helpers import enable_metric_governance
from src.artifacts.errors import ArtifactError
from src.artifacts.queries import Query
from src.artifacts.verified_metrics import pin_entry


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


@pytest.mark.parametrize("path", ["/metric-catalog", "/metric-catalog/revenue/mrr"])
def test_catalog_pages_answer_404(seeded_app, path):
    resp = seeded_app["client"].get(path, headers=_auth(seeded_app["analyst_token"]), follow_redirects=False)
    assert resp.status_code == 404


def test_approval_and_owner_apis_answer_feature_disabled(seeded_app):
    client = seeded_app["client"]
    headers = _auth(seeded_app["admin_token"])
    for resp in (
        client.get("/api/metric-approvals/revenue/mrr/preview", headers=headers),
        client.put("/api/admin/metric-owners/revenue/mrr", json={"owner": "x@example.com"}, headers=headers),
    ):
        assert resp.status_code == 404
        assert resp.json()["detail"]["code"] == "feature_disabled"


@pytest.mark.parametrize("path", ["/certified-queries", "/certified-queries/monthly-revenue"])
def test_certified_query_pages_answer_404(seeded_app, path):
    resp = seeded_app["client"].get(path, headers=_auth(seeded_app["analyst_token"]), follow_redirects=False)
    assert resp.status_code == 404


def test_certification_request_and_reference_apis_answer_feature_disabled(seeded_app):
    client = seeded_app["client"]
    headers = _auth(seeded_app["admin_token"])
    for resp in (
        client.get("/api/certification-requests/suggestions", params={"query": "revenue"}, headers=headers),
        client.get("/api/admin/certification-requests", headers=headers),
        client.delete("/api/metric-approvals/revenue/mrr/reference", headers=headers),
    ):
        assert resp.status_code == 404
        assert resp.json()["detail"]["code"] == "feature_disabled"


def test_publishing_a_metric_entry_is_refused(e2e_env):
    query = Query(name="mrr", sql="", description=None, max_rows=10, metric={"id": "revenue/mrr"})
    with pytest.raises(ArtifactError) as raised:
        pin_entry(query)
    assert raised.value.code == "feature_disabled"


def test_switch_on_serves_the_catalog_page(seeded_app, monkeypatch):
    enable_metric_governance(monkeypatch)
    resp = seeded_app["client"].get("/metric-catalog", headers=_auth(seeded_app["analyst_token"]))
    assert resp.status_code == 200


def test_revoked_approval_still_withholds_rows_when_off(e2e_env):
    from datetime import UTC, datetime

    from src.artifacts.verified_metrics import evaluate, withholds_rows

    query = Query(
        name="mrr",
        sql="",
        description=None,
        max_rows=10,
        metric={"id": "revenue/mrr"},
        pin={"approval_id": "missing", "definition_hash": "h"},
    )
    row = {"evidence": {"kind": "metric", "metric_id": "revenue/mrr"}, "result_id": "r1"}
    verification = evaluate(
        query, mode="shared", row=row, has_object=True, now=datetime.now(UTC), loaded=(None, None)
    )
    assert verification["status"] == "lapsed"
    assert withholds_rows(verification)
