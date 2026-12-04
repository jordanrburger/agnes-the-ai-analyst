from __future__ import annotations

import re

import pytest

from src.artifacts.links import run_index_job
from tests.artifacts.fakes import FakeObjectStore
from tests.db_pg.test_artifacts_api_pg import _auth, _other_user, _skip_unless_pg

pytestmark = [pytest.mark.pg_only, pytest.mark.usefixtures("search_index_mirror_on")]


@pytest.fixture(autouse=True)
def _artifacts_env(monkeypatch):
    store = FakeObjectStore()
    monkeypatch.setattr("src.artifacts.store.artifacts_object_store", lambda: store)
    monkeypatch.setenv("AGNES_ARTIFACTS_ENABLED", "1")
    monkeypatch.setenv("AGNES_ARTIFACTS_HOST", "hub.agnes.example.com")
    monkeypatch.setenv("AGNES_ARTIFACTS_EXTERNAL_ACCESS", "allow")


def _create(c, tok, title: str, body: str = "body", **extra) -> dict:
    r = c.post("/api/artifacts", json={"markdown": f"# {title}\n\n{body}", "title": title, **extra}, headers=tok)
    assert r.status_code == 201, r.text
    return r.json()


def _index() -> None:
    run_index_job({})


def _search(c, tok, q: str, **params) -> list[dict]:
    r = c.get("/api/artifacts", params={"q": q, **params}, headers=tok)
    assert r.status_code == 200, r.text
    return r.json()["data"]


def test_body_search_ranks_and_snippets(state_backend, seeded_app_both):
    _skip_unless_pg(state_backend)
    c, me = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    deep = _create(c, me, "Quarterly notes", "The zanzibar migration plan moves billing before the launch.")
    titled = _create(c, me, "Zanzibar overview", "Short page.")
    _create(c, me, "Unrelated", "Nothing to see.")

    assert {r["id"] for r in _search(c, me, "zanzibar")} == {titled["id"]}
    _index()
    rows = _search(c, me, "zanzibar migration")
    assert rows[0]["id"] == deep["id"]
    assert "<mark>" in rows[0]["search_snippet"] and "zanzibar" in rows[0]["search_snippet"].lower()
    ranked = _search(c, me, "zanzibar")
    assert {r["id"] for r in ranked} == {deep["id"], titled["id"]}
    assert ranked[0]["id"] == titled["id"]


def test_body_search_obeys_the_access_filter(state_backend, seeded_app_both):
    _skip_unless_pg(state_backend)
    c, me = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    other = _auth(_other_user(state_backend))
    secret = _create(c, me, "Private", "the quokka budget is confidential")
    shared = _create(c, me, "Shared", "the quokka roadmap is open", instance_audience="everyone")
    _index()

    assert {r["id"] for r in _search(c, other, "quokka")} == {shared["id"]}
    assert {r["id"] for r in _search(c, me, "quokka")} == {secret["id"], shared["id"]}


def test_head_change_reindexes_the_body(state_backend, seeded_app_both):
    _skip_unless_pg(state_backend)
    c, me = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    pub = _create(c, me, "Doc", "alpacas everywhere")
    _index()
    assert _search(c, me, "alpacas")

    v2 = c.post(
        f"/api/artifacts/{pub['id']}/versions", json={"markdown": "# Doc\n\nllamas now", "base_version": 1}, headers=me
    )
    assert v2.status_code == 201, v2.text
    assert not _search(c, me, "llamas")
    _index()
    assert _search(c, me, "llamas") and not _search(c, me, "alpacas")


def test_references_are_detected_and_backlinks_redacted(state_backend, seeded_app_both):
    _skip_unless_pg(state_backend)
    c, me = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    other = _auth(_other_user(state_backend))
    target = _create(c, me, "Target", "the thing", instance_audience="everyone")
    by_id = _create(
        c,
        me,
        "Cites by id",
        f"See [target](https://hub.agnes.example.com/artifacts/{target['id']}).",
        instance_audience="everyone",
    )
    hidden = _create(c, other, "Cites privately", f"See https://hub.agnes.example.com/p/{target['share_id']} for more.")
    _index()

    out = c.get(f"/api/artifacts/{by_id['id']}/links", headers=me).json()
    assert [x["id"] for x in out["references"]] == [target["id"]]
    assert out["references"][0]["source_version"] == 1 and out["references"][0]["kind"] == "reference"

    mine = c.get(f"/api/artifacts/{target['id']}/links", headers=me).json()
    assert {x["id"] for x in mine["referenced_by"]} == {by_id["id"]}
    theirs = c.get(f"/api/artifacts/{target['id']}/links", headers=other).json()
    assert {x["id"] for x in theirs["referenced_by"]} == {by_id["id"], hidden["id"]}
    assert hidden["title"] not in c.get(f"/api/artifacts/{target['id']}/links", headers=me).text


def test_foreign_urls_and_unknown_ids_are_not_references(state_backend, seeded_app_both):
    _skip_unless_pg(state_backend)
    c, me = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    doc = _create(
        c, me, "Doc", "see https://example.com/page and https://hub.agnes.example.com/artifacts/nonexistent123"
    )
    _index()
    out = c.get(f"/api/artifacts/{doc['id']}/links", headers=me).json()
    assert out == {"related": [], "references": [], "referenced_by": []}


def test_related_add_remove_permissions(state_backend, seeded_app_both):
    _skip_unless_pg(state_backend)
    c, me = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    other = _auth(_other_user(state_backend))
    a = _create(c, me, "A", instance_audience="everyone")
    b = _create(c, me, "B", instance_audience="everyone")
    private = _create(c, me, "Private")

    reader_try = c.post(f"/api/artifacts/{a['id']}/related", json={"target": b["id"]}, headers=other)
    assert reader_try.status_code == 403

    reader_of_b = c.post(f"/api/artifacts/{b['id']}/related", json={"target": private["id"]}, headers=other)
    assert reader_of_b.status_code == 403
    hidden_target = c.post(
        f"/api/artifacts/{other_owned(c, other)['id']}/related", json={"target": private["id"]}, headers=other
    )
    assert hidden_target.status_code == 404

    made = c.post(f"/api/artifacts/{a['id']}/related", json={"target": b["id"]}, headers=me)
    assert made.status_code == 201 and made.json()["created"] is True
    again = c.post(f"/api/artifacts/{b['id']}/related", json={"target": a["id"]}, headers=me)
    assert again.json()["created"] is False
    selfie = c.post(f"/api/artifacts/{a['id']}/related", json={"target": a["id"]}, headers=me)
    assert selfie.status_code == 400

    assert [x["id"] for x in c.get(f"/api/artifacts/{a['id']}/links", headers=other).json()["related"]] == [b["id"]]
    assert [x["id"] for x in c.get(f"/api/artifacts/{b['id']}/links", headers=other).json()["related"]] == [a["id"]]

    assert c.delete(f"/api/artifacts/{a['id']}/related/{b['id']}", headers=other).status_code == 403
    assert c.delete(f"/api/artifacts/{a['id']}/related/{b['id']}", headers=me).status_code == 204
    assert c.delete(f"/api/artifacts/{a['id']}/related/{b['id']}", headers=me).status_code == 404


def other_owned(c, tok) -> dict:
    return _create(c, tok, "Other's own")


def test_unreadable_related_artifact_is_omitted(state_backend, seeded_app_both):
    _skip_unless_pg(state_backend)
    c, me = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    other = _auth(_other_user(state_backend))
    a = _create(c, me, "A", instance_audience="everyone")
    private = _create(c, me, "Private")
    assert c.post(f"/api/artifacts/{a['id']}/related", json={"target": private["id"]}, headers=me).status_code == 201

    assert len(c.get(f"/api/artifacts/{a['id']}/links", headers=me).json()["related"]) == 1
    seen = c.get(f"/api/artifacts/{a['id']}/links", headers=other)
    assert seen.json()["related"] == [] and "Private" not in seen.text
    graph = c.get(f"/api/artifacts/{a['id']}/context", headers=other).json()
    assert [n["id"] for n in graph["nodes"]] == [a["id"]] and graph["edges"] == []


def test_context_graph_shape(state_backend, seeded_app_both):
    _skip_unless_pg(state_backend)
    c, me = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    a = _create(c, me, "A")
    b = _create(c, me, "B")
    cited = _create(c, me, "Cited")
    d = _create(c, me, "D", f"points at https://hub.agnes.example.com/artifacts/{a['id']}")
    c.post(f"/api/artifacts/{a['id']}/related", json={"target": b["id"]}, headers=me)
    c.put(f"/api/artifacts/{a['id']}/head", json={"mode": "latest"}, headers=me)
    _index()
    assert cited["id"]

    graph = c.get(f"/api/artifacts/{a['id']}/context", headers=me).json()
    nodes = {n["id"]: n for n in graph["nodes"]}
    assert set(nodes) == {a["id"], b["id"], d["id"]}
    assert nodes[a["id"]]["is_center"] is True and nodes[b["id"]]["is_center"] is False
    assert all(n["type"] == "artifact" for n in nodes.values())
    assert {(frozenset((e["source"], e["target"])), e["kind"]) for e in graph["edges"]} == {
        (frozenset((a["id"], b["id"])), "related"),
        (frozenset((d["id"], a["id"])), "reference"),
    }
    assert [e for e in graph["edges"] if e["kind"] == "reference"][0]["source"] == d["id"]


def test_trash_hides_and_purge_drops_links(state_backend, seeded_app_both):
    _skip_unless_pg(state_backend)
    c, me = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    a = _create(c, me, "A")
    b = _create(c, me, "B")
    c.post(f"/api/artifacts/{a['id']}/related", json={"target": b["id"]}, headers=me)
    assert c.delete(f"/api/artifacts/{b['id']}", headers=me).status_code == 204
    assert c.get(f"/api/artifacts/{a['id']}/links", headers=me).json()["related"] == []
    assert c.delete(f"/api/artifacts/{b['id']}/purge", headers=me).status_code == 204
    from src.repositories import artifacts_repo

    assert artifacts_repo().link_rows(a["id"])["related"] == []


def test_search_index_is_rebuilt_for_a_stale_head_by_the_sweep(state_backend, seeded_app_both):
    _skip_unless_pg(state_backend)
    c, me = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    _create(c, me, "Legacy", "wombat data")
    from src.repositories import artifacts_repo

    assert artifacts_repo().has_stale_index() is True
    result = run_index_job({})
    assert result["artifacts"] == 1 and result["errors"] == 0
    assert artifacts_repo().has_stale_index() is False


def test_list_shows_the_escaped_snippet_and_the_links_card(state_backend, seeded_app_both):
    _skip_unless_pg(state_backend)
    c, me = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    pub = _create(c, me, "Plan", "the <b>okapi</b> rollout & budget")
    _index()

    listed = c.get("/api/artifacts", params={"q": "okapi"}, headers=me)
    assert listed.status_code == 200
    (row,) = [r for r in listed.json()["data"] if r["id"] == pub["id"]]
    assert "<mark>okapi</mark>" in row["search_snippet"] and "<b>okapi</b>" not in row["search_snippet"]


def test_sweep_drains_more_stale_artifacts_than_one_batch(state_backend, seeded_app_both, monkeypatch):
    _skip_unless_pg(state_backend)
    c, me = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    for n in range(5):
        _create(c, me, f"Doc {n}", f"marmot {n}")
    monkeypatch.setattr("src.artifacts.links.SWEEP_BATCH", 2)
    from src.repositories import artifacts_repo

    result = run_index_job({})
    assert result["artifacts"] == 5 and result["errors"] == 0
    assert artifacts_repo().has_stale_index() is False


def test_snippet_is_null_when_only_the_summary_matches(state_backend, seeded_app_both):
    _skip_unless_pg(state_backend)
    c, me = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    r = c.post(
        "/api/artifacts",
        json={"markdown": "# Heading\n\nShort page.", "title": "Overview", "summary": "Narwhal sightings"},
        headers=me,
    )
    assert r.status_code == 201, r.text
    _index()
    rows = _search(c, me, "narwhal")
    assert len(rows) == 1 and rows[0]["search_snippet"] is None


def test_reversed_related_link_is_not_duplicated(state_backend, seeded_app_both):
    _skip_unless_pg(state_backend)
    c, me = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    a = _create(c, me, "A")
    b = _create(c, me, "B")
    from src.repositories import artifacts_repo

    repo = artifacts_repo()
    assert repo.add_related_link(a["id"], b["id"], None) is True
    assert repo.add_related_link(b["id"], a["id"], None) is False
    assert len(repo.link_rows(a["id"])["related"]) == 1


def test_a_sweep_where_everything_fails_does_not_chain(state_backend, seeded_app_both, monkeypatch):
    _skip_unless_pg(state_backend)
    c, me = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    for n in range(3):
        _create(c, me, f"Doc {n}", "body")
    monkeypatch.setattr("src.artifacts.links.SWEEP_BATCH", 1)
    monkeypatch.setattr("src.artifacts.links.SWEEP_BATCHES_PER_RUN", 2)
    chained = []
    monkeypatch.setattr("src.artifacts.links.enqueue_index", lambda *a, **k: chained.append(k))

    def boom(svc, artifact_id):
        raise RuntimeError("store down")

    monkeypatch.setattr("src.artifacts.links.index_artifact", boom)
    result = run_index_job({})
    assert result["errors"] == 2 and chained == []


def test_a_sweep_that_hits_its_limit_with_progress_chains(state_backend, seeded_app_both, monkeypatch):
    _skip_unless_pg(state_backend)
    c, me = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    for n in range(3):
        _create(c, me, f"Doc {n}", "body")
    monkeypatch.setattr("src.artifacts.links.SWEEP_BATCH", 1)
    monkeypatch.setattr("src.artifacts.links.SWEEP_BATCHES_PER_RUN", 2)
    chained = []
    monkeypatch.setattr("src.artifacts.links.enqueue_index", lambda *a, **k: chained.append(k))
    run_index_job({})
    assert chained == [{"continuation": True, "rest_seconds": 0.0}]


