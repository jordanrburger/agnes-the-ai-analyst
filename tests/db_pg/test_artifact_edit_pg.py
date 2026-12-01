from __future__ import annotations

import threading

import pytest

from src.artifacts.errors import ArtifactError
from tests.db_pg.test_artifact_import_pg import (  # noqa: F401
    _artifacts_env,
    _auth,
    _export,
    _import_now,
    _knowledge,
    _one,
    _pg,
    _service,
    _sql,
    fake_store,
)

pytestmark = pytest.mark.pg_only

OWNER = {"id": "analyst1", "agent_id": None, "level": "owner"}
HTML = (
    "<!doctype html><html><head><style>h1{color:#123}</style><script>const k='Q3';</script></head>"
    "<body><h1>Q3 revenue</h1><p>EMEA total: 4.1M</p></body></html>"
)
COMPANION = "# Q3 revenue\n\nEMEA total: 4.1M\n"
EDIT = [{"op": "replace_text", "old": "EMEA total: 4.1M", "new": "EMEA total: 4.3M"}]


@pytest.fixture
def store(request):
    return request.getfixturevalue("fake_store")


def _switch(monkeypatch, on: bool = True) -> None:
    from app import switches

    real = switches.switch_value
    monkeypatch.setattr(
        switches,
        "switch_value",
        lambda name: on if name == "artifact_content_and_design_separation" else real(name),
    )


def _env(state_backend, seeded_app_both, monkeypatch):
    _pg(state_backend)
    _switch(monkeypatch)
    return seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])


def _create(c, tok, **content) -> str:
    made = c.post("/api/artifacts", json=content or {"html": HTML, "markdown_source": COMPANION}, headers=tok)
    assert made.status_code == 201, made.text
    return made.json()["id"]


def _edit(aid: str, *, base: int = 1, key: str = "key-1", ops=None, actor=OWNER, source: int | None = None):
    from src.artifacts.artifact_edit import ArtifactEditor

    return ArtifactEditor(_service()).edit(
        actor=actor,
        artifact_id=aid,
        base_version=base,
        from_version=source,
        ops=EDIT if ops is None else ops,
        idempotency_key=key,
    )


def _live(aid: str) -> int:
    return _one("SELECT count(*) FROM artifact_versions WHERE artifact_id = :a AND state = 'live'", a=aid)


def _receipts(aid: str) -> int:
    return _one("SELECT count(*) FROM artifact_text_edits WHERE artifact_id = :a", a=aid)


def _stored(aid: str, number: int, column: str) -> str:
    row = _service().repo.get_version(aid, number)
    return _service().store.get_bytes(row[column]).decode("utf-8")


def _editor(aid: str):
    from src.repositories import artifacts_repo, users_repo

    users_repo().create(id="editor1", email="editor@test.com", name="Editor")
    repo = artifacts_repo()

    def grant(levels: dict) -> None:
        with repo.engine.begin() as conn:
            repo.replace_user_grants(conn, aid, levels, actor_id="analyst1")

    grant({"editor1": "manage"})
    return {"id": "editor1", "agent_id": None}, grant


def test_the_route_publishes_only_the_text_change_and_is_gone_when_the_switch_is_off(
    state_backend, seeded_app_both, monkeypatch
):
    c, tok = _env(state_backend, seeded_app_both, monkeypatch)
    aid = _create(c, tok)
    url = f"/api/artifacts/{aid}/edits"

    response = c.post(url, json={"base_version": 1, "ops": EDIT, "idempotency_key": "route-1"}, headers=tok)

    assert response.status_code == 200, response.text
    body = response.json()
    receipt = body["receipt"]
    assert (body["published_version"], body["replayed"], receipt["version"], receipt["from_version"]) == (
        2,
        False,
        2,
        1,
    )
    assert receipt["markup_unchanged"] is True and receipt["text_changes"] == 1
    assert receipt["parts"]["companion"]["state"] == "patched"
    assert receipt["parts"]["html"]["before_sha256"] == _service().repo.get_version(aid, 1)["html_sha256"]
    assert receipt["parts"]["html"]["after_sha256"] == _service().repo.get_version(aid, 2)["html_sha256"]
    assert _stored(aid, 2, "html_key") == HTML.replace("4.1M", "4.3M")
    assert _stored(aid, 2, "source_key") == COMPANION.replace("4.1M", "4.3M")
    assert _service().repo.get_version(aid, 2)["note"] == "Edited: changed \u201c4.1M\u201d to \u201c4.3M\u201d"
    empty = c.post(url, json={"base_version": 2, "ops": [], "idempotency_key": "route-2"}, headers=tok)
    assert empty.status_code == 422
    wrong = c.post(
        url,
        json={"base_version": 2, "ops": [{"op": "replace_text", "text": "x"}], "idempotency_key": "route-4"},
        headers=tok,
    )
    assert wrong.status_code == 422
    assert wrong.json()["detail"]["example"]["op"] == "replace_text"
    spans = c.get(f"/api/artifacts/{aid}/versions/2/outline", headers=tok)
    assert spans.status_code == 200, spans.text
    assert [span["text"] for span in spans.json()["data"]] == ["Q3 revenue", "EMEA total: 4.3M"]
    _switch(monkeypatch, on=False)
    off = c.post(url, json={"base_version": 2, "ops": EDIT, "idempotency_key": "route-3"}, headers=tok)
    assert off.status_code == 404
    assert off.json()["detail"]["error"] == "artifact_content_and_design_separation_disabled"
    assert _live(aid) == 2


