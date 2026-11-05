from __future__ import annotations

import threading
from contextlib import contextmanager

import pytest
import sqlalchemy as sa

from src.artifacts.errors import ArtifactError
from tests.db_pg import test_artifact_working_copies_pg as base

pytestmark = pytest.mark.pg_only

BASE = base.BASE
store = base.store
switch = base.switch
pages_switch = base.pages_switch
env = base.env
_artifacts_env = base._artifacts_env
_save = base._save
_publish = base._publish
_page_versions = base._page_versions
_version_count = base._version_count


def _add(env, root, title="Alpha", who="owner"):
    body = {"parent_working_copy_id": root["id"]}
    if title is not None:
        body["title"] = title
    return env["c"].post(BASE, json=body, headers=env[who])


def _family(env, titles=("Alpha", "Beta", "Gamma")):
    root = base._new(env, markdown="# Memo\n\nhome text", title="Memo")
    kids = []
    for title in titles:
        created = _add(env, root, title)
        assert created.status_code == 201, created.text
        saved = _save(env, created.json(), markdown=f"# {title}\n\ntext of {title}")
        assert saved.status_code == 200, saved.text
        kids.append(saved.json())
    return root, kids


def _get(env, wc, who="owner"):
    return env["c"].get(f"{BASE}/{wc['id']}", headers=env[who])


def _row(wc_id):
    from src.repositories import artifact_working_copies_repo

    return artifact_working_copies_repo().get(wc_id)


def _outcomes(published):
    return [p["outcome"] for p in published.json()["pages"]]


def _page_titles(env, artifact_id):
    r = env["c"].get(f"/api/artifacts/{artifact_id}/pages", headers=env["owner"])
    assert r.status_code == 200, r.text
    return [p["title"] for p in r.json()["data"]][1:]


def _publish_or_crash(env, wc, **extra):
    try:
        r = _publish(env, wc, **extra)
    except RuntimeError:
        return
    assert r.status_code == 500


def _spent(artifact_id):
    from src.artifacts.service import _utc_day, service
    from src.repositories import artifacts_repo

    actor = {"id": "analyst1", "agent_id": None, "level": "owner"}
    key = f"{artifact_id}:{service()._actor_key(actor)}"
    return artifacts_repo().read_counter("versions", key, _utc_day())


@contextmanager
def _interrupt(monkeypatch, name, mode="raise"):
    from src.artifacts.working_copies import WorkingCopies

    real = getattr(WorkingCopies, name)
    state = {"armed": True}

    def wrapper(self, *args, **kwargs):
        if not state["armed"]:
            return real(self, *args, **kwargs)
        if mode == "raise":
            raise RuntimeError("crash")
        return self._failed(args[3], "attach_conflict", "simulated")

    monkeypatch.setattr(WorkingCopies, name, wrapper)
    try:
        yield state
    finally:
        state["armed"] = False


def test_a_draft_page_is_a_seeded_child_of_its_document_and_is_listed_with_it(env, pages_switch):
    root = base._new(env, markdown="# Memo\n\nhome", title="Memo")
    first = _add(env, root, "Methods")
    assert first.status_code == 201, first.text
    page = first.json()
    assert page["parent_working_copy_id"] == root["id"]
    assert page["artifact_id"] is None and page["page_id"] is None
    assert page["planned_page_id"].startswith("ap_") and page["position"] == 1
    assert _get(env, page).json()["markdown"] == "# Methods\n"
    untitled = _add(env, root, None).json()
    assert untitled["title"] == "Untitled page" and untitled["position"] == 2
    assert _add(env, root, "   ").status_code == 400

    document = _get(env, root).json()
    assert [d["id"] for d in document["draft_pages"]] == [page["id"], untitled["id"]]
    assert document["draft_pages"][0]["planned_page_id"] == page["planned_page_id"]
    opened = _get(env, page).json()
    assert opened["parent_title"] == "Memo"
    assert [d["id"] for d in opened["draft_pages"]] == [page["id"], untitled["id"]]

    listed = env["c"].get(BASE, headers=env["owner"]).json()["data"]
    assert [row["id"] for row in listed] == [root["id"]]
    assert listed[0]["pending_pages"] == 2 and listed[0]["pending_pages_updated_at"] is not None


def test_draft_pages_do_not_take_places_in_the_paged_list(env, pages_switch):
    roots = [base._new(env, title=f"Doc {n}") for n in range(2)]
    for root in roots:
        for _ in range(2):
            assert _add(env, root).status_code == 201
    seen: list[str] = []
    cursor = None
    for _ in range(5):
        params = {"limit": 1, **({"cursor": cursor} if cursor else {})}
        body = env["c"].get(BASE, params=params, headers=env["owner"]).json()
        assert len(body["data"]) == 1
        seen.append(body["data"][0]["id"])
        cursor = body["next_cursor"]
        if not body["has_more"]:
            break
    assert sorted(seen) == sorted(r["id"] for r in roots)


