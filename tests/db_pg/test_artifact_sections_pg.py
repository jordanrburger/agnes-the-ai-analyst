from __future__ import annotations

import threading

import pytest

from src.artifacts.errors import ArtifactError
from tests.db_pg.test_artifact_import_pg import (  # noqa: F401
    _artifacts_env,
    _auth,
    _knowledge,
    _one,
    _pg,
    _service,
    _sql,
    fake_store,
)

pytestmark = pytest.mark.pg_only

OWNER = {"id": "analyst1", "agent_id": None, "level": "owner"}
DOC = "intro\n# Alpha\none\n## Child\nkid\n# Beta\ntwo\n"
KINDS = pytest.mark.parametrize("kind", ["home", "page"])


def _base(aid: str, page: str) -> str:
    return f"/api/artifacts/{aid}/pages/{page}"


def _setup(c, tok, kind: str, markdown: str = DOC) -> tuple[str, str]:
    aid = c.post("/api/artifacts", json={"markdown": markdown}, headers=tok).json()["id"]
    if kind == "home":
        return aid, "home"
    made = c.post(f"/api/artifacts/{aid}/pages", json={"title": "Sub", "markdown": markdown}, headers=tok)
    assert made.status_code == 201, made.text
    return aid, made.json()["id"]


def _outline(c, tok, aid: str, page: str, **params) -> dict:
    response = c.get(f"{_base(aid, page)}/outline", params=params, headers=tok)
    assert response.status_code == 200, response.text
    return response.json()


def _section(outline: dict, heading: str) -> dict:
    return next(row for row in outline["sections"] if row["heading"] == heading)


def _body(section: dict, markdown: str, *, base: int = 1, key: str = "key-1", **extra) -> dict:
    return {
        "expected_sha256": section["sha256"],
        "markdown": markdown,
        "base_version": base,
        "idempotency_key": key,
        **extra,
    }


def _put(c, tok, aid: str, page: str, section: dict, body: dict):
    return c.put(f"{_base(aid, page)}/sections/{section['id']}", json=body, headers=tok)


def _text(c, tok, aid: str, page: str) -> str:
    return c.get(f"{_base(aid, page)}/content", headers=tok).json()["content"]


def _live_count(aid: str, page: str) -> int:
    if page == "home":
        return _one("SELECT count(*) FROM artifact_versions WHERE artifact_id = :a AND state = 'live'", a=aid)
    return _one("SELECT count(*) FROM artifact_page_versions WHERE page_id = :p AND state = 'live'", p=page)


def _publish_whole(c, tok, aid: str, page: str, markdown: str, base: int) -> None:
    url = f"/api/artifacts/{aid}/versions" if page == "home" else f"{_base(aid, page)}/versions"
    made = c.post(url, json={"markdown": markdown, "base_version": base}, headers=tok)
    assert made.status_code == 201, made.text


def _editor():
    from src.artifacts.pages import ArtifactPagesService
    from src.artifacts.section_edit import SectionEditor

    return SectionEditor(ArtifactPagesService(_service()))


def _call(aid: str, page: str, section: dict, markdown: str, *, actor=OWNER, base: int = 1, key: str = "key-1"):
    return _editor().replace(
        actor=actor,
        artifact_id=aid,
        page_id=page,
        section_id=section["id"],
        expected_sha256=section["sha256"],
        markdown=markdown,
        base_version=base,
        idempotency_key=key,
    )


def _gate(monkeypatch):
    from src.artifacts.service import ArtifactsService

    entered, release = threading.Event(), threading.Event()
    real = ArtifactsService._upload_version_blobs

    def gated(self, **kwargs):
        if kwargs["source_key"] and kwargs["source_key"].endswith("/v2/source.md"):
            entered.set()
            assert release.wait(30)
        return real(self, **kwargs)

    monkeypatch.setattr(ArtifactsService, "_upload_version_blobs", gated)
    return entered, release


def _spawn(fn):
    out: dict = {}

    def run() -> None:
        try:
            out["value"] = fn()
        except Exception as exc:  # noqa: BLE001
            out["error"] = exc

    worker = threading.Thread(target=run)
    worker.start()
    return worker, out


