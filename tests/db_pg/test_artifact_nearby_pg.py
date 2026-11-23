from __future__ import annotations

import pytest

from src.artifacts.links import run_index_job
from tests.artifacts.fakes import FakeObjectStore
from tests.db_pg.test_artifacts_api_pg import _auth, _other_user, _skip_unless_pg

pytestmark = pytest.mark.pg_only

FILLER = " The field notes run long enough to count as a whole section of the document." * 4


@pytest.fixture(autouse=True)
def _artifacts_env(monkeypatch):
    store = FakeObjectStore()
    monkeypatch.setattr("src.artifacts.store.artifacts_object_store", lambda: store)
    monkeypatch.setenv("AGNES_ARTIFACTS_ENABLED", "1")
    monkeypatch.setenv("AGNES_ARTIFACTS_HOST", "hub.agnes.example.com")
    monkeypatch.setenv("AGNES_ARTIFACTS_EXTERNAL_ACCESS", "allow")


def _switches_on(monkeypatch, *names: str) -> None:
    from app import switches

    real = switches.switch_value
    monkeypatch.setattr(switches, "switch_value", lambda name: True if name in names else real(name))


def _embed(cfg, texts, **kw):
    out = []
    for text in texts:
        if "alpha" in text:
            out.append([1.0, 0.0, 0.0, 0.0])
        elif "beta" in text:
            out.append([0.8, 0.6, 0.0, 0.0])
        elif "gamma" in text:
            out.append([0.0, 1.0, 0.0, 0.0])
        elif "delta" in text:
            out.append([0.0, 0.0, 1.0, 0.0])
        elif "omega" in text:
            out.append([0.0, 0.0, 0.0, 1.0])
        else:
            out.append([-0.5, -0.5, -0.5, -0.5])
    return out


def _config(model: str = "m"):
    from src.artifacts.search_models import EmbeddingsConfig

    return EmbeddingsConfig(url="http://127.0.0.1:9/v1/embeddings", model=model, dimensions=4, timeout_ms=300, batch=8)


def _model(monkeypatch, config) -> None:
    from src.artifacts import links, nearby, section_vectors

    monkeypatch.setattr(section_vectors, "signal", lambda *args: None)
    monkeypatch.setattr(links, "embeddings_config", lambda: config)
    monkeypatch.setattr(links, "embed", _embed)
    monkeypatch.setattr(links, "enqueue_index", lambda artifact_id=None, **kw: None)
    monkeypatch.setattr(nearby, "embeddings_config", lambda: config)
    monkeypatch.setattr(nearby, "deadline_ms", lambda: 10000)


@pytest.fixture
def memory_index(monkeypatch):
    import sqlalchemy as sa

    from src.artifacts import section_vectors
    from src.repositories import artifact_search_sections_repo, artifacts_repo

    engine = artifacts_repo().engine
    with engine.begin() as conn:
        conn.execute(sa.text("DELETE FROM artifact_search_sections"))
        conn.execute(sa.text("ALTER TABLE artifact_search_sections ALTER COLUMN embedding TYPE real[] USING NULL"))
    section_vectors.reset()
    sections = artifact_search_sections_repo()
    config = _config()
    _model(monkeypatch, config)
    _switches_on(monkeypatch, "better_search")

    def load() -> None:
        section_vectors.load(sections, config.fingerprint, config.dimensions)

    yield load
    section_vectors.reset()
    with engine.begin() as conn:
        conn.execute(sa.text("DELETE FROM artifact_search_sections"))
    sections.enable_vector()


def _create(c, tok, title: str, *sections: str, **extra) -> str:
    body = "\n\n".join(f"## {heading}\n\n{text}" for heading, text in (s.split("|", 1) for s in sections))
    r = c.post("/api/artifacts", json={"markdown": f"# {title}\n\n{body}", "title": title, **extra}, headers=tok)
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _indexed(*ids: str) -> None:
    for artifact_id in ids:
        assert run_index_job({"artifact_id": artifact_id}) == {"status": "indexed"}


def _nearby(c, tok, artifact_id: str, **params):
    return c.get(f"/api/artifacts/{artifact_id}/nearby", params=params, headers=tok)