def test_a_sweep_on_the_built_in_model_rests_before_the_next_run_and_a_remote_model_does_not(
    state_backend, seeded_app_both, monkeypatch
):
    _skip_unless_pg(state_backend)
    from datetime import UTC, datetime, timedelta

    from src.artifacts import links
    from src.artifacts.search_models import EmbeddingsConfig
    from src.repositories import jobs_repo

    builtin = EmbeddingsConfig(url="", model="m", dimensions=4, timeout_ms=300, batch=8)
    remote = EmbeddingsConfig(url="http://127.0.0.1:9/v1/embeddings", model="m", dimensions=4, timeout_ms=300, batch=8)
    assert links._sweep_rest(builtin, 10.0) > 0
    assert links._sweep_rest(remote, 10.0) == 0.0
    assert links._sweep_rest(None, 10.0) == 0.0

    c, me = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    _create(c, me, "Doc", "body")
    monkeypatch.setattr(links, "semantic_indexing", lambda: builtin)
    monkeypatch.setattr(links, "_sweep_sections", lambda svc, config: (2, 0))
    monkeypatch.setattr(links, "_sweep_rest", lambda config, busy: 600.0 if config is builtin else 0.0)

    def pending() -> list[dict]:
        return jobs_repo().list_by_idempotency_prefix(links.SWEEP_CONTINUATION_KEY + "_", statuses=["queued"])

    jobs_repo().enqueue(
        "artifacts-index",
        {"links_backfill": True},
        run_after=datetime.now(UTC) + timedelta(hours=1),
        idempotency_key="artifacts-index:unrelated-retry",
    )
    before = len(pending())
    assert run_index_job({})["continued"] is True
    queued = pending()
    assert len(queued) == before + 1
    waits = [
        j["run_after"]
        for j in queued
        if j.get("run_after") and j["run_after"] > datetime.now(UTC) + timedelta(seconds=300)
    ]
    assert len(waits) == 1

    assert run_index_job({})["status"] == "resting"
    assert len(pending()) == len(queued)


def test_html_only_and_markdown_only_links_both_become_references(state_backend, seeded_app_both):
    _skip_unless_pg(state_backend)
    c, me = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    in_html = _create(c, me, "In html")
    in_markdown = _create(c, me, "In markdown")
    body = {
        "html": f'<html><body><a href="https://hub.agnes.example.com/artifacts/{in_html["id"]}">x</a></body></html>',
        "markdown_source": f"see https://hub.agnes.example.com/artifacts/{in_markdown['id']}",
        "title": "Both",
    }
    r = c.post("/api/artifacts", json=body, headers=me)
    assert r.status_code == 201, r.text
    _index()
    out = c.get(f"/api/artifacts/{r.json()['id']}/links", headers=me).json()
    assert {x["id"] for x in out["references"]} == {in_html["id"], in_markdown["id"]}


def test_decision_text_is_searchable_and_follows_delete(state_backend, seeded_app_both):
    _skip_unless_pg(state_backend)
    c, me = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    pub = _create(c, me, "Travel policy", "Economy class.")
    made = c.post(
        f"/api/artifacts/{pub['id']}/decisions",
        json={"title": "Hub choice", "statement": "Use the zanzibar hub", "rationale": "cost"},
        headers=me,
    )
    assert made.status_code == 201, made.text
    run_index_job({"artifact_id": pub["id"]})
    rows = _search(c, me, "zanzibar")
    assert [r["id"] for r in rows] == [pub["id"]]
    assert "zanzibar" in rows[0]["search_snippet"].lower()

    gone = c.delete(f"/api/artifacts/{pub['id']}/decisions/{made.json()['id']}", headers=me)
    assert gone.status_code == 204, gone.text
    run_index_job({"artifact_id": pub["id"]})
    assert not _search(c, me, "zanzibar")


def test_huge_decision_history_still_indexes(state_backend, seeded_app_both):
    _skip_unless_pg(state_backend)
    c, me = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    pub = _create(c, me, "Policy log", "Economy class.")
    for n in range(30):
        words = " ".join(f"w{n}x{i}" for i in range(2000))
        made = c.post(
            f"/api/artifacts/{pub['id']}/decisions",
            json={"title": f"Decision {n}", "statement": words, "rationale": words},
            headers=me,
        )
        assert made.status_code == 201, made.text
    c.post(
        f"/api/artifacts/{pub['id']}/decisions",
        json={"title": "Newest quokka ruling", "statement": "s", "rationale": "r", "decided_at": "2099-01-01"},
        headers=me,
    )
    assert run_index_job({"artifact_id": pub["id"]}) == {"status": "indexed"}
    assert [r["id"] for r in _search(c, me, "quokka")] == [pub["id"]]


def test_a_decision_edit_during_indexing_is_not_lost(state_backend, seeded_app_both, monkeypatch):
    _skip_unless_pg(state_backend)
    from src.repositories.artifact_decisions_pg import ArtifactDecisionsPgRepository

    c, me = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    pub = _create(c, me, "Doc", "plain body")
    made = c.post(
        f"/api/artifacts/{pub['id']}/decisions", json={"title": "Old", "statement": "s", "rationale": "r"}, headers=me
    )
    assert made.status_code == 201, made.text
    real = ArtifactDecisionsPgRepository.index_text
    calls = {"n": 0}

    def racing(self, artifact_id, **kw):
        out = real(self, artifact_id, **kw)
        calls["n"] += 1
        if calls["n"] == 1:
            r = c.patch(
                f"/api/artifacts/{pub['id']}/decisions/{made.json()['id']}", json={"title": "Renamed okapi"}, headers=me
            )
            assert r.status_code == 200, r.text
        return out

    monkeypatch.setattr(ArtifactDecisionsPgRepository, "index_text", racing)
    run_index_job({"artifact_id": pub["id"]})
    assert calls["n"] >= 2
    assert [r["id"] for r in _search(c, me, "okapi")] == [pub["id"]]


def test_a_row_marked_for_rebuild_is_still_searchable_until_the_sweep(state_backend, seeded_app_both, pg_engine):
    _skip_unless_pg(state_backend)
    import sqlalchemy as sa

    c, me = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    pub = _create(c, me, "Quarterly notes", "The narwhal migration plan.")
    _index()
    with pg_engine.begin() as conn:
        conn.execute(sa.text("UPDATE artifact_search_index SET indexed_at = 'epoch'::timestamptz"))
    assert [r["id"] for r in _search(c, me, "narwhal")] == [pub["id"]]
    _index()
    with pg_engine.connect() as conn:
        assert conn.execute(sa.text("SELECT indexed_at > 'epoch'::timestamptz FROM artifact_search_index")).scalar_one()
    assert [r["id"] for r in _search(c, me, "narwhal")] == [pub["id"]]


def test_decision_only_match_snippet_is_centred_and_highlighted(state_backend, seeded_app_both):
    _skip_unless_pg(state_backend)
    c, me = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    filler = " ".join(f"paragraph{n} covers routine reporting topics at length." for n in range(400))
    art = _create(c, me, "Long report", filler, summary="Routine reporting overview")
    made = c.post(
        f"/api/artifacts/{art['id']}/decisions",
        json={
            "title": "Adopt axolotl routing",
            "statement": "We chose axolotl routing for latency.",
            "rationale": "cost",
        },
        headers=me,
    )
    assert made.status_code == 201, made.text
    run_index_job({"artifact_id": art["id"]})
    rows = _search(c, me, "axolotl")
    assert len(rows) == 1
    snippet = rows[0]["search_snippet"]
    assert "<mark>axolotl</mark>" in snippet
    assert snippet.startswith("Adopt <mark>axolotl</mark>")


def test_body_snippet_is_a_short_window_with_the_match_near_the_start(state_backend, seeded_app_both):
    _skip_unless_pg(state_backend)
    c, me = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    body = "The mascot for the launch campaign is the quokka and everyone agreed on that " + " ".join(
        f"filler{n}" for n in range(200)
    )
    art = _create(c, me, "Launch", body, summary="Launch plan")
    run_index_job({"artifact_id": art["id"]})
    rows = _search(c, me, "quokka")
    snippet = rows[0]["search_snippet"]
    words = snippet.replace("<mark>", "").replace("</mark>", "").split()
    assert len(words) <= 16
    assert snippet.index("<mark>quokka</mark>") < 60


def test_better_search_matches_any_word_only_when_on(state_backend, seeded_app_both, monkeypatch):
    _skip_unless_pg(state_backend)
    from app import switches

    c, me = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    one = _create(c, me, "Notes", "The marmoset budget was approved.")
    _create(c, me, "Other", "Nothing relevant here.")
    _index()
    real = switches.switch_value

    monkeypatch.setattr(switches, "switch_value", lambda name: False if name == "better_search" else real(name))
    assert not _search(c, me, "marmoset zeppelin")

    monkeypatch.setattr(switches, "switch_value", lambda name: True if name == "better_search" else real(name))
    rows = _search(c, me, "marmoset zeppelin")
    assert [r["id"] for r in rows] == [one["id"]]
    assert "<mark>" in rows[0]["search_snippet"]


@pytest.fixture
def model_server():
    import http.server
    import json
    import threading

    from src.artifacts import search_models

    servers = []

    def serve(respond):
        seen: list[dict] = []

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                try:
                    sent = json.loads(raw)
                except ValueError:
                    sent = {}
                self.documents = sent.get("documents")
                seen.append(
                    {
                        "path": self.path,
                        "accept_encoding": self.headers.get("Accept-Encoding"),
                        "input": sent.get("input"),
                        "documents": self.documents,
                    }
                )
                respond(self)

            def log_message(self, *args):
                pass

        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        servers.append(server)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        return f"http://127.0.0.1:{server.server_port}/v1/embeddings", seen

    yield serve
    for server in servers:
        server.shutdown()
    search_models._shutdown()


def _free_model_slots() -> int:
    from src.artifacts import search_models

    held = 0
    while search_models._SLOTS.acquire(blocking=False):
        held += 1
    for _ in range(held):
        search_models._SLOTS.release()
    return held


@pytest.mark.parametrize(("exact", "shown"), [(0, 0), (37, 37), (123, 120), (25_499, 25_000), (199_999, 190_000)])
def test_the_vector_count_is_rounded_down_to_two_significant_digits(exact, shown):
    from src.artifacts.semantic_search import rounded_count

    assert rounded_count(exact) == shown


def test_semantic_search_falls_back_to_words_when_the_embedding_model_fails(
    state_backend, seeded_app_both, monkeypatch, model_server
):
    _skip_unless_pg(state_backend)
    from app import switches
    from src.artifacts import semantic_search
    from src.artifacts.search_models import EmbeddingsConfig
    from src.repositories.artifact_search_sections_pg import ArtifactSearchSectionsPgRepository

    c, me = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    one = _create(c, me, "Notes", "The capybara budget was approved.")
    _create(c, me, "Other", "Nothing relevant here.")
    _index()
    assert "search_mode" not in c.get("/api/artifacts", params={"q": "capybara"}, headers=me).json()

    def refuse(handler):
        handler.send_response(503)
        handler.send_header("Content-Length", "0")
        handler.end_headers()

    url, seen = model_server(refuse)
    real = switches.switch_value
    monkeypatch.setattr(switches, "switch_value", lambda name: True if name == "better_search" else real(name))
    config = EmbeddingsConfig(url=url, model="m", dimensions=4, timeout_ms=5000, batch=8)
    monkeypatch.setattr(semantic_search, "embeddings_config", lambda: config)
    monkeypatch.setattr(semantic_search, "deadline_ms", lambda: 10000)
    monkeypatch.setattr(ArtifactSearchSectionsPgRepository, "vector_enabled", lambda self: True)
    monkeypatch.setenv("AGNES_LLM_BASE_URL_HOST_ALLOWLIST", "127.0.0.1")

    body = c.get("/api/artifacts", params={"q": "capybara zeppelin"}, headers=me).json()
    assert [r["path"] for r in seen] == ["/v1/embeddings"]
    assert body["search_mode"] == "degraded"
    assert "search_stats" not in body
    assert [r["id"] for r in body["data"]] == [one["id"]]
    assert "<mark>" in body["data"][0]["search_snippet"]
    assert "best_section" not in body["data"][0]


def _trickling_handler(served: list[bytes]):
    import time

    def trickle(handler):
        handler.send_response(200)
        handler.send_header("Content-Type", "application/json")
        handler.end_headers()
        try:
            for piece in (b'{"data": [', b'{"index": 0, ', b'"embedding": ', b"[1, 0, 0, 0]}", b"]}"):
                handler.wfile.write(piece)
                handler.wfile.flush()
                served.append(piece)
                time.sleep(0.4)
        except OSError:
            pass

    return trickle


def _wait_for_every_model_slot(seconds=1.0) -> None:
    import time

    from src.artifacts import search_models

    give_up = time.monotonic() + seconds
    while _free_model_slots() < search_models.MODEL_CALL_SLOTS and time.monotonic() < give_up:
        time.sleep(0.005)


def test_semantic_search_gives_up_on_a_trickling_model_at_the_deadline(
    state_backend, seeded_app_both, monkeypatch, model_server
):
    _skip_unless_pg(state_backend)

    from app import switches
    from src.artifacts import search_models, semantic_search
    from src.artifacts.search_models import EmbeddingsConfig
    from src.repositories.artifact_search_sections_pg import ArtifactSearchSectionsPgRepository

    c, me = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    one = _create(c, me, "Notes", "The okapi budget was approved.")
    _index()
    served: list[bytes] = []
    url, seen = model_server(_trickling_handler(served))
    real = switches.switch_value
    monkeypatch.setattr(switches, "switch_value", lambda name: True if name == "better_search" else real(name))
    config = EmbeddingsConfig(url=url, model="m", dimensions=4, timeout_ms=900, batch=8)
    monkeypatch.setattr(semantic_search, "embeddings_config", lambda: config)
    monkeypatch.setattr(semantic_search, "deadline_ms", lambda: 1000)
    monkeypatch.setattr(ArtifactSearchSectionsPgRepository, "vector_enabled", lambda self: True)
    monkeypatch.setenv("AGNES_LLM_BASE_URL_HOST_ALLOWLIST", "127.0.0.1")

    body = c.get("/api/artifacts", params={"q": "okapi"}, headers=me).json()
    assert body["search_mode"] == "degraded"
    assert body["partial"] is True
    assert [r["id"] for r in body["data"]] == [one["id"]]
    assert len(served) < 5
    assert seen[0]["accept_encoding"] == "identity"
    _wait_for_every_model_slot()
    assert _free_model_slots() == search_models.MODEL_CALL_SLOTS