@KINDS
def test_a_replacement_publishes_a_full_revision_and_leaves_the_other_sections_alone(
    kind, state_backend, seeded_app_both, monkeypatch
):
    _pg(state_backend)
    _knowledge(monkeypatch)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid, page = _setup(c, tok, kind)
    first = _outline(c, tok, aid, page)
    alpha = _section(first, "Alpha")

    response = _put(c, tok, aid, page, alpha, _body(alpha, "# Alpha two\nnew\n## Child\nkid two\n"))

    assert response.status_code == 200, response.text
    saved = response.json()
    assert (saved["revision"], saved["head_version"], saved["replayed"]) == (2, 2, False)
    assert saved["section"]["id"] == alpha["id"]
    assert _text(c, tok, aid, page) == "intro\n# Alpha two\nnew\n## Child\nkid two\n# Beta\ntwo\n"
    second = _outline(c, tok, aid, page)
    assert second["version"] == 2
    for heading in ("Beta", "Child"):
        assert _section(second, heading)["id"] == _section(first, heading)["id"]
    assert _section(second, "Beta")["sha256"] == _section(first, "Beta")["sha256"]
    assert _live_count(aid, page) == 2


@KINDS
def test_a_retry_after_a_lost_response_returns_the_first_revision_even_when_the_head_moved(
    kind, state_backend, seeded_app_both, monkeypatch
):
    _pg(state_backend)
    _knowledge(monkeypatch)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid, page = _setup(c, tok, kind)
    beta = _section(_outline(c, tok, aid, page), "Beta")
    body = _body(beta, "# Beta\nchanged\n")

    first = _put(c, tok, aid, page, beta, body).json()
    again = _put(c, tok, aid, page, beta, body).json()
    assert (again["revision"], again["replayed"], again["section"]) == (first["revision"], True, first["section"])

    _publish_whole(c, tok, aid, page, "# Moved on\n", 2)
    later = _put(c, tok, aid, page, beta, body)

    assert later.status_code == 200, later.text
    assert (later.json()["revision"], later.json()["replayed"]) == (2, True)
    assert later.json()["section"] == first["section"]
    assert _live_count(aid, page) == 3


@KINDS
def test_the_same_key_with_other_text_is_not_a_replay(kind, state_backend, seeded_app_both, monkeypatch):
    _pg(state_backend)
    _knowledge(monkeypatch)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid, page = _setup(c, tok, kind)
    beta = _section(_outline(c, tok, aid, page), "Beta")
    assert _put(c, tok, aid, page, beta, _body(beta, "# Beta\nfirst\n")).status_code == 200

    other = _put(c, tok, aid, page, beta, _body(beta, "# Beta\nsecond\n"))

    assert other.status_code == 409
    assert other.json()["detail"]["error"] == "section_conflict"
    assert _text(c, tok, aid, page).endswith("# Beta\nfirst\n")
    assert _live_count(aid, page) == 2


@KINDS
def test_an_upload_that_failed_midway_is_retried_with_the_same_key_into_one_revision(
    kind,
    state_backend,
    seeded_app_both,
    monkeypatch,
    fake_store,  # noqa: F811
):
    _pg(state_backend)
    _knowledge(monkeypatch)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid, page = _setup(c, tok, kind)
    beta = _section(_outline(c, tok, aid, page), "Beta")
    body = _body(beta, "# Beta\nchanged\n")

    fake_store.fail_put = True
    failed = _put(c, tok, aid, page, beta, body)
    fake_store.fail_put = False

    assert failed.status_code >= 500
    assert _live_count(aid, page) == 1
    assert _text(c, tok, aid, page) == DOC
    retried = _put(c, tok, aid, page, beta, body)
    assert retried.status_code == 200, retried.text
    assert retried.json()["replayed"] is False
    assert _live_count(aid, page) == 2
    assert _put(c, tok, aid, page, beta, body).json()["replayed"] is True