def test_a_retry_after_a_lost_response_replays_the_first_result_even_after_newer_versions(
    state_backend, seeded_app_both, monkeypatch
):
    from src.artifacts.artifact_edit import ArtifactEditor

    c, tok = _env(state_backend, seeded_app_both, monkeypatch)
    aid = _create(c, tok)
    real = ArtifactEditor._answer
    lost = {"armed": True}

    def lose_the_response(self, *args, **kwargs):
        if lost["armed"] and not kwargs.get("replayed"):
            lost["armed"] = False
            raise RuntimeError("connection dropped")
        return real(self, *args, **kwargs)

    monkeypatch.setattr(ArtifactEditor, "_answer", lose_the_response)
    with pytest.raises(RuntimeError):
        _edit(aid)
    newer = c.post(f"/api/artifacts/{aid}/versions", json={"html": HTML, "base_version": 2}, headers=tok)
    assert newer.status_code == 201, newer.text

    again = _edit(aid)

    assert (again["published_version"], again["replayed"]) == (2, True)
    assert _live(aid) == 3 and _receipts(aid) == 1


def test_the_same_key_with_a_different_request_is_a_conflict(state_backend, seeded_app_both, monkeypatch):
    c, tok = _env(state_backend, seeded_app_both, monkeypatch)
    aid = _create(c, tok)
    assert _edit(aid)["published_version"] == 2

    with pytest.raises(ArtifactError) as refused:
        _edit(aid, base=2, ops=[{"op": "replace_text", "old": "Q3 revenue", "new": "Q4 revenue"}])

    assert (refused.value.code, refused.value.status) == ("idempotency_conflict", 409)
    assert _live(aid) == 2 and _receipts(aid) == 1


def test_concurrent_requests_with_the_same_key_publish_one_version(state_backend, seeded_app_both, monkeypatch, store):
    c, tok = _env(state_backend, seeded_app_both, monkeypatch)
    aid = _create(c, tok)
    uploading, release = threading.Event(), threading.Event()
    real = store.put_bytes

    def held(key, data, md5):
        if key.endswith("/v2/index.html"):
            uploading.set()
            assert release.wait(30)
        return real(key, data, md5)

    monkeypatch.setattr(store, "put_bytes", held)
    out: dict = {}

    def first() -> None:
        try:
            out["value"] = _edit(aid)
        except Exception as exc:  # noqa: BLE001
            out["error"] = exc

    worker = threading.Thread(target=first)
    worker.start()
    try:
        assert uploading.wait(30)
        with pytest.raises(ArtifactError) as busy:
            _edit(aid)
        assert busy.value.code == "publish_in_progress"
    finally:
        release.set()
        worker.join(30)

    assert out["value"]["published_version"] == 2, out
    assert _edit(aid)["replayed"] is True
    assert _live(aid) == 2 and _receipts(aid) == 1


@pytest.mark.parametrize("stop", ["plan", "upload"])
def test_access_revoked_before_the_publish_transaction_publishes_nothing(
    stop, state_backend, seeded_app_both, monkeypatch, store
):
    from src.artifacts import text_edit

    c, tok = _env(state_backend, seeded_app_both, monkeypatch)
    aid = _create(c, tok)
    editor, grant = _editor(aid)
    if stop == "plan":
        real_plan = text_edit.plan

        def revoke_after_plan(*args, **kwargs):
            out = real_plan(*args, **kwargs)
            grant({})
            return out

        monkeypatch.setattr(text_edit, "plan", revoke_after_plan)
    else:
        real_put = store.put_bytes

        def revoke_on_upload(key, data, md5):
            if key.endswith("/v2/index.html"):
                grant({})
            return real_put(key, data, md5)

        monkeypatch.setattr(store, "put_bytes", revoke_on_upload)

    with pytest.raises(ArtifactError) as refused:
        _edit(aid, actor=editor)

    assert refused.value.status in {403, 404}
    assert _live(aid) == 1 and _receipts(aid) == 0


