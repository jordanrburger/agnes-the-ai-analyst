from __future__ import annotations

import pytest

from app.auth.jwt import create_access_token
from src.brain_score.types import Checks, DerivedChecks
from src.repositories import brain_score_repo, metric_repo, user_group_members_repo, user_groups_repo, users_repo

pytestmark = pytest.mark.pg

ROOT_ID, ROOT_EMAIL = "root1", "root@test.com"


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _pg_only(seeded_app_both) -> None:
    if seeded_app_both["backend"] == "duckdb":
        pytest.skip("the Brain Score API answers the typed 501 on DuckDB")


def _seed() -> dict:
    repo = brain_score_repo()
    s = repo.create_set("Finance month-end", "admin1")
    q = repo.add_question(s["id"], "Salaries of my reports?", {"metric_id": "payroll"})
    p = repo.add_persona(s["id"], "analyst1", "Analyst", None)
    checks = {"outcome": "answer", "kind": "number", "values": [], "known_wrong": [], "forbidden": [], "statements": []}
    repo.upsert_expectation(
        q["id"], p["id"], "386,500 CZK a month", checks, "We check it says 386,500 CZK.", "admin1", "edited", None
    )
    return s


def test_admin_without_view_as_rights_sees_no_content_and_cannot_add_that_persona(
    seeded_app_both, super_admin_on, monkeypatch
):
    _pg_only(seeded_app_both)
    users_repo().create(id=ROOT_ID, email=ROOT_EMAIL, name="Root")
    user_group_members_repo().add_member(ROOT_ID, user_groups_repo().get_by_name("Admin")["id"], source="system_seed")
    s = _seed()
    super_admin_on([ROOT_EMAIL])
    c = seeded_app_both["client"]
    admin = _auth(seeded_app_both["admin_token"])
    root = _auth(create_access_token(ROOT_ID, ROOT_EMAIL))
    hidden = c.get(f"/api/admin/brain-score/sets/{s['id']}", headers=admin)
    assert hidden.status_code == 200, hidden.text
    item = hidden.json()["questions"][0]["expectations"][0]
    assert item["content_hidden"] is True and item["version"] == 1
    assert "expected_text" not in item and "checks_summary" not in item
    assert "386,500" not in hidden.text
    assert hidden.json()["personas"][0]["may_view"] is False
    question, persona = hidden.json()["questions"][0], hidden.json()["personas"][0]
    reworded = c.patch(
        f"/api/admin/brain-score/questions/{question['id']}",
        json={"question": "Salaries of my reports in 2026?", "persona_ids": [persona["id"]]},
        headers=admin,
    )
    assert (reworded.status_code, reworded.json()["detail"]["error"]) == (403, "hidden_expectations")
    shown = c.get(f"/api/admin/brain-score/sets/{s['id']}", headers=root).json()["questions"][0]["expectations"][0]
    assert shown["expected_text"] == "386,500 CZK a month" and "content_hidden" not in shown
    other = brain_score_repo().create_set("Second", "admin1")
    refused = c.post(f"/api/admin/brain-score/sets/{other['id']}/personas", json={"user_id": "analyst1"}, headers=admin)
    assert (refused.status_code, refused.json()["detail"]["error"]) == (403, "persona_not_permitted")
    added = c.post(f"/api/admin/brain-score/sets/{other['id']}/personas", json={"user_id": "analyst1"}, headers=root)
    assert added.status_code == 201, added.text
    metric_repo().create(id="m-street", name="m_street", display_name="Straße", category="geo", sql="SELECT 1")
    exact = c.get("/api/admin/brain-score/definitions", params={"q": "STRASSE", "exact": "true"}, headers=root)
    assert [d["id"] for d in exact.json()["data"]] == ["m-street"], exact.text
    mine = brain_score_repo().add_persona(s["id"], ROOT_ID, "Root", None)
    checks = {"outcome": "answer", "kind": "number", "values": [], "known_wrong": [], "forbidden": [], "statements": []}
    brain_score_repo().upsert_expectation(question["id"], mine["id"], "1 CZK", checks, "1 CZK.", ROOT_ID, "edited")
    path = f"/api/admin/brain-score/questions/{question['id']}"
    body = {"question": question["question"], "persona_ids": [mine["id"]], "per_persona": {mine["id"]: "1 CZK"}}
    stale = c.patch(path, json={**body, "repeats": 2}, headers=root)
    assert {e["persona_id"] for e in stale.json()["expectations"]} == {persona["id"], mine["id"]}, stale.text
    rederived = Checks(outcome="answer", kind="claim", values=[], known_wrong=[], forbidden=[], statements=["x"])
    monkeypatch.setattr(
        "src.brain_score.service.derive_checks",
        lambda q, t, _d=None: DerivedChecks(checks=rederived, summary=f"{q}|{t}"),
    )
    reworded = c.patch(path, json={**body, "question": "Salaries of my reports in 2027?"}, headers=root)
    omitted = next(e for e in reworded.json()["expectations"] if e["persona_id"] == persona["id"])
    assert omitted["checks_summary"] == "Salaries of my reports in 2027?|386,500 CZK a month", reworded.text
    dropped = c.patch(path, json={**body, "remove_persona_ids": [persona["id"]]}, headers=root)
    assert [e["persona_id"] for e in dropped.json()["expectations"]] == [mine["id"]], dropped.text