def test_a_draft_page_needs_a_new_document_of_its_own_person_and_the_caps_hold(env, pages_switch, monkeypatch):
    from app.instance_config import artifacts_limits

    real_limits = artifacts_limits
    root = base._new(env)
    with_artifact = {"parent_working_copy_id": root["id"], "artifact_id": "x"}
    assert env["c"].post(BASE, json=with_artifact, headers=env["owner"]).status_code == 400
    with_mode = {"parent_working_copy_id": root["id"], "mode": "slides"}
    assert env["c"].post(BASE, json=with_mode, headers=env["owner"]).status_code == 400
    assert _add(env, {"id": "nope"}).status_code == 404
    assert _add(env, root, who="other").status_code == 404

    page = _add(env, root, "One").json()
    nested = env["c"].post(BASE, json={"parent_working_copy_id": page["id"]}, headers=env["owner"])
    assert nested.status_code == 409 and nested.json()["detail"]["error"] == "invalid_state"

    capped = {**real_limits(), "max_pages_per_new_document": 2}
    monkeypatch.setattr("app.instance_config.artifacts_limits", lambda: capped)
    assert _add(env, root, "Two").status_code == 201
    refused = _add(env, root, "Three")
    assert refused.status_code == 409 and refused.json()["detail"]["error"] == "working_copy_limit"

    capped = {**real_limits(), "max_working_copies_per_user": 3}
    monkeypatch.setattr("app.instance_config.artifacts_limits", lambda: capped)
    full = _add(env, root, "Four")
    assert full.status_code == 409 and full.json()["detail"]["error"] == "working_copy_limit"

    monkeypatch.setattr("app.instance_config.artifacts_limits", real_limits)
    published = _publish(env, root)
    assert published.status_code == 200, published.text
    late = _add(env, root, "Late")
    assert late.status_code == 409 and late.json()["detail"]["error"] == "invalid_state"


def test_a_draft_page_follows_both_switches(env, pages_switch, switch):
    root = base._new(env)
    pages_switch["knowledge"] = False
    off = _add(env, root)
    assert off.status_code == 404 and off.json()["detail"]["error"] == "artifact_knowledge_spaces_disabled"
    pages_switch["knowledge"] = True
    switch["on"] = False
    closed = _add(env, root)
    assert closed.status_code == 404 and closed.json()["detail"]["error"] == "artifact_web_editor_disabled"


def test_the_database_refuses_a_draft_page_that_cannot_be_stored(env, pages_switch):
    from src.repositories import artifact_working_copies_repo

    root = base._new(env)
    page = _add(env, root).json()
    engine = artifact_working_copies_repo().engine
    with pytest.raises(sa.exc.IntegrityError), engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE artifact_working_copies SET artifact_id = :a WHERE id = :i"),
            {"a": "x", "i": page["id"]},
        )
    with pytest.raises(sa.exc.IntegrityError), engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE artifact_working_copies SET planned_page_id = NULL WHERE id = :i"), {"i": page["id"]}
        )


def test_a_draft_page_is_published_with_its_document_and_a_retry_changes_nothing(env, pages_switch):
    root, kids = _family(env)
    refused = _publish(env, kids[0])
    assert refused.status_code == 409
    assert refused.json()["detail"]["error"] == "publish_the_document"
    assert refused.json()["detail"]["root_working_copy_id"] == root["id"]

    published = _publish(env, root)
    assert published.status_code == 200, published.text
    body = published.json()
    assert body["status"] == "complete" and body["home"]["version"] == 1 and body["version"] == 1
    assert [p["outcome"] for p in body["pages"]] == ["published"] * 3
    assert [p["working_copy_id"] for p in body["pages"]] == [k["id"] for k in kids]
    assert all(p["unpublished_changes"] is False for p in body["pages"])
    artifact_id = body["artifact_id"]
    assert _page_titles(env, artifact_id) == ["Alpha", "Beta", "Gamma"]

    for kid in kids:
        row = _row(kid["id"])
        assert row["parent_working_copy_id"] is None and row["artifact_id"] == artifact_id
        assert row["page_id"] == row["planned_page_id"] and row["published_revision"] == kid["revision"]
        assert _page_versions(row["planned_page_id"]) == [1]
    assert _get(env, root).json()["draft_pages"] == []
    spent = _spent(artifact_id)

    again = _publish(env, root)
    assert again.status_code == 200 and again.json()["status"] == "complete" and again.json()["pages"] == []
    assert _version_count(artifact_id) == 1 and _spent(artifact_id) == spent
    assert [_page_versions(_row(k["id"])["planned_page_id"]) for k in kids] == [[1], [1], [1]]


def test_a_stale_initiating_page_publishes_nothing(env, pages_switch):
    root, kids = _family(env)
    behind = {"working_copy_id": kids[0]["id"], "revision": kids[0]["revision"] - 1}
    stale = _publish(env, root, initiating_page=behind)
    assert stale.status_code == 409 and stale.json()["detail"]["error"] == "stale_revision"
    assert stale.json()["detail"]["working_copy_id"] == kids[0]["id"]
    assert _row(root["id"])["artifact_id"] is None
    stranger = _publish(env, root, initiating_page={"working_copy_id": "nope", "revision": 1})
    assert stranger.status_code == 404
    fresh = _publish(env, root, initiating_page={"working_copy_id": kids[0]["id"], "revision": kids[0]["revision"]})
    assert fresh.status_code == 200 and fresh.json()["status"] == "complete"