@KINDS
def test_identical_requests_at_the_same_time_make_exactly_one_revision(
    kind, state_backend, seeded_app_both, monkeypatch
):
    _pg(state_backend)
    _knowledge(monkeypatch)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid, page = _setup(c, tok, kind)
    beta = _section(_outline(c, tok, aid, page), "Beta")
    start = threading.Barrier(2)

    def attempt():
        start.wait(30)
        return _call(aid, page, beta, "# Beta\nchanged\n")

    workers = [_spawn(attempt) for _ in range(2)]
    for worker, _ in workers:
        worker.join(60)

    results = [out for _, out in workers]
    for out in results:
        if "error" in out:
            assert isinstance(out["error"], ArtifactError) and out["error"].code == "publish_in_progress", out
        else:
            assert out["value"]["revision"] == 2
    assert any("value" in out for out in results)
    assert _live_count(aid, page) == 2
    assert _call(aid, page, beta, "# Beta\nchanged\n")["replayed"] is True


@KINDS
def test_two_writers_on_different_sections_lose_nothing(kind, state_backend, seeded_app_both, monkeypatch):
    _pg(state_backend)
    _knowledge(monkeypatch)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid, page = _setup(c, tok, kind)
    outline = _outline(c, tok, aid, page)
    start = threading.Barrier(2)

    def writer(heading: str, text: str):
        section = _section(outline, heading)
        start.wait(30)
        for _ in range(20):
            try:
                return _call(aid, page, section, text, key=f"k-{heading}")
            except ArtifactError as exc:
                if exc.code != "publish_in_progress":
                    raise
                threading.Event().wait(0.2)
        raise AssertionError("never published")

    workers = [
        _spawn(lambda: writer("Alpha", "# Alpha\nALPHA-EDIT\n## Child\nkid\n")),
        _spawn(lambda: writer("Beta", "# Beta\nBETA-EDIT\n")),
    ]
    for worker, _ in workers:
        worker.join(90)

    assert all("error" not in out for _, out in workers), [out for _, out in workers]
    text = _text(c, tok, aid, page)
    assert "ALPHA-EDIT" in text and "BETA-EDIT" in text
    assert _live_count(aid, page) == 3


@KINDS
def test_a_revision_in_flight_is_a_retryable_conflict_not_a_spin(kind, state_backend, seeded_app_both, monkeypatch):
    _pg(state_backend)
    _knowledge(monkeypatch)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid, page = _setup(c, tok, kind)
    outline = _outline(c, tok, aid, page)
    alpha, beta = _section(outline, "Alpha"), _section(outline, "Beta")
    entered, release = _gate(monkeypatch)
    slow, slow_out = _spawn(lambda: _call(aid, page, alpha, "# Alpha\nslow\n## Child\nkid\n", key="slow"))
    try:
        assert entered.wait(30)
        blocked = _put(c, tok, aid, page, beta, _body(beta, "# Beta\nfast\n", key="fast"))
        assert blocked.status_code == 409
        assert blocked.json()["detail"]["error"] == "publish_in_progress"
        waiting = _put(c, tok, aid, page, alpha, _body(alpha, "# Alpha\nslow\n## Child\nkid\n", key="slow"))
        assert waiting.status_code == 409 and waiting.json()["detail"]["error"] == "publish_in_progress"
    finally:
        release.set()
        slow.join(60)
    assert "error" not in slow_out, slow_out
    assert _live_count(aid, page) == 2


@KINDS
def test_turning_the_switch_off_during_the_upload_publishes_nothing(kind, state_backend, seeded_app_both, monkeypatch):
    _pg(state_backend)
    _knowledge(monkeypatch)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid, page = _setup(c, tok, kind)
    beta = _section(_outline(c, tok, aid, page), "Beta")
    entered, release = _gate(monkeypatch)
    worker, out = _spawn(lambda: _call(aid, page, beta, "# Beta\nchanged\n"))
    try:
        assert entered.wait(30)
        _knowledge(monkeypatch, on=False)
    finally:
        release.set()
        worker.join(60)

    assert "error" in out and isinstance(out["error"], ArtifactError), out
    _knowledge(monkeypatch, on=True)
    assert _live_count(aid, page) == 1
    assert _text(c, tok, aid, page) == DOC
    again = _put(c, tok, aid, page, beta, _body(beta, "# Beta\nchanged\n"))
    assert again.status_code == 200, again.text
    assert _live_count(aid, page) == 2


