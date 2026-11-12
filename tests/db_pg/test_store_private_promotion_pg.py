from __future__ import annotations

from pathlib import Path

from tests.db_pg._parity_sweep_util import build_seeded_client
from tests.test_store_entity_versions import _OK_DESC, _make_skill_zip


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _enable_guardrails(monkeypatch):
    monkeypatch.setattr("app.api.store.get_guardrails_enabled", lambda: True)
    monkeypatch.setattr("app.api.store.get_guardrails_llm_provider_ready", lambda: True)
    monkeypatch.setattr("app.api.store._schedule_llm_review", lambda *a, **kw: None)
    monkeypatch.setattr(
        "src.store_guardrails.llm_review.review_bundle",
        lambda *a, **kw: {
            "risk_level": "safe",
            "summary": "ok",
            "findings": [],
            "template_placeholders_found": 0,
            "reviewed_by_model": "mock",
            "error": None,
        },
    )


def _upload_private(client, token, name):
    response = client.post(
        "/api/store/entities",
        files={"file": ("s.zip", _make_skill_zip(name), "application/zip")},
        data={"type": "skill", "description": _OK_DESC, "access": "private"},
        headers=_auth(token),
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


def _submit_v2_and_review(client, token, eid, name):
    from app.utils import get_store_dir
    from src.repositories import store_submissions_repo
    from src.store_guardrails.runner import run_llm_review

    response = client.put(
        f"/api/store/entities/{eid}",
        files={"file": ("v2.zip", _make_skill_zip(name, body="v2 " * 80), "application/zip")},
        headers=_auth(token),
    )
    assert response.status_code == 200, response.text
    sub_id = store_submissions_repo().latest_for_entity(eid)["id"]
    run_llm_review(
        sub_id,
        plugin_dir=Path(get_store_dir()) / eid / "versions" / "v2" / "plugin",
        api_key_loader=lambda: "sk-test",
        model_loader=lambda: "claude-haiku-4-5-20251001",
    )


def test_approved_new_version_of_private_item_goes_live_on_postgres(tmp_path, monkeypatch, pg_engine):
    from app.auth.jwt import create_access_token
    from src.repositories import store_entities_repo

    client, _ = build_seeded_client("pg", tmp_path, monkeypatch, pg_engine)
    _enable_guardrails(monkeypatch)
    token = create_access_token("analyst1", "analyst@test.com")
    eid = _upload_private(client, token, "privpg")
    assert store_entities_repo().get(eid)["visibility_status"] == "hidden"

    _submit_v2_and_review(client, token, eid, "privpg")

    entity = store_entities_repo().get(eid)
    assert entity["version_no"] == 2
    assert entity["visibility_status"] == "hidden"
    live = client.get(f"/api/store/entities/{eid}/markdown", headers=_auth(token))
    assert live.status_code == 200, live.text
    assert "v2 v2 v2" in live.json()["skill_md"]


def test_new_version_of_quarantined_private_item_replaces_the_blocked_bundle_on_postgres(
    tmp_path, monkeypatch, pg_engine
):
    from app.auth.jwt import create_access_token
    from src.repositories import store_entities_repo, store_submissions_repo

    client, _ = build_seeded_client("pg", tmp_path, monkeypatch, pg_engine)
    _enable_guardrails(monkeypatch)
    token = create_access_token("analyst1", "analyst@test.com")
    eid = _upload_private(client, token, "privqpg")
    subs = store_submissions_repo()
    assert subs.update_status(subs.latest_for_entity(eid)["id"], status="blocked_llm", allow_terminal_overwrite=True)

    _submit_v2_and_review(client, token, eid, "privqpg")

    entity = store_entities_repo().get(eid)
    assert entity["version_no"] == 2
    assert entity["visibility_status"] == "hidden"
    live = client.get(f"/api/store/entities/{eid}/markdown", headers=_auth(token))
    assert "v2 v2 v2" in live.json()["skill_md"]