def test_a_lost_response_after_the_home_went_live_resumes_the_pages(env, pages_switch, monkeypatch):
    root, kids = _family(env)
    with _interrupt(monkeypatch, "_publish_child"):
        _publish_or_crash(env, root)
    artifact_id = _row(root["id"])["artifact_id"]
    assert artifact_id is not None and all(_row(k["id"])["artifact_id"] is None for k in kids)

    resumed = _publish(env, root)
    assert resumed.status_code == 200, resumed.text
    assert resumed.json()["status"] == "complete" and _outcomes(resumed) == ["published"] * 3
    assert _version_count(artifact_id) == 1
    assert _page_titles(env, artifact_id) == ["Alpha", "Beta", "Gamma"]


def test_a_crash_after_the_page_went_live_then_an_edit_then_a_retry_makes_one_page_and_keeps_the_edit(
    env, pages_switch, monkeypatch, store
):
    from src.repositories import artifact_pages_repo

    root, kids = _family(env)
    with _interrupt(monkeypatch, "_attach"):
        _publish_or_crash(env, root)
    alpha = _row(kids[0]["id"])
    assert alpha["parent_working_copy_id"] == root["id"] and alpha["artifact_id"] is None
    artifact_id = _row(root["id"])["artifact_id"]
    assert _page_versions(alpha["planned_page_id"]) == [1]
    spent = _spent(artifact_id)

    edited = _save(env, kids[0], markdown="# Alpha\n\nan edit made after the crash")
    assert edited.status_code == 200, edited.text
    resumed = _publish(env, root)
    assert resumed.status_code == 200, resumed.text
    pages = resumed.json()["pages"]
    assert [p["outcome"] for p in pages] == ["reconciled", "published", "published"]
    assert pages[0]["unpublished_changes"] is True and pages[1]["unpublished_changes"] is False
    assert _page_titles(env, artifact_id) == ["Alpha", "Beta", "Gamma"]
    assert _page_versions(alpha["planned_page_id"]) == [1]
    attached = _row(kids[0]["id"])
    assert attached["parent_working_copy_id"] is None and attached["page_id"] == alpha["planned_page_id"]
    assert attached["revision"] > attached["published_revision"]
    assert _spent(artifact_id) == spent + 2

    stored = artifact_pages_repo().version(alpha["planned_page_id"], 1)
    assert b"text of Alpha" in store.get_bytes(stored["source_key"])
    assert b"an edit made" not in store.get_bytes(stored["source_key"])
    ordinary = _publish(env, {"id": kids[0]["id"], "revision": attached["revision"]})
    assert ordinary.status_code == 200 and ordinary.json()["version"] == 2


def test_a_page_row_left_without_versions_is_resumed_in_its_position(env, pages_switch, monkeypatch):
    from src.repositories import artifact_pages_repo

    root, kids = _family(env)
    with _interrupt(monkeypatch, "_publish_child"):
        _publish_or_crash(env, root)
    artifact_id = _row(root["id"])["artifact_id"]
    planned = _row(kids[1]["id"])["planned_page_id"]
    artifact_pages_repo().create(artifact_id, "Beta", page_id=planned)

    resumed = _publish(env, root)
    assert resumed.status_code == 200, resumed.text
    assert resumed.json()["status"] == "complete"
    assert _page_versions(planned) == [1]
    assert _page_titles(env, artifact_id) == ["Alpha", "Beta", "Gamma"]
    assert artifact_pages_repo().get(artifact_id, planned)["position"] == 2


def test_a_planned_page_id_in_use_elsewhere_is_a_conflict_that_is_never_adopted(env, pages_switch, monkeypatch):
    from src.repositories import artifact_pages_repo

    root, kids = _family(env)
    with _interrupt(monkeypatch, "_publish_child"):
        _publish_or_crash(env, root)
    artifact_id = _row(root["id"])["artifact_id"]
    planned = _row(kids[0]["id"])["planned_page_id"]
    other = env["c"].post("/api/artifacts", json={"markdown": "# Elsewhere\n\ntext"}, headers=env["owner"]).json()
    artifact_pages_repo().create(other["id"], "Elsewhere", page_id=planned)

    resumed = _publish(env, root)
    assert resumed.status_code == 200, resumed.text
    body = resumed.json()
    assert body["status"] == "partial"
    assert [p["outcome"] for p in body["pages"]] == ["failed", "published", "published"]
    assert body["pages"][0]["error"]["code"] == "planned_page_conflict"
    assert _row(kids[0]["id"])["parent_working_copy_id"] == root["id"]
    assert artifact_pages_repo().get(other["id"], planned)["head_version"] is None
    assert _page_versions(planned) == []
    assert _page_titles(env, artifact_id) == ["Beta", "Gamma"]