@KINDS
@pytest.mark.parametrize("state", ["final", "trashed"])
def test_losing_the_right_to_edit_during_the_upload_publishes_nothing(
    kind, state, state_backend, seeded_app_both, monkeypatch
):
    _pg(state_backend)
    _knowledge(monkeypatch)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid, page = _setup(c, tok, kind)
    beta = _section(_outline(c, tok, aid, page), "Beta")
    entered, release = _gate(monkeypatch)
    worker, out = _spawn(lambda: _call(aid, page, beta, "# Beta\nchanged\n"))
    try:
        assert entered.wait(30)
        _sql("UPDATE artifacts SET status = :s WHERE id = :a", s=state, a=aid)
    finally:
        release.set()
        worker.join(60)

    assert "error" in out and isinstance(out["error"], ArtifactError), out
    assert _live_count(aid, page) == 1
    assert _one("SELECT count(*) FROM artifact_revision_outlines WHERE artifact_id = :a AND revision = 2", a=aid) == 0


@KINDS
def test_an_agent_with_a_content_grant_can_replace_a_section_until_it_is_revoked(
    kind, state_backend, seeded_app_both, monkeypatch
):
    _pg(state_backend)
    _knowledge(monkeypatch)
    from app.auth.session_principal import AgentPrincipal
    from src.artifacts.content_access import ArtifactContentAccess
    from src.artifacts.errors import InsufficientLevel
    from src.repositories import agents_repo

    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid, page = _setup(c, tok, kind)
    beta = _section(_outline(c, tok, aid, page), "Beta")
    agents_repo().create(id="section-agent", owner_user_id="analyst1", name="Section agent", slug="section-agent")
    principal = AgentPrincipal(
        session_id="test",
        agent_id="section-agent",
        owner_user_id="analyst1",
        owner_email="analyst@test.com",
        intersection={"artifact": frozenset({aid})},
    )
    agent = {"id": "analyst1", "agent_id": "section-agent", "principal": principal}
    access = ArtifactContentAccess(_service())
    with pytest.raises(InsufficientLevel):
        _call(aid, page, beta, "# Beta\nno grant\n", actor=agent)

    access.grant(actor=OWNER, artifact_id=aid, agent_id="section-agent")
    saved = _call(aid, page, beta, "# Beta\nby agent\n", actor=agent)
    assert saved["revision"] == 2
    assert _text(c, tok, aid, page).endswith("# Beta\nby agent\n")

    access.revoke(actor=OWNER, artifact_id=aid, agent_id="section-agent")
    newer = _section(_outline(c, tok, aid, page), "Beta")
    with pytest.raises(InsufficientLevel):
        _call(aid, page, newer, "# Beta\nafter revoke\n", actor=agent, base=2, key="key-2")


def test_a_pinned_home_is_edited_at_the_newest_live_revision(state_backend, seeded_app_both, monkeypatch):
    _pg(state_backend)
    _knowledge(monkeypatch)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid, page = _setup(c, tok, "home")
    _publish_whole(c, tok, aid, page, DOC + "more\n", 1)
    assert c.put(f"/api/artifacts/{aid}/head", json={"mode": "pinned", "number": 1}, headers=tok).status_code == 200
    beta = _section(_outline(c, tok, aid, page, version=2), "Beta")

    response = _put(c, tok, aid, page, beta, _body(beta, "# Beta\nchanged\nmore\n", base=2))

    assert response.status_code == 200, response.text
    saved = response.json()
    assert (saved["revision"], saved["head_version"], saved["head_pinned"]) == (3, 1, True)
    assert _outline(c, tok, aid, page)["version"] == 1
    assert _outline(c, tok, aid, page, version=3)["version"] == 3


def test_deleting_a_home_revision_removes_its_outline(state_backend, seeded_app_both, monkeypatch):
    _pg(state_backend)
    _knowledge(monkeypatch)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid, page = _setup(c, tok, "home")
    _publish_whole(c, tok, aid, page, DOC + "more\n", 1)
    _outline(c, tok, aid, page, version=1)
    count = "SELECT count(*) FROM artifact_revision_outlines WHERE artifact_id = :a AND revision = 1"
    assert _one(count, a=aid) == 1

    assert c.delete(f"/api/artifacts/{aid}/versions/1", headers=tok).status_code == 204

    assert _one(count, a=aid) == 0