def test_semantic_search_degrades_at_once_when_every_model_slot_is_busy(
    state_backend, seeded_app_both, monkeypatch, model_server
):
    _skip_unless_pg(state_backend)
    import threading
    import types

    from app import switches
    from src.artifacts import search_models, semantic_search
    from src.artifacts.search_models import EmbeddingsConfig
    from src.repositories.artifact_search_sections_pg import ArtifactSearchSectionsPgRepository

    c, me = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    one = _create(c, me, "Notes", "The pangolin budget was approved.")
    _index()

    def endpoint(handler):
        handler.send_response(500)
        handler.send_header("Content-Length", "0")
        handler.end_headers()

    url, seen = model_server(endpoint)
    real = switches.switch_value
    monkeypatch.setattr(switches, "switch_value", lambda name: True if name == "better_search" else real(name))
    config = EmbeddingsConfig(url=url, model="m", dimensions=4, timeout_ms=900, batch=8)
    monkeypatch.setattr(semantic_search, "embeddings_config", lambda: config)
    monkeypatch.setattr(ArtifactSearchSectionsPgRepository, "vector_enabled", lambda self: True)
    monkeypatch.setenv("AGNES_LLM_BASE_URL_HOST_ALLOWLIST", "127.0.0.1")
    frozen = types.SimpleNamespace(monotonic=lambda: 1000.0)
    monkeypatch.setattr(search_models, "time", frozen)
    monkeypatch.setattr(semantic_search, "time", frozen)
    busy = threading.BoundedSemaphore(2)
    assert busy.acquire(blocking=False) and busy.acquire(blocking=False)
    monkeypatch.setattr(search_models, "_SLOTS", busy)

    body = c.get("/api/artifacts", params={"q": "pangolin"}, headers=me).json()
    assert seen == []
    assert body["search_mode"] == "degraded"
    assert body["partial"] is True
    assert [r["id"] for r in body["data"]] == [one["id"]]


def test_a_cut_word_fallback_answers_from_the_word_matches_already_found(
    state_backend, seeded_app_both, monkeypatch, model_server
):
    _skip_unless_pg(state_backend)
    import json
    import threading

    import sqlalchemy as sa

    from src import db_pg
    from src.artifacts import semantic_search
    from src.artifacts.search_models import EmbeddingsConfig

    c, me = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    _switches_on(monkeypatch, "better_search")
    sections, config = _vector_sections(monkeypatch)
    one = _create(c, me, "Notes", "The narwhal budget was approved.")["id"]
    _index()

    def answer(handler):
        body = json.dumps({"data": [{"index": 0, "embedding": [1.0, 0.0, 0.0, 0.0]}]}).encode()
        handler.send_response(200)
        handler.send_header("Content-Type", "application/json")
        handler.send_header("Content-Length", str(len(body)))
        handler.end_headers()
        handler.wfile.write(body)

    url, seen = model_server(answer)
    monkeypatch.setenv("AGNES_LLM_BASE_URL_HOST_ALLOWLIST", "127.0.0.1")
    asked = EmbeddingsConfig(url=url, model="m", dimensions=4, timeout_ms=5000, batch=8)
    monkeypatch.setattr(semantic_search, "embeddings_config", lambda: asked)
    monkeypatch.setattr(semantic_search, "deadline_ms", lambda: 1500)
    engine = db_pg.get_engine()
    word_queries: list[str] = []

    with engine.connect() as sections_holder, engine.connect() as words_holder:

        def record(conn, cursor, statement, parameters, context, executemany):
            if "ts_rank" in statement:
                word_queries.append(statement)
            elif "scored AS" in statement:
                words_holder.execute(sa.text("LOCK TABLE artifact_search_index IN ACCESS EXCLUSIVE MODE"))

        sections_holder.execute(sa.text("LOCK TABLE artifact_search_sections IN ACCESS EXCLUSIVE MODE"))
        released = [threading.Timer(4.0, holder.rollback) for holder in (words_holder, sections_holder)]
        sa.event.listen(engine, "before_cursor_execute", record)
        try:
            for timer in released:
                timer.start()
            body = c.get("/api/artifacts", params={"q": "narwhal"}, headers=me).json()
        finally:
            sa.event.remove(engine, "before_cursor_execute", record)
            for timer in released:
                timer.join()

    assert [r["path"] for r in seen] == ["/v1/embeddings"]
    assert (body["search_mode"], body["partial"], body["total"]) == ("degraded", True, 1)
    assert [row["id"] for row in body["data"]] == [one]
    assert len(word_queries) == 2


def test_a_failed_section_embedding_marks_the_artifact_for_the_sweep(
    state_backend, seeded_app_both, pg_engine, monkeypatch
):
    _skip_unless_pg(state_backend)
    import sqlalchemy as sa

    from src.artifacts import links
    from src.artifacts.search_models import EmbeddingsConfig, SearchModelError
    from src.repositories import artifact_search_sections_repo
    from src.repositories.artifact_search_sections_pg import index_stamp

    c, me = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    pub = _create(c, me, "Wombat plan", "The wombat budget.")
    _index()
    config = EmbeddingsConfig(url="http://127.0.0.1:9/v1/embeddings", model="m", dimensions=4, timeout_ms=300, batch=8)
    with pg_engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO artifact_search_sections (artifact_id, page_id, ordinal, version_number, heading_path, "
                "text, embedding, model_fingerprint, index_stamp, generation) "
                "VALUES (:id, '', 0, 1, '', 'old', NULL, :fp, :stamp, 1)"
            ),
            {"id": pub["id"], "fp": config.fingerprint, "stamp": index_stamp([])},
        )
    sections = artifact_search_sections_repo()
    assert pub["id"] not in sections.stale_ids(config.fingerprint, 10)

    def down(*args, **kwargs):
        raise SearchModelError("down")

    monkeypatch.setattr(links, "semantic_indexing", lambda: config)
    monkeypatch.setattr(links, "embeddings_config", lambda: config)
    monkeypatch.setattr(links, "embed", down)
    run_index_job({"artifact_id": pub["id"]})

    assert pub["id"] in sections.stale_ids(config.fingerprint, 10)


def test_the_search_check_counts_the_artifacts_waiting_for_the_index(
    state_backend, seeded_app_both, pg_engine, monkeypatch
):
    _skip_unless_pg(state_backend)
    import sqlalchemy as sa

    from src.artifacts import links, search_models_check
    from src.artifacts.search_models import EmbeddingsConfig
    from src.repositories.artifact_search_sections_pg import index_stamp

    c, me = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    pub = _create(c, me, "Wombat plan", "The wombat budget.")
    config = EmbeddingsConfig(url="http://127.0.0.1:9/v1/embeddings", model="m", dimensions=4, timeout_ms=300, batch=8)
    monkeypatch.setattr(links, "semantic_indexing", lambda: config)

    waiting = search_models_check._artifact_backlog()
    assert waiting["artifacts_more"] is False and waiting["artifacts_to_index"] >= 1

    with pg_engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO artifact_search_sections (artifact_id, page_id, ordinal, version_number, heading_path, "
                "text, embedding, model_fingerprint, index_stamp, generation) "
                "VALUES (:id, '', 0, 1, '', 'old', NULL, :fp, :stamp, 1)"
            ),
            {"id": pub["id"], "fp": config.fingerprint, "stamp": index_stamp([])},
        )

    assert search_models_check._artifact_backlog()["artifacts_to_index"] == waiting["artifacts_to_index"] - 1


def test_live_pages_are_split_into_sections_under_the_artifact_and_page_title(
    state_backend, seeded_app_both, monkeypatch
):
    _skip_unless_pg(state_backend)
    from app import switches
    from src.artifacts import links
    from src.artifacts.service import service

    real = switches.switch_value
    monkeypatch.setattr(
        switches,
        "switch_value",
        lambda name: True if name in ("artifact_knowledge_spaces", "better_search") else real(name),
    )
    enqueued: list[str | None] = []
    monkeypatch.setattr(links, "enqueue_index", lambda artifact_id=None, **kw: enqueued.append(artifact_id))
    c, me = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid = _create(c, me, "Handbook", "Home text.")["id"]
    page = c.post(
        f"/api/artifacts/{aid}/pages",
        json={"title": "Travel", "markdown": "# Booking\nUse the portal.\n## Refunds\nAsk finance."},
        headers=me,
    ).json()
    gone = c.post(f"/api/artifacts/{aid}/pages", json={"title": "Old", "markdown": "# Old\nGone."}, headers=me).json()
    enqueued.clear()
    assert c.delete(f"/api/artifacts/{aid}/pages/{gone['id']}", headers=me).status_code == 204
    assert enqueued == [aid]

    sections = links._page_sections(service(), "Handbook", links._live_pages(aid))

    assert {s.page_id for s in sections} == {page["id"]}
    assert [s.heading_path for s in sections] == ["Booking", "Booking > Refunds"]
    assert sections[1].text.startswith("Handbook > Travel > Booking > Refunds\n\n")


def _switches_on(monkeypatch, *names: str) -> None:
    from app import switches

    real = switches.switch_value
    monkeypatch.setattr(switches, "switch_value", lambda name: True if name in names else real(name))


def _home_row(pg_engine, artifact_id: str, fingerprint: str, stamp: str) -> None:
    import sqlalchemy as sa

    with pg_engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO artifact_search_sections (artifact_id, page_id, ordinal, version_number, heading_path, "
                "text, embedding, model_fingerprint, index_stamp, generation) "
                "VALUES (:id, '', 0, 1, '', 'home', NULL, :fp, :stamp, 1)"
            ),
            {"id": artifact_id, "fp": fingerprint, "stamp": stamp},
        )


def test_a_home_only_index_from_before_the_format_bump_is_picked_by_the_sweep(
    state_backend, seeded_app_both, pg_engine, monkeypatch
):
    _skip_unless_pg(state_backend)
    from src.artifacts import links
    from src.artifacts.search_models import EmbeddingsConfig
    from src.repositories import artifact_search_sections_repo
    from src.repositories.artifact_search_sections_pg import index_stamp

    _switches_on(monkeypatch, "artifact_knowledge_spaces", "better_search")
    monkeypatch.setattr(links, "enqueue_index", lambda artifact_id=None, **kw: None)
    c, me = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    old = _create(c, me, "Old index", "Home text.")
    fresh = _create(c, me, "Fresh index", "Home text.")
    _index()
    config = EmbeddingsConfig(url="http://127.0.0.1:9/v1/embeddings", model="m", dimensions=4, timeout_ms=300, batch=8)
    _home_row(pg_engine, old["id"], config.fingerprint, "")
    _home_row(pg_engine, fresh["id"], config.fingerprint, index_stamp([]))
    sections = artifact_search_sections_repo()

    stale = sections.stale_ids(config.fingerprint, 10, pages=True)
    assert old["id"] in stale
    assert fresh["id"] not in stale

    page = c.post(
        f"/api/artifacts/{fresh['id']}/pages", json={"title": "Travel", "markdown": "# Booking\nPortal."}, headers=me
    )
    assert page.status_code == 201, page.text
    assert fresh["id"] in sections.stale_ids(config.fingerprint, 10, pages=True)
    assert fresh["id"] not in sections.stale_ids(config.fingerprint, 10, pages=False)


def test_page_changes_that_outlast_the_retries_leave_the_artifact_stale(state_backend, seeded_app_both, monkeypatch):
    _skip_unless_pg(state_backend)
    import itertools

    from src.artifacts import links
    from src.artifacts.search_models import EmbeddingsConfig
    from src.artifacts.service import service

    c, me = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid = _create(c, me, "Busy", "Home text.")["id"]
    config = EmbeddingsConfig(url="http://127.0.0.1:9/v1/embeddings", model="m", dimensions=4, timeout_ms=300, batch=8)
    versions = itertools.count(1)
    writes: list[str] = []
    monkeypatch.setattr(links, "semantic_indexing", lambda: config)
    monkeypatch.setattr(links, "_live_pages", lambda artifact_id: [{"id": "pg", "head_version": next(versions)}])
    monkeypatch.setattr(links, "_page_sections", lambda svc, title, pages, **kw: [])
    monkeypatch.setattr(links, "_write_sections", lambda artifact_id, *a, **kw: writes.append(kw["stamp"]) or True)

    assert links.index_artifact(service(), aid) == "stale"
    assert len(writes) == links.MAX_INDEX_ATTEMPTS
    assert len(set(writes)) == links.MAX_INDEX_ATTEMPTS


def _vector_sections(monkeypatch):
    from src.artifacts import links
    from src.artifacts.search_models import EmbeddingsConfig
    from src.repositories import artifact_search_sections_repo

    sections = artifact_search_sections_repo()
    if not sections.enable_vector():
        pytest.skip("pgvector is not installed on the test Postgres server")
    config = EmbeddingsConfig(url="http://127.0.0.1:9/v1/embeddings", model="m", dimensions=4, timeout_ms=300, batch=8)
    monkeypatch.setattr(links, "semantic_indexing", lambda: config)
    monkeypatch.setattr(links, "embeddings_config", lambda: config)
    monkeypatch.setattr(links, "embed", lambda cfg, texts, **kw: [[1.0, 0.0, 0.0, 0.0] for _ in texts])
    monkeypatch.setattr(links, "enqueue_index", lambda artifact_id=None, **kw: None)
    return sections, config