def test_a_trashed_or_foreign_planned_page_is_a_conflict_too(env, pages_switch, monkeypatch):
    from src.repositories import artifact_pages_repo

    root, kids = _family(env, titles=("Alpha", "Beta"))
    with _interrupt(monkeypatch, "_attach", mode="fail"):
        first = _publish(env, root)
    assert first.status_code == 200 and _outcomes(first) == ["failed", "failed"]
    artifact_id = _row(root["id"])["artifact_id"]
    alpha, beta = (_row(k["id"])["planned_page_id"] for k in kids)
    artifact_pages_repo().trash(artifact_id, alpha, trashed=True)
    with artifact_pages_repo().engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE artifact_page_versions SET publish_token = 'wc:somebody-else:1' WHERE page_id = :p"),
            {"p": beta},
        )
    resumed = _publish(env, root)
    assert resumed.status_code == 200, resumed.text
    assert _outcomes(resumed) == ["failed", "failed"]
    assert {p["error"]["code"] for p in resumed.json()["pages"]} == {"planned_page_conflict"}
    assert _page_versions(alpha) == [1] and _page_versions(beta) == [1]
    assert all(_row(k["id"])["parent_working_copy_id"] == root["id"] for k in kids)


def test_a_retried_planned_page_write_reaches_the_receipt_and_spends_nothing_more(env, pages_switch):
    from src.artifacts.pages import ArtifactPagesService
    from src.artifacts.service import service

    pub = env["c"].post("/api/artifacts", json={"markdown": "# Memo\n\nhome"}, headers=env["owner"]).json()
    actor = {"id": "analyst1", "agent_id": None, "level": "owner"}
    args = {
        "actor": actor,
        "artifact_id": pub["id"],
        "page_id": "ap_planned1",
        "position": 3,
        "title": "Alpha",
        "markdown": "# Alpha\n\ntext",
        "publish_token": "wc:child1:1",
    }
    first = ArtifactPagesService(service()).publish_planned(**args)
    spent = _spent(pub["id"])
    again = ArtifactPagesService(service()).publish_planned(**args)
    assert again["number"] == first["number"] and _page_versions("ap_planned1") == [1]
    assert _spent(pub["id"]) == spent


def test_edits_saves_and_deletes_during_a_publish_get_document_publishing(env, pages_switch, store, monkeypatch):
    root, kids = _family(env)
    reached, release = threading.Event(), threading.Event()
    real_put = store.put_bytes

    def slow(key, data, md5):
        if "/pages/" in key:
            reached.set()
            assert release.wait(30)
        return real_put(key, data, md5)

    monkeypatch.setattr(store, "put_bytes", slow)
    result: dict = {}
    worker = threading.Thread(target=lambda: result.update(r=_publish(env, root)))
    worker.start()
    try:
        assert reached.wait(30)
        refusals = [
            _save(env, kids[1], markdown="# Beta\n\nlate"),
            _save(env, root, markdown="# Memo\n\nlate"),
            env["c"].delete(f"{BASE}/{kids[1]['id']}", headers=env["owner"]),
            env["c"].delete(f"{BASE}/{root['id']}", headers=env["owner"]),
            _add(env, root, "Late"),
            base._rebase(env, kids[1], 1),
            _publish(env, root),
        ]
        errors = [r.json()["detail"]["error"] for r in refusals]
        assert [r.status_code for r in refusals] == [409] * 7
        assert errors == ["document_publishing"] * 7
    finally:
        release.set()
        worker.join(30)
    assert result["r"].status_code == 200, result["r"].text
    assert result["r"].json()["status"] == "complete"
    assert _row(kids[1]["id"])["revision"] == kids[1]["revision"]
    after = _save(env, {**_row(kids[1]["id"]), "title": "Beta"}, markdown="# Beta\n\nafter")
    assert after.status_code == 200


def test_a_request_that_finds_its_page_attached_meanwhile_retries_without_the_document_lock(
    env, pages_switch, monkeypatch
):
    from src.artifacts.working_copies import working_copies

    root, kids = _family(env, titles=("Alpha",))
    with _interrupt(monkeypatch, "_attach"):
        _publish_or_crash(env, root)
    child = _row(kids[0]["id"])
    svc = working_copies()
    repo = svc.repo
    real = repo.document_lock
    taken: list[str] = []

    @contextmanager
    def racing(target):
        taken.append(target)
        if len(taken) == 1:
            repo.attach_child(
                child["id"],
                "analyst1",
                root_working_copy_id=root["id"],
                artifact_id=_row(root["id"])["artifact_id"],
                revision=child["revision"],
                version=1,
            )
        with real(target) as held:
            yield held

    monkeypatch.setattr(repo, "document_lock", racing)
    seen = svc._in_document("analyst1", child["id"], lambda: repo.get_meta(child["id"]))
    assert taken == [root["id"]]
    assert seen["parent_working_copy_id"] is None and seen["page_id"] == child["planned_page_id"]