@KINDS
def test_a_page_over_the_section_limit_is_remembered_and_recomputed_when_the_limit_grows(
    kind, state_backend, seeded_app_both, monkeypatch
):
    _pg(state_backend)
    _knowledge(monkeypatch)
    monkeypatch.setattr("src.artifacts.sections.max_sections", lambda: 2)
    monkeypatch.setattr("src.artifacts.section_edit.max_sections", lambda: 2)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid, page = _setup(c, tok, kind)

    outline = _outline(c, tok, aid, page)
    assert (outline["status"], outline["sections"]) == ("too_many", [])
    row = "SELECT created_at, status, section_count FROM artifact_revision_outlines WHERE page_id = :p AND revision = 1"
    canonical = outline["canonical_id"]
    before = _sql(row, p=canonical)
    assert _outline(c, tok, aid, page)["status"] == "too_many"
    assert _sql(row, p=canonical) == before and before[0]["section_count"] == 4
    refused = c.put(
        f"{_base(aid, page)}/sections/sec_0123456789abcdef", json=_body({"sha256": "0" * 64}, "# x\n"), headers=tok
    )
    assert refused.status_code == 409 and refused.json()["detail"]["error"] == "section_limit"

    monkeypatch.setattr("src.artifacts.sections.max_sections", lambda: 100)
    monkeypatch.setattr("src.artifacts.section_edit.max_sections", lambda: 100)
    grown = _outline(c, tok, aid, page)
    assert grown["status"] == "ok" and len(grown["sections"]) == 4
    assert _sql(row, p=canonical)[0]["status"] == "ok"


def test_an_html_page_has_no_sections(state_backend, seeded_app_both, monkeypatch):
    _pg(state_backend)
    _knowledge(monkeypatch)
    monkeypatch.setattr("src.artifacts.spaces.require_reader_enabled", lambda: None)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid = c.post("/api/artifacts", json={"markdown": "# Home"}, headers=tok).json()["id"]
    made = c.post(
        f"/api/artifacts/{aid}/pages",
        json={"title": "Designed", "html": "<h1>Visual</h1>", "markdown_source": "# Visual\ntext\n"},
        headers=tok,
    )
    assert made.status_code == 201, made.text
    page = made.json()["id"]

    outline = _outline(c, tok, aid, page)

    assert (outline["status"], outline["sections"]) == ("no_source", [])
    refused = c.put(
        f"{_base(aid, page)}/sections/sec_0123456789abcdef", json=_body({"sha256": "0" * 64}, "# x\n"), headers=tok
    )
    assert refused.status_code == 409 and refused.json()["detail"]["error"] == "no_sections"


def test_with_the_switch_off_the_routes_are_gone_and_publishing_is_untouched(
    state_backend, seeded_app_both, monkeypatch
):
    _pg(state_backend)
    _knowledge(monkeypatch)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid, page = _setup(c, tok, "home")
    beta = _section(_outline(c, tok, aid, page), "Beta")
    _knowledge(monkeypatch, on=False)

    assert c.get(f"{_base(aid, page)}/outline", headers=tok).status_code == 404
    assert c.get(f"{_base(aid, page)}/sections/{beta['id']}", headers=tok).status_code == 404
    off = _put(c, tok, aid, page, beta, _body(beta, "# Beta\nx\n"))
    assert off.status_code == 404 and off.json()["detail"]["error"] == "artifact_knowledge_spaces_disabled"
    _publish_whole(c, tok, aid, page, "# Plain\n", 1)
    assert _one("SELECT count(*) FROM artifact_revision_outlines WHERE artifact_id = :a AND revision = 2", a=aid) == 0


def test_the_home_source_follows_the_editor_rule_and_a_subpage_the_reader_rule(
    state_backend, seeded_app_both, monkeypatch
):
    _pg(state_backend)
    _knowledge(monkeypatch)
    from tests.db_pg.test_artifacts_api_pg import _shared_with_reader

    c, owner = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    pub, reader = _shared_with_reader(c, owner, DOC)
    aid = pub["id"]
    sub = c.post(f"/api/artifacts/{aid}/pages", json={"title": "Sub", "markdown": DOC}, headers=owner).json()["id"]
    home_beta = _section(_outline(c, owner, aid, "home"), "Beta")
    sub_beta = _section(_outline(c, reader, aid, sub), "Beta")

    assert c.get(f"{_base(aid, 'home')}/outline", headers=reader).status_code == 403
    assert c.get(f"{_base(aid, 'home')}/sections/{home_beta['id']}", headers=reader).status_code == 403
    assert c.get(f"{_base(aid, sub)}/sections/{sub_beta['id']}", headers=reader).status_code == 200
    assert c.get(f"{_base(aid, 'home')}/sections/{home_beta['id']}", headers=owner).status_code == 200
    denied = _put(c, reader, aid, "home", home_beta, _body(home_beta, "# Beta\nx\n"))
    assert denied.status_code in (403, 404)
    assert _text(c, owner, aid, "home") == DOC
    missing = c.get(f"/api/artifacts/nonexistent-artifact/pages/home/sections/{home_beta['id']}", headers=reader)
    assert missing.status_code == 404