def test_short_sections_still_count_and_a_heading_resolves_by_its_last_part():
    from src.artifacts.nearby import SECTION, NearbyError, resolve_heading, select_sources

    def row(heading: str, text: str, ordinal: int) -> dict:
        return {
            "page_id": "",
            "ordinal": ordinal,
            "heading_path": heading,
            "text": text,
            "page_title": None,
            "embedding": [1.0, 0.0],
        }

    short = [row("Doc > A", "tiny", 0), row("Doc > B", "small", 1), row("Doc > C", "", 2)]
    assert [s.heading for s in select_sources(short, level="artifact", title="", heading=None)] == [
        "Doc > A",
        "Doc > B",
    ]
    long = [*short, row("Doc > D", "x" * 300, 3)]
    assert [s.heading for s in select_sources(long, level="page", title="", heading=None)] == ["Doc > D"]
    assert select_sources([row("Doc > C", "", 0)], level="artifact", title="", heading=None) == []

    paths = ["Doc > Plan > Risks", "Doc > Notes > Risks", "Doc > Root cause", "Doc"]
    assert resolve_heading(paths, "Doc > Root cause") == "Doc > Root cause"
    assert resolve_heading(paths, "Root cause") == "Doc > Root cause"
    assert resolve_heading(paths, "Plan > Risks") == "Doc > Plan > Risks"
    assert resolve_heading(paths, "Doc") == "Doc"
    with pytest.raises(NearbyError) as ambiguous:
        resolve_heading(paths, "Risks")
    assert ambiguous.value.status == 409 and ambiguous.value.code == "ambiguous_heading"
    assert ambiguous.value.detail()["candidates"] == ["Doc > Notes > Risks", "Doc > Plan > Risks"]
    for missing in ("cause", "Root", ""):
        with pytest.raises(NearbyError) as unknown:
            resolve_heading(paths, missing)
        assert unknown.value.code == "section_not_found"
    picked = select_sources(
        [row("Doc > Root cause", "why", 4), row("Doc > Root cause", "more", 5)],
        level=SECTION,
        title="",
        heading="Root cause",
    )
    assert [s.heading for s in picked] == ["Doc > Root cause", "Doc > Root cause"]


def test_coverage_counts_overlapping_windows_once_and_pairs_sections_one_to_one():
    from src.artifacts.nearby import Match, Target, score, section_id_for, weight

    def at(ordinal: int, heading: str = "A") -> Target:
        return Target("art_x", "", ordinal, heading, 1, 0, 1)

    both = {0: 1.0, 1: 1.0}
    assert score(both, [Match(0, at(0), 0.9), Match(1, at(1), 0.8)], target_sections=3) is None
    distinct = score(both, [Match(0, at(0), 0.9), Match(1, at(4, "B"), 0.8)], target_sections=3)
    assert distinct is not None and distinct.matched == 2 and abs(distinct.score - 0.85) < 1e-9
    shared = score(both, [Match(0, at(0), 0.9), Match(1, at(0), 0.95), Match(0, at(5, "C"), 0.7)], 3)
    assert shared is not None
    assert [(p.source, p.target.ordinal) for p in shared.pairs] == [(1, 0), (0, 5)]
    assert abs(shared.score - 0.925) < 1e-9
    assert score({0: 1.0}, [Match(0, at(0), 0.6)], target_sections=5) is not None
    assert score(both, [Match(0, at(0), 0.4), Match(1, at(3, "B"), 0.45)], target_sections=3) is None
    assert score({0: 0.5, 1: 1.0}, [Match(0, at(0), 0.9), Match(1, at(3, "B"), 0.6)], 1).score == pytest.approx(0.7)
    assert weight(1600) == 0.5 and weight(10000) == 1.0
    window_one, window_two, separate = at(0), at(1), at(5, "C")
    adversarial = score(
        both,
        [
            Match(0, window_one, 0.9),
            Match(1, window_one, 0.85),
            Match(1, window_two, 0.8),
            Match(1, separate, 0.7),
        ],
        target_sections=3,
    )
    assert adversarial is not None and adversarial.matched == 2
    assert adversarial.score == pytest.approx(0.875)
    assert separate in adversarial.contributors and window_one in adversarial.contributors
    apart = [Match(0, at(0), 0.9), Match(1, at(2), 0.85)]
    assert score(both, apart, target_sections=3) is not None
    widened = score(both, [*apart, Match(0, at(1), 0.6)], target_sections=3)
    assert widened is not None and widened.score == pytest.approx(0.875)
    crowded = [Match(1, at(1, "A"), 0.95), Match(0, at(5, "C"), 0.6)]
    assert score(both, crowded, target_sections=6) is not None
    neighbours = [Match(0, at(0, "A"), 0.9), Match(0, at(1, "A"), 0.8), Match(0, at(2, "A"), 0.7)]
    assert score(both, [*crowded, *neighbours], target_sections=6) is not None

    outline = {
        "status": "ok",
        "parser_version": 1,
        "sections": [
            {"id": "s0", "level": 0, "heading": "", "parent_id": None},
            {"id": "s1", "level": 1, "heading": "Plan", "parent_id": None},
            {"id": "s2", "level": 2, "heading": "Risks", "parent_id": "s1"},
            {"id": "s3", "level": 4, "heading": "Detail", "parent_id": "s2"},
            {"id": "s4", "level": 1, "heading": "Notes", "parent_id": None},
            {"id": "s5", "level": 2, "heading": "Risks", "parent_id": "s4"},
            {"id": "s6", "level": 2, "heading": "Risks", "parent_id": "s4"},
        ],
    }
    assert section_id_for(outline, "Plan > Risks") == "s2"
    assert section_id_for(outline, "Notes > Risks") is None
    assert section_id_for(outline, "") is None
    assert section_id_for({**outline, "parser_version": 0}, "Plan > Risks") is None