def test_pages_off_blocks_the_pages_not_the_document_and_a_later_publish_finishes_them(env, pages_switch):
    root, kids = _family(env, titles=("Alpha", "Beta"))
    assert env["c"].delete(f"{BASE}/{kids[1]['id']}", headers=env["owner"]).status_code == 204
    empty = _add(env, root, "Empty").json()
    assert _save(env, empty, markdown="").status_code == 200
    pages_switch["knowledge"] = False

    published = _publish(env, root)
    assert published.status_code == 200, published.text
    body = published.json()
    assert body["status"] == "partial" and [p["outcome"] for p in body["pages"]] == ["blocked", "blocked"]
    assert {p["error"]["code"] for p in body["pages"]} == {"pages_off"}
    read = _get(env, kids[0])
    assert read.status_code == 200 and read.json()["blocked"]["code"] == "artifact_knowledge_spaces_disabled"
    assert _save(env, kids[0], markdown="# Alpha\n\nx").status_code == 404

    pages_switch["knowledge"] = True
    invalid = _publish(env, root)
    assert invalid.status_code == 422 and invalid.json()["detail"]["error"] == "pages_invalid"
    assert [p["working_copy_id"] for p in invalid.json()["detail"]["pages"]] == [empty["id"]]
    artifact_id = body["artifact_id"]
    assert _page_titles(env, artifact_id) == []
    assert env["c"].delete(f"{BASE}/{empty['id']}", headers=env["owner"]).status_code == 204

    finished = _publish(env, root)
    assert finished.status_code == 200 and finished.json()["status"] == "complete"
    assert _page_titles(env, artifact_id) == ["Alpha"]
    assert _version_count(artifact_id) == 1


def test_an_empty_edit_of_an_already_live_page_does_not_block_the_recovery(env, pages_switch, monkeypatch):
    root, kids = _family(env, titles=("Alpha", "Beta"))
    with _interrupt(monkeypatch, "_attach"):
        _publish_or_crash(env, root)
    assert _save(env, kids[0], markdown="").status_code == 200
    resumed = _publish(env, root)
    assert resumed.status_code == 200, resumed.text
    assert _outcomes(resumed) == ["reconciled", "published"]
    assert resumed.json()["pages"][0]["unpublished_changes"] is True


def test_a_failed_first_page_is_published_later_in_its_own_place(env, pages_switch, store, monkeypatch):
    root, kids = _family(env)
    alpha = _row(kids[0]["id"])["planned_page_id"]
    real_put = store.put_bytes
    state = {"fail": True}

    def flaky(key, data, md5):
        if state["fail"] and f"/pages/{alpha}/" in key:
            raise RuntimeError("storage down")
        return real_put(key, data, md5)

    monkeypatch.setattr(store, "put_bytes", flaky)
    first = _publish(env, root)
    assert first.status_code == 200, first.text
    assert first.json()["status"] == "partial"
    assert _outcomes(first) == ["failed", "published", "published"]
    artifact_id = first.json()["artifact_id"]
    assert _page_titles(env, artifact_id) == ["Beta", "Gamma"]

    state["fail"] = False
    second = _publish(env, root)
    assert second.status_code == 200 and second.json()["status"] == "complete"
    assert _outcomes(second) == ["published"]
    assert _page_titles(env, artifact_id) == ["Alpha", "Beta", "Gamma"]
    assert _page_versions(alpha) == [1]


def test_discarding_the_document_discards_only_the_pages_that_are_not_published(env, pages_switch, store, monkeypatch):
    root, kids = _family(env)
    alpha = _row(kids[0]["id"])["planned_page_id"]
    real_put = store.put_bytes

    def flaky(key, data, md5):
        if f"/pages/{alpha}/" in key:
            raise RuntimeError("storage down")
        return real_put(key, data, md5)

    monkeypatch.setattr(store, "put_bytes", flaky)
    assert _publish(env, root).json()["status"] == "partial"
    assert env["c"].delete(f"{BASE}/{root['id']}", headers=env["owner"]).status_code == 204
    assert _row(kids[0]["id"]) is None
    assert _row(kids[1]["id"]) is not None and _row(kids[2]["id"]) is not None
    assert _get(env, kids[1]).status_code == 200


def test_a_pending_page_needs_editor_access_to_the_artifact_once_the_document_has_one(env, pages_switch, monkeypatch):
    from src.repositories import artifact_working_copies_repo, artifacts_repo

    root = base._new(env, markdown="# Theirs\n\nhome", title="Theirs")
    kid = _add(env, root, "Alpha").json()
    assert _save(env, kid, markdown="# Alpha\n\ntext").status_code == 200
    with _interrupt(monkeypatch, "_publish_child"):
        _publish_or_crash(env, root)
    artifact_id = _row(root["id"])["artifact_id"]
    assert _get(env, kid).status_code == 200

    engine = artifact_working_copies_repo().engine
    with engine.begin() as conn:
        conn.execute(sa.text("UPDATE artifacts SET owner_user_id = 'other1' WHERE id = :a"), {"a": artifact_id})
    repo = artifacts_repo()
    with repo.engine.begin() as conn:
        repo.replace_user_grants(conn, artifact_id, {}, actor_id="other1")

    current = _row(kid["id"])
    assert _get(env, kid).status_code == 404
    assert _save(env, {**current, "title": "Alpha"}, markdown="# Alpha\n\nsneaky").status_code == 404
    assert _publish(env, root).status_code in (403, 404)
    assert _row(kid["id"])["markdown"] == "# Alpha\n\ntext"
    assert env["c"].delete(f"{BASE}/{kid['id']}", headers=env["owner"]).status_code == 204