@KINDS
def test_revisions_without_a_stored_outline_share_the_ids_of_unchanged_sections(
    kind, state_backend, seeded_app_both, monkeypatch
):
    _pg(state_backend)
    _knowledge(monkeypatch)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid, page = _setup(c, tok, kind)
    _publish_whole(c, tok, aid, page, DOC, 1)
    _sql("DELETE FROM artifact_revision_outlines WHERE artifact_id = :a", a=aid)
    old = _outline(c, tok, aid, page, version=1)
    new = _outline(c, tok, aid, page, version=2)
    assert [row["id"] for row in old["sections"]] == [row["id"] for row in new["sections"]]
    assert len({row["id"] for row in new["sections"]}) == len(new["sections"])

    beta = _section(old, "Beta")
    replaced = _put(c, tok, aid, page, beta, _body(beta, "# Beta\nchanged\n", base=1))

    assert replaced.status_code == 200, replaced.text
    assert replaced.json()["revision"] == 3
    assert _section(_outline(c, tok, aid, page), "Alpha")["id"] == _section(old, "Alpha")["id"]


@KINDS
def test_a_corrected_retry_is_a_new_operation_and_an_exact_retry_is_not(
    kind, state_backend, seeded_app_both, monkeypatch
):
    _pg(state_backend)
    _knowledge(monkeypatch)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid, page = _setup(c, tok, kind)
    beta = _section(_outline(c, tok, aid, page), "Beta")
    body = _body(beta, "# Beta\nchanged\n", note="first note")
    assert _put(c, tok, aid, page, beta, body).json()["replayed"] is False

    assert _put(c, tok, aid, page, beta, body).json()["replayed"] is True
    corrected = _put(c, tok, aid, page, beta, {**body, "note": "corrected note"})
    assert corrected.status_code == 409
    assert corrected.json()["detail"]["error"] == "section_conflict"
    assert _live_count(aid, page) == 2


@KINDS
def test_title_keywords_and_the_summary_provenance_are_carried_to_the_new_revision(
    kind, state_backend, seeded_app_both, monkeypatch
):
    _pg(state_backend)
    _knowledge(monkeypatch)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid, page = _setup(c, tok, kind, "# Report\nintro\n## Part\nbody\n")
    table, where = (
        ("artifact_versions", "artifact_id = :k") if kind == "home" else ("artifact_page_versions", "page_id = :k")
    )
    key = aid if kind == "home" else page
    _sql(
        f"UPDATE {table} SET summary = 'Author words', summary_source = 'author', keywords = '[\"a\"]'::jsonb "
        f"WHERE {where} AND number = 1",
        k=key,
    )
    report = _section(_outline(c, tok, aid, page), "Report")

    assert _put(c, tok, aid, page, report, _body(report, "# Renamed\nintro\n## Part\nbody\n")).status_code == 200

    row = _sql(f"SELECT title, summary, summary_source, keywords FROM {table} WHERE {where} AND number = 2", k=key)[0]
    assert (row["summary"], row["summary_source"], row["keywords"]) == ("Author words", "author", ["a"])
    assert row["title"] == "Report" if kind == "home" else True

    _sql(f"UPDATE {table} SET summary_source = 'llm' WHERE {where} AND number = 2", k=key)
    renamed = _section(_outline(c, tok, aid, page), "Renamed")
    assert (
        _put(
            c, tok, aid, page, renamed, _body(renamed, "# Again\nintro\n## Part\nbody\n", base=2, key="k2")
        ).status_code
        == 200
    )
    third = _sql(f"SELECT summary, summary_source FROM {table} WHERE {where} AND number = 3", k=key)[0]
    expected = (None, None) if kind == "home" else ("Author words", "llm")
    assert (third["summary"], third["summary_source"]) == expected


