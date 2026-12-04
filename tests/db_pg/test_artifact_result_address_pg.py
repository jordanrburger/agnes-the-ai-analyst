from __future__ import annotations

import pytest

from src.artifacts.links import run_index_job
from tests.db_pg.test_artifact_search_links_pg import _artifacts_env, array_sections  # noqa: F401
from tests.db_pg.test_artifacts_api_pg import _auth, _shared_with_reader, _skip_unless_pg

pytestmark = pytest.mark.pg_only

DOC = "# Plan\nIntro words.\n## Habitat\nThe capybara lives by the river.\n## Budget\nQuarterly numbers.\n"
TWO = "# Plan\nIntro words.\n## Habitat\nThe capybara lives by the river.\n## Diet\nThe capybara eats zebra grass.\n"
EMPTY = {"section_id": None, "revision": None, "section_sha256": None}


@pytest.fixture
def switches(monkeypatch):
    from app import switches as registry

    real = registry.switch_value
    state = {"better_search": True, "artifact_knowledge_spaces": True}
    monkeypatch.setattr(registry, "switch_value", lambda name: state[name] if name in state else real(name))
    return state


@pytest.fixture
def index(array_sections):  # noqa: F811
    return array_sections


@pytest.fixture
def queued(monkeypatch, index):
    from src.artifacts import links

    found: list[str] = []
    monkeypatch.setattr(
        links, "enqueue_index", lambda artifact_id=None, **kw: artifact_id and found.append(artifact_id)
    )
    return found


def _publish(c, tok, markdown: str) -> str:
    made = c.post("/api/artifacts", json={"markdown": markdown}, headers=tok)
    assert made.status_code == 201, made.text
    return made.json()["id"]


def _page(c, tok, aid: str, markdown: str, **extra) -> str:
    made = c.post(f"/api/artifacts/{aid}/pages", json={"title": "Travel", "markdown": markdown, **extra}, headers=tok)
    assert made.status_code == 201, made.text
    return made.json()["id"]


def _load(index, queued, *aids: str) -> None:
    from src.artifacts import section_vectors

    for aid in aids:
        assert run_index_job({"artifact_id": aid}) == {"status": "indexed"}
    sections, config = index
    section_vectors.load(sections, config.fingerprint, config.dimensions)
    queued.clear()


def _semantic_searches() -> float:
    from app.observability.metrics import REGISTRY

    return sum(
        sample.value
        for family in REGISTRY.collect()
        if family.name == "agnes_artifact_searches"
        for sample in family.samples
        if sample.name == "agnes_artifact_searches_total" and sample.labels["mode"] == "semantic"
    )


def _api_best(c, tok, aid: str) -> dict | None:
    before = _semantic_searches()
    body = c.get("/api/artifacts", params={"q": "capybara river", "sort": "relevance"}, headers=tok).json()
    assert body["search_mode"] == "semantic", body
    assert _semantic_searches() - before == 1
    return next(row for row in body["data"] if row["id"] == aid).get("best_section")


def _owner() -> dict:
    from src.repositories import users_repo

    return users_repo().get_by_id("analyst1")


def _search(actor, aid: str):
    from app.api.artifacts import _list_filters
    from src.artifacts import semantic_search
    from src.artifacts.service import service

    kwargs = _list_filters(actor, view="all", tag=None, keyword=None, watching=False, made_by_agents=False)
    outcome = semantic_search.search(
        service(), actor, q="capybara river", limit=20, offset=0, list_kwargs={"include_trashed": False, **kwargs}
    )
    assert outcome.mode == "semantic"
    row = next(row for row in outcome.rows if row["id"] == aid)
    return row.get("best_section"), row, outcome


def _during_hydration(monkeypatch, effect) -> None:
    from src.repositories.artifacts_pg import ArtifactsPgRepository

    real = ArtifactsPgRepository.list_view
    done: list[bool] = []

    def hooked(self, *args, **kwargs):
        if kwargs.get("artifact_ids") and not done:
            done.append(True)
            effect()
        return real(self, *args, **kwargs)

    monkeypatch.setattr(ArtifactsPgRepository, "list_view", hooked)


