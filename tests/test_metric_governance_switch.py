from __future__ import annotations

import pytest

from src.artifacts.errors import ArtifactError
from src.artifacts.queries import Query
from src.artifacts.verified_metrics import pin_entry


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture(autouse=True)
def _switch_off(monkeypatch):
    monkeypatch.delenv("AGNES_METRIC_GOVERNANCE_ENABLED", raising=False)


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


def test_publishing_a_metric_entry_is_refused():
    query = Query(name="mrr", sql="", description=None, max_rows=10, metric={"id": "revenue/mrr"})
    with pytest.raises(ArtifactError) as raised:
        pin_entry(query)
    assert raised.value.code == "feature_disabled"


def test_switch_on_lifts_the_approval_api_gate(seeded_app, monkeypatch):
    monkeypatch.setenv("AGNES_METRIC_GOVERNANCE_ENABLED", "1")
    resp = seeded_app["client"].get(
        "/api/metric-approvals/revenue/mrr/preview", headers=_auth(seeded_app["admin_token"])
    )
    detail = resp.json().get("detail")
    assert not (isinstance(detail, dict) and detail.get("code") == "feature_disabled")