def test_the_assistant_resolves_a_pending_page_through_its_document(env, pages_switch):
    from src.artifacts import editor_assistant
    from src.artifacts.errors import InvalidContent, WorkingCopyNotFound
    from src.artifacts.working_copies import working_copies

    root = base._new(env)
    kid = _add(env, root, "Alpha").json()
    svc = working_copies()
    assert editor_assistant._authorize(svc, "analyst1", kid["id"])["id"] == kid["id"]
    with pytest.raises(WorkingCopyNotFound):
        editor_assistant._authorize(svc, "other1", kid["id"])
    with pytest.raises(InvalidContent):
        editor_assistant._open_comment(_row(kid["id"]), "analyst1", "c1")
    pages_switch["knowledge"] = False
    with pytest.raises(ArtifactError):
        editor_assistant._authorize(svc, "analyst1", kid["id"])


def test_a_switch_turned_off_between_pages_stops_the_rest_cleanly(env, pages_switch, switch, monkeypatch):
    from src.artifacts.working_copies import WorkingCopies

    root, kids = _family(env)
    real = WorkingCopies._publish_child

    def then_off(self, *args, **kwargs):
        out = real(self, *args, **kwargs)
        switch["on"] = False
        return out

    monkeypatch.setattr(WorkingCopies, "_publish_child", then_off)
    first = _publish(env, root)
    assert first.status_code == 200, first.text
    assert _outcomes(first) == ["published", "blocked", "blocked"]
    assert first.json()["status"] == "partial"
    assert first.json()["pages"][1]["error"]["code"] == "artifact_web_editor_disabled"
    assert _row(kids[1]["id"])["parent_working_copy_id"] == root["id"]
    monkeypatch.setattr(WorkingCopies, "_publish_child", real)
    switch["on"] = True
    done = _publish(env, root)
    assert done.status_code == 200 and done.json()["status"] == "complete"
    assert _page_titles(env, first.json()["artifact_id"]) == ["Alpha", "Beta", "Gamma"]


def test_the_pages_switch_turned_off_while_a_page_is_written_leaves_no_half_page(env, pages_switch, store, monkeypatch):
    from src.repositories import artifact_pages_repo

    root, kids = _family(env)
    real_put = store.put_bytes

    def flip(key, data, md5):
        if "/pages/" in key:
            pages_switch["knowledge"] = False
        return real_put(key, data, md5)

    monkeypatch.setattr(store, "put_bytes", flip)
    first = _publish(env, root)
    assert first.status_code == 200, first.text
    assert _outcomes(first) == ["failed", "blocked", "blocked"]
    assert first.json()["pages"][0]["error"]["code"] == "artifact_knowledge_spaces_disabled"
    planned = [_row(k["id"])["planned_page_id"] for k in kids]
    assert [_page_versions(p) for p in planned] == [[], [], []]
    assert artifact_pages_repo().has_reserved(planned[0]) is False

    monkeypatch.setattr(store, "put_bytes", real_put)
    pages_switch["knowledge"] = True
    done = _publish(env, root)
    assert done.status_code == 200 and done.json()["status"] == "complete"
    assert [_page_versions(p) for p in planned] == [[1], [1], [1]]


def test_access_lost_between_pages_blocks_the_rest(env, pages_switch, monkeypatch):
    from src.artifacts.working_copies import WorkingCopies
    from src.repositories import artifacts_repo

    root, kids = _family(env)
    real = WorkingCopies._publish_child
    done: list[str] = []

    def then_revoke(self, user, user_id, root_id, child, artifact_id):
        out = real(self, user, user_id, root_id, child, artifact_id)
        if not done:
            done.append(artifact_id)
            repo = artifacts_repo()
            with repo.engine.begin() as conn:
                conn.execute(sa.text("UPDATE artifacts SET owner_user_id = 'other1' WHERE id = :a"), {"a": artifact_id})
                repo.replace_user_grants(conn, artifact_id, {}, actor_id="other1")
        return out

    monkeypatch.setattr(WorkingCopies, "_publish_child", then_revoke)
    first = _publish(env, root)
    assert first.status_code == 200, first.text
    assert _outcomes(first) == ["published", "blocked", "blocked"]
    assert first.json()["status"] == "partial"
    assert [_page_versions(_row(k["id"])["planned_page_id"]) for k in kids[1:]] == [[], []]


def test_a_reader_cannot_attach_a_live_page_through_a_retried_publish(env, pages_switch, monkeypatch):
    from src.repositories import artifacts_repo

    root, kids = _family(env, titles=("Alpha",))
    with _interrupt(monkeypatch, "_attach"):
        _publish_or_crash(env, root)
    artifact_id = _row(root["id"])["artifact_id"]
    repo = artifacts_repo()
    with repo.engine.begin() as conn:
        conn.execute(sa.text("UPDATE artifacts SET owner_user_id = 'other1' WHERE id = :a"), {"a": artifact_id})
        repo.replace_user_grants(conn, artifact_id, {"analyst1": "read"}, actor_id="other1")
    refused = _publish(env, root)
    assert refused.status_code in (403, 404), refused.text
    assert _row(kids[0]["id"])["parent_working_copy_id"] == root["id"]