def _unaddressed(best: dict, reason: str) -> None:
    assert {key: best[key] for key in EMPTY} == EMPTY
    assert best["address_unavailable"] == reason


def test_a_home_hit_gets_an_address_section_read_opens_and_a_reader_gets_none(
    state_backend, seeded_app_both, index, switches, queued
):
    _skip_unless_pg(state_backend)
    c, owner = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    pub, reader = _shared_with_reader(c, owner, DOC)
    aid = pub["id"]
    _load(index, queued, aid)

    best = _api_best(c, owner, aid)
    assert best["heading"].endswith("Habitat") and best["page_id"] is None
    assert best["revision"] == 1 and best["address_unavailable"] is None
    read = c.get(
        f"/api/artifacts/{aid}/pages/home/sections/{best['section_id']}",
        params={"version": best["revision"]},
        headers=owner,
    )
    assert read.status_code == 200, read.text
    assert read.json()["section"]["sha256"] == best["section_sha256"]
    assert "capybara" in read.json()["content"]

    denied = _api_best(c, reader, aid)
    assert denied["heading"] == best["heading"]
    _unaddressed(denied, "no_source_access")
    assert queued == []


@pytest.mark.parametrize("grant", ["none", "granted", "revoked_mid_request"])
def test_a_restricted_agent_gets_an_address_only_through_the_owners_content_grant(
    grant, state_backend, seeded_app_both, index, switches, queued, monkeypatch
):
    _skip_unless_pg(state_backend)
    from app.auth.session_principal import AgentPrincipal
    from src.artifacts.content_access import ArtifactContentAccess
    from src.artifacts.service import service
    from src.repositories import agents_repo

    c, owner = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid = _publish(c, owner, DOC)
    _load(index, queued, aid)
    agents_repo().create(id="address-agent", owner_user_id="analyst1", name="Address agent", slug="address-agent")
    principal = AgentPrincipal(
        session_id="test",
        agent_id="address-agent",
        owner_user_id="analyst1",
        owner_email="analyst@test.com",
        intersection={"artifact": frozenset({aid})},
    )
    access = ArtifactContentAccess(service())
    if grant != "none":
        access.grant(actor={"id": "analyst1"}, artifact_id=aid, agent_id="address-agent")
    if grant == "revoked_mid_request":
        _during_hydration(
            monkeypatch, lambda: access.revoke(actor={"id": "analyst1"}, artifact_id=aid, agent_id="address-agent")
        )

    best, _, _ = _search(principal, aid)

    if grant == "granted":
        assert best["section_id"] and best["revision"] == 1 and best["address_unavailable"] is None
    else:
        _unaddressed(best, "no_source_access")
    assert queued == []


@pytest.mark.parametrize("cause", ["map_missing", "page_head_moved", "home_published"])
def test_a_window_behind_the_current_map_or_head_has_no_address_and_queues_one_reindex(
    cause, state_backend, seeded_app_both, index, switches, queued, monkeypatch, pg_engine
):
    _skip_unless_pg(state_backend)
    import sqlalchemy as sa

    from src.artifacts.pages import home_page_id

    c, owner = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    if cause == "map_missing":
        aid = _publish(c, owner, DOC)
        _load(index, queued, aid)
        with pg_engine.begin() as conn:
            conn.execute(sa.text("DELETE FROM artifact_revision_outlines WHERE page_id = :p"), {"p": home_page_id(aid)})
    elif cause == "home_published":
        aid = _publish(c, owner, DOC)
        _load(index, queued, aid)

        def publish_home() -> None:
            made = c.post(
                f"/api/artifacts/{aid}/versions",
                json={"markdown": "# Plan\nRewritten.\n", "base_version": 1},
                headers=owner,
            )
            assert made.status_code == 201, made.text
            queued.clear()

        _during_hydration(monkeypatch, publish_home)
    else:
        aid = _publish(c, owner, "# Plan\nIntro words.\n")
        page_id = _page(c, owner, aid, "# Booking\nThe capybara lives by the river.\n")
        _load(index, queued, aid)

        def publish() -> None:
            made = c.post(
                f"/api/artifacts/{aid}/pages/{page_id}/versions",
                json={"markdown": "# Booking\nThe capybara moved.\n", "base_version": 1},
                headers=owner,
            )
            assert made.status_code == 201, made.text
            queued.clear()

        _during_hydration(monkeypatch, publish)

    best, row, _ = _search(_owner(), aid)

    if cause == "map_missing":
        assert best is not None and "capybara" in best["snippet"]
        _unaddressed(best, "stale")
    else:
        assert best is None
        assert "capybara" not in (row.get("search_snippet") or "")
    assert queued == [aid]


