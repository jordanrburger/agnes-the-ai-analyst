from __future__ import annotations

from tests.test_artifacts_web import (  # noqa: F401 — pytest fixtures
    _make_pub,
    fake_comments_repo,
    fake_config,
    fake_repo,
    fake_service,
    owner_headers,
    viewer_headers,
    web_client,
)


# -- the backing account's own page, for an admin ------------------------------


def _with_account(monkeypatch, *, unoffered: int):
    from app.web import artifact_page_state

    monkeypatch.setattr(
        artifact_page_state,
        "artifact_backing_accounts",
        lambda: [{"id": "svc1", "name": "svc-finance", "email": "svc@example.com", "audience_names": ["Finance"]}],
    )
    monkeypatch.setattr(artifact_page_state, "artifact_unoffered_service_accounts", lambda offered: unoffered)


def test_non_admin_manager_sees_the_account_but_no_admin_links(web_client, owner_headers, fake_service, monkeypatch):  # noqa: F811
    _with_account(monkeypatch, unoffered=5)
    pub = _make_pub(fake_service, "Account doc")
    fake_service.repo.update_settings(pub["id"], data_mode="shared", data_identity_user_id="svc1")
    r = web_client.get(f"/api/artifacts/{pub['id']}/page-context", headers=owner_headers)
    assert r.status_code == 200, r.text
    panel = r.json()["data_panel"]
    assert [a["label"] for a in panel["backing_accounts"]] == ["svc-finance"]
    assert panel["other_service_accounts"] == 0
    assert panel["viewer_authors"]["group_id"] is None