def test_the_switch_turned_off_during_the_upload_publishes_nothing(state_backend, seeded_app_both, monkeypatch, store):
    c, tok = _env(state_backend, seeded_app_both, monkeypatch)
    aid = _create(c, tok)
    real_put = store.put_bytes

    def switch_off_on_upload(key, data, md5):
        if key.endswith("/v2/index.html"):
            _switch(monkeypatch, on=False)
        return real_put(key, data, md5)

    monkeypatch.setattr(store, "put_bytes", switch_off_on_upload)

    with pytest.raises(ArtifactError) as refused:
        _edit(aid)

    assert refused.value.code == "artifact_content_and_design_separation_disabled"
    assert _live(aid) == 1 and _receipts(aid) == 0


def test_a_pinned_head_is_reported_as_what_readers_still_see(state_backend, seeded_app_both, monkeypatch):
    c, tok = _env(state_backend, seeded_app_both, monkeypatch)
    aid = _create(c, tok)
    _service().set_head(actor=OWNER, artifact_id=aid, mode="pinned", number=1)

    saved = _edit(aid)

    assert (saved["published_version"], saved["head_version"], saved["receipt"]["pinned_head"]) == (2, 1, 1)


def test_final_artifacts_and_versions_that_are_not_html_are_refused(state_backend, seeded_app_both, monkeypatch):
    c, tok = _env(state_backend, seeded_app_both, monkeypatch)
    final = _create(c, tok)
    _sql("UPDATE artifacts SET status = 'final' WHERE id = :a", a=final)
    markdown = _create(c, tok, markdown="# Q3 revenue\n\nEMEA total: 4.1M\n")

    with pytest.raises(ArtifactError) as frozen:
        _edit(final)
    with pytest.raises(ArtifactError) as not_html:
        _edit(markdown)

    assert (frozen.value.code, frozen.value.status) == ("finalized", 409)
    assert (not_html.value.code, not_html.value.status) == ("not_an_html_version", 409)
    assert _live(final) == 1 and _live(markdown) == 1


def test_an_agent_whose_own_read_access_is_revoked_during_the_upload_publishes_nothing(
    state_backend, seeded_app_both, monkeypatch, store
):
    from app import switches
    from app.auth.session_principal import AgentPrincipal
    from src.agent_scope_intersection import resolve_caller_authority
    from src.artifacts.content_access import ArtifactContentAccess
    from src.repositories import agents_repo, artifacts_repo

    c, _ = _env(state_backend, seeded_app_both, monkeypatch)
    real = switches.switch_value
    on = {"artifact_knowledge_spaces", "agent_artifact_reach"}
    monkeypatch.setattr(switches, "switch_value", lambda name: True if name in on else real(name))
    admin = _auth(seeded_app_both["admin_token"])
    made = c.post(
        "/api/artifacts",
        json={"html": HTML, "markdown_source": COMPANION, "instance_audience": "shared"},
        headers=admin,
    )
    assert made.status_code == 201, made.text
    aid = made.json()["id"]
    repo = artifacts_repo()

    def read_grant(levels: dict) -> None:
        with repo.engine.begin() as conn:
            repo.replace_user_grants(conn, aid, levels, actor_id="admin1")

    read_grant({"analyst1": "read"})
    agents_repo().create(id="text-agent", owner_user_id="analyst1", name="Text agent", slug="text-agent")
    ArtifactContentAccess(_service()).grant(
        actor={"id": "admin1", "agent_id": None}, artifact_id=aid, agent_id="text-agent"
    )
    authority = resolve_caller_authority("text-agent", "analyst1")
    assert aid in authority.get("artifact", frozenset())
    principal = AgentPrincipal(
        session_id="test",
        agent_id="text-agent",
        owner_user_id="analyst1",
        owner_email="analyst@test.com",
        intersection=authority,
        caller_user_id="analyst1",
        caller_email="analyst@test.com",
    )
    agent = {"id": "analyst1", "agent_id": "text-agent", "principal": principal}
    real_put = store.put_bytes

    def revoke_on_upload(key, data, md5):
        if key.endswith("/v2/index.html"):
            read_grant({})
        return real_put(key, data, md5)

    monkeypatch.setattr(store, "put_bytes", revoke_on_upload)

    with pytest.raises(ArtifactError) as refused:
        _edit(aid, actor=agent)

    assert refused.value.status in {403, 404}
    assert _live(aid) == 1 and _receipts(aid) == 0
    assert _one("SELECT count(*) FROM artifact_versions WHERE artifact_id = :a AND state <> 'live'", a=aid) == 0


