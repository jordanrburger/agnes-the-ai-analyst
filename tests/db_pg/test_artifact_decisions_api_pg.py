from __future__ import annotations

import pytest
import sqlalchemy as sa

from tests.db_pg.test_artifacts_api_pg import _auth, _other_user, _skip_unless_pg


@pytest.fixture(autouse=True)
def _artifacts_env(monkeypatch):
    from tests.artifacts.fakes import FakeObjectStore

    store = FakeObjectStore()
    monkeypatch.setattr("src.artifacts.store.artifacts_object_store", lambda: store)
    monkeypatch.setenv("AGNES_ARTIFACTS_ENABLED", "1")
    monkeypatch.setenv("AGNES_ARTIFACTS_HOST", "hub.agnes.example.com")
    monkeypatch.setenv("AGNES_ARTIFACTS_EXTERNAL_ACCESS", "allow")


def _create(c, tok, title="Travel policy", **extra) -> dict:
    body = {"markdown": f"# {title}\n\nEconomy class.", "title": title, **extra}
    r = c.post("/api/artifacts", json=body, headers=tok)
    assert r.status_code == 201, r.text
    return r.json()


def _decisions(pub) -> str:
    return f"/api/artifacts/{pub['id']}/decisions"


def _count(pg_engine, pub) -> int:
    with pg_engine.connect() as conn:
        return conn.execute(
            sa.text("SELECT count(*) FROM artifact_decisions WHERE artifact_id = :id"), {"id": pub["id"]}
        ).scalar_one()


def test_crud_round_trip_and_reader_visibility(state_backend, seeded_app_both):
    _skip_unless_pg(state_backend)
    c, owner = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    reader = _auth(_other_user(state_backend))
    pub = _create(c, owner, visibility="instance", instance_audience="everyone")

    made = c.post(
        _decisions(pub),
        json={
            "title": "Economy under 6 hours",
            "statement": "Economy class for short flights.",
            "rationale": "Cost.",
            "outcome": "accepted",
            "decided_by_name": "CEO",
            "decided_at": "2026-09-01",
            "version_number": 1,
        },
        headers=owner,
    )
    assert made.status_code == 201, made.text
    row = made.json()
    assert row["id"].startswith("adc_") and row["decided_by_name"] == "CEO" and row["superseded"] is False

    listed = c.get(_decisions(pub), headers=reader)
    assert listed.status_code == 200
    assert [d["id"] for d in listed.json()["data"]] == [row["id"]] and listed.json()["may_manage"] is False
    assert c.get(f"{_decisions(pub)}/{row['id']}", headers=reader).json()["title"] == "Economy under 6 hours"
    assert c.get(_decisions(pub), headers=owner).json()["may_manage"] is True

    patched = c.patch(f"{_decisions(pub)}/{row['id']}", json={"outcome": "deferred"}, headers=owner)
    assert patched.status_code == 200 and patched.json()["outcome"] == "deferred"
    assert patched.json()["title"] == "Economy under 6 hours"

    assert c.delete(f"{_decisions(pub)}/{row['id']}", headers=owner).status_code == 204
    assert c.get(f"{_decisions(pub)}/{row['id']}", headers=owner).status_code == 404


def test_a_reader_cannot_write_and_a_stranger_cannot_see(state_backend, seeded_app_both):
    _skip_unless_pg(state_backend)
    c, owner = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    reader = _auth(_other_user(state_backend))
    shared = _create(c, owner, visibility="instance", instance_audience="everyone")
    private = _create(c, owner, "Private")
    made = c.post(_decisions(shared), json={"title": "D"}, headers=owner).json()

    r = c.post(_decisions(shared), json={"title": "Mine"}, headers=reader)
    assert r.status_code == 403 and r.json()["detail"]["error"] == "insufficient_level"
    assert c.patch(f"{_decisions(shared)}/{made['id']}", json={"title": "x"}, headers=reader).status_code == 403
    assert c.delete(f"{_decisions(shared)}/{made['id']}", headers=reader).status_code == 403
    assert c.get(_decisions(private), headers=reader).status_code == 404


def test_validation_errors_are_typed(state_backend, seeded_app_both):
    _skip_unless_pg(state_backend)
    c, owner = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    pub = _create(c, owner)
    r = c.post(_decisions(pub), json={"title": "D", "version_number": 9}, headers=owner)
    assert r.status_code == 400 and r.json()["detail"]["error"] == "invalid_content"
    assert c.post(_decisions(pub), json={"title": "D", "outcome": "maybe"}, headers=owner).status_code == 422