def test_kill_switch_off_refuses_every_route(seeded_app_both):
    _pg_only(seeded_app_both)
    c, admin = seeded_app_both["client"], _auth(seeded_app_both["admin_token"])
    off = {"sections": {"features": {"brain_score": False}}}
    assert c.post("/api/admin/server-config", json=off, headers=admin).status_code == 200
    responses = [
        c.get("/api/admin/brain-score/sets", headers=admin),
        c.post("/api/admin/brain-score/sets", json={"title": "A"}, headers=admin),
    ]
    assert [(r.status_code, r.json()["detail"]["error"]) for r in responses] == [(404, "brain_score_disabled")] * 2
    off["sections"]["features"]["brain_score"] = True
    assert c.post("/api/admin/server-config", json=off, headers=admin).status_code == 200
    assert c.get("/api/admin/brain-score/sets", headers=admin).status_code == 200


def test_a_set_story_is_validated_stored_and_removed_and_a_runs_test_data_purged(seeded_app_both):
    from datetime import UTC, datetime

    from src.brain_testing.context import bind_test_run
    from src.repositories import brain_test_data_repo, brain_test_held_repo

    _pg_only(seeded_app_both)
    s = _seed()
    c = seeded_app_both["client"]
    admin = _auth(seeded_app_both["admin_token"])
    path = f"/api/admin/brain-score/sets/{s['id']}/story"
    chat = {"chat": {"persona": "Analyst", "messages": [{"role": "user", "content": "Warranty is 24 months."}]}}
    assert c.get(path, headers=admin).status_code == 404

    unknown = c.put(path, json={"steps": [{"chat": {**chat["chat"], "persona": "Nobody"}}]}, headers=admin)
    assert unknown.status_code == 422, unknown.text
    assert unknown.json()["detail"][0]["loc"][:4] == ["body", "story", "steps[0]", "chat"]

    saved = c.put(path, json={"steps": [{**chat, "checks": [{"proposal": "update"}]}]}, headers=admin)
    assert saved.status_code == 200, saved.text
    steps = c.get(path, headers=admin).json()["steps"]
    assert [(st["kind"], st.get("to"), st["checks"]) for st in steps] == [
        ("chat", None, [{"proposal": "update"}]),
        ("brain", "store", []),
    ]
    assert steps[0]["persona"]["label"] == "Analyst"
    assert c.delete(path, headers=admin).status_code == 204
    assert c.get(path, headers=admin).status_code == 404

    run = "bsr_00000000000000d4"
    purge = f"/api/admin/brain-score/runs/{run}/test-data"
    assert c.delete(purge, headers=admin).json()["detail"]["error"] == "test_data_not_found"
    brain_test_data_repo().record(run, now=datetime.now(UTC))
    with bind_test_run(run):
        brain_test_held_repo().record(effect="job", name="brain-pages-sync")
    assert c.delete(purge, headers=admin).status_code == 204
    assert brain_test_held_repo().for_run(run) == []