@pytest.mark.parametrize("stage", ["receipt", "finalize"])
def test_a_finalization_that_fails_before_commit_releases_its_reservation(
    stage, state_backend, seeded_app_both, monkeypatch
):
    import sqlalchemy as sa

    from src.repositories.artifact_text_edits_pg import ArtifactTextEditsPgRepository
    from src.repositories.artifacts_pg import ArtifactsPgRepository

    c, tok = _env(state_backend, seeded_app_both, monkeypatch)
    aid = _create(c, tok)
    owner, method = (
        (ArtifactTextEditsPgRepository, "store") if stage == "receipt" else (ArtifactsPgRepository, "stamp_edited")
    )
    real = getattr(owner, method)

    def broken(*_args, **_kwargs):
        raise sa.exc.OperationalError("statement", {}, Exception("canceling statement due to statement timeout"))

    monkeypatch.setattr(owner, method, broken)
    with pytest.raises((ArtifactError, sa.exc.OperationalError)):
        _edit(aid)

    assert _live(aid) == 1 and _receipts(aid) == 0
    assert _one("SELECT count(*) FROM artifact_versions WHERE artifact_id = :a AND state <> 'live'", a=aid) == 0
    monkeypatch.setattr(owner, method, real)
    assert _edit(aid)["published_version"] > 1
    assert _live(aid) == 2 and _receipts(aid) == 1


def test_an_older_version_is_edited_directly_and_becomes_the_new_head(state_backend, seeded_app_both, monkeypatch):
    c, tok = _env(state_backend, seeded_app_both, monkeypatch)
    aid = _create(c, tok)
    redesigned = HTML.replace("h1{color:#123}", "h1{color:#f00}").replace("<h1>", "<h1 class=new>")
    newer = c.post(
        f"/api/artifacts/{aid}/versions",
        json={"html": redesigned, "markdown_source": COMPANION, "base_version": 1},
        headers=tok,
    )
    assert newer.status_code == 201, newer.text

    saved = _edit(aid, base=2, source=1)

    assert (saved["published_version"], saved["receipt"]["from_version"], saved["receipt"]["base_version"]) == (3, 1, 2)
    assert _stored(aid, 3, "html_key") == HTML.replace("4.1M", "4.3M")
    assert _stored(aid, 2, "html_key") == redesigned
    assert saved["receipt"]["parts"]["html"]["before_sha256"] == _service().repo.get_version(aid, 1)["html_sha256"]
    assert _edit(aid, base=3, source=2, key="key-2")["published_version"] == 4


def test_a_source_version_that_is_not_a_live_version_of_this_artifact_is_refused(
    state_backend, seeded_app_both, monkeypatch
):
    c, tok = _env(state_backend, seeded_app_both, monkeypatch)
    aid = _create(c, tok)
    other = _create(c, tok)
    assert _edit(other, key="other")["published_version"] == 2

    with pytest.raises(ArtifactError) as unknown:
        _edit(aid, source=2)
    _sql("UPDATE artifacts SET status = 'trashed' WHERE id = :a", a=aid)
    with pytest.raises(ArtifactError) as trashed:
        _edit(aid, key="key-2")

    assert (unknown.value.code, unknown.value.status) == ("version_not_found", 404)
    assert trashed.value.status in {404, 409}
    assert _live(aid) == 1


def test_a_version_published_between_planning_and_commit_is_refused_as_base_not_head(
    state_backend, seeded_app_both, monkeypatch
):
    from src.artifacts import text_edit

    c, tok = _env(state_backend, seeded_app_both, monkeypatch)
    aid = _create(c, tok)
    real_plan = text_edit.plan

    def publish_after_plan(*args, **kwargs):
        out = real_plan(*args, **kwargs)
        landed = c.post(f"/api/artifacts/{aid}/versions", json={"html": HTML, "base_version": 1}, headers=tok)
        assert landed.status_code == 201, landed.text
        return out

    monkeypatch.setattr(text_edit, "plan", publish_after_plan)

    with pytest.raises(ArtifactError) as refused:
        _edit(aid)

    assert (refused.value.code, refused.value.status) == ("base_not_head", 409)
    assert _live(aid) == 2 and _receipts(aid) == 0