def test_writes_leave_audit_rows_without_content(state_backend, seeded_app_both, pg_engine):
    _skip_unless_pg(state_backend)
    c, owner = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    pub = _create(c, owner)
    made = c.post(_decisions(pub), json={"title": "D", "statement": "SECRET-STATEMENT"}, headers=owner).json()
    c.patch(f"{_decisions(pub)}/{made['id']}", json={"statement": "SECRET-EDIT"}, headers=owner)
    c.delete(f"{_decisions(pub)}/{made['id']}", headers=owner)
    with pg_engine.connect() as conn:
        rows = conn.execute(
            sa.text(
                "SELECT action, params::text FROM audit_log WHERE action LIKE 'artifact.decision.%' ORDER BY timestamp"
            )
        ).all()
    assert [r[0] for r in rows] == ["artifact.decision.create", "artifact.decision.update", "artifact.decision.delete"]
    assert not any("SECRET" in (r[1] or "") for r in rows)


class _FakeExtractor:
    def __init__(self, result=None, error=None) -> None:
        self.calls: list[dict] = []
        self._result = result
        self._error = error

    def extract_json(self, prompt, max_tokens, json_schema, schema_name, system=None, *, timeout_s=None):
        from src.observability.llm_context import current_llm_context

        self.calls.append({"prompt": prompt, "purpose": current_llm_context().purpose, "timeout_s": timeout_s})
        if self._error is not None:
            raise self._error
        return self._result


@pytest.fixture
def fake_llm(monkeypatch):
    from app.coordination.factory import reset_coordination_for_tests

    reset_coordination_for_tests()
    fake = _FakeExtractor()
    monkeypatch.setattr("src.artifacts.summaries._extractor", lambda: fake)
    return fake


def _suggest_url(pub, number=2) -> str:
    return f"/api/artifacts/{pub['id']}/versions/{number}/decision-suggestions"


def _publish_v2(c, owner, pub, note="Switched to business class over 6 hours"):
    r = c.post(
        f"/api/artifacts/{pub['id']}/versions",
        json={"markdown": "# Travel policy\n\nBusiness class over 6 hours.", "base_version": 1, "note": note},
        headers=owner,
    )
    assert r.status_code == 201, r.text


def test_suggestions_are_drafts_only_and_cite_real_threads(state_backend, seeded_app_both, fake_llm, pg_engine):
    _skip_unless_pg(state_backend)
    c, owner = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    pub = _create(c, owner)
    thread = c.post(
        f"/api/artifacts/{pub['id']}/comments", json={"body": "Allow business class for long flights."}, headers=owner
    ).json()
    _publish_v2(c, owner, pub)
    c.patch(
        f"/api/artifacts/{pub['id']}/comments/{thread['id']}",
        json={"status": "addressed", "addressed_in_version": 2},
        headers=owner,
    )
    fake_llm._result = {
        "decisions": [
            {
                "title": "Business class over 6 hours",
                "statement": "Long flights may be booked in business class.",
                "rationale": "Requested in review.",
                "outcome": "accepted",
                "source_thread_ids": [thread["id"], "pct_invented"],
            },
            {"title": "", "statement": "", "rationale": "", "outcome": "accepted", "source_thread_ids": []},
        ]
    }

    r = c.post(_suggest_url(pub), headers=owner)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["version"] == 2 and len(body["drafts"]) == 1
    assert body["drafts"][0]["source_thread_ids"] == [thread["id"]]
    call = fake_llm.calls[0]
    assert call["purpose"] == "artifact_decision_suggest" and call["timeout_s"] == 60.0
    assert "Business class over 6 hours." in call["prompt"] and thread["id"] in call["prompt"]
    assert _count(pg_engine, pub) == 0
    assert c.get(_decisions(pub), headers=owner).json()["data"] == []


def test_suggestions_need_an_editor_and_a_model(state_backend, seeded_app_both, fake_llm, monkeypatch):
    _skip_unless_pg(state_backend)
    c, owner = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    reader = _auth(_other_user(state_backend))
    pub = _create(c, owner, visibility="instance", instance_audience="everyone")
    _publish_v2(c, owner, pub)
    fake_llm._result = {"decisions": []}

    r = c.post(_suggest_url(pub), headers=reader)
    assert r.status_code == 403 and fake_llm.calls == []
    assert c.post(_suggest_url(pub, 9), headers=owner).status_code == 404

    def _none():
        raise ValueError("LLM not configured")

    monkeypatch.setattr("src.artifacts.summaries._extractor", _none)
    r = c.post(_suggest_url(pub), headers=owner)
    assert r.status_code == 409 and r.json()["detail"]["error"] == "llm_not_configured"