def _semantic_hits(artifact_id: str, config) -> list[dict]:
    from src.repositories import artifacts_repo

    owner = artifacts_repo().get(artifact_id)["owner_user_id"]
    found = artifacts_repo().semantic_candidates(
        owner,
        query_vector="[1,0,0,0]",
        fingerprint=config.fingerprint,
        dimensions=4,
        include_pages=True,
        include_everyone=True,
    )
    return [s for entry in found if entry["id"] == artifact_id for s in entry["sections"]]


def test_an_edited_page_drops_its_old_sections_before_the_reindex(state_backend, seeded_app_both, monkeypatch):
    _skip_unless_pg(state_backend)
    _switches_on(monkeypatch, "artifact_knowledge_spaces", "better_search")
    sections, config = _vector_sections(monkeypatch)
    c, me = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid = _create(c, me, "Handbook", "Home text.")["id"]
    page = c.post(f"/api/artifacts/{aid}/pages", json={"title": "Travel", "markdown": "# Old\nOld rule."}, headers=me)
    assert page.status_code == 201, page.text
    page_id = page.json()["id"]
    assert run_index_job({"artifact_id": aid}) == {"status": "indexed"}
    assert any(s["page_id"] == page_id for s in _semantic_hits(aid, config))

    edited = c.post(
        f"/api/artifacts/{aid}/pages/{page_id}/versions",
        json={"markdown": "# New\nNew rule.", "base_version": 1},
        headers=me,
    )
    assert edited.status_code == 201, edited.text

    assert not any(s["page_id"] == page_id for s in _semantic_hits(aid, config))
    assert aid in sections.stale_ids(config.fingerprint, 10, pages=True)


def test_a_trashed_artifact_is_not_indexed_or_returned_by_semantic_search(state_backend, seeded_app_both, monkeypatch):
    _skip_unless_pg(state_backend)
    import sqlalchemy as sa

    from src.repositories import artifacts_repo

    _switches_on(monkeypatch, "better_search")
    sections, config = _vector_sections(monkeypatch)
    c, me = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid = _create(c, me, "Binned", "Home text.")["id"]
    assert run_index_job({"artifact_id": aid}) == {"status": "indexed"}
    assert _semantic_hits(aid, config)

    assert c.delete(f"/api/artifacts/{aid}", headers=me).status_code == 204

    assert _semantic_hits(aid, config) == []
    assert aid in sections.stale_ids(config.fingerprint, 10)
    assert run_index_job({"artifact_id": aid}) == {"status": "indexed"}
    with artifacts_repo().engine.connect() as conn:
        kept = conn.execute(
            sa.text("SELECT count(*) FROM artifact_search_sections WHERE artifact_id = :id AND version_number <> 0"),
            {"id": aid},
        ).scalar()
    assert kept == 0
    assert aid not in sections.stale_ids(config.fingerprint, 10)
    head = artifacts_repo().get(aid)["head_version"]
    assert (
        sections.replace(
            aid,
            version_number=head,
            fingerprint=config.fingerprint,
            generation=sections.next_generation(),
            sections=[],
            stamp="",
            current_fingerprint=lambda: config.fingerprint,
        )
        is False
    )


@pytest.fixture
def array_sections(monkeypatch):
    import sqlalchemy as sa

    from src.artifacts import links, section_vectors, semantic_search
    from src.artifacts.search_models import EmbeddingsConfig
    from src.repositories import artifact_search_sections_repo, artifacts_repo

    engine = artifacts_repo().engine
    with engine.begin() as conn:
        conn.execute(sa.text("DELETE FROM artifact_search_sections"))
        conn.execute(sa.text("ALTER TABLE artifact_search_sections ALTER COLUMN embedding TYPE real[] USING NULL"))
    section_vectors.reset()
    sections = artifact_search_sections_repo()
    assert not sections.vector_enabled()
    config = EmbeddingsConfig(url="http://127.0.0.1:9/v1/embeddings", model="m", dimensions=4, timeout_ms=300, batch=8)

    def embed(cfg, texts, **kw):
        return [[1.0, 0.0, 0.0, 0.0] if "capybara" in t else [0.0, 1.0, 0.0, 0.0] for t in texts]

    class Pending:
        elapsed_ms = None

        def result(self):
            return [1.0, 0.0, 0.0, 0.0]

        def cancel(self):
            pass

    monkeypatch.setattr(section_vectors, "signal", lambda *args: None)
    monkeypatch.setattr(links, "embeddings_config", lambda: config)
    monkeypatch.setattr(links, "embed", embed)
    monkeypatch.setattr(links, "enqueue_index", lambda artifact_id=None, **kw: None)
    monkeypatch.setattr(semantic_search, "embeddings_config", lambda: config)
    monkeypatch.setattr(semantic_search, "deadline_ms", lambda: 10000)
    monkeypatch.setattr(semantic_search, "start_query_embedding", lambda cfg, query, deadline: Pending())
    _switches_on(monkeypatch, "better_search")
    yield sections, config
    section_vectors.reset()
    with engine.begin() as conn:
        conn.execute(sa.text("DELETE FROM artifact_search_sections"))
    sections.enable_vector()


def test_a_search_starts_the_pgvector_conversion_when_nothing_is_stale(
    state_backend, seeded_app_both, array_sections, monkeypatch
):
    _skip_unless_pg(state_backend)
    import sqlalchemy as sa

    from src.artifacts import links, semantic_search
    from src.repositories import artifacts_repo
    from src.repositories.artifact_search_sections_pg import ArtifactSearchSectionsPgRepository
    from src.repositories.artifacts_pg import ArtifactsPgRepository

    sections, _ = array_sections
    with artifacts_repo().engine.connect() as conn:
        if not conn.execute(sa.text("SELECT 1 FROM pg_available_extensions WHERE name = 'vector'")).first():
            pytest.skip("pgvector is not installed on the test Postgres server")
    enqueued: list[str | None] = []
    monkeypatch.setattr(ArtifactsPgRepository, "has_stale_index", lambda self: False)
    monkeypatch.setattr(ArtifactSearchSectionsPgRepository, "stale_ids", lambda self, *a, **k: [])
    monkeypatch.setattr(links, "enqueue_index", lambda artifact_id=None, **kw: enqueued.append(artifact_id))

    semantic_search.refresh_stale_index(ArtifactsPgRepository(None))
    assert enqueued == [None]

    links.run_index_job({})
    assert sections.vector_enabled() and not sections.vector_pending()


@pytest.mark.parametrize(
    ("kind", "extension", "pending"),
    [(None, True, False), ("vector(1024)", True, False), ("real[]", False, False), ("real[]", True, True)],
)
def test_the_conversion_is_pending_only_for_an_array_column_that_can_become_a_vector(kind, extension, pending):
    from contextlib import contextmanager

    from src.repositories.artifact_search_sections_pg import ArtifactSearchSectionsPgRepository

    class Result:
        def __init__(self, value):
            self.value = value

        def scalar(self):
            return self.value

        def first(self):
            return (1,) if self.value else None

    class Conn:
        def execute(self, clause, params=None):
            return Result(extension if "pg_available_extensions" in str(clause) else kind)

    class Engine:
        @contextmanager
        def connect(self):
            yield Conn()

    assert ArtifactSearchSectionsPgRepository(Engine()).vector_pending() is pending


def test_a_next_page_and_a_repeated_search_reuse_work_but_never_access(
    state_backend, seeded_app_both, monkeypatch, model_server
):
    _skip_unless_pg(state_backend)
    import json

    from src.artifacts import semantic_search
    from src.artifacts.search_models import EmbeddingsConfig, RerankerConfig

    _switches_on(monkeypatch, "better_search", "artifact_knowledge_spaces")
    _vector_sections(monkeypatch)
    refusing: list[bool] = []
    by_title = {"One": 0.1, "Two": 0.2, "Three": 0.3}

    def answer(handler):
        if handler.documents is None:
            found = {"data": [{"index": 0, "embedding": [1.0, 0.0, 0.0, 0.0]}]}
        else:
            scores = [by_title.get(d.split("\n")[0], 0.0) for d in handler.documents]
            found = {"results": [{"index": i, "relevance_score": score} for i, score in enumerate(scores)]}
        body = json.dumps(found).encode()
        handler.send_response(503 if refusing and handler.documents is not None else 200)
        handler.send_header("Content-Type", "application/json")
        handler.send_header("Content-Length", str(len(body)))
        handler.end_headers()
        handler.wfile.write(body)

    url, seen = model_server(answer)
    monkeypatch.setenv("AGNES_LLM_BASE_URL_HOST_ALLOWLIST", "127.0.0.1")
    asked = EmbeddingsConfig(url=url, model="m", dimensions=4, timeout_ms=5000, batch=8)
    reranker = RerankerConfig(
        url=url.replace("embeddings", "rerank"), model="r", prompt_template="none", timeout_ms=5000, top_n=20
    )
    monkeypatch.setattr(semantic_search, "embeddings_config", lambda: asked)
    monkeypatch.setattr(semantic_search, "reranker_config", lambda: reranker)
    monkeypatch.setattr(semantic_search, "deadline_ms", lambda: 20000)
    c, me = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])

    def embedded():
        return sum(r["documents"] is None for r in seen)

    def passages():
        return [d for r in seen for d in r["documents"] or []]

    def publish(title):
        body = f"## Habitat\n\ncapybara habitat of {title}\n\n## Diet\n\ncapybara diet of {title}"
        aid = _create(c, me, title, body)["id"]
        assert run_index_job({"artifact_id": aid}) == {"status": "indexed"}
        return aid

    def search(offset, q="capybara", headers=me, **params):
        params = {"q": q, "limit": 1, "offset": offset, **params}
        body = c.get("/api/artifacts", params=params, headers=headers).json()
        assert body["search_mode"] == "semantic", body
        return body

    def page(offset, **kwargs):
        return [row["id"] for row in search(offset, **kwargs)["data"]]

    one, two = publish("One"), publish("Two")
    assert page(0) == [two]
    sent = len(passages())
    second = search(1)
    assert [row["id"] for row in second["data"]] == [one] and "reread" not in second["search_stats"]
    assert embedded() == 1 and len(passages()) > sent

    sent = len(passages())
    assert page(0) == [two]
    assert (embedded(), len(passages())) == (2, sent)

    page(1, view="mine")
    page(1, headers=_auth(seeded_app_both["admin_token"]))
    assert embedded() == 4

    page(0, q="capybara diet")
    semantic_search._SCORES.clear()
    refusing.append(True)
    page(0, q="capybara diet")
    refusing.clear()
    page(1, q="capybara diet")
    assert embedded() == 7

    page(0)
    three = publish("Three")
    sent = len(passages())
    assert page(0) == [three]
    titles = {d.split("\n")[0] for d in passages()[sent:]}
    assert "Three" in titles and not titles & {"One", "Two"}

    nest = "## Nest\n\ncapybara nest secret\n\n## Food\n\ncapybara food secret"
    extra = c.post(f"/api/artifacts/{one}/pages", json={"title": "Extra", "markdown": nest}, headers=me)
    assert extra.status_code == 201, extra.text
    assert run_index_job({"artifact_id": one}) == {"status": "indexed"}
    assert page(0, q="nest") == [three]
    semantic_search._SCORES.clear()
    assert c.delete(f"/api/artifacts/{one}/pages/{extra.json()['id']}", headers=me).status_code == 204
    sent = len(passages())
    assert page(2, q="nest") == [one]
    assert passages()[sent:] and not any("secret" in d for d in passages()[sent:])

    decisions = f"/api/artifacts/{one}/decisions"
    made = c.post(decisions, json={"title": "Hub", "statement": "Use the zanzibar hub", "rationale": "r"}, headers=me)
    assert made.status_code == 201 and run_index_job({"artifact_id": one}) == {"status": "indexed"}, made.text
    assert page(0, q="zanzibar") == [three]
    edited = c.patch(f"{decisions}/{made.json()['id']}", json={"statement": "Use the daily hub"}, headers=me)
    assert edited.status_code == 200 and run_index_job({"artifact_id": one}) == {"status": "indexed"}, edited.text
    semantic_search._SCORES.clear()
    sent = len(passages())
    ranked = [page(offset, q="zanzibar") for offset in (1, 2)]
    assert [one] in ranked and not any("zanzibar hub" in d for d in passages()[sent:]), ranked

    assert c.delete(f"/api/artifacts/{one}", headers=me).status_code == 204
    semantic_search._SCORES.clear()
    sent = len(passages())
    assert page(2, q="nest") == []
    assert len(passages()) == sent


def test_a_reranked_search_reports_how_many_results_the_reranker_reread(monkeypatch):
    import time

    from src.artifacts import semantic_search
    from src.artifacts.search_models import RerankerConfig

    reranker = RerankerConfig(
        url="http://127.0.0.1:9/rerank", model="m", prompt_template="none", timeout_ms=300, top_n=2
    )
    monkeypatch.setattr(semantic_search, "reranker_config", lambda: reranker)
    monkeypatch.setattr(semantic_search, "rerank", lambda cfg, query, documents, timeout: [0.1, 0.9])
    outcome = semantic_search.SearchOutcome(rows=[], total=0, mode="semantic")

    ordered = semantic_search._reranked("q", ["a", "b", "c"], {}, {}, time.monotonic() + 10, outcome)

    assert ordered == ["b", "a", "c"]
    assert outcome.stats["reread"] == 2


def test_a_sweep_with_nothing_to_index_runs_template_detection_and_survives_its_failure(
    state_backend, seeded_app_both, array_sections, monkeypatch
):
    _skip_unless_pg(state_backend)
    from src.artifacts import links, templates

    calls: list[object] = []
    monkeypatch.setattr(links, "_templates_seen", {})
    monkeypatch.setattr(templates, "detect", lambda config: calls.append(config) or {"status": "skipped"})
    assert links.run_index_job({})["status"] == "swept"
    assert len(calls) == 1

    def fail(config):
        calls.append(config)
        raise RuntimeError("detection failed")

    monkeypatch.setattr(templates, "detect", fail)
    assert links.run_index_job({})["status"] == "swept"
    assert len(calls) == 2