def test_a_request_that_fails_before_reserving_leaves_another_requests_reservation_alone(
    state_backend, seeded_app_both, monkeypatch, store
):
    c, tok = _env(state_backend, seeded_app_both, monkeypatch)
    aid = _create(c, tok)
    loading, reserved, failed = threading.Event(), threading.Event(), threading.Event()
    armed = {"load": True}
    real_get, real_put = store.get_bytes, store.put_bytes

    def slow_load(key):
        if armed["load"] and key.endswith("/v1/index.html"):
            armed["load"] = False
            loading.set()
            assert reserved.wait(30)
            raise OSError("object store read failed")
        return real_get(key)

    def held_upload(key, data, md5):
        if key.endswith("/v2/index.html"):
            reserved.set()
            assert failed.wait(30)
        return real_put(key, data, md5)

    monkeypatch.setattr(store, "get_bytes", slow_load)
    monkeypatch.setattr(store, "put_bytes", held_upload)
    outcomes: dict = {}

    def run(name: str) -> None:
        try:
            outcomes[name] = _edit(aid)
        except Exception as exc:  # noqa: BLE001
            outcomes[name] = exc

    first = threading.Thread(target=run, args=("a",))
    first.start()
    assert loading.wait(30)
    second = threading.Thread(target=run, args=("b",))
    second.start()
    first.join(30)
    failed.set()
    second.join(30)

    assert isinstance(outcomes["a"], OSError)
    assert outcomes["b"]["published_version"] == 2, outcomes
    assert _live(aid) == 2 and _receipts(aid) == 1


def test_a_receipt_committed_between_the_two_replay_reads_is_replayed(state_backend, seeded_app_both, monkeypatch):
    from src.repositories.artifact_text_edits_pg import ArtifactTextEditsPgRepository

    c, tok = _env(state_backend, seeded_app_both, monkeypatch)
    aid = _create(c, tok)
    first = _edit(aid)
    real = ArtifactTextEditsPgRepository.get_by_key
    reads = {"count": 0}

    def read_before_the_commit(self, *args, **kwargs):
        reads["count"] += 1
        return None if reads["count"] == 1 else real(self, *args, **kwargs)

    monkeypatch.setattr(ArtifactTextEditsPgRepository, "get_by_key", read_before_the_commit)

    again = _edit(aid)

    assert (again["replayed"], again["receipt"]) == (True, first["receipt"])
    assert _live(aid) == 2 and _receipts(aid) == 1


def test_paging_an_outline_charges_the_export_allowance_once_per_version(state_backend, seeded_app_both, monkeypatch):
    c, tok = _env(state_backend, seeded_app_both, monkeypatch)
    aid = _create(c, tok)

    url = f"/api/artifacts/{aid}/versions/1/outline"
    first = c.get(url, params={"limit": 1}, headers=tok)
    second = c.get(url, params={"limit": 1, "cursor": first.json()["next_cursor"]}, headers=tok)
    junk = c.get(url, params={"limit": 1, "cursor": "not-a-cursor"}, headers=tok)

    assert [first.status_code, second.status_code, junk.status_code] == [200, 200, 400]
    assert (first.json()["has_more"], second.json()["has_more"], second.json()["next_cursor"]) == (True, False, None)
    assert [span["text"] for page in (first, second) for span in page.json()["data"]] == [
        "Q3 revenue",
        "EMEA total: 4.1M",
    ]
    charged = _one(
        "SELECT coalesce(sum(value), 0) FROM artifact_counters WHERE scope = 'exports' AND key LIKE :k", k=f"{aid}:%"
    )
    assert charged == 1


def test_span_section_ids_go_to_an_editor_and_never_to_a_reader(state_backend, seeded_app_both, monkeypatch):
    _pg(state_backend)
    from app import switches
    from app.auth.jwt import create_access_token
    from src.repositories import users_repo

    real = switches.switch_value
    on = {
        "artifact_content_and_design_separation",
        "artifact_knowledge_spaces",
        "artifact_agnes_panel",
        "artifact_viewer",
    }
    monkeypatch.setattr(switches, "switch_value", lambda name: True if name in on else real(name))
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid = _create(c, tok)
    users_repo().create(id="reader1", email="reader1@test.com", name="Reader")
    shared = c.put(
        f"/api/sharing/artifact/{aid}",
        json={"users": [{"email": "reader1@test.com", "level": "read"}]},
        headers=tok,
    )
    assert shared.status_code == 200, shared.text
    reader = _auth(create_access_token("reader1", "reader1@test.com"))
    sections = c.get(f"/api/artifacts/{aid}/pages/home/outline", headers=tok).json()["sections"]
    url = f"/api/artifacts/{aid}/versions/1/outline"

    owner = c.get(url, headers=tok)
    read = c.get(url, headers=reader)

    assert owner.status_code == 200 and read.status_code == 200, read.text
    assert [span["section_id"] for span in owner.json()["data"]] == [sections[0]["id"], sections[0]["id"]]
    assert [span["section_id"] for span in read.json()["data"]] == [None, None]

    edited = c.post(
        f"/api/artifacts/{aid}/edits",
        json={"base_version": 1, "to": "working_copy", "ops": EDIT, "idempotency_key": "wc-sections"},
        headers=tok,
    )
    assert edited.status_code == 200, edited.text
    draft = c.get(url, params={"working_copy": True}, headers=tok)
    assert draft.status_code == 200, draft.text
    assert [span["section_id"] for span in draft.json()["data"]] == [sections[0]["id"], sections[0]["id"]]