def test_a_page_trashed_between_the_check_and_the_attach_is_not_attached(env, pages_switch, monkeypatch):
    from src.repositories import artifact_pages_repo
    from src.repositories.artifact_working_copies_pg import ArtifactWorkingCopiesPgRepository

    root, kids = _family(env, titles=("Alpha", "Beta"))
    real = ArtifactWorkingCopiesPgRepository.attach_child
    state = {"first": True}

    def trash_first(self, working_copy_id, owner_user_id, **kwargs):
        if state["first"]:
            state["first"] = False
            row = self.get(working_copy_id)
            artifact_pages_repo().trash(kwargs["artifact_id"], row["planned_page_id"], trashed=True)
        return real(self, working_copy_id, owner_user_id, **kwargs)

    monkeypatch.setattr(ArtifactWorkingCopiesPgRepository, "attach_child", trash_first)
    first = _publish(env, root)
    assert first.status_code == 200, first.text
    assert _outcomes(first) == ["failed", "published"]
    assert first.json()["pages"][0]["error"]["code"] == "planned_page_conflict"
    assert _row(kids[0]["id"])["parent_working_copy_id"] == root["id"]


def test_opening_a_live_page_whose_draft_is_pending_attaches_that_draft_instead_of_a_second_copy(
    env, pages_switch, monkeypatch
):
    root, kids = _family(env, titles=("Alpha",))
    with _interrupt(monkeypatch, "_attach"):
        _publish_or_crash(env, root)
    pending = _row(kids[0]["id"])
    artifact_id = _row(root["id"])["artifact_id"]
    edited = _save(env, kids[0], markdown="# Alpha\n\nedited after the crash")
    assert edited.status_code == 200
    opened = env["c"].post(
        BASE, json={"artifact_id": artifact_id, "page_id": pending["planned_page_id"]}, headers=env["owner"]
    )
    assert opened.status_code == 200, opened.text
    assert opened.json()["id"] == kids[0]["id"]
    attached = _row(kids[0]["id"])
    assert attached["parent_working_copy_id"] is None and attached["page_id"] == pending["planned_page_id"]
    assert attached["markdown"].endswith("edited after the crash")
    with _row_engine().connect() as conn:
        copies = conn.execute(
            sa.text("SELECT count(*) FROM artifact_working_copies WHERE page_id = :p"),
            {"p": pending["planned_page_id"]},
        ).scalar()
    assert copies == 1
    again = _publish(env, root)
    assert again.status_code == 200 and again.json()["status"] == "complete"


def _row_engine():
    from src.repositories import artifact_working_copies_repo

    return artifact_working_copies_repo().engine


def test_a_never_published_document_without_pages_is_also_locked_against_a_publish(env, pages_switch):
    from src.repositories import artifact_working_copies_repo

    root = base._new(env)
    repo = artifact_working_copies_repo()
    with repo.document_lock(root["id"]) as held:
        assert held
        saved = _save(env, root, markdown="# Memo\n\nlate")
        gone = env["c"].delete(f"{BASE}/{root['id']}", headers=env["owner"])
    assert saved.status_code == 409 and saved.json()["detail"]["error"] == "document_publishing"
    assert gone.status_code == 409 and gone.json()["detail"]["error"] == "document_publishing"
    assert _row(root["id"]) is not None


def test_a_document_discarded_while_a_page_is_added_answers_not_found_not_a_server_error(
    env, pages_switch, monkeypatch
):
    from src.repositories.artifact_working_copies_pg import ArtifactWorkingCopiesPgRepository

    root = base._new(env)

    def vanished(self, **kwargs):
        raise sa.exc.IntegrityError("insert", {}, Exception("foreign key"))

    monkeypatch.setattr(ArtifactWorkingCopiesPgRepository, "create_child", vanished)
    assert _add(env, root).status_code == 404


def test_a_page_too_large_once_built_is_caught_before_the_home_goes_live(env, pages_switch, monkeypatch):
    from src.artifacts.errors import TooLarge
    from src.artifacts.service import ArtifactsService

    real = ArtifactsService.check_built_sizes

    def check(self, document, source_bytes):
        if source_bytes and b"BIGPAGE" in source_bytes:
            raise TooLarge("built page too large")
        return real(self, document, source_bytes)

    monkeypatch.setattr(ArtifactsService, "check_built_sizes", check)
    root, kids = _family(env, titles=("Alpha",))
    assert _save(env, kids[0], markdown="# Alpha\n\nBIGPAGE").status_code == 200
    refused = _publish(env, root)
    assert refused.status_code == 422 and refused.json()["detail"]["error"] == "pages_invalid"
    assert refused.json()["detail"]["pages"][0]["code"] == "too_large"
    assert _row(root["id"])["artifact_id"] is None


def test_a_page_naming_an_unknown_asset_is_caught_before_the_home_goes_live(env, pages_switch):
    root, kids = _family(env, titles=("Alpha",))
    marker = "9" * 64
    assert _save(env, kids[0], markdown=f"# Alpha\n\n![x](agnes-asset:{marker})").status_code == 200
    refused = _publish(env, root)
    assert refused.status_code == 422 and refused.json()["detail"]["error"] == "pages_invalid"
    assert refused.json()["detail"]["pages"][0]["code"] == "unknown_asset"
    assert _row(root["id"])["artifact_id"] is None