@pytest.mark.parametrize("origin", ["decisions", "page_description"])
def test_a_match_in_the_decision_log_or_a_page_description_is_not_a_section(
    origin, state_backend, seeded_app_both, index, switches, queued
):
    _skip_unless_pg(state_backend)
    c, owner = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid = _publish(c, owner, "# Plan\nIntro words.\n")
    if origin == "decisions":
        made = c.post(
            f"/api/artifacts/{aid}/decisions",
            json={"title": "Habitat", "statement": "Keep the capybara by the river", "rationale": "x"},
            headers=owner,
        )
        assert made.status_code == 201, made.text
    else:
        _page(c, owner, aid, "# Booking\nUse the portal.\n", summary="A capybara guide.", keywords=["river"])
    _load(index, queued, aid)

    best = _api_best(c, owner, aid)

    assert (best["page_id"] is None) == (origin == "decisions")
    _unaddressed(best, "not_a_section")
    assert queued == []


@pytest.mark.parametrize("cause", ["pages_off", "limit_lowered"])
def test_switched_off_pages_and_a_lowered_section_limit_give_no_address(
    cause, state_backend, seeded_app_both, index, switches, queued, monkeypatch
):
    _skip_unless_pg(state_backend)
    from tests.db_pg.test_artifact_sections_pg import _config

    c, owner = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid = _publish(c, owner, DOC)
    _load(index, queued, aid)
    if cause == "pages_off":
        switches["artifact_knowledge_spaces"] = False
    else:
        _config(monkeypatch, max_sections=2)

    best = _api_best(c, owner, aid)

    assert best["heading"].endswith("Habitat")
    _unaddressed(best, "unavailable" if cause == "pages_off" else "too_many_sections")
    assert queued == []


@pytest.mark.parametrize("change", ["page_trashed", "pages_switched_off"])
def test_a_page_hit_that_stops_being_eligible_mid_request_loses_its_whole_best_section(
    change, state_backend, seeded_app_both, index, switches, queued, monkeypatch
):
    _skip_unless_pg(state_backend)
    c, owner = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid = _publish(c, owner, "# Plan\nIntro words.\n")
    page_id = _page(c, owner, aid, "# Booking\nThe capybara lives by the river.\n")
    _load(index, queued, aid)

    def change_it() -> None:
        if change == "page_trashed":
            assert c.delete(f"/api/artifacts/{aid}/pages/{page_id}", headers=owner).status_code == 204
            queued.clear()
        else:
            switches["artifact_knowledge_spaces"] = False

    _during_hydration(monkeypatch, change_it)

    best, row, _ = _search(_owner(), aid)

    assert best is None
    assert "capybara" not in (row.get("search_snippet") or "")
    assert queued == []