def _meta(aid: str, number: int) -> tuple:
    row = _service().repo.get_version(aid, number)
    return row["title"], row.get("summary"), list(row.get("keywords") or [])


def test_r11_set_meta_takes_unsent_metadata_from_the_newest_version_and_not_from_from_version(
    state_backend, seeded_app_both, monkeypatch
):
    c, tok = _env(state_backend, seeded_app_both, monkeypatch)
    aid = _create(c, tok)
    _service().set_version_summary(actor=OWNER, artifact_id=aid, number=1, summary="First", keywords=["alpha"])
    assert _edit(aid, key="k-1")["published_version"] == 2
    _service().set_version_summary(actor=OWNER, artifact_id=aid, number=2, summary="Second", keywords=["beta"])

    saved = _edit(
        aid,
        base=2,
        source=1,
        key="k-2",
        ops=[
            {"op": "replace_text", "old": "Q3 revenue", "new": "Q4 revenue"},
            {"op": "set_meta", "keywords": ["delta"]},
        ],
    )

    receipt = saved["receipt"]
    assert (saved["published_version"], receipt["from_version"], receipt["metadata_changed"]) == (3, 1, ["keywords"])
    assert _meta(aid, 3)[1:] == ("Second", ["delta"])
    assert _service().repo.get_version(aid, 3)["summary_source"] == "author"
    assert "metadata changed: keywords" in receipt["summary"]
    assert _stored(aid, 3, "html_key") == HTML.replace("Q3 revenue", "Q4 revenue")


def test_r11_set_meta_alone_renames_clears_and_refuses_an_empty_title_through_the_route(
    state_backend, seeded_app_both, monkeypatch
):
    c, tok = _env(state_backend, seeded_app_both, monkeypatch)
    aid = _create(c, tok)
    _service().set_version_summary(actor=OWNER, artifact_id=aid, number=1, summary="First", keywords=["alpha"])
    url = f"/api/artifacts/{aid}/edits"

    renamed = c.post(
        url,
        json={"base_version": 1, "ops": [{"op": "set_meta", "title": "  Q4 review  "}], "idempotency_key": "m-1"},
        headers=tok,
    )

    assert renamed.status_code == 200, renamed.text
    receipt = renamed.json()["receipt"]
    assert (receipt["metadata_changed"], receipt["text_changes"], receipt["markup_unchanged"]) == (["title"], 0, True)
    assert _service().repo.get(aid)["title"] == "Q4 review"
    assert _meta(aid, 2) == ("Q4 review", "First", ["alpha"])
    assert _stored(aid, 2, "html_key") == HTML and _stored(aid, 2, "source_key") == COMPANION

    cleared = c.post(
        url,
        json={
            "base_version": 2,
            "ops": [*EDIT, {"op": "set_meta", "summary": "", "keywords": ""}],
            "idempotency_key": "m-2",
        },
        headers=tok,
    )
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["receipt"]["metadata_changed"] == ["summary", "keywords"]
    assert _meta(aid, 3) == ("Q4 review", None, [])

    for ops in ([{"op": "set_meta", "title": " "}], [{"op": "set_meta", "title": "Q4 review"}]):
        refused = c.post(url, json={"base_version": 3, "ops": ops, "idempotency_key": "m-3"}, headers=tok)
        assert refused.status_code == 422 and refused.json()["detail"]["error"] == "invalid_edit", refused.text
    copy = c.post(
        url,
        json={
            "base_version": 3,
            "to": "working_copy",
            "ops": [{"op": "set_meta", "title": "x"}],
            "idempotency_key": "m-4",
        },
        headers=tok,
    )
    assert copy.status_code == 422, copy.text
    assert _live(aid) == 3 and _service().repo.get(aid)["title"] == "Q4 review"


