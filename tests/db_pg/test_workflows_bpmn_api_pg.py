from __future__ import annotations

import pytest

from tests.db_pg.test_artifacts_api_pg import _auth


@pytest.fixture(autouse=True)
def _artifacts_env(monkeypatch):
    from tests.artifacts.fakes import FakeObjectStore

    store = FakeObjectStore()
    monkeypatch.setattr("src.artifacts.store.artifacts_object_store", lambda: store)
    monkeypatch.setenv("AGNES_ARTIFACTS_ENABLED", "1")
    monkeypatch.setenv("AGNES_ARTIFACTS_HOST", "hub.agnes.example.com")
    monkeypatch.setenv("AGNES_ARTIFACTS_EXTERNAL_ACCESS", "allow")


@pytest.fixture
def switch(monkeypatch):
    from app import switches

    state = {"on": True}
    real = switches.switch_value
    monkeypatch.setattr(
        switches,
        "switch_value",
        lambda name, *a, **k: state["on"] if name == "agent_workflows" else real(name, *a, **k),
    )
    return state


BPMN = (
    '<?xml version="1.0"?><bpmn:definitions xmlns:bpmn="http://www.omg.org/spec/BPMN/20100524/MODEL" id="d">'
    '<bpmn:process id="p" name="Expense check"><bpmn:startEvent id="s"/>'
    '<bpmn:userTask id="u" name="Check receipt"/><bpmn:boundaryEvent id="b" attachedToRef="u">'
    '<bpmn:timerEventDefinition/></bpmn:boundaryEvent><bpmn:endEvent id="e"/>'
    '<bpmn:sequenceFlow id="f1" sourceRef="s" targetRef="u"/><bpmn:sequenceFlow id="f2" sourceRef="u" targetRef="e"/>'
    "</bpmn:process></bpmn:definitions>"
)


@pytest.mark.pg_only
def test_import_answers_with_a_draft_and_a_report_saves_nothing_and_the_draft_saves_once_bound(
    state_backend, seeded_app_both, switch
):
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])

    r = c.post("/api/workflows/bpmn-drafts", json={"xml": BPMN}, headers=tok)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["validation"]["valid"] and body["draft"]["workflow"] == "expense-check"
    outcomes = {e["id"]: e["outcome"] for e in body["report"]["elements"]}
    assert outcomes["u"] == "mapped" and outcomes["b"] == "not_carried"
    assert [b["name"] for b in body["report"]["bindings_to_fill"]] == ["person"]
    assert c.get("/api/workflows", headers=tok).json()["data"] == []

    saved = c.post("/api/workflows", json={"definition": body["draft"]}, headers=tok)
    assert saved.status_code == 201, saved.text
    assert len(c.get("/api/workflows", headers=tok).json()["data"]) == 1


@pytest.mark.pg_only
def test_import_refuses_hostile_and_malformed_files_with_400_and_stops_when_the_switch_is_off(
    state_backend, seeded_app_both, switch
):
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    xxe = BPMN.replace(
        "<bpmn:definitions", '<!DOCTYPE d [<!ENTITY x SYSTEM "file:///etc/passwd">]><bpmn:definitions', 1
    ).replace('name="Expense check"', 'name="&x;"')
    for xml in (xxe, "<root/>", "<a><b></a>"):
        refused = c.post("/api/workflows/bpmn-drafts", json={"xml": xml}, headers=tok)
        assert (refused.status_code, refused.json()["detail"]["error"]) == (400, "invalid_bpmn")
    assert c.post("/api/workflows/bpmn-drafts", json={"xml": "x" * (1024 * 1024 + 1)}, headers=tok).status_code == 422

    switch["on"] = False
    off = c.post("/api/workflows/bpmn-drafts", json={"xml": BPMN}, headers=tok)
    assert (off.status_code, off.json()["detail"]["error"]) == (404, "feature_disabled")


@pytest.mark.pg_only
def test_deeply_branched_files_never_crash_the_route_and_an_empty_process_id_is_refused(
    state_backend, seeded_app_both, switch
):
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])

    def deep_xml(n: int) -> str:
        body = '<bpmn:startEvent id="S"/><bpmn:sequenceFlow id="fs" sourceRef="S" targetRef="G0"/>'
        for i in range(n):
            nxt = f"G{i + 1}" if i + 1 < n else "Z"
            body += (
                f'<bpmn:parallelGateway id="G{i}"/><bpmn:task id="T{i}"/><bpmn:endEvent id="E{i}"/>'
                f'<bpmn:sequenceFlow id="x{i}" sourceRef="G{i}" targetRef="T{i}"/>'
                f'<bpmn:sequenceFlow id="y{i}" sourceRef="T{i}" targetRef="E{i}"/>'
                f'<bpmn:sequenceFlow id="z{i}" sourceRef="G{i}" targetRef="{nxt}"/>'
            )
        return (
            '<bpmn:definitions xmlns:bpmn="http://www.omg.org/spec/BPMN/20100524/MODEL">'
            f'<bpmn:process id="p" name="Deep">{body}<bpmn:task id="Z"/></bpmn:process></bpmn:definitions>'
        )

    invalid = c.post("/api/workflows/bpmn-drafts", json={"xml": deep_xml(10)}, headers=tok)
    assert invalid.status_code == 200, invalid.text[:300]
    assert invalid.json()["validation"]["valid"] is False and invalid.json()["yaml"] is None

    too_deep = c.post("/api/workflows/bpmn-drafts", json={"xml": deep_xml(100)}, headers=tok)
    assert (too_deep.status_code, too_deep.json()["detail"]["error"]) == (400, "invalid_bpmn")

    empty = c.post("/api/workflows/bpmn-drafts", json={"xml": BPMN, "process": ""}, headers=tok)
    assert (empty.status_code, empty.json()["detail"]["error"]) == (400, "invalid_bpmn")