def test_nearby_compares_only_what_each_caller_may_read(state_backend, seeded_app_both, memory_index, monkeypatch):
    _skip_unless_pg(state_backend)
    from src.artifacts import nearby

    c, me = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    other = _auth(_other_user(state_backend))
    source = _create(
        c, me, "Field guide", f"One|alpha{FILLER}", f"Two|alpha again{FILLER}", instance_audience="everyone"
    )
    secret = _create(c, me, "Private notes", f"First|alpha{FILLER}", f"Second|alpha too{FILLER}")
    shared = _create(
        c, me, "Open notes", f"Here|beta{FILLER}", f"There|beta more{FILLER}", instance_audience="everyone"
    )
    far = _create(c, me, "Budget", f"Costs|numbers{FILLER}", instance_audience="everyone")
    private_source = _create(c, me, "Hidden source", f"Only|alpha{FILLER}")
    _indexed(source, secret, shared, far, private_source)
    memory_index()
    related = c.post(f"/api/artifacts/{source}/related", json={"target": shared}, headers=me)
    assert related.status_code in (200, 201), related.text

    mine = _nearby(c, me, source).json()
    assert mine["level"] == "artifact" and mine["index"]["status"] == "ok"
    assert mine["has_more"] is False and mine["next_cursor"] is None
    ids = [item["artifact_id"] for item in mine["data"]]
    assert set(ids[:2]) == {secret, private_source} and ids[2:] == [shared]

    monkeypatch.setattr(nearby, "ANN_FIRST", 2)
    theirs = _nearby(c, other, source).json()
    assert theirs["index"] == {"status": "ok", "reason": nearby.PAGES_OFF_REASON, "partial": False}
    assert [item["artifact_id"] for item in theirs["data"]] == [shared]
    item = theirs["data"][0]
    assert item["matched"] == 2 and item["score"] == pytest.approx(0.8, abs=1e-3)
    assert item["already_linked"] is True and item["page_id"] is None
    assert len(item["pairs"]) == 2
    pair = item["pairs"][0]
    assert pair["open"] == {"tool": "artifact_read", "artifact_id": shared}
    assert "beta" in pair["snippet"] and pair["source_page_id"] is None and pair["page_id"] is None
    assert "Private notes" not in str(theirs)

    assert _nearby(c, other, private_source).status_code == 404

    section = _nearby(c, other, source, heading="Field guide > Two").json()
    assert section["level"] == "section" and section["source"]["heading"] == "Field guide > Two"
    assert [(s["artifact_id"], len(s["pairs"])) for s in section["data"]] == [(shared, 1), (shared, 1)]
    by_last_part = _nearby(c, other, source, heading="Two").json()
    assert by_last_part["data"] == section["data"]