def test_r11_set_meta_with_a_stale_base_publishes_nothing_and_a_retry_replays_the_metadata_receipt(
    state_backend, seeded_app_both, monkeypatch
):
    c, tok = _env(state_backend, seeded_app_both, monkeypatch)
    aid = _create(c, tok)
    title = _service().repo.get(aid)["title"]
    assert _edit(aid, key="first")["published_version"] == 2
    meta = [{"op": "set_meta", "title": "Renamed"}]

    with pytest.raises(ArtifactError) as stale:
        _edit(aid, base=1, key="stale", ops=meta)

    assert (stale.value.code, stale.value.status) == ("base_not_head", 409)
    assert _live(aid) == 2 and _service().repo.get(aid)["title"] == title
    saved = _edit(aid, base=2, key="meta", ops=meta)
    again = _edit(aid, base=2, key="meta", ops=meta)
    assert (again["replayed"], again["published_version"], again["receipt"]["metadata_changed"]) == (
        True,
        saved["published_version"],
        ["title"],
    )
    with pytest.raises(ArtifactError) as conflict:
        _edit(aid, base=2, key="meta", ops=[{"op": "set_meta", "title": "Other"}])
    assert conflict.value.code == "idempotency_conflict"
    assert _live(aid) == 3 and _receipts(aid) == 2


def test_r11_set_meta_on_a_final_artifact_is_refused_and_a_content_grant_agent_cannot_rename(
    state_backend, seeded_app_both, monkeypatch
):
    from app import switches
    from app.auth.session_principal import AgentPrincipal
    from src.agent_scope_intersection import resolve_caller_authority
    from src.artifacts.content_access import ArtifactContentAccess
    from src.repositories import agents_repo, artifacts_repo

    c, tok = _env(state_backend, seeded_app_both, monkeypatch)
    final = _create(c, tok)
    _sql("UPDATE artifacts SET status = 'final' WHERE id = :a", a=final)
    with pytest.raises(ArtifactError) as frozen:
        _edit(final, ops=[{"op": "set_meta", "title": "Renamed"}])
    assert (frozen.value.code, frozen.value.status) == ("finalized", 409)

    real = switches.switch_value
    on = {"artifact_knowledge_spaces", "agent_artifact_reach"}
    monkeypatch.setattr(switches, "switch_value", lambda name: True if name in on else real(name))
    admin = _auth(seeded_app_both["admin_token"])
    made = c.post(
        "/api/artifacts",
        json={"html": HTML, "markdown_source": COMPANION, "instance_audience": "shared"},
        headers=admin,
    )
    assert made.status_code == 201, made.text
    aid = made.json()["id"]
    repo = artifacts_repo()
    with repo.engine.begin() as conn:
        repo.replace_user_grants(conn, aid, {"analyst1": "read"}, actor_id="admin1")
    agents_repo().create(id="meta-agent", owner_user_id="analyst1", name="Meta agent", slug="meta-agent")
    ArtifactContentAccess(_service()).grant(
        actor={"id": "admin1", "agent_id": None}, artifact_id=aid, agent_id="meta-agent"
    )
    principal = AgentPrincipal(
        session_id="test",
        agent_id="meta-agent",
        owner_user_id="analyst1",
        owner_email="analyst@test.com",
        intersection=resolve_caller_authority("meta-agent", "analyst1"),
        caller_user_id="analyst1",
        caller_email="analyst@test.com",
    )
    agent = {"id": "analyst1", "agent_id": "meta-agent", "principal": principal}
    title = _service().repo.get(aid)["title"]

    with pytest.raises(ArtifactError) as rename:
        _edit(aid, actor=agent, key="rename", ops=[*EDIT, {"op": "set_meta", "title": "Renamed"}])
    tagged = _edit(aid, actor=agent, key="tags", ops=[*EDIT, {"op": "set_meta", "keywords": ["emea"]}])

    assert rename.value.status == 403
    assert tagged["receipt"]["metadata_changed"] == ["keywords"]
    assert _service().repo.get(aid)["title"] == title and _meta(aid, 2)[2] == ["emea"]
    assert _live(aid) == 2


def test_r11_set_meta_title_is_refused_at_commit_when_editor_access_is_lost_during_the_upload(
    state_backend, seeded_app_both, monkeypatch, store
):
    from src.artifacts.content_access import ArtifactContentAccess

    c, tok = _env(state_backend, seeded_app_both, monkeypatch)
    aid = _create(c, tok)
    title = _service().repo.get(aid)["title"]
    editor, grant = _editor(aid)
    monkeypatch.setattr(ArtifactContentAccess, "may_edit", lambda self, actor, artifact: True)
    real_put = store.put_bytes

    def downgrade_on_upload(key, data, md5):
        if key.endswith("/v2/index.html"):
            grant({"editor1": "read"})
        return real_put(key, data, md5)

    monkeypatch.setattr(store, "put_bytes", downgrade_on_upload)

    with pytest.raises(ArtifactError) as refused:
        _edit(aid, actor=editor, key="rename", ops=[*EDIT, {"op": "set_meta", "title": "Renamed"}])

    assert refused.value.status in {403, 404}
    assert _live(aid) == 1 and _receipts(aid) == 0
    assert _service().repo.get(aid)["title"] == title