def test_a_provider_failure_is_a_readable_502_and_an_empty_version_a_409(
    state_backend, seeded_app_both, fake_llm, monkeypatch
):
    _skip_unless_pg(state_backend)
    from connectors.llm.exceptions import LLMTimeoutError

    c, owner = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    pub = _create(c, owner)
    _publish_v2(c, owner, pub)
    fake_llm._error = LLMTimeoutError("deadline")
    r = c.post(_suggest_url(pub), headers=owner)
    assert r.status_code == 502 and r.json()["detail"]["error"] == "llm_failed"

    same = c.post(
        f"/api/artifacts/{pub['id']}/versions",
        json={"markdown": "# Travel policy\n\nBusiness class over 6 hours.", "base_version": 2},
        headers=owner,
    )
    assert same.status_code == 201, same.text
    fake_llm._error = None
    r = c.post(_suggest_url(pub, 3), headers=owner)
    assert r.status_code == 409 and r.json()["detail"]["error"] == "nothing_to_suggest"


def test_decisions_fail_clean_on_duckdb(state_backend, seeded_app_both):
    if state_backend != "duckdb":
        pytest.skip("the typed 501 is the DuckDB leg")
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    r = c.get("/api/artifacts/whatever/decisions", headers=tok)
    assert r.status_code == 501 and r.json()["error"] == "requires_postgres_backend"


def test_the_detail_page_shows_decisions_to_readers_and_the_form_to_editors(state_backend, seeded_app_both):
    _skip_unless_pg(state_backend)
    c, owner = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    reader = _auth(_other_user(state_backend))
    pub = _create(c, owner, visibility="instance", instance_audience="everyone", comments_visible=False)
    thread = c.post(f"/api/artifacts/{pub['id']}/comments", json={"body": "Private note."}, headers=owner).json()
    old = c.post(_decisions(pub), json={"title": "Economy only"}, headers=owner).json()
    c.post(
        _decisions(pub),
        json={"title": "Business over 6 hours", "supersedes_id": old["id"], "source_thread_ids": [thread["id"]]},
        headers=owner,
    )

    owner_page = c.get(f"/artifacts/{pub['id']}", headers=owner).text
    assert 'id="pd-decisions"' in owner_page and "Business over 6 hours" in owner_page
    assert 'id="pd-decision-new"' in owner_page and 'data-decision-action="edit"' in owner_page
    assert "Superseded by" in owner_page

    reader_page = c.get(f"/artifacts/{pub['id']}", headers=reader).text
    assert "Business over 6 hours" in reader_page and "Source comment unavailable" in reader_page
    assert 'id="pd-decision-new"' not in reader_page and "data-decision-action" not in reader_page


def test_context_graph_carries_decision_nodes(state_backend, seeded_app_both):
    _skip_unless_pg(state_backend)
    c, owner = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    reader = _auth(_other_user(state_backend))
    private = _create(c, owner, "Hidden")
    pub = _create(c, owner, visibility="instance", instance_audience="everyone")

    def decide(title, **extra):
        body = {"title": title, "statement": "s", "rationale": "r", "outcome": "accepted", "decided_by_name": "CEO"}
        made = c.post(_decisions(pub), json={**body, **extra}, headers=owner)
        assert made.status_code == 201, made.text
        return made.json()

    older = decide("Older")
    newer = decide("Newer", supersedes_id=older["id"])

    graph = c.get(f"/api/artifacts/{pub['id']}/context", headers=reader).json()
    nodes = {n["id"]: n for n in graph["nodes"]}
    assert nodes[older["id"]]["type"] == "decision" and nodes[older["id"]]["superseded"] is True
    assert nodes[newer["id"]]["outcome"] == "accepted" and nodes[newer["id"]]["superseded"] is False
    edges = {(e["source"], e["target"], e["kind"]) for e in graph["edges"]}
    assert (pub["id"], older["id"], "decision") in edges
    assert (newer["id"], older["id"], "supersedes") in edges
    assert c.get(f"/api/artifacts/{private['id']}/context", headers=reader).status_code == 404