def test_nearby_off_paths_and_statuses(state_backend, seeded_app_both, memory_index, monkeypatch):
    _skip_unless_pg(state_backend)
    from app.api.mcp.foundation_tools import feature_hidden_tool_names
    from src.artifacts import nearby

    c, me = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    source = _create(c, me, "Field guide", f"One|alpha{FILLER}", f"Two|alpha again{FILLER}")
    short = _create(c, me, "Stub", "A|alpha", "B|alpha")
    empty = _create(c, me, "Empty")
    twice = c.post(
        "/api/artifacts",
        json={
            "title": "Plan",
            "markdown": f"# Plan\n\n## A\n\n### Risks\n\nalpha{FILLER}\n\n## B\n\n### Risks\n\nalpha{FILLER}",
        },
        headers=me,
    ).json()["id"]
    assert "artifact_nearby" not in feature_hidden_tool_names()

    assert _nearby(c, me, source).json()["index"]["status"] == "pending"
    _indexed(source, short, empty, twice)
    memory_index()

    assert _nearby(c, me, source).json()["index"]["status"] == "ok"
    only_short = _nearby(c, me, short).json()
    assert only_short["index"]["status"] == "ok" and source in [i["artifact_id"] for i in only_short["data"]]
    assert _nearby(c, me, empty).json()["index"]["status"] == "not_indexable"
    ambiguous = _nearby(c, me, twice, heading="Risks")
    assert ambiguous.status_code == 409
    assert ambiguous.json()["detail"]["error"] == "ambiguous_heading"
    assert ambiguous.json()["detail"]["candidates"] == ["Plan > A > Risks", "Plan > B > Risks"]
    assert _nearby(c, me, twice, heading="A > Risks").json()["index"]["status"] == "ok"
    assert _nearby(c, me, twice, heading="isks").json()["detail"]["error"] == "section_not_found"
    assert _nearby(c, me, source, heading="").status_code == 404
    assert _nearby(c, me, source, heading="").json()["detail"]["error"] == "section_not_found"
    assert _nearby(c, me, source, page_id="").json()["detail"]["error"] == "invalid_page_id"
    off_pages = _nearby(c, me, source, page_id="ap_missing")
    assert off_pages.status_code == 404 and off_pages.json()["detail"]["error"] == "artifact_knowledge_spaces_disabled"

    monkeypatch.setattr(nearby, "embeddings_config", lambda: _config("another"))
    changed = _nearby(c, me, source).json()
    assert changed["index"]["status"] == "model_changed" and changed["data"] == [] and changed["index"]["reason"]
    monkeypatch.setattr(nearby, "embeddings_config", lambda: None)
    assert _nearby(c, me, source).json()["index"]["status"] == "not_configured"

    from app import switches

    real = switches.switch_value
    monkeypatch.setattr(switches, "switch_value", lambda name: False if name == "better_search" else real(name))
    off = _nearby(c, me, source)
    assert off.status_code == 404 and off.json()["detail"]["error"] == "better_search_disabled"
    assert c.get(f"/api/artifacts/{source}/nearby").status_code == 401
    assert "artifact_nearby" in feature_hidden_tool_names()


def test_nearby_answers_unavailable_when_the_vectors_exceed_the_memory_ceiling(
    state_backend, seeded_app_both, memory_index, monkeypatch
):
    _skip_unless_pg(state_backend)
    from src.artifacts import section_vectors

    c, me = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    source = _create(c, me, "Field guide", f"One|alpha{FILLER}", f"Two|alpha again{FILLER}")
    target = _create(c, me, "Open notes", f"Here|beta{FILLER}", f"There|beta more{FILLER}")
    _indexed(source, target)
    monkeypatch.setattr(section_vectors, "memory_max_sections", lambda: 2)
    with pytest.raises(section_vectors.TooLarge):
        memory_index()

    for _ in range(2):
        body = _nearby(c, me, source).json()
        assert body["index"]["status"] == "unavailable" and body["data"] == []

    monkeypatch.setattr(section_vectors, "memory_max_sections", lambda: 1000)
    memory_index()
    assert [item["artifact_id"] for item in _nearby(c, me, source).json()["data"]] == [target]