def test_adding_a_page_rechecks_both_switches_after_waiting_for_the_owner_lock(env, pages_switch, switch, monkeypatch):
    from src.repositories.artifact_working_copies_pg import ArtifactWorkingCopiesPgRepository

    real = ArtifactWorkingCopiesPgRepository.owner_lock

    @contextmanager
    def flipped(self, owner):
        with real(self, owner):
            pages_switch["knowledge"] = False
            yield

    root = base._new(env)
    monkeypatch.setattr(ArtifactWorkingCopiesPgRepository, "owner_lock", flipped)
    off = _add(env, root)
    assert off.status_code == 404 and off.json()["detail"]["error"] == "artifact_knowledge_spaces_disabled"

    @contextmanager
    def closed(self, owner):
        with real(self, owner):
            pages_switch["knowledge"] = True
            switch["on"] = False
            yield

    pages_switch["knowledge"] = True
    monkeypatch.setattr(ArtifactWorkingCopiesPgRepository, "owner_lock", closed)
    shut = _add(env, root)
    assert shut.status_code == 404 and shut.json()["detail"]["error"] == "artifact_web_editor_disabled"


def test_the_editor_switch_turned_off_while_a_page_is_written_leaves_no_half_page(
    env, pages_switch, switch, store, monkeypatch
):
    root, kids = _family(env)
    real_put = store.put_bytes

    def flip(key, data, md5):
        if "/pages/" in key:
            switch["on"] = False
        return real_put(key, data, md5)

    monkeypatch.setattr(store, "put_bytes", flip)
    first = _publish(env, root)
    assert first.status_code == 200, first.text
    assert _outcomes(first) == ["failed", "blocked", "blocked"]
    assert first.json()["pages"][0]["error"]["code"] == "artifact_web_editor_disabled"
    planned = [_row(k["id"])["planned_page_id"] for k in kids]
    assert [_page_versions(p) for p in planned] == [[], [], []]


def test_a_home_receipt_is_recorded_before_the_pages_are_checked(env, pages_switch, monkeypatch):
    root, kids = _family(env, titles=("Alpha", "Beta"))
    with _interrupt(monkeypatch, "_receipt"):
        _publish_or_crash(env, root)
    assert _row(root["id"])["artifact_id"] is None
    assert _save(env, kids[1], markdown="").status_code == 200
    refused = _publish(env, root)
    assert refused.status_code == 422 and refused.json()["detail"]["error"] == "pages_invalid"
    assert _row(root["id"])["artifact_id"] is not None


def test_a_lock_that_cannot_be_released_cleanly_drops_its_connection(env):
    from src.repositories.artifact_working_copies_pg import ArtifactWorkingCopiesPgRepository

    real_engine = _row_engine()

    class Proxy:
        def __init__(self, conn):
            self.conn = conn
            self.invalidated = False

        def execute(self, statement, *args, **kwargs):
            if "pg_advisory_unlock" in str(statement):
                raise sa.exc.OperationalError("unlock", {}, Exception("lost"))
            return self.conn.execute(statement, *args, **kwargs)

        def commit(self):
            self.conn.commit()

        def invalidate(self):
            self.invalidated = True
            self.conn.invalidate()

        def close(self):
            self.conn.close()

    proxies: list[Proxy] = []

    class Engine:
        def connect(self):
            proxy = Proxy(real_engine.connect())
            proxies.append(proxy)
            return proxy

    repo = ArtifactWorkingCopiesPgRepository(Engine())
    with repo.document_lock("doc-under-test") as held:
        assert held
    assert proxies[0].invalidated is True
    with ArtifactWorkingCopiesPgRepository(real_engine).document_lock("doc-under-test") as again:
        assert again


def test_the_attach_rechecks_the_switches_after_it_holds_the_row_locks(env, pages_switch, monkeypatch):
    from src.repositories.artifact_pages_pg import ArtifactPagesPgRepository
    from src.repositories.artifact_working_copies_pg import ArtifactWorkingCopiesPgRepository

    real_attach = ArtifactWorkingCopiesPgRepository.attach_child
    real_get = ArtifactPagesPgRepository.get
    state = {"attaching": False}

    def attach(self, *args, **kwargs):
        state["attaching"] = True
        try:
            return real_attach(self, *args, **kwargs)
        finally:
            state["attaching"] = False

    def get(self, artifact_id, page_id, **kwargs):
        found = real_get(self, artifact_id, page_id, **kwargs)
        if state["attaching"] and kwargs.get("lock"):
            pages_switch["knowledge"] = False
        return found

    monkeypatch.setattr(ArtifactWorkingCopiesPgRepository, "attach_child", attach)
    monkeypatch.setattr(ArtifactPagesPgRepository, "get", get)
    root, kids = _family(env, titles=("Alpha",))
    first = _publish(env, root)
    assert first.status_code == 200, first.text
    assert _outcomes(first) == ["blocked"]
    assert first.json()["pages"][0]["error"]["code"] == "artifact_knowledge_spaces_disabled"
    assert _row(kids[0]["id"])["parent_working_copy_id"] == root["id"]