def test_without_pgvector_sections_are_stored_as_arrays_and_ranked(
    state_backend, seeded_app_both, array_sections, monkeypatch
):
    _skip_unless_pg(state_backend)
    import sqlalchemy as sa

    from src.artifacts import section_vectors, semantic_search
    from src.repositories import artifacts_repo

    sections, config = array_sections

    c, me = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    near = _create(c, me, "Wetlands", "The capybara habitat report.")["id"]
    far = _create(c, me, "Budget", "Quarterly numbers.")["id"]
    assert run_index_job({"artifact_id": near}) == {"status": "indexed"}
    assert run_index_job({"artifact_id": far}) == {"status": "indexed"}
    with artifacts_repo().engine.connect() as conn:
        kind = conn.execute(
            sa.text(
                "SELECT format_type(atttypid, atttypmod) FROM pg_attribute "
                "WHERE attrelid = 'artifact_search_sections'::regclass AND attname = 'embedding'"
            )
        ).scalar()
        stored = conn.execute(
            sa.text("SELECT count(*) FROM artifact_search_sections WHERE cardinality(embedding) = 4")
        ).scalar()
    assert kind == "real[]" and stored >= 2
    section_vectors.load(sections, config.fingerprint, config.dimensions)

    body = c.get("/api/artifacts", params={"q": "zzqx", "sort": "relevance"}, headers=me).json()
    assert body["search_mode"] == "semantic"
    assert [r["id"] for r in body["data"]][:2] == [near, far]
    assert body["data"][0]["best_section"]["heading"] is not None
    stats = body["search_stats"]
    assert stats["dimensions"] == 4 and stats["candidates"] >= 2
    assert "vectors_compared" not in stats and "compare_ms" not in stats
    assert "reread" not in stats

    monkeypatch.setattr(semantic_search, "MIN_REPORTED_VECTORS", 1)
    stats = c.get("/api/artifacts", params={"q": "zzqx", "sort": "relevance"}, headers=me).json()["search_stats"]
    assert stats["vectors_compared"] >= 2 and stats["compare_ms"] >= 0


def test_memory_search_still_obeys_the_access_filter(state_backend, seeded_app_both, array_sections):
    _skip_unless_pg(state_backend)
    from src.artifacts import section_vectors

    sections, config = array_sections
    c, me = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    other = _auth(_other_user(state_backend))
    secret = _create(c, me, "Private", "The capybara salary list.")["id"]
    shared = _create(c, me, "Shared", "The capybara roadmap.", instance_audience="everyone")["id"]
    assert run_index_job({"artifact_id": secret}) == {"status": "indexed"}
    assert run_index_job({"artifact_id": shared}) == {"status": "indexed"}
    section_vectors.load(sections, config.fingerprint, config.dimensions)

    body = c.get("/api/artifacts", params={"q": "zzqx", "sort": "relevance"}, headers=other).json()
    assert body["search_mode"] == "semantic"
    assert [r["id"] for r in body["data"]] == [shared]


def _sections_of_a_gone_page(artifact_id: str, count: int) -> None:
    import sqlalchemy as sa

    from src.repositories import artifacts_repo

    with artifacts_repo().engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO artifact_search_sections (artifact_id, page_id, page_version, ordinal, version_number, "
                "heading_path, text, embedding, model_fingerprint, index_stamp, generation) "
                "SELECT artifact_id, 'gone-page', 1, n, version_number, 'Gone', 'Gone text.', "
                "CAST(ARRAY[1, 0, 0, 0] AS real[]), model_fingerprint, index_stamp, generation "
                "FROM artifact_search_sections CROSS JOIN generate_series(1, :count) AS n "
                "WHERE artifact_id = :id AND page_id = '' AND ordinal = 0"
            ),
            {"id": artifact_id, "count": count},
        )


def test_memory_search_keeps_an_artifact_whose_best_sections_are_invalid(
    state_backend, seeded_app_both, array_sections, monkeypatch
):
    _skip_unless_pg(state_backend)
    from src.artifacts import section_vectors

    sections, config = array_sections
    _switches_on(monkeypatch, "better_search", "artifact_knowledge_spaces")
    c, me = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    budget = _create(c, me, "Budget", "Quarterly numbers.")["id"]
    assert run_index_job({"artifact_id": budget}) == {"status": "indexed"}
    _sections_of_a_gone_page(budget, 6)
    section_vectors.load(sections, config.fingerprint, config.dimensions)

    body = c.get("/api/artifacts", params={"q": "zzqx", "sort": "relevance"}, headers=me).json()

    assert body["search_mode"] == "semantic"
    assert [r["id"] for r in body["data"]] == [budget]
    assert body["data"][0]["best_section"]["page_id"] is None


def test_an_unreadable_artifact_does_not_force_the_full_candidate_query(
    state_backend, seeded_app_both, array_sections, monkeypatch
):
    _skip_unless_pg(state_backend)
    from src.artifacts import section_vectors

    sections, config = array_sections
    _switches_on(monkeypatch, "better_search", "artifact_knowledge_spaces")
    c, me = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    other = _auth(_other_user(state_backend))
    secret = _create(c, me, "Private", "The capybara salary list.")["id"]
    shared = _create(c, me, "Shared", "The capybara roadmap.", instance_audience="everyone")["id"]
    assert run_index_job({"artifact_id": secret}) == {"status": "indexed"}
    assert run_index_job({"artifact_id": shared}) == {"status": "indexed"}
    _sections_of_a_gone_page(secret, 6)
    section_vectors.load(sections, config.fingerprint, config.dimensions)
    fulls: list[bool] = []
    select = section_vectors.Scorer._select

    def spy(self, pool, extra, home_only=False, full=False, *args):
        fulls.append(full)
        return select(self, pool, extra, home_only, full, *args)

    monkeypatch.setattr(section_vectors.Scorer, "_select", spy)

    body = c.get("/api/artifacts", params={"q": "zzqx", "sort": "relevance"}, headers=other).json()

    assert [r["id"] for r in body["data"]] == [shared]
    assert fulls == [False]


def test_a_section_cut_keeps_ties_and_names_the_truncated_artifacts():
    import numpy as np

    from src.artifacts.section_vectors import Snapshot

    sims = [0.9, 0.8, 0.7, 0.6, 0.6, 0.1, 0.5]
    matrix = np.array([[x, (1 - x * x) ** 0.5] for x in sims], dtype=np.float32)
    ids = np.array(["a"] * 6 + ["b"], dtype=object)
    snapshot = Snapshot(
        key=("test",),
        ids=ids,
        pages=np.array(["", "", "p", "p", "p", "p", ""], dtype=object),
        ordinals=np.arange(7),
        versions=np.ones(7, dtype=np.int64),
        section_generations=np.ones(7, dtype=np.int64),
        names=np.array(["a", "b"], dtype=object),
        codes=np.array([0] * 6 + [1], dtype=np.int64),
        matrix=matrix,
    )
    scorer = snapshot.scorer([1.0, 0.0])

    cut = scorer.sections_for([])(10)
    assert cut["v_artifact"].count("a") == 5 and cut["v_artifact"].count("b") == 1
    assert cut["v_truncated"] == ["a"]
    assert sorted(cut["v_ordinal"]) == [0, 1, 2, 3, 4, 6]

    whole = scorer.sections_for([])(10, True)
    assert len(whole["v_artifact"]) == 7 and whole["v_truncated"] == []

    home = scorer.sections_for([], home_only=True)(10)
    assert sorted(home["v_ordinal"]) == [0, 1, 6] and home["v_truncated"] == []


def test_the_stale_index_check_runs_after_the_response_and_at_most_once_a_minute(
    state_backend, seeded_app_both, array_sections, monkeypatch
):
    _skip_unless_pg(state_backend)
    from src.artifacts import links, semantic_search
    from src.repositories.artifact_search_sections_pg import ArtifactSearchSectionsPgRepository
    from src.repositories.artifacts_pg import ArtifactsPgRepository

    checks: list[str] = []
    enqueued: list[str | None] = []
    monkeypatch.setattr(semantic_search, "_next_index_check", 0.0)
    monkeypatch.setattr(ArtifactsPgRepository, "has_stale_index", lambda self: False)
    monkeypatch.setattr(
        ArtifactSearchSectionsPgRepository, "stale_ids", lambda self, *a, **k: checks.append("checked") or ["stale"]
    )
    monkeypatch.setattr(links, "enqueue_index", lambda artifact_id=None, **kw: enqueued.append(artifact_id))
    c, me = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])

    for _ in range(3):
        assert c.get("/api/artifacts", params={"q": "zzqx", "sort": "relevance"}, headers=me).status_code == 200

    assert checks == ["checked"] and enqueued == [None]


def test_a_failed_stale_index_check_is_retried_by_the_next_search(state_backend, seeded_app_both, monkeypatch):
    _skip_unless_pg(state_backend)
    from src.artifacts import semantic_search
    from src.repositories.artifacts_pg import ArtifactsPgRepository

    calls: list[int] = []

    def fail(self):
        calls.append(1)
        raise RuntimeError("connection lost")

    monkeypatch.setattr(semantic_search, "_next_index_check", 0.0)
    monkeypatch.setattr(ArtifactsPgRepository, "has_stale_index", fail)

    assert semantic_search._index_check_due() is True
    semantic_search.refresh_stale_index(ArtifactsPgRepository(None))

    assert calls == [1] and semantic_search._index_check_due() is True


def test_the_vector_cache_follows_a_reindexed_and_a_deleted_artifact(state_backend, seeded_app_both, array_sections):
    _skip_unless_pg(state_backend)
    from src.artifacts import section_vectors
    from src.repositories import artifacts_repo
    from src.repositories.artifact_search_sections_pg import SectionRow

    sections, config = array_sections
    c, me = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    one = _create(c, me, "One", "The capybara note.")["id"]
    two = _create(c, me, "Two", "Quarterly numbers.")["id"]
    assert run_index_job({"artifact_id": one}) == {"status": "indexed"}
    assert run_index_job({"artifact_id": two}) == {"status": "indexed"}

    def best(snapshot, artifact_id):
        found = snapshot.scorer([0.0, 0.0, 1.0, 0.0]).sections_for([artifact_id])(100)
        return [s for a, s in zip(found["v_artifact"], found["v_sim"]) if a == artifact_id]

    def refreshed():
        return section_vectors.load(sections, config.fingerprint, config.dimensions)

    snapshot = refreshed()
    assert {one, two} <= set(snapshot.generations)
    assert max(best(snapshot, one)) == pytest.approx(0.0)

    head = artifacts_repo().get(one)["head_version"]
    assert sections.replace(
        one,
        version_number=head,
        fingerprint=config.fingerprint,
        generation=sections.next_generation(),
        sections=[SectionRow(page_id="", ordinal=0, heading_path="", text="x", embedding=[0.0, 0.0, 5.0, 0.0])],
        stamp="",
        current_fingerprint=lambda: config.fingerprint,
    )
    snapshot = refreshed()
    assert best(snapshot, one) == [pytest.approx(1.0)]

    assert sections.delete(two, generation=sections.next_generation())
    snapshot = refreshed()
    assert best(snapshot, two) == []


def _memory_hits(user_id: str, sections, config, **kw) -> list[dict]:
    from src.artifacts import section_vectors
    from src.repositories import artifacts_repo

    snapshot = section_vectors.load(sections, config.fingerprint, config.dimensions)
    scorer = snapshot.scorer([1.0, 0.0, 0.0, 0.0])
    memory = kw.pop("memory", None) or scorer.sections_for([])
    return artifacts_repo().semantic_candidates(
        user_id,
        query_vector="",
        fingerprint=config.fingerprint,
        memory=memory,
        include_pages=True,
        **kw,
        include_everyone=True,
    )


def test_inaccessible_high_scores_do_not_starve_an_accessible_result(state_backend, seeded_app_both, array_sections):
    _skip_unless_pg(state_backend)
    sections, config = array_sections
    c, me = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    _other_user(state_backend)
    for n in range(3):
        aid = _create(c, me, f"Private {n}", "The capybara salary list.")["id"]
        assert run_index_job({"artifact_id": aid}) == {"status": "indexed"}
    shared = _create(c, me, "Shared", "Quarterly numbers.", instance_audience="everyone")["id"]
    assert run_index_job({"artifact_id": shared}) == {"status": "indexed"}
    found = _memory_hits("other1", sections, config, limit=1, ann_sections=1)
    assert [e["id"] for e in found] == [shared]


def test_a_stale_generation_never_gets_a_similarity(state_backend, seeded_app_both, array_sections):
    _skip_unless_pg(state_backend)
    from src.repositories import artifacts_repo

    sections, config = array_sections
    c, me = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid = _create(c, me, "Wetlands", "The capybara habitat report.")["id"]
    assert run_index_job({"artifact_id": aid}) == {"status": "indexed"}
    owner = artifacts_repo().get(aid)["owner_user_id"]
    assert [e["id"] for e in _memory_hits(owner, sections, config)] == [aid]

    def stale(pool, full=False):
        out = _memory_scorer_sections(sections, config, pool)
        out["v_generation"] = [g - 1 for g in out["v_generation"]]
        return out

    assert _memory_hits(owner, sections, config, memory=stale) == []


def _memory_scorer_sections(sections, config, pool):
    from src.artifacts import section_vectors

    snapshot = section_vectors.load(sections, config.fingerprint, config.dimensions)
    return snapshot.scorer([1.0, 0.0, 0.0, 0.0]).sections_for([])(pool)