def test_nearby_answers_deadline_when_both_computation_slots_are_busy(
    state_backend, seeded_app_both, memory_index, monkeypatch
):
    _skip_unless_pg(state_backend)
    from src.artifacts import nearby

    c, me = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    source = _create(c, me, "Field guide", f"One|alpha{FILLER}", f"Two|alpha again{FILLER}")
    target = _create(c, me, "Open notes", f"Here|beta{FILLER}", f"There|beta more{FILLER}")
    _indexed(source, target)
    memory_index()
    monkeypatch.setattr(nearby, "deadline_ms", lambda: 300)

    held = [nearby._SLOTS.acquire(timeout=1) for _ in range(nearby.MAX_COMPUTATIONS)]
    try:
        assert all(held)
        busy = _nearby(c, me, source).json()
        assert busy["index"]["status"] == "deadline" and busy["data"] == []
    finally:
        for _ in held:
            nearby._SLOTS.release()
    assert [item["artifact_id"] for item in _nearby(c, me, source).json()["data"]] == [target]

    monkeypatch.setattr(nearby, "deadline_ms", lambda: 0)
    expired = {"status": "deadline", "reason": nearby.DEADLINE_REASON, "partial": False}
    assert _nearby(c, me, source).json()["index"] == expired
    monkeypatch.setattr(nearby, "deadline_ms", lambda: 10000)

    from src.repositories.artifacts_pg import ArtifactsPgRepository

    real_remaining = nearby._remaining_ms

    def out_of_time(deadline: float) -> int:
        raise nearby._Stop(nearby.DEADLINE, nearby.DEADLINE_REASON)

    for phase in ("nearby_source", "nearby_hydrate"):
        real_phase = getattr(ArtifactsPgRepository, phase)

        def expires_after(self, *args, _real=real_phase, **kwargs):
            found = _real(self, *args, **kwargs)
            monkeypatch.setattr(nearby, "_remaining_ms", out_of_time)
            return found

        monkeypatch.setattr(ArtifactsPgRepository, phase, expires_after)
        body = _nearby(c, me, source).json()
        assert body["index"] == expired and body["data"] == [], phase
        monkeypatch.setattr(ArtifactsPgRepository, phase, real_phase)
        monkeypatch.setattr(nearby, "_remaining_ms", real_remaining)
    assert [item["artifact_id"] for item in _nearby(c, me, source).json()["data"]] == [target]


def test_nearby_drops_a_result_whose_access_was_revoked_after_scoring(
    state_backend, seeded_app_both, memory_index, monkeypatch
):
    _skip_unless_pg(state_backend)
    import sqlalchemy as sa

    from src.repositories import artifacts_repo
    from src.repositories.artifacts_pg import ArtifactsPgRepository

    c, me = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    other = _auth(_other_user(state_backend))
    source = _create(
        c, me, "Field guide", f"One|alpha{FILLER}", f"Two|alpha again{FILLER}", instance_audience="everyone"
    )
    target = _create(
        c, me, "Open notes", f"Here|beta{FILLER}", f"There|beta more{FILLER}", instance_audience="everyone"
    )
    _indexed(source, target)
    memory_index()
    assert [item["artifact_id"] for item in _nearby(c, other, source).json()["data"]] == [target]

    real = ArtifactsPgRepository.nearby_hydrate

    def revoked_then_hydrated(self, *args, **kwargs):
        with artifacts_repo().engine.begin() as conn:
            conn.execute(sa.text("UPDATE artifacts SET instance_audience = 'shared' WHERE id = :id"), {"id": target})
        return real(self, *args, **kwargs)

    monkeypatch.setattr(ArtifactsPgRepository, "nearby_hydrate", revoked_then_hydrated)
    body = _nearby(c, other, source).json()
    assert body["index"]["status"] == "ok" and body["data"] == []


