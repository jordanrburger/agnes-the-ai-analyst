from __future__ import annotations

import json
import threading

import pytest

from src.artifacts.errors import ArtifactError
from tests.db_pg.test_artifact_import_pg import (  # noqa: F401
    _artifacts_env,
    _auth,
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


def _config(monkeypatch, *, max_sections: int | None = None, **features: bool) -> None:
    import copy

    from app import instance_config

    config = copy.deepcopy(instance_config.load_instance_config())
    config["features"] = {**(config.get("features") or {}), **features}
    if max_sections is not None:
        artifacts = config.setdefault("artifacts", {})
        artifacts["limits"] = {**(artifacts.get("limits") or {}), "max_sections_per_revision": max_sections}
    monkeypatch.setattr(instance_config, "_instance_config", config)


def _knowledge(monkeypatch, on: bool = True) -> None:
    _config(monkeypatch, artifact_knowledge_spaces=on)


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
    _config(monkeypatch, max_sections=2)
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

    _config(monkeypatch, max_sections=100)
    grown = _outline(c, tok, aid, page)
    assert grown["status"] == "ok" and len(grown["sections"]) == 4
    assert _sql(row, p=canonical)[0]["status"] == "ok"


def test_an_html_page_is_outlined_and_read_from_its_companion_but_never_replaced(
    state_backend, seeded_app_both, monkeypatch
):
    _pg(state_backend)
    _knowledge(monkeypatch)
    _config(monkeypatch, artifact_space_reader=True)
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

    assert (outline["status"], outline["source_kind"]) == ("ok", "html_companion")
    visual = _section(outline, "Visual")
    read = c.get(f"{_base(aid, page)}/sections/{visual['id']}", headers=tok)
    assert read.status_code == 200 and read.json()["content"] == "# Visual\ntext\n"
    assert read.json()["source_kind"] == "html_companion"
    refused = _put(c, tok, aid, page, visual, _body(visual, "# Visual\nother\n"))
    detail = refused.json()["detail"]
    assert refused.status_code == 409 and detail["error"] == "section_replace_unsupported"
    assert "publish a new revision of the Page" in detail["hint"]
    assert _live_count(aid, page) == 1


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
    _config(monkeypatch, max_sections=2)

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


MATH_DOC = "# A\nx\n\\[\n# B\n\\]\n# C\ny\n"
OUTLINE_ROW = (
    "SELECT status, parser_version, source_kind, parser_settings, section_count, sections "
    "FROM artifact_revision_outlines WHERE page_id = :p AND revision = :r"
)


def _stored(page_id: str, revision: int) -> dict:
    return _sql(OUTLINE_ROW, p=page_id, r=revision)[0]


def _html_home(c, tok, companion: str = DOC) -> tuple[str, str]:
    made = c.post("/api/artifacts", json={"html": "<h1>Alpha</h1>", "markdown_source": companion}, headers=tok)
    assert made.status_code == 201, made.text
    aid = made.json()["id"]
    return aid, _outline(c, tok, aid, "home")["canonical_id"]


def test_a_parser_one_no_source_row_of_an_html_home_is_rebuilt_and_its_sections_read_but_not_replaced(
    state_backend, seeded_app_both, monkeypatch
):
    _pg(state_backend)
    _knowledge(monkeypatch)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid, canonical = _html_home(c, tok)
    _sql(
        "UPDATE artifact_revision_outlines SET parser_version = 1, status = 'no_source', section_count = 0, "
        "sections = '[]'::jsonb, source_kind = NULL, parser_settings = NULL WHERE page_id = :p",
        p=canonical,
    )

    outline = _outline(c, tok, aid, "home")

    assert (outline["status"], outline["source_kind"], outline["parser_version"]) == ("ok", "html_companion", 2)
    stored = _stored(canonical, 1)
    assert (stored["status"], stored["parser_version"], stored["source_kind"]) == ("ok", 2, "html_companion")
    assert stored["parser_settings"] == {"math": False}
    beta = _section(outline, "Beta")
    read = c.get(f"{_base(aid, 'home')}/sections/{beta['id']}", headers=tok)
    assert read.status_code == 200 and read.json()["content"] == "# Beta\ntwo\n"
    refused = _put(c, tok, aid, "home", beta, _body(beta, "# Beta\nx\n"))
    detail = refused.json()["detail"]
    assert refused.status_code == 409 and detail["error"] == "section_replace_unsupported"
    assert "agnes artifact outline" in detail["hint"] and "agnes artifact edit" in detail["hint"]


def test_an_older_parser_never_overwrites_a_newer_map(state_backend, seeded_app_both, monkeypatch):
    _pg(state_backend)
    _knowledge(monkeypatch)
    from src.db_pg import get_engine
    from src.repositories import artifact_revision_outlines_repo

    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid, page = _setup(c, tok, "home")
    canonical = _outline(c, tok, aid, page)["canonical_id"]
    before = _stored(canonical, 1)

    with get_engine().begin() as conn:
        written = artifact_revision_outlines_repo().store(
            conn,
            aid,
            canonical,
            1,
            status="no_source",
            source_sha256=None,
            parser_version=1,
            section_count=0,
            sections=[],
            replace_stale=True,
        )

    assert written is False
    assert _stored(canonical, 1) == before


@KINDS
def test_a_section_replace_splices_and_records_with_the_settings_of_the_map_it_edits(
    kind, state_backend, seeded_app_both, monkeypatch
):
    _pg(state_backend)
    _config(monkeypatch, artifact_knowledge_spaces=True, artifact_web_editor=True)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid, page = _setup(c, tok, kind, MATH_DOC)
    outline = _outline(c, tok, aid, page)
    assert [row["heading"] for row in outline["sections"]] == ["A", "C"]
    _config(monkeypatch, artifact_knowledge_spaces=True, artifact_web_editor=False)
    gamma = _section(outline, "C")

    replaced = _put(c, tok, aid, page, gamma, _body(gamma, "# C\nchanged\n"))

    assert replaced.status_code == 200, replaced.text
    stored = _stored(outline["canonical_id"], 2)
    assert stored["parser_settings"] == {"math": True}
    assert [row["heading"] for row in stored["sections"]] == ["A", "C"]


def test_lazy_maps_get_the_same_ids_whichever_revision_is_materialized_first(
    state_backend, seeded_app_both, monkeypatch
):
    _pg(state_backend)
    _knowledge(monkeypatch)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid, page = _setup(c, tok, "page")
    _publish_whole(c, tok, aid, page, DOC.replace("kid", "child"), 1)
    orders = []
    for first, second in ((2, 1), (1, 2)):
        _sql("DELETE FROM artifact_revision_outlines WHERE artifact_id = :a", a=aid)
        ids = {}
        for number in (first, second):
            ids[number] = [row["id"] for row in _outline(c, tok, aid, page, version=number)["sections"]]
        orders.append(ids)

    assert orders[0] == orders[1]


def test_lookup_returns_only_current_parser_maps_and_applies_the_runtime_limit(
    state_backend, seeded_app_both, monkeypatch
):
    _pg(state_backend)
    _knowledge(monkeypatch)
    from src.artifacts.section_edit import lookup_maps

    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid, page = _setup(c, tok, "home")
    _publish_whole(c, tok, aid, page, DOC + "more\n", 1)
    canonical = _outline(c, tok, aid, page)["canonical_id"]
    _outline(c, tok, aid, page, version=1)
    _sql("UPDATE artifact_revision_outlines SET parser_version = 1 WHERE page_id = :p AND revision = 1", p=canonical)

    found = lookup_maps([(canonical, 1), (canonical, 2)])

    assert list(found) == [(canonical, 2)] and found[(canonical, 2)]["status"] == "ok"
    _config(monkeypatch, max_sections=2)
    lowered = lookup_maps([(canonical, 2)])[(canonical, 2)]
    assert (lowered["status"], lowered["sections"]) == ("too_many", [])
    assert _stored(canonical, 1)["parser_version"] == 1


def test_tampered_source_bytes_refuse_section_read_and_replace(state_backend, seeded_app_both, monkeypatch, request):
    _pg(state_backend)
    _knowledge(monkeypatch)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid, page = _setup(c, tok, "page")
    beta = _section(_outline(c, tok, aid, page), "Beta")
    key = _one("SELECT source_key FROM artifact_page_versions WHERE page_id = :p AND number = 1", p=page)
    request.getfixturevalue("fake_store").objects[key] = DOC.replace("two", "TWO").encode()

    read = c.get(f"{_base(aid, page)}/sections/{beta['id']}", headers=tok)
    replaced = _put(c, tok, aid, page, beta, _body(beta, "# Beta\nx\n"))

    assert read.status_code == 503 and read.json()["detail"]["error"] == "storage_failed"
    assert replaced.status_code == 503 and replaced.json()["detail"]["error"] == "storage_failed"
    assert _live_count(aid, page) == 1


def test_a_composed_artifact_records_its_reading_kind_at_publish_and_after_a_rebuild(
    state_backend, seeded_app_both, monkeypatch
):
    _pg(state_backend)
    _config(monkeypatch, artifact_knowledge_spaces=True, artifact_content_and_design_separation=True)
    from tests.db_pg.test_artifact_composed_pg import PARTS

    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    made = c.post("/api/artifacts", json={"title": "Plan", "parts": PARTS}, headers=tok)
    assert made.status_code == 201, made.text
    aid = made.json()["id"]
    from src.artifacts.pages import home_page_id

    canonical = home_page_id(aid)
    assert _stored(canonical, 1)["source_kind"] == "composed_reading"
    _sql("DELETE FROM artifact_revision_outlines WHERE page_id = :p", p=canonical)

    outline = _outline(c, tok, aid, "home")

    assert (outline["status"], outline["source_kind"]) == ("ok", "composed_reading")
    first = outline["sections"][0]
    read = c.get(f"{_base(aid, 'home')}/sections/{first['id']}", headers=tok)
    assert read.status_code == 200 and read.json()["source_kind"] == "composed_reading"
    refused = _put(c, tok, aid, "home", first, _body(first, "# Plan\n"))
    assert refused.status_code == 409 and refused.json()["detail"]["error"] == "section_replace_unsupported"


def test_concurrent_lazy_builds_of_one_revision_store_one_map(state_backend, seeded_app_both, monkeypatch):
    _pg(state_backend)
    _knowledge(monkeypatch)
    import src.artifacts.section_edit as module

    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid, page = _setup(c, tok, "page")
    _sql("DELETE FROM artifact_revision_outlines WHERE artifact_id = :a", a=aid)
    barrier = threading.Barrier(2)
    real = module.outline_of

    def paired(*args, **kwargs):
        barrier.wait(10)
        return real(*args, **kwargs)

    monkeypatch.setattr(module, "outline_of", paired)
    editor = _editor()
    workers = [_spawn(lambda: editor.outline(actor=OWNER, artifact_id=aid, page_id=page, version=1)) for _ in range(2)]
    for worker, _ in workers:
        worker.join(30)

    results = [out["value"] for _, out in workers]
    assert results[0]["sections"] == results[1]["sections"] and results[0]["status"] == "ok"
    assert _one("SELECT count(*) FROM artifact_revision_outlines WHERE page_id = :p", p=page) == 1


def test_the_settings_captured_before_the_upload_are_the_ones_recorded(state_backend, seeded_app_both, monkeypatch):
    _pg(state_backend)
    _config(monkeypatch, artifact_knowledge_spaces=True, artifact_web_editor=False)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid, page = _setup(c, tok, "home", MATH_DOC)
    canonical = _outline(c, tok, aid, page)["canonical_id"]
    entered, release = _gate(monkeypatch)
    worker, out = _spawn(lambda: _publish_whole(c, tok, aid, page, MATH_DOC + "more\n", 1))
    assert entered.wait(30)
    _config(monkeypatch, artifact_knowledge_spaces=True, artifact_web_editor=True)
    release.set()
    worker.join(30)

    assert "error" not in out
    stored = _stored(canonical, 2)
    assert stored["parser_settings"] == {"math": False}
    assert [row["heading"] for row in stored["sections"]] == ["A", "B", "C"]


def test_a_map_of_a_newer_parser_is_left_stored_and_the_outline_is_unavailable(
    state_backend, seeded_app_both, monkeypatch
):
    _pg(state_backend)
    _knowledge(monkeypatch)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid, page = _setup(c, tok, "page")
    beta = _section(_outline(c, tok, aid, page), "Beta")
    _sql("UPDATE artifact_revision_outlines SET parser_version = 99 WHERE page_id = :p", p=page)
    newer = _stored(page, 1)

    outline = c.get(f"{_base(aid, page)}/outline", headers=tok)
    read = c.get(f"{_base(aid, page)}/sections/{beta['id']}", headers=tok)

    for response in (outline, read):
        assert response.status_code == 503 and response.json()["detail"]["error"] == "outline_unavailable"
    assert _stored(page, 1) == newer


def test_section_addresses_need_the_page_of_the_same_artifact(state_backend, seeded_app_both, monkeypatch):
    _pg(state_backend)
    _knowledge(monkeypatch)
    from src.artifacts.pages import resolve_page
    from src.artifacts.section_access import may_address_sections
    from src.repositories import artifact_pages_repo

    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid, page = _setup(c, tok, "page")
    other_aid, other_page = _setup(c, tok, "page")
    svc = _service()
    artifact = svc.repo.get(aid)
    ref = resolve_page(artifact, page)

    assert may_address_sections(svc, OWNER, artifact, ref) is True
    assert may_address_sections(svc, OWNER, artifact, ref, artifact_pages_repo().get(aid, page)) is True
    assert may_address_sections(svc, OWNER, artifact, ref, artifact_pages_repo().get(other_aid, other_page)) is False


@KINDS
def test_the_first_publish_after_the_parser_upgrade_keeps_the_ids_of_unchanged_sections(
    kind, state_backend, seeded_app_both, monkeypatch
):
    _pg(state_backend)
    _knowledge(monkeypatch)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid, page = _setup(c, tok, kind)
    _publish_whole(c, tok, aid, page, DOC.replace("one", "one changed"), 1)
    before = _outline(c, tok, aid, page, version=2)
    _sql("UPDATE artifact_revision_outlines SET parser_version = 1 WHERE artifact_id = :a", a=aid)

    _publish_whole(c, tok, aid, page, DOC.replace("one", "one changed").replace("two", "three"), 2)

    after = _outline(c, tok, aid, page, version=3)
    for heading in ("Alpha", "Child", "Beta"):
        assert _section(after, heading)["id"] == _section(before, heading)["id"]


def test_an_older_map_written_during_a_lazy_build_is_upgraded_and_keeps_its_ids(
    state_backend, seeded_app_both, monkeypatch
):
    _pg(state_backend)
    _knowledge(monkeypatch)
    import src.artifacts.section_edit as module

    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid, page = _setup(c, tok, "page")
    first = _outline(c, tok, aid, page)
    old = _sql("SELECT * FROM artifact_revision_outlines WHERE page_id = :p", p=page)[0]
    _sql("DELETE FROM artifact_revision_outlines WHERE page_id = :p", p=page)
    real = module.outline_of

    def racing(*args, **kwargs):
        _sql(
            "INSERT INTO artifact_revision_outlines (artifact_id, page_id, revision, status, source_sha256, "
            "parser_version, section_count, sections) VALUES (:a, :p, 1, 'ok', :sha, 1, :n, CAST(:rows AS jsonb))",
            a=aid,
            p=page,
            sha=old["source_sha256"],
            n=old["section_count"],
            rows=json.dumps(old["sections"]),
        )
        return real(*args, **kwargs)

    monkeypatch.setattr(module, "outline_of", racing)

    outline = _outline(c, tok, aid, page)

    assert (outline["status"], outline["parser_version"]) == ("ok", 2)
    assert [row["id"] for row in outline["sections"]] == [row["id"] for row in first["sections"]]
    assert _stored(page, 1)["parser_version"] == 2


@KINDS
def test_identical_sibling_sections_keep_their_ids_when_an_older_parser_map_is_rebuilt(
    kind, state_backend, seeded_app_both, monkeypatch
):
    _pg(state_backend)
    _knowledge(monkeypatch)
    twins = "# A\nsame\n# A\nsame\n# B\nold\n"
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid, page = _setup(c, tok, kind, twins)
    before = _outline(c, tok, aid, page)
    _sql("UPDATE artifact_revision_outlines SET parser_version = 1 WHERE artifact_id = :a", a=aid)

    _publish_whole(c, tok, aid, page, twins.replace("old", "new"), 1)

    rebuilt = _outline(c, tok, aid, page, version=1)
    assert [row["id"] for row in rebuilt["sections"]] == [row["id"] for row in before["sections"]]
    published = _outline(c, tok, aid, page, version=2)
    assert _section(published, "B")["id"] == _section(before, "B")["id"]


def test_a_too_many_map_that_fits_the_current_limit_is_stale_and_rebuilt(state_backend, seeded_app_both, monkeypatch):
    _pg(state_backend)
    _knowledge(monkeypatch)
    from src.artifacts.section_edit import lookup_maps

    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid, page = _setup(c, tok, "page")
    _sql(
        "UPDATE artifact_revision_outlines SET status = 'too_many', section_count = 5, sections = '[]'::jsonb "
        "WHERE page_id = :p",
        p=page,
    )

    assert lookup_maps([(page, 1)]) == {}
    outline = _outline(c, tok, aid, page)

    assert (outline["status"], outline["section_count"]) == ("ok", 4)
    assert _stored(page, 1)["status"] == "ok"


def _knowledge_outline(c, tok, aid: str) -> dict:
    response = c.get(f"/api/artifacts/{aid}/knowledge", headers=tok)
    assert response.status_code == 200, response.text
    return response.json()["outline"]


def test_knowledge_lists_the_map_and_gives_ids_only_to_a_caller_who_may_read_the_source(
    state_backend, seeded_app_both, monkeypatch
):
    _pg(state_backend)
    _knowledge(monkeypatch)
    from app.artifacts import knowledge
    from app.auth.session_principal import AgentPrincipal
    from src.artifacts.content_access import ArtifactContentAccess
    from src.repositories import agents_repo

    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid, _ = _setup(c, tok, "home")
    sections = _outline(c, tok, aid, "home")["sections"]
    owner = _knowledge_outline(c, tok, aid)
    assert (owner["status"], owner["revision"], owner["representation"]) == ("ok", 1, "author_markdown")
    assert [(h["level"], h["text"], h["offset"]) for h in owner["headings"]] == [
        (row["level"], row["heading"], row["start"]) for row in sections if row["level"] > 0
    ]
    assert [(h["id"], h["parent_id"]) for h in owner["headings"]] == [
        (row["id"], row["parent_id"]) for row in sections if row["level"] > 0
    ]

    agents_repo().create(id="map-agent", owner_user_id="analyst1", name="Map agent", slug="map-agent")
    principal = AgentPrincipal(
        session_id="test",
        agent_id="map-agent",
        owner_user_id="analyst1",
        owner_email="analyst@test.com",
        intersection={"artifact": frozenset({aid})},
    )
    agent = {"id": "analyst1", "agent_id": "map-agent", "principal": principal}
    pub = _service().repo.get(aid)
    meta, headings = knowledge._outline_block(_service(), pub, agent)
    assert meta["status"] == "ok" and [h["text"] for h in headings] == ["Alpha", "Child", "Beta"]
    assert all("id" not in h and "parent_id" not in h for h in headings)

    ArtifactContentAccess(_service()).grant(actor=OWNER, artifact_id=aid, agent_id="map-agent")
    _, granted = knowledge._outline_block(_service(), pub, agent)
    assert [h["id"] for h in granted] == [h["id"] for h in owner["headings"]]


def test_knowledge_of_an_html_only_artifact_has_no_source_and_no_headings(state_backend, seeded_app_both, monkeypatch):
    _pg(state_backend)
    _knowledge(monkeypatch)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    made = c.post("/api/artifacts", json={"html": "<h1>Alpha</h1><p>one</p><h2>Beta</h2>"}, headers=tok)
    assert made.status_code == 201, made.text

    outline = _knowledge_outline(c, tok, made.json()["id"])

    assert (outline["status"], outline["headings"], outline["representation"]) == ("no_source", [], "converted_text")


def test_knowledge_of_an_html_companion_and_a_composed_artifact_lists_the_headings_of_their_map(
    state_backend, seeded_app_both, monkeypatch
):
    _pg(state_backend)
    _config(monkeypatch, artifact_knowledge_spaces=True, artifact_content_and_design_separation=True)
    from tests.db_pg.test_artifact_composed_pg import PARTS

    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    companion, _ = _html_home(c, tok)
    made = c.post("/api/artifacts", json={"title": "Plan", "parts": PARTS}, headers=tok)
    assert made.status_code == 201, made.text
    composed = made.json()["id"]

    for aid, expected in (
        (companion, [(1, "Alpha"), (2, "Child"), (1, "Beta")]),
        (composed, [(1, "Delivery plan"), (2, "Datasets"), (3, "phases")]),
    ):
        outline = _knowledge_outline(c, tok, aid)
        text = c.get(f"/api/artifacts/{aid}/content", headers=tok).json()["content"]
        assert outline["status"] == "ok" and outline["representation"] == "author_markdown"
        assert [(h["level"], h["text"]) for h in outline["headings"]] == expected
        assert all(text[h["offset"] :].startswith("#" * h["level"] + " " + h["text"]) for h in outline["headings"])


def test_a_newer_parser_map_makes_knowledge_and_the_span_outline_unaddressed_not_failed(
    state_backend, seeded_app_both, monkeypatch
):
    _pg(state_backend)
    _config(monkeypatch, artifact_knowledge_spaces=True, artifact_content_and_design_separation=True)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid, canonical = _html_home(c, tok, "# Alpha\n")
    assert c.get(f"/api/artifacts/{aid}/versions/1/outline", headers=tok).json()["data"][0]["section_id"]
    _sql("UPDATE artifact_revision_outlines SET parser_version = 99 WHERE page_id = :p", p=canonical)

    outline = _knowledge_outline(c, tok, aid)
    spans = c.get(f"/api/artifacts/{aid}/versions/1/outline", headers=tok)

    assert (outline["status"], outline["headings"]) == ("unavailable", [])
    assert spans.status_code == 200 and [span["section_id"] for span in spans.json()["data"]] == [None]


def test_a_database_error_on_the_map_degrades_knowledge_and_the_span_outline(
    state_backend, seeded_app_both, monkeypatch
):
    _pg(state_backend)
    _config(monkeypatch, artifact_knowledge_spaces=True, artifact_content_and_design_separation=True)
    from sqlalchemy.exc import OperationalError

    from src.artifacts import section_edit

    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid, _ = _html_home(c, tok, "# Alpha\n")

    class Down:
        def __getattr__(self, name):
            raise OperationalError("SELECT 1", {}, Exception("connection lost"))

    monkeypatch.setattr(section_edit, "_repo", lambda: Down())
    knowledge = c.get(f"/api/artifacts/{aid}/knowledge", headers=tok)
    spans = c.get(f"/api/artifacts/{aid}/versions/1/outline", headers=tok)

    assert knowledge.status_code == 200, knowledge.text
    body = knowledge.json()
    assert (body["outline"]["status"], body["outline"]["headings"]) == ("unavailable", [])
    cut = next(o for o in body["omitted"] if o["section"] == "outline.headings")
    assert cut["reason"] == "map_unavailable"
    assert spans.status_code == 200 and [span["section_id"] for span in spans.json()["data"]] == [None]


def test_the_span_outline_only_looks_maps_up_and_never_builds_one(state_backend, seeded_app_both, monkeypatch):
    _pg(state_backend)
    _config(monkeypatch, artifact_knowledge_spaces=True, artifact_content_and_design_separation=True)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid, canonical = _html_home(c, tok, "# Alpha\n")
    _sql("DELETE FROM artifact_revision_outlines WHERE page_id = :p", p=canonical)

    spans = c.get(f"/api/artifacts/{aid}/versions/1/outline", headers=tok).json()["data"]

    assert [span["section_id"] for span in spans] == [None]
    assert _sql(OUTLINE_ROW, p=canonical, r=1) == []


def test_knowledge_over_the_section_limit_reports_how_many_sections_it_left_out(
    state_backend, seeded_app_both, monkeypatch
):
    _pg(state_backend)
    _knowledge(monkeypatch)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid, _ = _setup(c, tok, "home")
    _config(monkeypatch, max_sections=1, artifact_knowledge_spaces=True)

    body = c.get(f"/api/artifacts/{aid}/knowledge", headers=tok).json()

    assert (body["outline"]["status"], body["outline"]["headings"]) == ("too_many", [])
    cut = next(o for o in body["omitted"] if o["section"] == "outline.headings")
    assert (cut["reason"], cut["count"]) == ("too_many", 4)