def test_a_lowered_ceiling_evicts_a_warm_cache_and_a_cold_cache_degrades(
    state_backend, seeded_app_both, array_sections, monkeypatch
):
    _skip_unless_pg(state_backend)
    from src.artifacts import section_vectors

    sections, config = array_sections
    c, me = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid = _create(c, me, "Wetlands", "The capybara habitat report.")["id"]
    assert run_index_job({"artifact_id": aid}) == {"status": "indexed"}

    cold = c.get("/api/artifacts", params={"q": "capybara"}, headers=me).json()
    assert cold["search_mode"] == "degraded" and [r["id"] for r in cold["data"]] == [aid]

    section_vectors.load(sections, config.fingerprint, config.dimensions)
    assert c.get("/api/artifacts", params={"q": "capybara"}, headers=me).json()["search_mode"] == "semantic"

    monkeypatch.setattr(section_vectors, "memory_max_sections", lambda: 0)
    assert c.get("/api/artifacts", params={"q": "capybara"}, headers=me).json()["search_mode"] == "degraded"
    assert section_vectors._SNAPSHOT is None


def test_the_pool_widens_past_a_stale_high_score_to_a_better_artifact(state_backend, seeded_app_both, array_sections):
    _skip_unless_pg(state_backend)
    import sqlalchemy as sa

    from src.repositories import artifacts_repo

    sections, config = array_sections
    c, me = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    stale = _create(c, me, "Stale", "The capybara old text.")["id"]
    better = _create(c, me, "Better", "The capybara new text.")["id"]
    assert run_index_job({"artifact_id": stale}) == {"status": "indexed"}
    assert run_index_job({"artifact_id": better}) == {"status": "indexed"}
    with artifacts_repo().engine.begin() as conn:
        conn.execute(
            sa.text(
                "UPDATE artifact_search_sections SET embedding = CAST('{0.6,0.8,0,0}' AS real[]) WHERE artifact_id = :id"
            ),
            {"id": better},
        )
        conn.execute(
            sa.text("UPDATE artifact_search_sections SET version_number = 99 WHERE artifact_id = :id"), {"id": stale}
        )
    owner = artifacts_repo().get(better)["owner_user_id"]
    found = _memory_hits(owner, sections, config, limit=1, ann_sections=1)
    assert [e["id"] for e in found] == [better]


def test_a_reset_during_a_load_prevents_its_publication(monkeypatch):
    from src.artifacts import section_vectors

    class Sections:
        def cache_key(self):
            return "k"

        def generations(self, timeout_ms=0):
            return {"a": 1}

        def count(self, fingerprint, dimensions, artifact_ids=None, timeout_ms=0):
            return 1

        def vectors(self, ids, fingerprint, dimensions, timeout_ms=0):
            section_vectors.reset()
            yield [("a", "", 0, 1, 1, [1.0, 0.0, 0.0, 0.0])]

    section_vectors.reset()
    section_vectors.load(Sections(), "f", 4)
    assert section_vectors._SNAPSHOT is None

    epoch = section_vectors._EPOCH
    section_vectors.reset()
    section_vectors.load(Sections(), "f", 4, epoch)
    assert section_vectors._SNAPSHOT is None
    assert section_vectors._EPOCH == epoch + 1


WINDOW_ROWS = (
    "SELECT page_id, ordinal, page_version, version_number, heading_path, text, origin, section_id, "
    "section_sha256, parser_version, generation, index_stamp FROM artifact_search_sections "
    "WHERE artifact_id = :id ORDER BY page_id <> '', page_id, ordinal"
)
SECTIONED = "# Plan\nPlan text.\n## Decisions\nAuthored decision text.\n### Only a heading\n#### Risks\nRisk text.\n"


def _features(monkeypatch, **features: bool) -> None:
    import copy

    from app import instance_config

    config = copy.deepcopy(instance_config.load_instance_config())
    config["features"] = {**(config.get("features") or {}), **features}
    monkeypatch.setattr(instance_config, "_instance_config", config)


def _window_rows(artifact_id: str) -> list[dict]:
    import sqlalchemy as sa

    from src.repositories import artifacts_repo

    with artifacts_repo().engine.connect() as conn:
        return [dict(r) for r in conn.execute(sa.text(WINDOW_ROWS), {"id": artifact_id}).mappings()]


def _stored_map(artifact_id: str, page_id: str | None, revision: int) -> dict:
    from src.artifacts.pages import home_page_id
    from src.artifacts.section_edit import lookup_maps

    key = (page_id or home_page_id(artifact_id), revision)
    return lookup_maps([key])[key]


def _sections_of(found: list[dict], artifact_id: str) -> list[dict]:
    return next(entry["sections"] for entry in found if entry["id"] == artifact_id)


def _assert_addressed(rows: list[dict], stored: dict) -> None:
    from src.artifacts.sections import PARSER_VERSION

    by_id = {entry["id"]: entry for entry in stored["sections"]}
    for row in rows:
        assert row["origin"] == "section"
        assert by_id[row["section_id"]]["sha256"] == row["section_sha256"]
        assert row["parser_version"] == PARSER_VERSION


def _sectioned(c, tok) -> str:
    made = c.post("/api/artifacts", json={"markdown": SECTIONED, "title": "Launch"}, headers=tok)
    assert made.status_code == 201, made.text
    return made.json()["id"]


def test_home_windows_follow_the_map_then_the_decisions_and_the_pgvector_path_carries_the_address(
    state_backend, seeded_app_both, monkeypatch
):
    _skip_unless_pg(state_backend)
    from src.repositories import artifacts_repo

    _features(monkeypatch, better_search=True)
    _, config = _vector_sections(monkeypatch)
    c, me = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid = _sectioned(c, me)
    decided = c.post(
        f"/api/artifacts/{aid}/decisions",
        json={"title": "Hub", "statement": "Use the hub", "rationale": "x"},
        headers=me,
    )
    assert decided.status_code == 201, decided.text

    assert run_index_job({"artifact_id": aid}) == {"status": "indexed"}

    rows = _window_rows(aid)
    assert [(r["heading_path"], r["origin"]) for r in rows] == [
        ("Plan", "section"),
        ("Plan > Decisions", "section"),
        ("Plan > Decisions > Only a heading > Risks", "section"),
        ("Decisions", "decisions"),
    ]
    assert [r["ordinal"] for r in rows] == [0, 1, 2, 3]
    assert all(r["page_version"] == 1 == r["version_number"] for r in rows)
    _assert_addressed(rows[:3], _stored_map(aid, None, 1))
    assert rows[3]["section_id"] is None and rows[3]["section_sha256"] is None

    owner = artifacts_repo().get(aid)["owner_user_id"]
    assert [s["section_id"] for s in _semantic_hits(aid, config)] == [r["section_id"] for r in rows[:2]]
    eight = [
        s
        for entry in artifacts_repo().semantic_candidates(
            owner,
            query_vector="[1,0,0,0]",
            fingerprint=config.fingerprint,
            dimensions=4,
            include_pages=True,
            include_everyone=True,
            windows=8,
        )
        if entry["id"] == aid
        for s in entry["sections"]
    ]
    assert [(s["section_id"], s["section_sha256"], s["origin"], s["page_version"]) for s in eight] == [
        (r["section_id"], r["section_sha256"], r["origin"], r["page_version"]) for r in rows
    ]
    assert all(s["parser_version"] == rows[0]["parser_version"] for s in eight[:3])


def test_semantic_candidates_score_only_the_sections_the_index_returned(state_backend, seeded_app_both, monkeypatch):
    _skip_unless_pg(state_backend)
    from src.repositories import artifacts_repo

    _switches_on(monkeypatch, "better_search")
    sections, config = _vector_sections(monkeypatch)
    c, me = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid = _sectioned(c, me)
    assert run_index_job({"artifact_id": aid}) == {"status": "indexed"}
    assert sections.ensure_vector_index(config.dimensions)

    found = artifacts_repo().semantic_candidates(
        artifacts_repo().get(aid)["owner_user_id"],
        query_vector="[1,0,0,0]",
        fingerprint=config.fingerprint,
        dimensions=config.dimensions,
        include_pages=True,
        include_everyone=True,
        include_ids=[aid],
        windows=8,
        limit=1,
        ann_sections=1,
    )

    assert [(entry["id"], len(entry["sections"])) for entry in found] == [(aid, 1)]


def test_the_memory_path_returns_up_to_eight_addressed_windows(state_backend, seeded_app_both, array_sections):
    _skip_unless_pg(state_backend)
    from src.artifacts import section_vectors
    from src.repositories import artifacts_repo

    sections, config = array_sections
    c, me = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid = _sectioned(c, me)
    assert run_index_job({"artifact_id": aid}) == {"status": "indexed"}
    rows = _window_rows(aid)
    owner = artifacts_repo().get(aid)["owner_user_id"]

    snapshot = section_vectors.load(sections, config.fingerprint, config.dimensions)
    scorer = snapshot.scorer([1.0, 0.0, 0.0, 0.0])
    two = _memory_hits(owner, sections, config)
    eight = _memory_hits(owner, sections, config, memory=scorer.sections_for([], per_artifact=8), windows=8)

    assert [s["section_id"] for s in _sections_of(two, aid)] == [r["section_id"] for r in rows[:2]]
    found = _sections_of(eight, aid)
    assert len(found) == 3
    assert [(s["section_id"], s["section_sha256"], s["origin"], s["page_version"]) for s in found] == [
        (r["section_id"], r["section_sha256"], r["origin"], r["page_version"]) for r in rows
    ]


def test_a_page_is_mapped_from_its_whole_source_and_the_text_budget_only_limits_its_windows(
    state_backend, seeded_app_both, monkeypatch
):
    _skip_unless_pg(state_backend)
    from src.artifacts import links

    _features(monkeypatch, better_search=True, artifact_knowledge_spaces=True)
    _vector_sections(monkeypatch)
    monkeypatch.setattr(links, "MAX_PAGE_TEXT_CHARS", 300)
    c, me = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid = _create(c, me, "Handbook", "Home text.")["id"]
    long_body = "a" * 1500
    page = c.post(
        f"/api/artifacts/{aid}/pages",
        json={
            "title": "Travel",
            "markdown": f"# Booking\n{long_body}\n# Refunds\nAsk finance.\n",
            "summary": "How to book trips.",
            "keywords": ["travel"],
        },
        headers=me,
    )
    assert page.status_code == 201, page.text
    page_id = page.json()["id"]

    assert run_index_job({"artifact_id": aid}) == {"status": "indexed"}

    windows = [r for r in _window_rows(aid) if r["page_id"] == page_id]
    assert [(r["origin"], r["heading_path"]) for r in windows] == [("page_description", ""), ("section", "Booking")]
    assert windows[0]["text"] == "Handbook > Travel\n\nHow to book trips. travel"
    assert windows[0]["section_id"] is None
    assert windows[1]["text"] == f"Handbook > Travel > Booking\n\n{long_body}"
    stored = _stored_map(aid, page_id, 1)
    _assert_addressed(windows[1:], stored)
    assert [e["plain"] for e in stored["sections"]] == ["Booking", "Refunds"]
    assert all(r["page_version"] == 1 for r in windows)


def test_a_failed_or_interrupted_index_run_keeps_the_previous_windows_and_the_next_run_completes(
    state_backend, seeded_app_both, pg_engine, monkeypatch
):
    _skip_unless_pg(state_backend)
    import sqlalchemy as sa

    from src.artifacts import links
    from src.artifacts.search_models import SearchModelError
    from src.repositories.artifact_search_sections_pg import ArtifactSearchSectionsPgRepository

    _features(monkeypatch, better_search=True)
    sections, config = _vector_sections(monkeypatch)
    c, me = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid = _sectioned(c, me)
    assert run_index_job({"artifact_id": aid}) == {"status": "indexed"}
    before = _window_rows(aid)

    def down(*args, **kwargs):
        raise SearchModelError("down")

    working = links.embed
    monkeypatch.setattr(links, "embed", down)
    with pg_engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE artifact_search_sections SET embedding = NULL WHERE artifact_id = :id"), {"id": aid}
        )
    assert run_index_job({"artifact_id": aid}) == {"status": "indexed"}
    failed = _window_rows(aid)
    assert [(r["section_id"], r["text"]) for r in failed] == [(r["section_id"], r["text"]) for r in before]
    assert failed[0]["generation"] > before[0]["generation"]
    assert aid in sections.stale_ids(config.fingerprint, 10)

    monkeypatch.setattr(links, "embed", working)
    real_replace = ArtifactSearchSectionsPgRepository.replace

    def interrupted(self, *args, **kwargs):
        raise RuntimeError("worker stopped")

    monkeypatch.setattr(ArtifactSearchSectionsPgRepository, "replace", interrupted)
    with pg_engine.begin() as conn:
        conn.execute(sa.text("DELETE FROM artifact_revision_outlines WHERE artifact_id = :id"), {"id": aid})
    with pytest.raises(RuntimeError):
        links.index_artifact(_svc(), aid)
    interrupted_rows = _window_rows(aid)
    assert [(r["section_id"], r["text"]) for r in interrupted_rows] == [(r["section_id"], r["text"]) for r in before]
    assert interrupted_rows[0]["generation"] > failed[0]["generation"]
    assert aid in sections.stale_ids(config.fingerprint, 10)
    assert _stored_map(aid, None, 1)["status"] == "ok"

    monkeypatch.setattr(ArtifactSearchSectionsPgRepository, "replace", real_replace)
    assert run_index_job({"artifact_id": aid}) == {"status": "indexed"}
    after = _window_rows(aid)
    assert [r["section_id"] for r in after] == [r["section_id"] for r in before]
    assert after[0]["generation"] > before[0]["generation"]
    assert aid not in sections.stale_ids(config.fingerprint, 10)


def _svc():
    from src.artifacts.service import service

    return service()