def test_r11_set_meta_without_summary_keeps_the_newest_generated_summary_and_its_source(
    state_backend, seeded_app_both, monkeypatch
):
    c, tok = _env(state_backend, seeded_app_both, monkeypatch)
    aid = _create(c, tok)
    _service().repo.set_version_summary(aid, 1, summary="Generated gist", summary_source="llm")

    saved = _edit(aid, key="tags", ops=[{"op": "set_meta", "keywords": ["emea"]}])

    row = _service().repo.get_version(aid, saved["published_version"])
    assert (row["summary"], row["summary_source"], list(row["keywords"])) == ("Generated gist", "llm", ["emea"])


def test_r11_an_explicitly_cleared_summary_is_never_refilled_by_the_summarizer(
    state_backend, seeded_app_both, monkeypatch
):
    c, tok = _env(state_backend, seeded_app_both, monkeypatch)
    aid = _create(c, tok)
    _service().set_version_summary(actor=OWNER, artifact_id=aid, number=1, summary="First", keywords=["alpha"])

    _edit(aid, key="clear", ops=[{"op": "set_meta", "summary": "", "keywords": []}])
    refilled = _service().repo.set_llm_summary(aid, 2, summary="Model gist", keywords=["model"])
    _edit(aid, base=2, key="text", ops=[{"op": "replace_text", "old": "EMEA total: 4.1M", "new": "EMEA total: 4.5M"}])

    assert refilled is False
    for number in (2, 3):
        row = _service().repo.get_version(aid, number)
        assert (row["summary"], row["summary_source"], list(row["keywords"] or [])) == (None, "cleared", [])
    assert _service().repo.set_llm_summary(aid, 3, summary="Model gist", keywords=["model"]) is False


def test_r11_set_meta_title_is_compared_with_the_newest_version_when_the_head_is_pinned(
    state_backend, seeded_app_both, monkeypatch
):
    c, tok = _env(state_backend, seeded_app_both, monkeypatch)
    aid = _create(c, tok, html=HTML, markdown_source=COMPANION, title="Old")
    _service().set_head(actor=OWNER, artifact_id=aid, mode="pinned", number=1)
    _edit(aid, key="new", ops=[{"op": "set_meta", "title": "New"}])
    assert (_service().repo.get(aid)["title"], _meta(aid, 2)[0]) == ("Old", "New")

    back = _edit(aid, base=2, key="old", ops=[{"op": "set_meta", "title": "Old"}])

    assert (back["published_version"], back["receipt"]["metadata_changed"]) == (3, ["title"])
    assert _meta(aid, 3)[0] == "Old"


def test_r11_clearing_a_summary_that_was_never_written_records_the_clear(state_backend, seeded_app_both, monkeypatch):
    c, tok = _env(state_backend, seeded_app_both, monkeypatch)
    aid = _create(c, tok)
    assert _service().repo.get_version(aid, 1)["summary"] is None

    saved = _edit(aid, key="clear-empty", ops=[{"op": "set_meta", "summary": ""}])

    assert (saved["published_version"], saved["receipt"]["metadata_changed"]) == (2, ["summary"])
    assert _service().repo.get_version(aid, 2)["summary_source"] == "cleared"
    assert _service().repo.set_llm_summary(aid, 2, summary="Model gist", keywords=["model"]) is False
    with pytest.raises(ArtifactError) as again:
        _edit(aid, base=2, key="clear-again", ops=[{"op": "set_meta", "summary": ""}])
    assert again.value.code == "invalid_edit"


def test_r11_a_cleared_summary_stays_cleared_after_export_and_import(
    state_backend, seeded_app_both, monkeypatch, store
):
    c, tok = _env(state_backend, seeded_app_both, monkeypatch)
    _knowledge(monkeypatch)
    aid = _create(c, tok)
    _service().set_version_summary(actor=OWNER, artifact_id=aid, number=1, summary="First", keywords=["alpha"])
    _edit(aid, key="clear", ops=[{"op": "set_meta", "summary": "", "keywords": []}])

    new = _import_now(c, tok, _export(c, tok, aid))

    head = _one("SELECT max(number) FROM artifact_versions WHERE artifact_id = :a AND state = 'live'", a=new)
    row = _service().repo.get_version(new, head)
    assert (row["summary"], row["summary_source"]) == (None, "cleared")
    assert _service().repo.set_llm_summary(new, head, summary="Model gist", keywords=["model"]) is False
    first = _service().repo.get_version(new, head - 1)
    assert (first["summary"], first["summary_source"]) == ("First", "author")
