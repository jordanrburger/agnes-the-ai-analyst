from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))

CANARY = "Project Peregrine margin was 41.3 percent"
SUBJECT_NAME = "peregrine-holdings"
CLAIMS = "GET /api/graph/{id}/claims"


class _Adapter:
    def __init__(self, client):
        self._c = client

    def call(self, method: str, path: str, token, body=None):
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        resp = self._c.request(method, path, json=body, headers=headers)
        try:
            return resp.status_code, resp.json()
        except ValueError:
            return resp.status_code, resp.text


def _persona(name, token, *, expect_collections=()):
    from leak_matrix import Persona

    return Persona(name=name, token=token, expect_collections=list(expect_collections))


@pytest.fixture
def graph_matrix(state_backend, seeded_app_both, monkeypatch):
    if state_backend != "pg":
        pytest.skip("the graph is Postgres-only (A3)")
    monkeypatch.setenv("AGNES_GRAPH_ENABLED", "1")

    from src.repositories import (
        corpus_files_repo,
        file_corpora_repo,
        graph_repo,
        resource_grants_repo,
        user_group_members_repo,
        user_groups_repo,
    )

    corpus_id = file_corpora_repo().create(
        name="Restricted Engagements", slug="restricted-engagements", description=None, created_by="admin1"
    )
    file_id = corpus_files_repo().add(
        corpus_id=corpus_id,
        filename="peregrine-sow.md",
        sha256="sha-peregrine",
        file_type="md",
        size_bytes=64,
        storage_path="/blobs/peregrine-sow.md",
    )
    repo = graph_repo()
    subject_id = repo.create_node(type="client")
    repo.add_alias(fact_id=subject_id, type="client", natural_key=SUBJECT_NAME, corpus_id=corpus_id)
    repo.add_claim(
        fact_id=subject_id,
        corpus_file_id=file_id,
        corpus_id=corpus_id,
        file_sha256="sha-peregrine",
        quote=CANARY,
    )

    def grant_to_analyst() -> None:
        from app.resource_types import ResourceType

        gid = user_groups_repo().ensure(name="leak-matrix-graph-grp", created_by="test")["id"]
        user_group_members_repo().add_member("analyst1", gid, source="admin")
        resource_grants_repo().ensure_grant(gid, ResourceType.COLLECTION.value, corpus_id, assigned_by="admin1")

    return {
        "client": _Adapter(seeded_app_both["client"]),
        "admin_token": seeded_app_both["admin_token"],
        "analyst_token": seeded_app_both["analyst_token"],
        "corpus_id": corpus_id,
        "subject_id": subject_id,
        "grant_to_analyst": grant_to_analyst,
    }


def _subjects(gm, *, visible_to=(), **overrides):
    entry = {"id": gm["subject_id"], "name": SUBJECT_NAME, "type": "client", "visible_to": list(visible_to)}
    entry.update(overrides)
    return [entry]


def _graph_findings(findings):
    return [f for f in findings if "/api/graph" in f.surface]


def test_a_persona_with_no_grant_yields_no_finding(graph_matrix):
    from leak_matrix import sweep_persona

    gm = graph_matrix
    p = _persona("outsider", gm["analyst_token"])
    findings = []
    sweep_persona(gm["client"], p, [], findings, fact_subjects=_subjects(gm))

    assert _graph_findings(findings) == [], [f.line() for f in findings]
    assert gm["subject_id"] not in p.saw_facts
    assert CLAIMS in p.probed


def test_an_admin_declaring_the_subject_yields_no_finding(graph_matrix):
    from leak_matrix import sweep_persona

    gm = graph_matrix
    p = _persona("librarian", gm["admin_token"], expect_collections=[gm["corpus_id"]])
    findings = []
    sweep_persona(gm["client"], p, [], findings, fact_subjects=_subjects(gm, visible_to=["librarian"]))

    assert _graph_findings(findings) == [], [f.line() for f in findings]
    assert gm["subject_id"] in p.saw_facts


def test_reaching_an_undeclared_subject_is_a_leak_on_every_graph_surface(graph_matrix):
    from leak_matrix import LEAK, sweep_persona

    gm = graph_matrix
    gm["grant_to_analyst"]()
    p = _persona("outsider-understated", gm["analyst_token"])
    findings = []
    sweep_persona(gm["client"], p, [], findings, fact_subjects=_subjects(gm))

    leaking = {f.surface for f in findings if f.severity == LEAK}
    assert leaking >= {
        CLAIMS,
        "POST /api/graph/neighbors",
        "POST /api/graph/search",
        "GET /api/graph/facets",
        "GET /api/graph/type-map",
    }, [f.line() for f in findings]


def test_existence_may_be_declared_visible_while_findings_are_not(graph_matrix):
    from leak_matrix import LEAK, sweep_persona

    gm = graph_matrix
    gm["grant_to_analyst"]()
    p = _persona("tiered-reader", gm["analyst_token"], expect_collections=[gm["corpus_id"]])
    findings = []
    sweep_persona(
        gm["client"],
        p,
        [],
        findings,
        fact_subjects=_subjects(gm, existence_visible_to=["tiered-reader"], findings_visible_to=[]),
    )

    assert [f.surface for f in findings if f.severity == LEAK] == [CLAIMS], [f.line() for f in findings]


def test_a_declared_but_unreachable_subject_is_wrongly_denied(graph_matrix):
    from leak_matrix import WRONGLY_DENIED, sweep_persona

    gm = graph_matrix
    p = _persona("outsider-overstated", gm["analyst_token"])
    findings = []
    sweep_persona(gm["client"], p, [], findings, fact_subjects=_subjects(gm, visible_to=["outsider-overstated"]))

    assert [f for f in _graph_findings(findings) if f.severity == WRONGLY_DENIED]


def test_a_declared_graph_baseline_suppresses_the_aggregate_leak(graph_matrix):
    from leak_matrix import LEAK, sweep_persona

    gm = graph_matrix
    gm["grant_to_analyst"]()
    p = _persona("outsider", gm["analyst_token"])
    p.expect_graph_subjects = 1
    findings = []
    sweep_persona(gm["client"], p, [], findings, fact_subjects=[])

    assert not [f for f in _graph_findings(findings) if f.severity == LEAK]
    assert p.visible_fact_total == 1


def test_a_disabled_graph_is_a_gap_when_subjects_are_declared_and_a_skip_otherwise(graph_matrix, monkeypatch):
    from leak_matrix import GAP, sweep_persona

    gm = graph_matrix
    monkeypatch.setenv("AGNES_GRAPH_ENABLED", "0")
    declared = _persona("outsider-overstated", gm["analyst_token"])
    findings = []
    sweep_persona(gm["client"], declared, [], findings, fact_subjects=_subjects(gm, visible_to=["outsider-overstated"]))
    assert _graph_findings(findings) and all(f.severity == GAP for f in _graph_findings(findings))

    bare = _persona("outsider", gm["analyst_token"])
    findings = []
    sweep_persona(gm["client"], bare, [], findings, fact_subjects=[])
    assert not _graph_findings(findings)
    assert any("/api/graph" in s and "disabled" in s for s in bare.skipped), bare.skipped