def test_nearby_drops_a_result_when_a_contributor_not_shown_went_stale(
    state_backend, seeded_app_both, memory_index, monkeypatch
):
    _skip_unless_pg(state_backend)
    import sqlalchemy as sa

    from src.repositories import artifacts_repo
    from src.repositories.artifacts_pg import ArtifactsPgRepository

    c, me = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    markers = ("alpha", "gamma", "delta", "omega")
    source = _create(c, me, "Field guide", *(f"Part {m}|{m}{FILLER}" for m in markers))
    target = _create(c, me, "Open notes", *(f"Topic {m}|{m} again{FILLER}" for m in markers))
    _indexed(source, target)
    memory_index()
    item = _nearby(c, me, source).json()["data"][0]
    assert item["artifact_id"] == target and item["matched"] == 4 and len(item["pairs"]) == 3
    hidden = "Open notes > Topic omega"
    assert hidden not in {pair["heading"] for pair in item["pairs"]}

    real = ArtifactsPgRepository.nearby_hydrate

    def reindexed_then_hydrated(self, *args, **kwargs):
        with artifacts_repo().engine.begin() as conn:
            conn.execute(
                sa.text(
                    "UPDATE artifact_search_sections SET generation = generation + 1 "
                    "WHERE artifact_id = :id AND heading_path = :heading"
                ),
                {"id": target, "heading": hidden},
            )
        return real(self, *args, **kwargs)

    monkeypatch.setattr(ArtifactsPgRepository, "nearby_hydrate", reindexed_then_hydrated)
    assert _nearby(c, me, source).json()["data"] == []


def test_nearby_compares_one_page_and_opens_the_matched_section(
    state_backend, seeded_app_both, memory_index, monkeypatch
):
    _skip_unless_pg(state_backend)
    _switches_on(monkeypatch, "better_search", "artifact_knowledge_spaces")
    c, me = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    source = _create(c, me, "Handbook", "Intro|plain words")
    target = _create(c, me, "Guide home", "Intro|plain words")

    def page(artifact_id: str, title: str, markdown: str) -> str:
        r = c.post(f"/api/artifacts/{artifact_id}/pages", json={"title": title, "markdown": markdown}, headers=me)
        assert r.status_code == 201, r.text
        return r.json()["id"]

    source_page = page(source, "Travel", f"# Trips\n\nalpha{FILLER}\n\n## Hotels\n\nalpha more{FILLER}")
    target_page = page(target, "Guide", f"# Booking\n\nbeta{FILLER}\n\n## Refunds\n\nbeta more{FILLER}")
    _indexed(source, target)
    memory_index()
    outline = c.get(f"/api/artifacts/{target}/pages/{target_page}/outline", headers=me)
    assert outline.status_code == 200, outline.text
    ids = {section["heading"]: section["id"] for section in outline.json()["sections"]}

    body = _nearby(c, me, source, page_id=source_page).json()
    assert body["level"] == "page" and body["index"]["status"] == "ok"
    assert [(i["artifact_id"], i["page_id"], i["page_title"]) for i in body["data"]] == [(target, target_page, "Guide")]
    pairs = body["data"][0]["pairs"]
    assert {pair["source_page_id"] for pair in pairs} == {source_page}
    for pair in pairs:
        assert pair["open"] == {
            "tool": "artifact_page_section_read",
            "artifact_id": target,
            "page_id": target_page,
            "section_id": ids[pair["heading"].split(" > ")[-1]],
        }

    missing = _nearby(c, me, source, page_id="ap_nope")
    assert missing.status_code == 404 and missing.json()["detail"]["error"] == "page_not_found"