@pytest.mark.parametrize("deadline", ["enough", "exhausted"])
def test_the_reranker_picks_the_best_section_unless_the_deadline_leaves_no_time(
    deadline, state_backend, seeded_app_both, index, switches, queued, monkeypatch
):
    _skip_unless_pg(state_backend)
    from src.artifacts import search_models, semantic_search
    from src.artifacts.search_models import RerankerConfig

    c, owner = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid = _publish(c, owner, TWO)
    _load(index, queued, aid)
    config = RerankerConfig(url="http://127.0.0.1:9/rerank", model="r", prompt_template="", timeout_ms=5000, top_n=20)
    calls: list[list[str]] = []

    def post(url, body, until, mode, allowance, endpoint, parse, provider):
        calls.append(body["documents"])
        return parse(
            {
                "results": [
                    {"index": i, "relevance_score": 1.0 if "zebra" in d else 0.1}
                    for i, d in enumerate(body["documents"])
                ]
            }
        )

    monkeypatch.setattr(semantic_search, "reranker_config", lambda: config)
    monkeypatch.setattr(search_models, "_checked", post)
    if deadline == "exhausted":
        monkeypatch.setattr(semantic_search, "HYDRATION_RESERVE_MS", 10**9)

    best, _, outcome = _search(_owner(), aid)

    assert {"candidates", "score", "section_rerank", "address"} <= set(outcome.stages)
    if deadline == "enough":
        assert best["heading"].endswith("Diet")
        assert any(len(documents) == 3 and sum("capybara" in d for d in documents) == 2 for documents in calls)
        assert outcome.partial is False
    else:
        assert best["heading"].endswith("Habitat")
        assert calls == [] and outcome.partial is True
    assert best["section_id"] and best["address_unavailable"] is None


@pytest.mark.parametrize("failure", ["deadline_spent", "lookup_error"])
def test_when_the_address_stage_cannot_finish_no_unverified_page_snippet_survives(
    failure, state_backend, seeded_app_both, index, switches, queued, monkeypatch
):
    _skip_unless_pg(state_backend)
    import sqlalchemy as sa

    from src.artifacts import section_edit, semantic_search

    c, owner = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    paged = _publish(c, owner, "# Plan\nIntro words.\n")
    page_id = _page(c, owner, paged, "# Booking\nThe capybara lives by the river.\n")
    home = _publish(c, owner, DOC)
    _load(index, queued, paged, home)
    if failure == "deadline_spent":
        monkeypatch.setattr(semantic_search, "SNIPPET_FLOOR_MS", 10**9)
    else:

        def trash() -> None:
            assert c.delete(f"/api/artifacts/{paged}/pages/{page_id}", headers=owner).status_code == 204
            queued.clear()

        def broken(keys):
            raise sa.exc.OperationalError("SELECT", {}, Exception("connection lost"))

        _during_hydration(monkeypatch, trash)
        monkeypatch.setattr(section_edit, "lookup_maps", broken)

    page_best, page_row, outcome = _search(_owner(), paged)
    home_best, _, _ = _search(_owner(), home)

    assert page_best is None
    assert "capybara" not in (page_row.get("search_snippet") or "")
    assert home_best["heading"].endswith("Habitat")
    _unaddressed(home_best, "unavailable")
    assert outcome.mode == "semantic" and outcome.partial is (failure == "deadline_spent")
    assert queued == []


def test_a_failed_reindex_request_stops_further_requests_and_marks_the_answer_partial(
    state_backend, seeded_app_both, index, switches, queued, monkeypatch, pg_engine
):
    _skip_unless_pg(state_backend)
    import sqlalchemy as sa

    from src.artifacts import links

    c, owner = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    ids = [_publish(c, owner, DOC) for _ in range(2)]
    _load(index, queued, *ids)
    with pg_engine.begin() as conn:
        conn.execute(sa.text("DELETE FROM artifact_revision_outlines WHERE artifact_id = ANY(:ids)"), {"ids": ids})
    calls: list[tuple[str | None, bool]] = []

    def failing(artifact_id=None, **kw):
        calls.append((artifact_id, kw.get("strict", False)))
        raise sa.exc.OperationalError("INSERT", {}, Exception("canceling statement due to statement timeout"))

    monkeypatch.setattr(links, "enqueue_index", failing)

    best, _, outcome = _search(_owner(), ids[0])

    _unaddressed(best, "stale")
    assert len(calls) == 1 and calls[0][1] is True
    assert outcome.partial is True