def test_an_older_generation_a_lower_format_or_a_switched_off_search_never_replaces_the_windows(
    state_backend, seeded_app_both, monkeypatch
):
    _skip_unless_pg(state_backend)
    import sqlalchemy as sa

    from src.artifacts import links
    from src.repositories import artifacts_repo
    from src.repositories.artifact_search_sections_pg import INDEX_FORMAT

    _features(monkeypatch, better_search=True)
    switch_checked = links.semantic_indexing
    sections, config = _vector_sections(monkeypatch)
    c, me = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid = _create(c, me, "Formats", "Home text.")["id"]
    older = sections.next_generation()
    assert run_index_job({"artifact_id": aid}) == {"status": "indexed"}
    indexed = [r["generation"] for r in _window_rows(aid)]

    def write(generation: int) -> bool:
        return sections.replace(
            aid,
            version_number=1,
            fingerprint=config.fingerprint,
            generation=generation,
            sections=[],
            stamp=f"{INDEX_FORMAT}:x",
            current_fingerprint=lambda: config.fingerprint,
        )

    def set_stamp(stamp: str) -> None:
        with artifacts_repo().engine.begin() as conn:
            conn.execute(
                sa.text("UPDATE artifact_search_sections SET index_stamp = :stamp WHERE artifact_id = :id"),
                {"id": aid, "stamp": stamp},
            )

    assert write(older) is False
    set_stamp(f"{INDEX_FORMAT + 1}:newer")
    assert write(sections.next_generation()) is False
    assert [r["generation"] for r in _window_rows(aid)] == indexed

    set_stamp("")
    working = links.embed

    def switched_off_while_embedding(cfg, texts, **kw):
        _features(monkeypatch, better_search=False)
        monkeypatch.setattr(links, "semantic_indexing", switch_checked)
        return working(cfg, texts, **kw)

    monkeypatch.setattr(links, "embed", switched_off_while_embedding)
    with artifacts_repo().engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE artifact_search_sections SET embedding = NULL WHERE artifact_id = :id"), {"id": aid}
        )
    links.index_artifact(_svc(), aid)
    assert [r["generation"] for r in _window_rows(aid)] == indexed


def test_a_queued_reindex_turns_a_stale_no_source_map_of_an_html_companion_into_addressed_windows(
    state_backend, seeded_app_both, pg_engine, monkeypatch
):
    _skip_unless_pg(state_backend)
    import sqlalchemy as sa

    from src.artifacts.pages import home_page_id

    _features(monkeypatch, better_search=True, artifact_knowledge_spaces=True)
    _vector_sections(monkeypatch)
    c, me = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    made = c.post(
        "/api/artifacts",
        json={"html": "<h1>Alpha</h1><p>one</p>", "markdown_source": "# Alpha\none\n## Child\nkid\n", "title": "Doc"},
        headers=me,
    )
    assert made.status_code == 201, made.text
    aid = made.json()["id"]
    with pg_engine.begin() as conn:
        conn.execute(
            sa.text(
                "UPDATE artifact_revision_outlines SET parser_version = 1, status = 'no_source', section_count = 0, "
                "sections = '[]'::jsonb, source_kind = NULL, parser_settings = NULL WHERE page_id = :p"
            ),
            {"p": home_page_id(aid)},
        )

    assert run_index_job({"artifact_id": aid}) == {"status": "indexed"}

    rows = _window_rows(aid)
    assert [r["heading_path"] for r in rows] == ["Alpha", "Alpha > Child"]
    stored = _stored_map(aid, None, 1)
    assert (stored["status"], stored["source_kind"]) == ("ok", "html_companion")
    _assert_addressed(rows, stored)


def test_a_failed_run_fences_off_an_older_run_that_finishes_later(state_backend, seeded_app_both, monkeypatch):
    _skip_unless_pg(state_backend)
    from src.repositories.artifact_search_sections_pg import INDEX_FORMAT

    _features(monkeypatch, better_search=True)
    sections, config = _vector_sections(monkeypatch)
    c, me = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid = _sectioned(c, me)
    never = _create(c, me, "Never indexed", "Home text.")["id"]
    assert run_index_job({"artifact_id": aid}) == {"status": "indexed"}
    before = _window_rows(aid)
    run_a = sections.next_generation()
    run_b = sections.next_generation()

    def finish(artifact_id: str, generation: int) -> bool:
        return sections.replace(
            artifact_id,
            version_number=1,
            fingerprint=config.fingerprint,
            generation=generation,
            sections=[],
            stamp=f"{INDEX_FORMAT}:fresh",
            current_fingerprint=lambda: config.fingerprint,
        )

    assert sections.mark_stale(aid, generation=run_b) is True
    assert finish(aid, run_a) is False
    kept = _window_rows(aid)
    assert [(r["section_id"], r["text"]) for r in kept] == [(r["section_id"], r["text"]) for r in before]
    assert kept[0]["generation"] == run_b
    assert aid in sections.stale_ids(config.fingerprint, 10)

    assert sections.mark_stale(never, generation=run_b) is True
    assert finish(never, run_a) is False
    assert never in sections.stale_ids(config.fingerprint, 10)
    assert sections.mark_stale("no-such-artifact", generation=run_b) is False


def test_a_transient_map_failure_keeps_the_windows_and_is_retried(state_backend, seeded_app_both, monkeypatch):
    _skip_unless_pg(state_backend)
    import sqlalchemy as sa

    from src.artifacts import links
    from src.repositories.artifact_revision_outlines_pg import ArtifactRevisionOutlinesPgRepository

    _features(monkeypatch, better_search=True)
    sections, config = _vector_sections(monkeypatch)
    c, me = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid = _sectioned(c, me)
    assert run_index_job({"artifact_id": aid}) == {"status": "indexed"}
    before = _window_rows(aid)
    real_get = ArtifactRevisionOutlinesPgRepository.get
    calls: list[int] = []

    def flaky(self, *args, **kwargs):
        calls.append(1)
        if len(calls) == 1:
            raise sa.exc.OperationalError("SELECT", {}, Exception("connection reset"))
        return real_get(self, *args, **kwargs)

    monkeypatch.setattr(ArtifactRevisionOutlinesPgRepository, "get", flaky)
    with pytest.raises(sa.exc.OperationalError):
        links.index_artifact(_svc(), aid, strict_sections=True)

    kept = _window_rows(aid)
    assert [(r["section_id"], r["text"], r["origin"]) for r in kept] == [
        (r["section_id"], r["text"], r["origin"]) for r in before
    ]
    assert kept[0]["generation"] > before[0]["generation"]
    assert aid in sections.stale_ids(config.fingerprint, 10)

    assert run_index_job({"artifact_id": aid}) == {"status": "indexed"}
    after = _window_rows(aid)
    assert [(r["section_id"], r["origin"]) for r in after] == [(r["section_id"], r["origin"]) for r in before]
    assert aid not in sections.stale_ids(config.fingerprint, 10)


def test_a_page_whose_source_object_is_gone_is_left_out_and_the_other_pages_are_indexed(
    state_backend, seeded_app_both, monkeypatch
):
    _skip_unless_pg(state_backend)
    from src.repositories import artifact_pages_repo

    _features(monkeypatch, better_search=True, artifact_knowledge_spaces=True)
    sections, config = _vector_sections(monkeypatch)
    c, me = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid = _create(c, me, "Handbook", "Home text.")["id"]
    made = [
        c.post(f"/api/artifacts/{aid}/pages", json={"title": name, "markdown": f"# {name}\n{name} text."}, headers=me)
        for name in ("Lost", "Kept")
    ]
    assert all(r.status_code == 201 for r in made), [r.text for r in made]
    lost, kept = (r.json()["id"] for r in made)
    _svc().store.delete_object(artifact_pages_repo().version(lost, 1)["source_key"])

    assert run_index_job({"artifact_id": aid}) == {"status": "indexed"}

    pages = {r["page_id"] for r in _window_rows(aid)}
    assert kept in pages and lost not in pages
    assert aid not in sections.stale_ids(config.fingerprint, 10, pages=True)


def test_a_failed_run_drops_decision_windows_it_could_not_confirm(state_backend, seeded_app_both, monkeypatch):
    _skip_unless_pg(state_backend)
    from src.artifacts import links
    from src.artifacts.search_models import SearchModelError

    _features(monkeypatch, better_search=True)
    _vector_sections(monkeypatch)
    c, me = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid = _sectioned(c, me)
    decided = c.post(
        f"/api/artifacts/{aid}/decisions",
        json={"title": "Hub", "statement": "Use the hub", "rationale": "x"},
        headers=me,
    )
    assert decided.status_code == 201, decided.text
    assert run_index_job({"artifact_id": aid}) == {"status": "indexed"}
    before = _window_rows(aid)
    assert "decisions" in {r["origin"] for r in before}
    gone = c.delete(f"/api/artifacts/{aid}/decisions/{decided.json()['id']}", headers=me)
    assert gone.status_code == 204, gone.text

    def down(*args, **kwargs):
        raise SearchModelError("down")

    monkeypatch.setattr(links, "embed", down)
    assert run_index_job({"artifact_id": aid}) == {"status": "indexed"}

    kept = _window_rows(aid)
    assert [(r["section_id"], r["text"]) for r in kept] == [
        (r["section_id"], r["text"]) for r in before if r["origin"] != "decisions"
    ]


def test_a_failure_before_the_windows_are_built_still_fences_off_an_older_run(
    state_backend, seeded_app_both, monkeypatch
):
    _skip_unless_pg(state_backend)
    import sqlalchemy as sa

    from src.artifacts import links
    from src.repositories.artifact_search_sections_pg import INDEX_FORMAT

    _features(monkeypatch, better_search=True)
    sections, config = _vector_sections(monkeypatch)
    c, me = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid = _sectioned(c, me)
    assert run_index_job({"artifact_id": aid}) == {"status": "indexed"}
    before = _window_rows(aid)
    older = sections.next_generation()

    def broken(artifact_id):
        raise sa.exc.OperationalError("SELECT", {}, Exception("connection reset"))

    monkeypatch.setattr(links, "_live_pages", broken)
    with pytest.raises(sa.exc.OperationalError):
        links.index_artifact(_svc(), aid)

    fenced = _window_rows(aid)
    assert fenced[0]["generation"] > before[0]["generation"]
    assert aid in sections.stale_ids(config.fingerprint, 10)
    assert (
        sections.replace(
            aid,
            version_number=1,
            fingerprint=config.fingerprint,
            generation=older,
            sections=[],
            stamp=f"{INDEX_FORMAT}:fresh",
            current_fingerprint=lambda: config.fingerprint,
        )
        is False
    )


def test_a_fence_keeps_the_format_of_a_decision_only_home_and_never_covers_a_newer_format(
    state_backend, seeded_app_both, monkeypatch
):
    _skip_unless_pg(state_backend)
    import sqlalchemy as sa

    from src.repositories import artifacts_repo
    from src.repositories.artifact_search_sections_pg import INDEX_FORMAT

    _features(monkeypatch, better_search=True)
    sections, config = _vector_sections(monkeypatch)
    c, me = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])

    def decision_only(title: str) -> str:
        made = c.post("/api/artifacts", json={"markdown": "# Only a heading\n", "title": title}, headers=me)
        assert made.status_code == 201, made.text
        artifact_id = made.json()["id"]
        decided = c.post(
            f"/api/artifacts/{artifact_id}/decisions",
            json={"title": "Hub", "statement": "Use the hub", "rationale": "x"},
            headers=me,
        )
        assert decided.status_code == 201, decided.text
        assert run_index_job({"artifact_id": artifact_id}) == {"status": "indexed"}
        rows = _window_rows(artifact_id)
        assert [r["origin"] for r in rows] == ["decisions"]
        return artifact_id

    def finish(artifact_id: str) -> bool:
        return sections.replace(
            artifact_id,
            version_number=1,
            fingerprint=config.fingerprint,
            generation=sections.next_generation(),
            sections=[],
            stamp=f"{INDEX_FORMAT}:fresh",
            current_fingerprint=lambda: config.fingerprint,
        )

    same = decision_only("Same format")
    assert sections.mark_stale(same, generation=sections.next_generation()) is True
    tombstone = _window_rows(same)
    assert [(r["origin"], r["index_stamp"]) for r in tombstone] == [(None, f"{INDEX_FORMAT}:")]

    newer = decision_only("Newer format")
    with artifacts_repo().engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE artifact_search_sections SET index_stamp = :stamp WHERE artifact_id = :id"),
            {"id": newer, "stamp": f"{INDEX_FORMAT + 1}:x"},
        )
    assert sections.mark_stale(newer, generation=sections.next_generation()) is False
    assert [r["index_stamp"] for r in _window_rows(newer)] == [f"{INDEX_FORMAT + 1}:x"]
    assert finish(newer) is False


@pytest.mark.parametrize("better_search", [True, False])
def test_one_index_run_ensures_each_head_map_once(state_backend, seeded_app_both, monkeypatch, better_search):
    _skip_unless_pg(state_backend)
    from src.artifacts import links, section_edit
    from src.artifacts.pages import home_page_id

    _features(monkeypatch, better_search=better_search, artifact_knowledge_spaces=True)
    if better_search:
        _vector_sections(monkeypatch)
    else:
        monkeypatch.setattr(links, "enqueue_index", lambda artifact_id=None, **kw: None)
    c, me = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid = _create(c, me, "Handbook", "Home text.")["id"]
    page = c.post(f"/api/artifacts/{aid}/pages", json={"title": "Travel", "markdown": "# Go\nNow."}, headers=me)
    assert page.status_code == 201, page.text
    real = section_edit.ensure_map
    calls: list[str] = []

    def counted(artifacts, artifact_id, page_id, *args, **kwargs):
        calls.append(page_id)
        return real(artifacts, artifact_id, page_id, *args, **kwargs)

    monkeypatch.setattr(section_edit, "ensure_map", counted)
    assert run_index_job({"artifact_id": aid}) == {"status": "indexed"}

    assert sorted(calls) == sorted([home_page_id(aid), page.json()["id"]])