def test_the_cli_and_the_mcp_tool_send_heading_and_page_only_when_given(monkeypatch):
    import asyncio
    from unittest.mock import AsyncMock, MagicMock, patch

    import httpx

    import cli.commands.artifact as artifact_mod
    from cli.main import app
    from tests._cli import CliRunner

    body = {
        "level": "artifact",
        "source": {"artifact_id": "art_1", "page_id": None, "heading": None},
        "index": {"status": "ok", "reason": None, "partial": False},
        "data": [],
        "has_more": False,
        "next_cursor": None,
    }
    sent: list[dict] = []

    def fake_get(path, **kwargs):
        if path.endswith("/nearby"):
            sent.append(dict(kwargs.get("params") or {}))
        return httpx.Response(200, json=body, request=httpx.Request("GET", f"http://agnes.test{path}"))

    monkeypatch.setattr(artifact_mod, "api_get", fake_get)
    runner = CliRunner()
    assert runner.invoke(app, ["artifact", "nearby", "art_1"]).exit_code == 0
    assert runner.invoke(app, ["artifact", "nearby", "art_1", "--heading", "", "--page", "pg_1"]).exit_code == 0
    assert sent == [{"limit": 10}, {"limit": 10, "page_id": "pg_1", "heading": ""}]

    mod = pytest.importorskip("app.api.mcp_http")
    calls: list[tuple[str, dict]] = []

    def answer(url, **kwargs):
        calls.append((url, dict(kwargs.get("params") or {})))
        response = MagicMock()
        response.status_code = 200
        response.json.return_value = body
        response.headers = {"content-type": "application/json"}
        return response

    with patch("app.api.mcp_http._current_token") as token, patch("httpx.AsyncClient") as client_class:
        token.get.return_value = "tok"
        client_class.return_value.__aenter__.return_value.get = AsyncMock(side_effect=answer)
        asyncio.run(mod.artifact_nearby("art_1"))
        asyncio.run(mod.artifact_nearby("art_1", heading=""))
    nearby_calls = [params for url, params in calls if url.endswith("/nearby")]
    assert nearby_calls == [{"limit": 10}, {"limit": 10, "heading": ""}]


def test_the_cli_lists_the_candidates_of_an_ambiguous_heading(monkeypatch):
    import httpx

    import cli.commands.artifact as artifact_mod
    from cli.main import app
    from tests._cli import CliRunner

    detail = {
        "error": "ambiguous_heading",
        "message": "More than one section ends with that heading",
        "candidates": ["Plan > A > Risks", "Plan > B > Risks"],
    }

    def fake_get(path, **kwargs):
        return httpx.Response(409, json={"detail": detail}, request=httpx.Request("GET", f"http://agnes.test{path}"))

    monkeypatch.setattr(artifact_mod, "api_get", fake_get)
    result = CliRunner().invoke(app, ["artifact", "nearby", "art_1", "--heading", "Risks"])
    assert result.exit_code != 0
    output = result.output + getattr(result, "stderr", "")
    assert "Plan > A > Risks" in output and "Plan > B > Risks" in output


def test_nearby_over_the_vector_index_skips_the_sources_own_sections_before_the_limit(
    state_backend, seeded_app_both, monkeypatch
):
    _skip_unless_pg(state_backend)
    import sqlalchemy as sa

    from src.artifacts import nearby
    from src.repositories import artifact_search_sections_repo, artifacts_repo
    from src.repositories.artifact_search_sections_pg import hnsw_index_name

    sections = artifact_search_sections_repo()
    if not sections.enable_vector():
        pytest.skip("pgvector is not installed on the test Postgres server")
    config = _config()
    _model(monkeypatch, config)
    _switches_on(monkeypatch, "better_search")
    c, me = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    source = _create(c, me, "Field guide", *(f"Part {n}|alpha {n}{FILLER}" for n in range(6)))
    target = _create(c, me, "Open notes", f"Here|beta{FILLER}", f"There|beta more{FILLER}")
    _indexed(source, target)

    with artifacts_repo().engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
        conn.execute(sa.text(f"DROP INDEX IF EXISTS {hnsw_index_name(config.dimensions)}"))
    assert _nearby(c, me, source).json()["index"]["status"] == "pending"
    assert sections.ensure_vector_index(config.dimensions)
    monkeypatch.setattr(nearby, "ANN_FIRST", 2)
    monkeypatch.setattr(nearby, "ANN_WIDE", 2)

    body = _nearby(c, me, source).json()
    assert body["index"]["status"] == "ok"
    assert [item["artifact_id"] for item in body["data"]] == [target]
    assert body["data"][0]["matched"] == 6