def test_more_than_five_stale_results_queue_five_artifacts_and_one_sweep(
    state_backend, seeded_app_both, index, switches, queued, monkeypatch, pg_engine
):
    _skip_unless_pg(state_backend)
    import sqlalchemy as sa

    from src.artifacts import links

    c, owner = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    ids = [_publish(c, owner, DOC) for _ in range(6)]
    _load(index, queued, *ids)
    with pg_engine.begin() as conn:
        conn.execute(sa.text("DELETE FROM artifact_revision_outlines WHERE artifact_id = ANY(:ids)"), {"ids": ids})
    calls: list[str | None] = []
    monkeypatch.setattr(links, "enqueue_index", lambda artifact_id=None, **kw: calls.append(artifact_id))

    for aid in ids:
        _unaddressed(_search(_owner(), aid)[0], "stale")
        targeted = [call for call in calls if call is not None]
        assert len(targeted) == len(set(targeted)) == 5 and set(targeted) <= set(ids)
        assert calls.count(None) == 1
        calls.clear()


def test_a_fallback_window_over_a_sound_map_is_unavailable_and_queues_nothing(
    state_backend, seeded_app_both, index, switches, queued, pg_engine
):
    _skip_unless_pg(state_backend)
    import sqlalchemy as sa

    c, owner = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid = _publish(c, owner, DOC)
    _load(index, queued, aid)
    with pg_engine.begin() as conn:
        conn.execute(
            sa.text(
                "UPDATE artifact_search_sections SET origin = 'fallback', section_id = NULL, section_sha256 = NULL "
                "WHERE artifact_id = :id"
            ),
            {"id": aid},
        )

    best = _api_best(c, owner, aid)

    assert best["heading"].endswith("Habitat")
    _unaddressed(best, "unavailable")
    assert queued == []


def test_the_section_rerank_sends_at_most_top_n_windows_from_the_first_results_in_order(
    state_backend, seeded_app_both, index, switches, queued, monkeypatch
):
    _skip_unless_pg(state_backend)
    from src.artifacts import search_models, semantic_search
    from src.artifacts.search_models import RerankerConfig

    c, owner = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    first = _publish(c, owner, TWO)
    second = _publish(c, owner, TWO.replace("# Plan", "# Other"))
    _load(index, queued, first, second)
    config = RerankerConfig(url="http://127.0.0.1:9/rerank", model="r", prompt_template="", timeout_ms=5000, top_n=3)
    calls: list[list[str]] = []

    def post(url, body, until, mode, allowance, endpoint, parse, provider):
        calls.append(body["documents"])
        return parse({"results": [{"index": i, "relevance_score": 0.5} for i in range(len(body["documents"]))]})

    monkeypatch.setattr(semantic_search, "reranker_config", lambda: config)
    monkeypatch.setattr(search_models, "_checked", post)

    _, _, outcome = _search(_owner(), first)

    lead = outcome.rows[0]["title"]
    assert len(calls[-1]) == 3 and all(document.startswith(lead) for document in calls[-1])