def test_a_failed_first_reindex_drops_windows_of_the_older_format(state_backend, seeded_app_both, monkeypatch):
    _skip_unless_pg(state_backend)
    import sqlalchemy as sa

    from src.artifacts import links
    from src.artifacts.search_models import SearchModelError
    from src.repositories import artifacts_repo

    _features(monkeypatch, better_search=True)
    sections, config = _vector_sections(monkeypatch)
    c, me = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid = _sectioned(c, me)
    decided = c.post(
        f"/api/artifacts/{aid}/decisions",
        json={"title": "Hub", "statement": "Use the hub", "rationale": "x"},
        headers=me,
    )
    assert decided.status_code == 201, decided.text
    assert run_index_job({"artifact_id": aid}) == {"status": "indexed"}
    with artifacts_repo().engine.begin() as conn:
        conn.execute(
            sa.text(
                "UPDATE artifact_search_sections SET origin = NULL, section_id = NULL, section_sha256 = NULL, "
                "parser_version = NULL, page_version = 0, index_stamp = '2:legacy', embedding = NULL WHERE artifact_id = :id"
            ),
            {"id": aid},
        )
    assert "Decisions" in {r["heading_path"] for r in _window_rows(aid)}

    def down(*args, **kwargs):
        raise SearchModelError("down")

    monkeypatch.setattr(links, "embed", down)
    assert run_index_job({"artifact_id": aid}) == {"status": "indexed"}

    rows = _window_rows(aid)
    assert [(r["page_id"], r["ordinal"], r["text"], r["version_number"], r["index_stamp"]) for r in rows] == [
        ("", 0, "", 0, "2:")
    ]
    assert aid in sections.stale_ids(config.fingerprint, 10)


def test_an_edit_embeds_only_the_changed_sections_and_keeps_the_rest_identical(
    state_backend, seeded_app_both, pg_engine, monkeypatch, model_server
):
    _skip_unless_pg(state_backend)
    import json

    import sqlalchemy as sa

    from src.artifacts import links
    from src.artifacts.search_models import EmbeddingsConfig

    def answer(handler):
        asked = seen[-1]["input"]
        body = json.dumps(
            {
                "data": [
                    {"index": i, "embedding": [float(len(t) % 7), 1.0, 0.0, float(len(t) % 5)]}
                    for i, t in enumerate(asked)
                ]
            }
        ).encode()
        handler.send_response(200)
        handler.send_header("Content-Type", "application/json")
        handler.send_header("Content-Length", str(len(body)))
        handler.end_headers()
        handler.wfile.write(body)

    url, seen = model_server(answer)
    monkeypatch.setenv("AGNES_LLM_BASE_URL_HOST_ALLOWLIST", "127.0.0.1")
    config = EmbeddingsConfig(url=url, model="m", dimensions=4, timeout_ms=5000, batch=8)
    monkeypatch.setattr(links, "semantic_indexing", lambda: config)
    monkeypatch.setattr(links, "embeddings_config", lambda: config)
    c, me = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])

    def body(second: str) -> str:
        return f"# Plan\n\nIntro.\n\n## Alpha\n\nalpha text\n\n## Beta\n\n{second}\n\n## Gamma\n\ngamma text\n"

    pub = c.post("/api/artifacts", json={"markdown": body("beta text"), "title": "Plan"}, headers=me).json()
    run_index_job({"artifact_id": pub["id"]})
    assert len(seen[-1]["input"]) == 4
    requests_before = len(seen)

    def rows():
        with pg_engine.connect() as conn:
            return conn.execute(
                sa.text(
                    "SELECT ordinal, text, CAST(embedding AS text) FROM artifact_search_sections "
                    "WHERE artifact_id = :id AND text <> '' ORDER BY ordinal"
                ),
                {"id": pub["id"]},
            ).all()

    before = rows()
    r = c.post(
        f"/api/artifacts/{pub['id']}/versions", json={"markdown": body("beta changed"), "base_version": 1}, headers=me
    )
    assert r.status_code == 201, r.text
    run_index_job({"artifact_id": pub["id"]})

    assert len(seen) == requests_before + 1
    assert len(seen[-1]["input"]) == 1 and "beta changed" in seen[-1]["input"][0]
    after = rows()
    assert [r[0] for r in after] == [r[0] for r in before]
    assert [r[2] for r in after if "beta" not in r[1]] == [r[2] for r in before if "beta" not in r[1]]


def test_stored_vectors_lose_the_endpoint_from_their_label_and_keep_their_model_and_revision(
    state_backend, seeded_app_both, pg_engine
):
    _skip_unless_pg(state_backend)
    import importlib

    import sqlalchemy as sa

    c, me = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    legacy = {
        "BAAI/bge-m3|1024|builtin|": "BAAI/bge-m3|1024|",
        "BAAI/bge-m3|1024|https://gpu.example:10000/embed/v1/embeddings|r2": "BAAI/bge-m3|1024|r2",
        "BAAI/bge-m3|1024|r3": "BAAI/bge-m3|1024|r3",
        "BAAI/bge-m3|1024|builtin|r2|mean": "BAAI/bge-m3|1024|r2|mean",
        "BAAI/bge-m3|1024|r4|mean": "BAAI/bge-m3|1024|r4|mean",
    }
    ids = {}
    for old in legacy:
        pub = _create(c, me, f"Wombat {len(ids)}")
        ids[old] = pub["id"]
        _home_row(pg_engine, pub["id"], old, "")

    migration = importlib.import_module("migrations.versions.0681_search_fp_no_endpoint")
    with pg_engine.begin() as conn:
        conn.execute(migration.DROP_ENDPOINT)
        stored = {
            row[0]: row[1]
            for row in conn.execute(
                sa.text(
                    "SELECT artifact_id, model_fingerprint FROM artifact_search_sections WHERE artifact_id = ANY(:ids)"
                ),
                {"ids": list(ids.values())},
            )
        }
    assert {old: stored[artifact_id] for old, artifact_id in ids.items()} == legacy

    with pg_engine.begin() as conn:
        conn.execute(migration.DROP_ENDPOINT)
        conn.execute(migration.RESTORE_BUILTIN)
        restored = {
            row[0]: row[1]
            for row in conn.execute(
                sa.text(
                    "SELECT artifact_id, model_fingerprint FROM artifact_search_sections WHERE artifact_id = ANY(:ids)"
                ),
                {"ids": list(ids.values())},
            )
        }
    assert {restored[artifact_id] for artifact_id in ids.values()} == {
        "BAAI/bge-m3|1024|builtin|",
        "BAAI/bge-m3|1024|builtin|r2",
        "BAAI/bge-m3|1024|builtin|r3",
        "BAAI/bge-m3|1024|builtin|r2|mean",
        "BAAI/bge-m3|1024|builtin|r4|mean",
    }


_STORAGE_SQL = (
    "SELECT attstorage FROM pg_attribute "
    "WHERE attrelid = 'artifact_search_sections'::regclass AND attname = 'embedding'"
)
_NOTE_SQL = (
    "SELECT col_description('artifact_search_sections'::regclass, attnum) FROM pg_attribute "
    "WHERE attrelid = 'artifact_search_sections'::regclass AND attname = 'embedding'"
)


def _wide_sections(engine, artifact_ids: list[str]) -> int:
    import sqlalchemy as sa

    with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
        conn.execute(sa.text("ALTER TABLE artifact_search_sections ALTER COLUMN embedding SET STORAGE EXTERNAL"))
        conn.execute(sa.text("COMMENT ON COLUMN artifact_search_sections.embedding IS NULL"))
        conn.execute(
            sa.text("DELETE FROM artifact_search_sections WHERE artifact_id = ANY(:ids)"), {"ids": artifact_ids}
        )
        for artifact_id in artifact_ids:
            conn.execute(
                sa.text(
                    "INSERT INTO artifact_search_sections (artifact_id, page_id, ordinal, version_number, "
                    "heading_path, text, embedding, model_fingerprint, index_stamp, generation) "
                    "SELECT :id, '', g, 1, '', 'wide', (SELECT array_agg(random()::real) FROM generate_series(1, 1024))::vector, 'wide|1024|', 'x', 1 "
                    "FROM generate_series(0, 1) g"
                ),
                {"id": artifact_id},
            )
        return _toast_bytes(conn)


def _toast_bytes(conn) -> int:
    import sqlalchemy as sa

    conn.execute(sa.text("VACUUM artifact_search_sections"))
    name = conn.execute(
        sa.text("SELECT reltoastrelid::regclass::text FROM pg_class WHERE oid = 'artifact_search_sections'::regclass")
    ).scalar()
    assert re.fullmatch(r"pg_toast\.pg_toast_\d+", name)
    return conn.execute(sa.text(f"SELECT coalesce(sum(length(chunk_data)), 0) FROM {name}")).scalar()


def test_section_vectors_move_into_their_rows_in_batches_and_stay_there(state_backend, seeded_app_both, monkeypatch):
    _skip_unless_pg(state_backend)
    import sqlalchemy as sa

    from src.artifacts import links
    from src.repositories import artifact_search_sections_pg, artifacts_repo

    sections, _config = _vector_sections(monkeypatch)
    _switches_on(monkeypatch, "better_search")
    monkeypatch.setattr(artifact_search_sections_pg, "_INLINE_REWRITE_ARTIFACTS", 1)
    c, me = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    ids = [_create(c, me, f"Wide vectors {n}", "Home text.")["id"] for n in range(3)]
    engine = artifacts_repo().engine
    before = _wide_sections(engine, ids)
    assert before >= 6 * 4000

    assert sections.ensure_inline_vectors(budget_s=0) is False
    with engine.connect() as conn:
        first = conn.execute(
            sa.text("SELECT min(artifact_id) FROM artifact_search_sections WHERE artifact_id = ANY(:ids)"), {"ids": ids}
        ).scalar()
        assert conn.execute(sa.text(_NOTE_SQL)).scalar() == f"inline vectors: after {first}"
        assert conn.execute(sa.text(_STORAGE_SQL)).scalar() == "m"

    links.repair_vector_column()

    with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
        assert conn.execute(sa.text(_NOTE_SQL)).scalar() == "inline vectors: done"
        assert _toast_bytes(conn) < 1000
        count = conn.execute(
            sa.text(
                "SELECT count(*) FROM artifact_search_sections WHERE artifact_id = ANY(:ids) AND embedding IS NOT NULL"
            ),
            {"ids": ids},
        ).scalar()
        assert count == 6
    assert sections.ensure_inline_vectors() is True


def test_section_vectors_are_only_switched_above_the_row_cap_and_wait_for_the_lock(
    state_backend, seeded_app_both, monkeypatch
):
    _skip_unless_pg(state_backend)
    import sqlalchemy as sa

    from src.repositories import artifact_search_sections_pg, artifacts_repo

    from src.artifacts import links

    real_enqueue = links.enqueue_index
    sections, _config = _vector_sections(monkeypatch)
    _switches_on(monkeypatch, "better_search")
    monkeypatch.setattr(links, "enqueue_index", real_enqueue)
    c, me = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid = _create(c, me, "Wide vectors", "Home text.")["id"]
    engine = artifacts_repo().engine
    _wide_sections(engine, [aid])
    queued = "SELECT count(*) FROM jobs WHERE kind = 'artifacts-index' AND idempotency_key LIKE :key"

    with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as holder:
        holder.execute(sa.text("SELECT pg_advisory_lock(hashtext('artifact_search_sections:inline'))"))
        try:
            assert sections.ensure_inline_vectors() is False
            with engine.begin() as conn:
                conn.execute(sa.text("DELETE FROM jobs WHERE kind = 'artifacts-index'"))
            links.repair_vector_column()
            with engine.connect() as conn:
                assert conn.execute(sa.text(_STORAGE_SQL)).scalar() == "e"
                assert conn.execute(sa.text(queued), {"key": "%artifacts-index-sweep%"}).scalar() == 1
        finally:
            holder.execute(sa.text("SELECT pg_advisory_unlock(hashtext('artifact_search_sections:inline'))"))

    with engine.begin() as conn:
        conn.execute(sa.text("UPDATE jobs SET run_after = now() - interval '1 second' WHERE kind = 'artifacts-index'"))
    assert links.run_index_job({}) is not None
    with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
        assert conn.execute(sa.text(_STORAGE_SQL)).scalar() == "m"
        assert conn.execute(sa.text(_NOTE_SQL)).scalar() == "inline vectors: done"
        assert _toast_bytes(conn) < 1000

    before = _wide_sections(engine, [aid])
    monkeypatch.setattr(artifact_search_sections_pg, "_INLINE_REWRITE_MAX_ROWS", 1)
    assert sections.ensure_inline_vectors() is True
    with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
        assert conn.execute(sa.text(_STORAGE_SQL)).scalar() == "m"
        assert conn.execute(sa.text(_NOTE_SQL)).scalar() == "inline vectors: done"
        assert _toast_bytes(conn) == before


def test_the_migration_sets_storage_main_on_a_vector_column_and_the_downgrade_restores_it(
    state_backend, seeded_app_both, monkeypatch
):
    _skip_unless_pg(state_backend)
    import importlib.util
    from pathlib import Path

    import sqlalchemy as sa
    from alembic.operations import Operations
    from alembic.runtime.migration import MigrationContext

    from src.repositories import artifacts_repo

    sections, _config = _vector_sections(monkeypatch)
    path = Path(__file__).resolve().parents[2] / "migrations" / "versions" / "0719_section_vectors_in_row.py"
    spec = importlib.util.spec_from_file_location("migration_0719", path)
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    engine = artifacts_repo().engine

    def run(step: str) -> None:
        with engine.begin() as conn, Operations.context(MigrationContext.configure(conn)):
            getattr(migration, step)()

    def state() -> tuple:
        with engine.connect() as conn:
            return conn.execute(sa.text(_STORAGE_SQL)).scalar(), conn.execute(sa.text(_NOTE_SQL)).scalar()

    run("downgrade")
    assert state() == ("e", None)
    with engine.begin() as conn:
        conn.execute(sa.text("COMMENT ON COLUMN artifact_search_sections.embedding IS 'inline vectors: after x'"))
    run("upgrade")
    assert state() == ("m", "inline vectors: after x")
    run("downgrade")
    assert state() == ("e", None)
    run("upgrade")
    assert sections.ensure_inline_vectors() is True
    assert state() == ("m", "inline vectors: done")