def test_a_pinned_home_carries_the_keywords_of_the_revision_it_edits(state_backend, seeded_app_both, monkeypatch):
    _pg(state_backend)
    _knowledge(monkeypatch)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid, page = _setup(c, tok, "home")
    _publish_whole(c, tok, aid, page, DOC + "more\n", 1)
    _sql("UPDATE artifact_versions SET keywords = '[\"old\"]'::jsonb WHERE artifact_id = :a AND number = 1", a=aid)
    _sql("UPDATE artifact_versions SET keywords = '[\"current\"]'::jsonb WHERE artifact_id = :a AND number = 2", a=aid)
    assert c.put(f"/api/artifacts/{aid}/head", json={"mode": "pinned", "number": 1}, headers=tok).status_code == 200
    beta = _section(_outline(c, tok, aid, page, version=2), "Beta")

    assert _put(c, tok, aid, page, beta, _body(beta, "# Beta\nchanged\nmore\n", base=2)).status_code == 200

    keywords = "SELECT keywords FROM artifact_versions WHERE artifact_id = :a AND number = 3"
    assert _one(keywords, a=aid) == ["current"]


def test_two_agents_of_one_owner_never_share_a_receipt(state_backend, seeded_app_both, monkeypatch):
    _pg(state_backend)
    _knowledge(monkeypatch)
    from app.auth.session_principal import AgentPrincipal
    from src.artifacts.content_access import ArtifactContentAccess
    from src.repositories import agents_repo

    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid, page = _setup(c, tok, "home")
    beta = _section(_outline(c, tok, aid, page), "Beta")
    actors = []
    for name in ("agent-a", "agent-b"):
        agents_repo().create(id=name, owner_user_id="analyst1", name=name, slug=name)
        ArtifactContentAccess(_service()).grant(actor=OWNER, artifact_id=aid, agent_id=name)
        principal = AgentPrincipal(
            session_id="test",
            agent_id=name,
            owner_user_id="analyst1",
            owner_email="analyst@test.com",
            intersection={"artifact": frozenset({aid})},
        )
        actors.append({"id": "analyst1", "agent_id": name, "principal": principal})

    first = _call(aid, page, beta, "# Beta\nby a\n", actor=actors[0])
    assert first["replayed"] is False
    with pytest.raises(ArtifactError) as raised:
        _call(aid, page, beta, "# Beta\nby a\n", actor=actors[1])
    assert raised.value.code == "section_conflict"
    assert _call(aid, page, beta, "# Beta\nby a\n", actor=actors[0])["replayed"] is True


def test_lowering_the_limit_turns_a_stored_outline_into_a_refusal(state_backend, seeded_app_both, monkeypatch):
    _pg(state_backend)
    _knowledge(monkeypatch)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid, page = _setup(c, tok, "home")
    beta = _section(_outline(c, tok, aid, page), "Beta")
    monkeypatch.setattr("src.artifacts.sections.max_sections", lambda: 2)
    monkeypatch.setattr("src.artifacts.section_edit.max_sections", lambda: 2)

    assert _outline(c, tok, aid, page)["status"] == "too_many"
    refused = _put(c, tok, aid, page, beta, _body(beta, "# Beta\nx\n"))
    assert refused.status_code == 409 and refused.json()["detail"]["error"] == "section_limit"


@KINDS
def test_the_first_whole_page_publish_after_an_upgrade_keeps_the_ids_of_unchanged_sections(
    kind, state_backend, seeded_app_both, monkeypatch
):
    _pg(state_backend)
    _knowledge(monkeypatch)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid, page = _setup(c, tok, kind)
    _sql("DELETE FROM artifact_revision_outlines WHERE artifact_id = :a", a=aid)

    _publish_whole(c, tok, aid, page, DOC.replace("two", "three"), 1)

    first = _outline(c, tok, aid, page, version=1)
    second = _outline(c, tok, aid, page, version=2)
    for heading in ("Alpha", "Child", "Beta"):
        assert _section(second, heading)["id"] == _section(first, heading)["id"]