def test_a_drop_decided_before_a_later_lookup_fails_still_holds(
    state_backend, seeded_app_both, index, switches, queued, monkeypatch
):
    _skip_unless_pg(state_backend)
    import sqlalchemy as sa

    from src.artifacts import section_edit
    from src.repositories.artifacts_pg import ArtifactsPgRepository

    c, owner = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    moved = _publish(c, owner, DOC)
    kept = _publish(c, owner, DOC)
    _load(index, queued, moved, kept)
    real = ArtifactsPgRepository.get_many
    done: list[bool] = []

    def reread(self, artifact_ids):
        if not done:
            done.append(True)
            made = c.post(
                f"/api/artifacts/{moved}/versions",
                json={"markdown": "# Plan\nRewritten.\n", "base_version": 1},
                headers=owner,
            )
            assert made.status_code == 201, made.text
        return real(self, artifact_ids)

    def broken(keys):
        raise sa.exc.OperationalError("SELECT", {}, Exception("connection lost"))

    monkeypatch.setattr(ArtifactsPgRepository, "get_many", reread)
    monkeypatch.setattr(section_edit, "lookup_maps", broken)

    moved_best, moved_row, outcome = _search(_owner(), moved)
    kept_row = next(row for row in outcome.rows if row["id"] == kept)

    assert moved_best is None
    assert "capybara" not in (moved_row.get("search_snippet") or "")
    _unaddressed(kept_row["best_section"], "unavailable")
    assert outcome.mode == "semantic"


def test_a_snippet_lookup_without_a_pooled_connection_keeps_the_semantic_answer(
    state_backend, seeded_app_both, index, switches, queued, monkeypatch
):
    _skip_unless_pg(state_backend)
    import sqlalchemy as sa

    from src.repositories.artifacts_pg import ArtifactsPgRepository

    c, owner = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid = _publish(c, owner, "# Plan\nIntro words.\n")
    page_id = _page(c, owner, aid, "# Booking\nThe capybara lives by the river.\n")
    _load(index, queued, aid)

    def trash() -> None:
        assert c.delete(f"/api/artifacts/{aid}/pages/{page_id}", headers=owner).status_code == 204

    def no_connection(self, ids, query):
        raise sa.exc.TimeoutError("QueuePool limit reached")

    _during_hydration(monkeypatch, trash)
    monkeypatch.setattr(ArtifactsPgRepository, "search_snippets", no_connection)

    best, row, outcome = _search(_owner(), aid)

    assert best is None and row.get("search_snippet") is None
    assert outcome.mode == "semantic" and outcome.partial is True


def test_the_search_gate_gives_the_same_answer_as_the_section_read_gate(state_backend, seeded_app_both, switches):
    _skip_unless_pg(state_backend)
    from app.auth.session_principal import AgentPrincipal
    from src.artifacts.pages import resolve_page
    from src.artifacts.section_access import may_address_many, may_address_sections
    from src.artifacts.service import service
    from src.repositories import agents_repo, artifact_pages_repo, artifacts_repo, users_repo

    c, owner = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid = _publish(c, owner, DOC)
    elsewhere = _publish(c, owner, DOC)
    page = _page(c, owner, aid, DOC)
    for uid in ("manager9", "reader9", "stranger9"):
        users_repo().create(id=uid, email=f"{uid}@test.com", name=uid)
    with artifacts_repo().engine.begin() as conn:
        import sqlalchemy as sa

        conn.execute(
            sa.text(
                "INSERT INTO artifact_user_grants (artifact_id, user_id, level) VALUES (:a, 'manager9', 'manage'), "
                "(:a, 'reader9', 'read')"
            ),
            {"a": aid},
        )
    for agent in ("granted-agent", "plain-agent", "outside-agent"):
        agents_repo().create(id=agent, owner_user_id="analyst1", name=agent, slug=agent)

    def agent(agent_id: str, artifacts: set[str]) -> dict:
        principal = AgentPrincipal(
            session_id="parity",
            agent_id=agent_id,
            owner_user_id="analyst1",
            owner_email="analyst@test.com",
            intersection={"artifact": frozenset(artifacts)},
        )
        return {"id": "analyst1", "agent_id": agent_id, "principal": principal}

    svc = service()
    from src.artifacts.content_access import ArtifactContentAccess

    access = ArtifactContentAccess(svc)
    access.grant(actor={"id": "analyst1"}, artifact_id=aid, agent_id="granted-agent")
    access.grant(actor={"id": "analyst1"}, artifact_id=aid, agent_id="outside-agent")
    callers = {
        "owner": {"id": "analyst1", "email": "analyst@test.com", "is_admin": False},
        "manager": {"id": "manager9", "email": "manager9@test.com", "is_admin": False},
        "reader": {"id": "reader9", "email": "reader9@test.com", "is_admin": False},
        "stranger": {"id": "stranger9", "email": "stranger9@test.com", "is_admin": False},
        "admin": {"id": "admin1", "email": "admin@test.com", "is_admin": True},
        "granted_agent": agent("granted-agent", {aid}),
        "plain_agent": agent("plain-agent", {aid}),
        "outside_agent": agent("outside-agent", {elsewhere}),
    }
    artifact = svc.repo.get(aid)
    home = resolve_page(artifact, "home")
    sub = resolve_page(artifact, page)
    sub_row = artifact_pages_repo().get(aid, page)

    got: dict[tuple[str, str], tuple[bool, bool]] = {}
    for name, actor in callers.items():
        for label, ref, row in (("home", home, None), ("page", sub, sub_row)):
            got[(name, label)] = (
                may_address_sections(svc, actor, artifact, ref, row),
                may_address_many(svc, actor, [(artifact, ref, row)])[0],
            )

    assert {key: pair for key, pair in got.items() if pair[0] != pair[1]} == {}
    assert got[("owner", "home")] == (True, True) and got[("owner", "page")] == (True, True)
    assert got[("reader", "home")] == (False, False) and got[("reader", "page")] == (True, True)
    assert got[("stranger", "home")] == (False, False) and got[("stranger", "page")] == (False, False)
    assert got[("granted_agent", "home")] == (True, True)
    assert got[("plain_agent", "home")] == (False, False)
    assert got[("outside_agent", "home")] == (False, False)


def test_a_withheld_admin_gets_the_same_search_answer_as_the_section_read_gate(
    state_backend, seeded_app_both, switches, super_admin_on
):
    _skip_unless_pg(state_backend)
    from src.artifacts.pages import resolve_page
    from src.artifacts.section_access import may_address_many, may_address_sections
    from src.artifacts.service import service

    c, owner = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid = _publish(c, owner, DOC)
    svc = service()
    artifact = svc.repo.get(aid)
    home = resolve_page(artifact, "home")
    admin = {"id": "admin1", "email": "admin@test.com", "is_admin": True}

    assert may_address_many(svc, admin, [(artifact, home, None)]) == [True]
    super_admin_on(["root@test.com"])

    assert [may_address_sections(svc, admin, artifact, home)] == may_address_many(svc, admin, [(artifact, home, None)])


def test_the_list_command_prints_the_page_id_with_the_address_of_a_titled_page_match(monkeypatch):
    import httpx

    import cli.commands.artifact as artifact_mod
    from cli.main import app
    from tests._cli import CliRunner

    row = {
        "id": "art_1",
        "status": "final",
        "title": "Handbook",
        "best_section": {
            "heading": "Travel > Hotels",
            "page_id": "ap_page1",
            "page_title": "Travel",
            "section_id": "sec_1",
            "revision": 3,
            "section_sha256": "abc",
        },
    }
    body = {"data": [row], "total": 1, "limit": 20, "offset": 0, "view": "all", "search_mode": "semantic"}

    asked: list[tuple[str, dict]] = []

    def fake_get(path, **kwargs):
        asked.append((path, dict(kwargs.get("params") or {})))
        return httpx.Response(200, json=body, request=httpx.Request("GET", f"http://agnes.test{path}"))

    monkeypatch.setattr(artifact_mod, "api_get", fake_get)
    result = CliRunner().invoke(app, ["artifact", "list", "hotels"])

    assert result.exit_code == 0, result.output
    assert asked[0][0] == "/api/artifacts" and asked[0][1]["q"] == "hotels"
    assert "[sec_1 @ revision 3]" in result.output and "[page ap_page1]" in result.output
