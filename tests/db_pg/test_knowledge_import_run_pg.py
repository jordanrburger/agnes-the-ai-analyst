from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import pytest
import sqlalchemy as sa

from tests.db_pg.test_knowledge_imports_pg import (  # noqa: F401
    BASE,
    _connect_oauth,
    _vault_key,
    env,
)
from tests.knowledge_import_site import MEDIA_HOST, FakeSite
from tests.test_knowledge_import_pilot import seed_guide

KIND = "knowledge-import-run"


@pytest.fixture
def world(request, monkeypatch):
    ctx = request.getfixturevalue("env")
    from src.artifacts import transfer_import
    from src.knowledge_import import confluence_client
    from tests.artifacts.fakes import FakeObjectStore

    store = FakeObjectStore()
    monkeypatch.setattr("src.artifacts.store.artifacts_object_store", lambda: store)
    monkeypatch.setenv("AGNES_ARTIFACTS_ENABLED", "1")
    monkeypatch.setenv("AGNES_ARTIFACTS_HOST", "hub.agnes.example.com")
    monkeypatch.setenv("AGNES_ARTIFACTS_EXTERNAL_ACCESS", "allow")
    ctx.cfg[("artifacts",)] = {"enabled": True, "default_visibility": "public"}
    ctx.flags["artifact_knowledge_spaces"] = True
    ctx.flags["artifact_space_reader"] = True
    ctx.cfg[("knowledge_import", "concurrency")] = 1
    site = FakeSite()
    seed_guide(site)
    site.versions["10"][0]["body"] = '<ac:structured-macro ac:name="livesearch"/>'
    site.add_folder("40", "Archive folder", parent="10")
    site.add_page("41", "In folder", parent="40", parent_type="folder", body="<p>inside</p>")
    site.add_page("30", "Secret", parent="10", body="<p>hidden</p>")
    site.add_page("31", "Under secret", parent="30", body="<p>hidden too</p>")
    site.restricted["30"] = True
    monkeypatch.setattr(confluence_client, "_send", site)
    monkeypatch.setattr(confluence_client, "_stream", site.stream_factory())
    monkeypatch.setattr(transfer_import, "enqueue_job", lambda artifact_id: transfer_import.run_import(artifact_id))
    ctx.site = site
    return ctx


def _inventoried(w) -> str:
    import_id = str(_connect_oauth(w)["id"])
    with w.engine.begin() as conn:
        conn.execute(sa.text("UPDATE knowledge_imports SET state = 'inventory_done' WHERE id = :i"), {"i": import_id})
        conn.execute(
            sa.text(
                "INSERT INTO knowledge_import_items (import_id, kind, source_id, title, payload) "
                "VALUES (:i, 'space', '1', 'Engineering', CAST(:p AS jsonb))"
            ),
            {"i": import_id, "p": json.dumps({"key": "ENG", "type": "global"})},
        )
    return import_id


def _preview(w, import_id, fresh=False) -> dict:
    started = w.client.post(f"{BASE}/{import_id}/plans", json={"space_id": "1", "fresh": fresh}, headers=w.admin)
    assert started.status_code == 202, started.text
    _drain()
    shown = w.client.get(f"{BASE}/{import_id}/plans/{started.json()['id']}", headers=w.admin)
    assert shown.status_code == 200, shown.text
    return shown.json()


def _start(w, import_id):
    url = f"{BASE}/{import_id}/runs"
    first = w.client.post(url, json={"space_id": "1"}, headers=w.admin)
    if first.status_code != 409 or first.json()["detail"]["error"] != "plan_required":
        return first
    plan = _preview(w, import_id)
    return w.client.post(url, json={"space_id": "1", "plan_id": plan["id"]}, headers=w.admin)


def _drain(limit=100, on_claim=None):
    from app.worker.registry import ClaimContext, Deferred
    from src.knowledge_import.run import run_import
    from src.repositories import jobs_repo

    jobs = jobs_repo()
    for _ in range(limit):
        job = jobs.claim_next(kinds=[KIND], worker_id="test-worker", lease_seconds=600)
        if job is None:
            return None
        if on_claim is not None:
            on_claim(job)
        result = run_import(job["payload_json"], ClaimContext(job["id"], job["lease_token"]))
        if isinstance(result, Deferred):
            jobs.defer(job["id"], job["lease_token"], datetime.now(UTC) - timedelta(seconds=1), payload=result.payload)
            continue
        jobs.complete(job["id"], "test-worker", job["lease_token"], result=result)
        return result
    raise AssertionError("the run never finished")


def _run(w, import_id) -> dict:
    started = _start(w, import_id)
    assert started.status_code == 202, started.text
    _drain()
    shown = w.client.get(f"{BASE}/{import_id}/runs/{started.json()['id']}", headers=w.admin)
    assert shown.status_code == 200, shown.text
    return shown.json()


def _sql(w, sql, **params):
    with w.engine.connect() as conn:
        return [dict(r) for r in conn.execute(sa.text(sql), params).mappings()]


def _imported(w) -> list[dict]:
    return _sql(w, "SELECT * FROM artifacts WHERE origin = 'confluence' ORDER BY title")


def test_a_space_becomes_owner_only_artifacts_with_versions_dates_comments_tree_and_file_names(world):
    import_id = _inventoried(world)
    run = _run(world, import_id)
    assert run["state"] == "done" and run["error"] is None
    assert run["progress"]["timings"]["artifacts_built"] == 3
    assert [(a["title"], a["state"]) for a in run["artifacts"]] == [
        ("Home", "done"),
        ("Guide", "done"),
        ("In folder", "done"),
    ]
    assert [(s["id"], s["reason"], s["descendants"]) for s in run["result"]["skipped"]] == [("30", "restricted", 1)]
    assert "title" not in run["result"]["skipped"][0]
    owner = _sql(world, "SELECT created_by FROM knowledge_imports WHERE id = :i", i=import_id)[0]["created_by"]
    rows = _imported(world)
    assert [r["title"] for r in rows] == ["Guide", "Home", "In folder"]
    assert {r["owner_user_id"] for r in rows} == {owner}
    assert {r["visibility"] for r in rows} == {"instance"} and {r["instance_audience"] for r in rows} == {"shared"}
    guide = next(r for r in rows if r["title"] == "Guide")
    assert guide["original_created_at"].year == 2024
    versions = _sql(world, "SELECT count(*) AS n FROM artifact_versions WHERE artifact_id = :a", a=guide["id"])[0]["n"]
    page_versions = _sql(
        world,
        "SELECT count(*) AS n FROM artifact_page_versions v JOIN artifact_pages p ON p.id = v.page_id WHERE p.artifact_id = :a",
        a=guide["id"],
    )[0]["n"]
    assert (versions, page_versions) == (2, 2)
    pages = {
        p["title"]: p["parent_page_id"]
        for p in _sql(
            world, "SELECT id, title, parent_page_id FROM artifact_pages WHERE artifact_id = :a", a=guide["id"]
        )
    }
    child = _sql(world, "SELECT id FROM artifact_pages WHERE artifact_id = :a AND title = 'Child'", a=guide["id"])[0][
        "id"
    ]
    assert pages["Grandchild"] == child and pages["Child"] is None
    threads = _sql(world, "SELECT count(*) AS n FROM artifact_comment_threads WHERE artifact_id = :a", a=guide["id"])[
        0
    ]["n"]
    replies = _sql(
        world,
        "SELECT count(*) AS n FROM artifact_comment_replies r JOIN artifact_comment_threads t ON t.id = r.thread_id WHERE t.artifact_id = :a",
        a=guide["id"],
    )[0]["n"]
    assert (threads, replies) == (5, 1)
    names = {
        r["filename"] for r in _sql(world, "SELECT filename FROM artifact_assets WHERE artifact_id = :a", a=guide["id"])
    }
    assert names == {"diagram.png", "report.pdf"}
    assert not [r for r in _sql(world, "SELECT 1 FROM artifacts WHERE title IN ('Secret', 'Under secret')")]


def test_a_crash_after_acceptance_before_the_mapping_does_not_duplicate(world, monkeypatch):
    from src.repositories.knowledge_imports_pg import KnowledgeImportsPgRepository as Repo

    import_id = _inventoried(world)
    real = Repo.set_artifact
    crashed = {"done": False}

    def flaky(self, *args, **kwargs):
        if kwargs.get("state") == "accepted" and not crashed["done"]:
            crashed["done"] = True
            raise RuntimeError("crash")
        return real(self, *args, **kwargs)

    monkeypatch.setattr(Repo, "set_artifact", flaky)
    first = _run(world, import_id)
    assert first["state"] == "failed" and first["error"] == "internal_error"
    assert len(_imported(world)) == 1
    second = _run(world, import_id)
    assert second["state"] == "done"
    titles = [r["title"] for r in _imported(world)]
    assert sorted(titles) == ["Guide", "Home", "In folder"]


def test_a_second_run_skips_what_is_finished(world):
    import_id = _inventoried(world)
    assert _run(world, import_id)["state"] == "done"
    before = len(_imported(world))
    reads = len([1 for p, _, _ in world.site.calls if p.endswith("/versions")])
    downloads = len(world.site.downloads)
    again = _run(world, import_id)
    assert again["state"] == "done" and [a["state"] for a in again["artifacts"]] == ["done"] * 3
    assert len(_imported(world)) == before
    assert len([1 for p, _, _ in world.site.calls if p.endswith("/versions")]) == reads
    assert len(world.site.downloads) == downloads


def test_cancel_and_end_import_stop_the_run(world):
    import_id = _inventoried(world)
    started = {}

    def cancel_while_reading_the_last_page(index, path, query):
        if path == "/api/v2/pages/41/versions" and not started.get("cancelled"):
            started["cancelled"] = True
            stopped = world.client.post(f"{BASE}/{import_id}/runs/{started['run']}/cancel", headers=world.admin)
            assert stopped.status_code == 200, stopped.text

    world.site.hook = cancel_while_reading_the_last_page
    first = _start(world, import_id)
    started["run"] = first.json()["id"]
    _drain()
    shown = world.client.get(f"{BASE}/{import_id}/runs/{started['run']}", headers=world.admin).json()
    assert shown["state"] == "cancelled"
    assert [r["title"] for r in _imported(world)] == ["Guide", "Home"]

    world.site.hook = None
    second = _start(world, import_id)
    assert second.status_code == 202

    def end_import(index, path, query):
        if path == "/api/v2/pages/41/versions":
            world.client.post(f"{BASE}/{import_id}/close", headers=world.admin)

    world.site.hook = end_import
    _drain()
    ended = world.client.get(f"{BASE}/{import_id}/runs/{second.json()['id']}", headers=world.admin)
    assert ended.status_code == 200 and ended.json()["state"] == "cancelled"
    assert [r["title"] for r in _imported(world)] == ["Guide", "Home"]
    row = _sql(world, "SELECT state, access_token_enc FROM knowledge_imports WHERE id = :i", i=import_id)[0]
    assert row["state"] == "closed" and row["access_token_enc"] is None


def test_a_cancelled_run_stops_the_queued_importer_job(world, monkeypatch):
    from src.artifacts import transfer_import

    import_id = _inventoried(world)
    monkeypatch.setattr("src.knowledge_import.run.POLL_SECONDS", 0)
    state = {}

    def queue_then_cancel(artifact_id):
        state["artifact"] = artifact_id
        stopped = world.client.post(f"{BASE}/{import_id}/runs/{state['run']}/cancel", headers=world.admin)
        assert stopped.status_code == 200, stopped.text

    monkeypatch.setattr(transfer_import, "enqueue_job", queue_then_cancel)
    started = _start(world, import_id)
    state["run"] = started.json()["id"]
    _drain()
    shown = world.client.get(f"{BASE}/{import_id}/runs/{state['run']}", headers=world.admin).json()
    assert shown["state"] == "cancelled"
    outcome = transfer_import.run_import(state["artifact"])
    assert outcome["status"] == "failed" and outcome["reason"] == "origin_revoked"
    row = _sql(world, "SELECT import_state FROM artifacts WHERE id = :a", a=state["artifact"])[0]
    assert row["import_state"] == "failed"


def test_a_crash_between_acceptance_and_hand_over_is_repaired_without_a_duplicate(world, monkeypatch):
    from src.artifacts import transfer_import

    import_id = _inventoried(world)
    real = transfer_import.finish_accept
    crashed = {"done": False}

    def flaky(svc, accepted, spool):
        if not crashed["done"]:
            crashed["done"] = True
            raise RuntimeError("crash")
        return real(svc, accepted, spool)

    monkeypatch.setattr(transfer_import, "finish_accept", flaky)
    assert _run(world, import_id)["state"] == "failed"
    assert _sql(world, "SELECT count(*) AS n FROM artifacts WHERE import_state = 'importing'")[0]["n"] == 1
    second = _run(world, import_id)
    assert second["state"] == "done"
    done = sorted(r["title"] for r in _imported(world) if r["import_state"] is None)
    assert done == ["Guide", "Home", "In folder"]
    assert _sql(world, "SELECT count(*) AS n FROM artifacts WHERE import_state = 'failed'")[0]["n"] == 1


def test_a_second_run_keeps_the_partition_of_the_first(world):
    import_id = _inventoried(world)
    assert _run(world, import_id)["state"] == "done"
    world.site.add_page("50", "Brand new", parent="10", body="<p>new</p>")
    world.site.pages["22"]["parentId"] = "10"
    again = _run(world, import_id)
    assert again["state"] == "done" and [a["title"] for a in again["artifacts"]] == ["Home", "Guide", "In folder"]
    assert sorted(r["title"] for r in _imported(world)) == ["Guide", "Home", "In folder"]
    guide = next(r for r in _imported(world) if r["title"] == "Guide")
    pages = _sql(world, "SELECT title FROM artifact_pages WHERE artifact_id = :a", a=guide["id"])
    assert "Grandchild" in {p["title"] for p in pages}


def test_macro_replacement_required_by_a_new_restriction_is_kept_in_the_plan(world):
    import_id = _inventoried(world)
    world.site.restricted.clear()

    def restrict_while_reading_the_guide(index, path, query):
        if path == "/api/v2/pages/20/versions":
            world.site.restricted["20"] = True

    world.site.hook = restrict_while_reading_the_guide
    first = _run(world, import_id)
    assert first["state"] == "failed"
    assert [a["error"] for a in first["artifacts"] if a["state"] == "failed"] == ["restriction_changed"]
    query = (
        "SELECT plan ->> 'strip_macros' AS strip FROM knowledge_import_runs WHERE mode = 'import' ORDER BY created_at"
    )
    assert [p["strip"] for p in _sql(world, query)] == ["true"]
    second = _run(world, import_id)
    assert [p["strip"] for p in _sql(world, query)] == ["true", "true"] and second["id"] != first["id"]


def test_an_adopting_run_authorizes_the_nested_import_a_cancelled_run_left_queued(world, monkeypatch):
    from src.artifacts import transfer_import

    import_id = _inventoried(world)
    monkeypatch.setattr("src.knowledge_import.run.POLL_SECONDS", 0)
    state = {}

    def queue_then_cancel(artifact_id):
        state["artifact"] = artifact_id
        world.client.post(f"{BASE}/{import_id}/runs/{state['run']}/cancel", headers=world.admin)

    monkeypatch.setattr(transfer_import, "enqueue_job", queue_then_cancel)
    state["run"] = _start(world, import_id).json()["id"]
    _drain()
    monkeypatch.setattr(transfer_import, "enqueue_job", lambda artifact_id: transfer_import.run_import(artifact_id))
    second = _run(world, import_id)
    assert second["state"] == "done"
    done = sorted(r["title"] for r in _imported(world) if r["import_state"] is None)
    assert done == ["Guide", "Home", "In folder"]
    assert _sql(world, "SELECT count(*) AS n FROM artifacts WHERE import_state = 'failed'")[0]["n"] == 0


def _owner(w, import_id):
    from src.repositories import users_repo

    created = _sql(w, "SELECT created_by FROM knowledge_imports WHERE id = :i", i=import_id)[0]["created_by"]
    return users_repo().get_by_id(created)


def _row(run, title):
    return next(a for a in run["artifacts"] if a["title"] == title)


def test_a_preview_reports_the_plan_and_writes_no_artifact(world):
    import_id = _inventoried(world)
    shown = _preview(world, import_id)
    assert shown["mode"] == "preview" and shown["state"] == "done" and shown["error"] is None
    summary = shown["result"]["summary"]
    assert (summary["spaces"], summary["artifacts"], summary["pages"], summary["skipped"]) == (1, 2, 5, 1)
    assert [(t["title"], t["depth"], t["pages"]) for t in summary["tree"]] == [("Home", 1, 5)]
    assert _imported(world) == []
    assert _sql(world, "SELECT count(*) AS n FROM knowledge_import_artifacts")[0]["n"] == 0
    assert _sql(world, "SELECT count(*) AS n FROM artifact_spaces")[0]["n"] == 0


def test_a_preview_read_in_parallel_stores_the_plan_and_digest_of_a_sequential_one(world):
    import threading

    for page in ("60", "61", "62", "63", "64"):
        world.site.add_page(page, f"Extra {page}", parent="10", body=f"<p>{page}</p>")
    world.site.restricted["62"] = "error"
    world.site.add_folder("70", "Nested folder", parent="64")
    for folder in ("71", "72", "73", "74", "75"):
        world.site.add_folder(folder, f"Folder {folder}", parent=str(int(folder) - 1), parent_type="folder")
    refused = {
        "/api/v2/pages/20/attachments",
        "/api/v2/pages/63/attachments",
        "/api/v2/folders/75/direct-children",
    }
    import_id = _inventoried(world)

    def soft_failures(index, path, query):
        return (403,) if path in refused else None

    def stored(shown):
        row = _sql(world, "SELECT plan, plan_digest FROM knowledge_import_runs WHERE id = :i", i=shown["id"])[0]
        return row["plan"], row["plan_digest"]

    order: list[str] = []

    def children_read(path, query):
        if path.endswith("/direct-children") and "cursor" not in query:
            return next(part for part in path.split("/") if part.isdigit())
        return None

    def sequential_reads(index, path, query):
        node = children_read(path, query)
        if node is not None:
            order.append(node)
        return soft_failures(index, path, query)

    world.site.hook = sequential_reads
    sequential = stored(_preview(world, import_id))
    world.cfg[("knowledge_import", "concurrency")] = 3
    holds = {
        ("restriction", "10"): "64",
        ("attachments", "10"): "64",
        ("children", "64"): "62",
        ("children", "61"): "41",
    }
    released = {key: threading.Event() for key in holds}
    held: dict[tuple[str, str], bool] = {}
    requested: list[str] = []
    retained = {"peak": 0}
    lock = threading.Lock()

    def out_of_order(index, path, query):
        read = children_read(path, query)
        if read is not None:
            with lock:
                requested.append(read)
                ahead = sum(order.index(other) >= order.index(read) for other in requested)
                retained["peak"] = max(retained["peak"], ahead)
        if "/restriction/" in path:
            kind = "restriction"
        elif path.endswith("/attachments"):
            kind = "attachments"
        elif path.endswith("/direct-children"):
            kind = "children"
        else:
            return soft_failures(index, path, query)
        node = next(part for part in path.split("/") if part.isdigit())
        for key, trigger in holds.items():
            if key[0] == kind and trigger == node:
                released[key].set()
        if (kind, node) in holds and (kind, node) not in held:
            held[(kind, node)] = released[(kind, node)].wait(timeout=5)
        return soft_failures(index, path, query)

    world.site.hook = out_of_order
    parallel = stored(_preview(world, import_id))
    assert held == dict.fromkeys(holds, True)
    assert sorted(requested) == sorted(order) and retained["peak"] == 3
    assert sequential[0]["incomplete"]["75"] == "forbidden"
    assert set(sequential[0]["incomplete"]) >= {"20", "63"}
    assert any(s["id"] == "62" for s in sequential[0]["skipped"])
    assert parallel == sequential


def test_a_run_binds_the_confirmed_plan_and_a_changed_source_asks_again(world):
    import_id = _inventoried(world)
    url = f"{BASE}/{import_id}/runs"
    refused = world.client.post(url, json={"space_id": "1"}, headers=world.admin)
    assert refused.status_code == 409 and refused.json()["detail"]["error"] == "plan_required"
    unknown = world.client.post(
        url, json={"space_id": "1", "plan_id": "00000000-0000-4000-8000-000000000000"}, headers=world.admin
    )
    assert unknown.status_code == 409 and unknown.json()["detail"]["error"] == "plan_unknown"
    plan = _preview(world, import_id)
    world.site.add_page("50", "Late arrival", parent="10", body="<p>new</p>")
    started = world.client.post(url, json={"space_id": "1", "plan_id": plan["id"]}, headers=world.admin)
    assert started.status_code == 202 and started.json()["bound_plan_id"] == plan["id"]
    _drain()
    stale = world.client.get(f"{url}/{started.json()['id']}", headers=world.admin).json()
    assert stale["state"] == "failed" and stale["error"] == "source_changed"
    assert _imported(world) == []
    assert _sql(world, "SELECT count(*) AS n FROM knowledge_import_artifacts")[0]["n"] == 0
    fresh_plan = _preview(world, import_id)
    assert fresh_plan["result"]["summary"]["artifacts"] == 3
    again = world.client.post(url, json={"space_id": "1", "plan_id": fresh_plan["id"]}, headers=world.admin)
    assert again.status_code == 202
    _drain()
    done = world.client.get(f"{url}/{again.json()['id']}", headers=world.admin).json()
    assert done["state"] == "done" and done["bound_plan_id"] == fresh_plan["id"]
    digests = _sql(
        world,
        "SELECT id, plan_digest FROM knowledge_import_runs WHERE id IN (:a, :b)",
        a=fresh_plan["id"],
        b=done["id"],
    )
    assert len({d["plan_digest"] for d in digests}) == 1
    assert sorted(r["title"] for r in _imported(world)) == ["Guide", "Home", "In folder", "Late arrival"]


def test_a_large_subtree_becomes_a_nested_space_built_through_the_spaces_service_and_stays_owner_only(world):
    from app.artifacts.access import effective_level
    from src.artifacts.errors import NotFound
    from src.artifacts.spaces import service as spaces_service
    from src.repositories import artifacts_repo, knowledge_imports_repo, users_repo

    world.cfg[("knowledge_import", "artifact_max_pages")] = 2
    import_id = _inventoried(world)
    run = _run(world, import_id)
    assert run["state"] == "done" and run["error"] is None
    assert [(a["title"], a["role"], a["parent_key"], a["state"]) for a in run["artifacts"]] == [
        ("Home", "space", None, "done"),
        ("Guide", "space", "10:0", "done"),
        ("Guide", "artifact", "20:0", "done"),
        ("Child", "artifact", "20:0", "done"),
        ("In folder", "artifact", "10:0", "done"),
    ]
    home, guide = _row(run, "Home")["artifact_id"], _row(run, "Guide")["artifact_id"]
    guide_document = next(a for a in run["artifacts"] if a["title"] == "Guide" and a["role"] == "artifact")[
        "artifact_id"
    ]
    assert run["result"]["top_space"]["artifact_id"] == home
    assert {r["artifact_id"] for r in _sql(world, "SELECT artifact_id FROM artifact_spaces")} == {home, guide}
    owner = _owner(world, import_id)
    spaces = spaces_service()
    top = spaces.curation(user=owner, artifact_id=home)
    assert top["home_mode"] == "index"
    assert [m["id"] for m in top["members"]] == [guide, _row(run, "In folder")["artifact_id"]]
    nested = spaces.curation(user=owner, artifact_id=guide)
    assert nested["home_mode"] == "index" and [m["id"] for m in nested["members"]] == [
        guide_document,
        _row(run, "Child")["artifact_id"],
    ]
    users_repo().create(id="other", email="other@test.com", name="Other")
    other = users_repo().get_by_id("other")
    for artifact_id in (home, guide, _row(run, "Child")["artifact_id"]):
        assert effective_level(other, artifacts_repo().get(artifact_id)) is None
    with pytest.raises(NotFound):
        spaces.curation(user=other, artifact_id=home)
    hub = knowledge_imports_repo().imported_page("cloud-1", "20")
    assert hub["artifact_id"] == guide_document and hub["is_home"] is True
    assert knowledge_imports_repo().imported_page("cloud-1", "10")["artifact_id"] == home


def test_a_crash_after_the_imports_before_the_spaces_are_built_resumes_and_never_overwrites_a_person(
    world, monkeypatch
):
    from src.artifacts.spaces import service as spaces_service
    from src.repositories.knowledge_imports_pg import KnowledgeImportsPgRepository as Repo

    import_id = _inventoried(world)
    real = Repo.mark_reconciled
    crashed = {"done": False}

    def flaky(self, *args, **kwargs):
        if not crashed["done"]:
            crashed["done"] = True
            raise RuntimeError("crash")
        return real(self, *args, **kwargs)

    monkeypatch.setattr(Repo, "mark_reconciled", flaky)
    first = _run(world, import_id)
    assert first["state"] == "failed" and first["error"] == "internal_error" and first["phase"] == "reconcile"
    assert [a["state"] for a in first["artifacts"]] == ["done"] * 3
    monkeypatch.setattr(Repo, "mark_reconciled", real)
    second = _run(world, import_id)
    assert second["state"] == "done" and second["progress"]["gaps"] == ["some pages or folders were left out"]
    assert len(_imported(world)) == 3
    home, guide = _row(second, "Home")["artifact_id"], _row(second, "Guide")["artifact_id"]
    owner = _owner(world, import_id)
    spaces = spaces_service()
    top = spaces.curation(user=owner, artifact_id=home)
    assert top["home_mode"] == "index" and [m["id"] for m in top["members"]] == [
        guide,
        _row(second, "In folder")["artifact_id"],
    ]
    spaces.curate(
        user=owner,
        artifact_id=home,
        base_revision=top["revision"],
        base_incarnation=top["incarnation"],
        home_mode="authored",
        index_layout=top["index_layout"],
        members=[{"id": guide}],
    )
    third = _run(world, import_id)
    assert third["state"] == "done"
    assert any("edited by a person" in gap for gap in third["progress"]["gaps"])
    after = spaces.curation(user=owner, artifact_id=home)
    assert after["home_mode"] == "authored" and [m["id"] for m in after["members"]] == [guide]
    fourth = _run(world, import_id)
    assert fourth["state"] == "done" and any("edited by a person" in gap for gap in fourth["progress"]["gaps"])
    again = spaces.curation(user=owner, artifact_id=home)
    assert again["home_mode"] == "authored" and [m["id"] for m in again["members"]] == [guide]
    assert again["revision"] == after["revision"]


def test_a_hub_rejected_at_runtime_becomes_a_clean_container_named_after_the_space(world):
    import_id = _inventoried(world)

    def restrict_while_reading_the_home(index, path, query):
        if path == "/api/v2/pages/10/versions":
            world.site.restricted["10"] = True

    world.site.hook = restrict_while_reading_the_home
    run = _run(world, import_id)
    top = next(a for a in run["artifacts"] if a["parent_key"] is None)
    assert top["role"] == "space" and top["title"] == "Engineering" and top["state"] == "done"
    row = _sql(world, "SELECT title, original_created_at FROM artifacts WHERE id = :a", a=top["artifact_id"])[0]
    assert row["title"] == "Engineering" and row["original_created_at"] is None
    assert "Home" not in {r["title"] for r in _imported(world)}
    originals = _sql(
        world, "SELECT imported_original_id FROM artifact_versions WHERE artifact_id = :a", a=top["artifact_id"]
    )
    assert originals and all(":10:" not in (o["imported_original_id"] or "") for o in originals)


def test_a_space_home_with_text_becomes_its_first_document_and_the_page_link_resolves_to_it(world):
    from src.repositories import knowledge_imports_repo

    world.site.versions["10"][0]["body"] = "<p>Start here</p>"
    world.site.comments["10"] = [
        {"id": "c10", "kind": "footer", "createdAt": "2024-03-01T00:00:00Z", "body": "<p>question</p>", "page": "10"}
    ]
    import_id = _inventoried(world)
    run = _run(world, import_id)
    assert run["state"] == "done"
    hub, document = run["artifacts"][0], run["artifacts"][1]
    assert (hub["role"], hub["synthetic"], hub["parent_key"], hub["state"]) == ("space", True, None, "done")
    assert (document["root_page_id"], document["role"], document["position"]) == ("10", "artifact", 0)
    assert document["parent_key"] == "10:0" and document["state"] == "done"
    assert [a["title"] for a in run["artifacts"]] == ["Home", "Home", "Guide", "In folder"]
    mapped = knowledge_imports_repo().imported_page("cloud-1", "10")
    assert mapped is not None
    assert str(mapped["artifact_id"]) == document["artifact_id"] != hub["artifact_id"]
    assert mapped["is_home"] is True
    threads = _sql(
        world,
        "SELECT count(*) AS n FROM artifact_comment_threads WHERE artifact_id = :a",
        a=document["artifact_id"],
    )[0]["n"]
    assert threads == 1
    originals = _sql(
        world, "SELECT imported_original_id FROM artifact_versions WHERE artifact_id = :a", a=hub["artifact_id"]
    )
    assert originals and all(":10:" not in (o["imported_original_id"] or "") for o in originals)


def test_a_comment_added_to_an_empty_home_after_the_preview_makes_the_plan_stale(world):
    import_id = _inventoried(world)
    plan = _preview(world, import_id)
    world.site.comments["10"] = [
        {"id": "c10", "kind": "footer", "createdAt": "2024-03-01T00:00:00Z", "body": "<p>question</p>", "page": "10"}
    ]
    started = world.client.post(
        f"{BASE}/{import_id}/runs", json={"space_id": "1", "plan_id": plan["id"]}, headers=world.admin
    )
    assert started.status_code == 202
    _drain()
    stale = world.client.get(f"{BASE}/{import_id}/runs/{started.json()['id']}", headers=world.admin).json()
    assert stale["state"] == "failed" and stale["error"] == "source_changed"
    assert _imported(world) == []


def test_an_artifact_that_failed_in_one_slice_is_not_rebuilt_in_the_next(world, monkeypatch):
    from src.knowledge_import import bundle, run

    import_id = _inventoried(world)
    real = bundle.build_bundle
    builds: list[str] = []

    def counted(build_env, planned, *args, **kwargs):
        builds.append(planned.title)
        if planned.title == "Guide":
            raise bundle.PageUnreadable("macro output could not be matched")
        return real(build_env, planned, *args, **kwargs)

    monkeypatch.setattr(bundle, "build_bundle", counted)
    monkeypatch.setattr(run, "SLICE_SECONDS", -1.0)
    finished = _run(world, import_id)
    assert finished["state"] == "failed"
    assert [(a["title"], a["state"]) for a in finished["artifacts"]] == [
        ("Home", "done"),
        ("Guide", "failed"),
        ("In folder", "done"),
    ]
    assert builds.count("Guide") == 1


def test_a_run_over_several_slices_reports_the_time_and_traffic_of_all_of_them(world, monkeypatch):
    import re
    from urllib.parse import urlsplit

    from src.knowledge_import import run

    import_id = _inventoried(world)
    plan = _preview(world, import_id)
    site = world.site
    calls, downloads = len(site.calls), len(site.downloads)
    monkeypatch.setattr(run, "SLICE_SECONDS", -1.0)
    started = world.client.post(
        f"{BASE}/{import_id}/runs", json={"space_id": "1", "plan_id": plan["id"]}, headers=world.admin
    )
    assert started.status_code == 202, started.text
    _drain()
    shown = world.client.get(f"{BASE}/{import_id}/runs/{started.json()['id']}", headers=world.admin)
    assert shown.status_code == 200, shown.text
    assert shown.json()["state"] == "done"
    progress = shown.json()["progress"]
    fetched = site.downloads[downloads:]
    files = [re.search(r"/file/(\d+)-(\d+)/binary", urlsplit(url).path) for url, _ in fetched]
    sizes = [
        len(site.file_bytes(f"att{found.group(1)}", int(found.group(2))))
        for (url, _), found in zip(fetched, files, strict=True)
        if urlsplit(url).netloc == MEDIA_HOST and found
    ]
    assert progress["request_total"] == len(site.calls) - calls + len(fetched)
    assert progress["requests"] < progress["request_total"]
    timings = progress["timings"]
    assert timings["artifacts_built"] == 3
    assert timings["download_bytes"] == sum(sizes) > 0
    assert {"build_seconds", "handover_seconds", "importer_wait_seconds", "request_seconds"} <= timings.keys()


def test_a_long_rate_limit_wait_while_planning_halves_the_parallel_page_checks(world):
    world.cfg[("knowledge_import", "concurrency")] = 4
    import_id = _inventoried(world)
    limited: list[int] = []

    def limit_once(index, path, query):
        if path.endswith("/restriction/byOperation/read") and not limited:
            limited.append(index)
            return (429, {"retry-after": "120"})
        return None

    world.site.hook = limit_once
    shown = _preview(world, import_id)
    assert limited and shown["state"] == "done", shown
    assert shown["progress"]["concurrency"] == 2


def test_a_run_that_keeps_losing_the_site_ends_failed_after_the_outage_limit(world, monkeypatch):
    from src.knowledge_import import confluence_client, run

    monkeypatch.setattr(confluence_client, "BACKOFF_BASE_SECONDS", 0.0)
    import_id = _inventoried(world)
    started = _start(world, import_id)
    assert started.status_code == 202, started.text

    def down(index, path, query):
        raise confluence_client.ConfluenceError("unreachable")

    world.site.hook = down
    _drain()
    run_id = started.json()["id"]
    shown = world.client.get(f"{BASE}/{import_id}/runs/{run_id}", headers=world.admin).json()
    assert shown["state"] == "failed" and shown["error"] == "unreachable", shown
    stored = _sql(world, "SELECT progress FROM knowledge_import_runs WHERE id = :r", r=run_id)[0]["progress"]
    assert stored["outages"] == run.MAX_OUTAGES


def test_two_artifacts_are_read_and_handed_over_at_the_same_time(world, monkeypatch):
    import threading

    from src.knowledge_import import bundle

    world.cfg[("knowledge_import", "concurrency")] = 2
    real = bundle.build_bundle
    together = threading.Barrier(2)
    lock = threading.Lock()
    builds: list[str] = []

    def paired(build_env, planned, *args, **kwargs):
        with lock:
            builds.append(planned.title)
            first_two = len(builds) <= 2
        if first_two:
            together.wait(timeout=10)
        return real(build_env, planned, *args, **kwargs)

    monkeypatch.setattr(bundle, "build_bundle", paired)
    finished = _run(world, _inventoried(world))
    assert finished["state"] == "done" and finished["error"] is None
    assert [(a["title"], a["state"]) for a in finished["artifacts"]] == [
        ("Home", "done"),
        ("Guide", "done"),
        ("In folder", "done"),
    ]
    assert sorted(r["title"] for r in _imported(world)) == ["Guide", "Home", "In folder"]
    assert finished["progress"]["concurrency"] == 2 and finished["progress"]["in_flight"] == 0


def test_a_stop_in_one_artifact_stops_the_run_and_starts_no_further_artifact(world, monkeypatch):
    import threading

    from src.knowledge_import import bundle, run

    world.cfg[("knowledge_import", "concurrency")] = 2
    import_id = _inventoried(world)
    started = _start(world, import_id)
    assert started.status_code == 202, started.text
    run_id = started.json()["id"]
    real = bundle.build_bundle
    together = threading.Barrier(2)
    cancelled = threading.Event()
    lock = threading.Lock()
    builds: list[str] = []

    def stopping(build_env, planned, *args, **kwargs):
        with lock:
            builds.append(planned.title)
        together.wait(timeout=10)
        if planned.title == "Guide":
            stopped = world.client.post(f"{BASE}/{import_id}/runs/{run_id}/cancel", headers=world.admin)
            cancelled.set()
            assert stopped.status_code == 200, stopped.text
            raise run._Stop("cancel")
        assert cancelled.wait(timeout=10)
        return real(build_env, planned, *args, **kwargs)

    monkeypatch.setattr(bundle, "build_bundle", stopping)
    _drain()
    shown = world.client.get(f"{BASE}/{import_id}/runs/{run_id}", headers=world.admin).json()
    assert shown["state"] == "cancelled"
    assert sorted(builds) == ["Guide", "Home"]
    assert _imported(world) == []


def test_an_artifact_built_before_a_sibling_required_stripping_is_rebuilt_stripped(world, monkeypatch):
    import threading

    from src.knowledge_import import bundle
    from src.repositories.knowledge_imports_pg import KnowledgeImportsPgRepository

    world.cfg[("knowledge_import", "concurrency")] = 4
    world.site.restricted.clear()
    real_build = bundle.build_bundle
    real_require = KnowledgeImportsPgRepository.require_strip
    required = threading.Event()
    folder_started = threading.Event()
    folder_builds: list[bool] = []

    def require_and_tell(self, *args, **kwargs):
        real_require(self, *args, **kwargs)
        required.set()

    def racing(build_env, planned, *args, **kwargs):
        if planned.title == "In folder":
            folder_builds.append(build_env.strip_macros)
            if len(folder_builds) == 1:
                folder_started.set()
                assert required.wait(timeout=10)
            return real_build(build_env, planned, *args, **kwargs)
        if planned.title == "Guide":
            assert folder_started.wait(timeout=10)
        built = real_build(build_env, planned, *args, **kwargs)
        if planned.title == "Guide":
            world.site.restricted["20"] = True
        return built

    monkeypatch.setattr(KnowledgeImportsPgRepository, "require_strip", require_and_tell)
    monkeypatch.setattr(bundle, "build_bundle", racing)
    finished = _run(world, _inventoried(world))
    assert _row(finished, "Guide")["error"] == "restriction_changed"
    assert _row(finished, "In folder")["state"] == "done"
    assert folder_builds == [False, True]


def test_a_space_whose_fallback_was_interrupted_gets_it_in_the_next_slice(world, monkeypatch):
    from src.knowledge_import import run
    from src.repositories.knowledge_imports_pg import KnowledgeImportsPgRepository

    import_id = _inventoried(world)

    def restrict_while_reading_the_home(index, path, query):
        if path == "/api/v2/pages/10/versions":
            world.site.restricted["10"] = True

    world.site.hook = restrict_while_reading_the_home
    real = KnowledgeImportsPgRepository.fallback_row
    calls: list[str] = []

    def interrupted_once(self, *args, **kwargs):
        calls.append("fallback")
        if len(calls) == 1:
            raise run._Defer(datetime.now(UTC))
        return real(self, *args, **kwargs)

    monkeypatch.setattr(KnowledgeImportsPgRepository, "fallback_row", interrupted_once)
    finished = _run(world, import_id)
    top = next(a for a in finished["artifacts"] if a["parent_key"] is None)
    assert len(calls) == 2
    assert top["role"] == "space" and top["title"] == "Engineering" and top["state"] == "done"


def test_small_artifacts_keep_importing_while_the_largest_one_runs_past_the_slice(world, monkeypatch):
    import threading

    from src.knowledge_import import run

    world.cfg[("knowledge_import", "concurrency")] = 2
    clock = [0.0]
    real_init = run.RunJob.__init__

    def on_the_test_clock(self, **kwargs):
        real_init(self, **{**kwargs, "monotonic": lambda: clock[0]})

    monkeypatch.setattr(run.RunJob, "__init__", on_the_test_clock)
    import_id = _inventoried(world)
    folder_read = threading.Event()
    slices = [0]
    first_read: dict[str, int] = {}
    held: list[bool] = []

    def hold_the_guide(index, path, query):
        for page in ("10", "20", "41"):
            if path == f"/api/v2/pages/{page}/versions":
                first_read.setdefault(page, slices[0])
        if path == "/api/v2/pages/20/versions" and not held:
            held.append(folder_read.wait(timeout=30))
        elif path == "/api/v2/pages/10/versions":
            clock[0] += 2 * run.SLICE_SECONDS + 1
        elif path == "/api/v2/pages/41/versions":
            folder_read.set()

    def count_slice(job):
        slices[0] += 1

    world.site.hook = hold_the_guide
    started = _start(world, import_id)
    assert started.status_code == 202, started.text
    _drain(on_claim=count_slice)
    finished = world.client.get(f"{BASE}/{import_id}/runs/{started.json()['id']}", headers=world.admin).json()
    assert held == [True]
    assert first_read["10"] == first_read["20"] == first_read["41"]
    assert finished["state"] == "done"
    assert [r["title"] for r in _imported(world)] == ["Guide", "Home", "In folder"]


def test_the_artifact_with_the_most_pages_is_imported_first(world):
    import_id = _inventoried(world)
    reads: list[str] = []

    def record(index, path, query):
        for page in ("10", "20", "41"):
            if path == f"/api/v2/pages/{page}/versions" and page not in reads:
                reads.append(page)

    world.site.hook = record
    finished = _run(world, import_id)
    assert finished["state"] == "done"
    assert reads == ["20", "10", "41"]


def test_every_slice_closes_its_connections_when_deferred_cancelled_or_done(world, monkeypatch):
    from src.knowledge_import import confluence_client, run
    from src.net.ssrf_safe_client import build_client

    built = []

    def recorded(**kwargs):
        made = build_client(**kwargs)
        built.append(made)
        return made

    served: list[int] = []

    def counted(url, headers, client=None):
        served.append(id(client))
        return world.site(url, headers)

    monkeypatch.setattr(confluence_client, "build_client", recorded)
    monkeypatch.setattr(confluence_client, "_send", counted)
    import_id = _inventoried(world)
    plan = _preview(world, import_id)
    assert len(built) == 1 and built[0].is_closed
    monkeypatch.setattr(run, "SLICE_SECONDS", -1.0)
    started = {}

    def cancel_while_reading_the_last_page(index, path, query):
        if path == "/api/v2/pages/41/versions" and not started.get("cancelled"):
            started["cancelled"] = True
            stopped = world.client.post(f"{BASE}/{import_id}/runs/{started['run']}/cancel", headers=world.admin)
            assert stopped.status_code == 200, stopped.text

    world.site.hook = cancel_while_reading_the_last_page
    first = world.client.post(
        f"{BASE}/{import_id}/runs", json={"space_id": "1", "plan_id": plan["id"]}, headers=world.admin
    )
    assert first.status_code == 202, first.text
    started["run"] = first.json()["id"]
    _drain()
    shown = world.client.get(f"{BASE}/{import_id}/runs/{started['run']}", headers=world.admin).json()
    assert shown["state"] == "cancelled"
    assert all(made.is_closed for made in built)
    assert max(served.count(id(made)) for made in built) > 1


def test_a_new_import_of_a_space_whose_artifacts_are_in_the_trash_stops_without_adopting_them(world):
    from src.artifacts.service import service

    first_import = _inventoried(world)
    assert _run(world, first_import)["state"] == "done"
    owner = _owner(world, first_import)
    for row in _imported(world):
        service().trash(actor=owner, artifact_id=row["id"])
    before = len(_imported(world))
    assert world.client.post(f"{BASE}/{first_import}/close", headers=world.admin).status_code == 200
    run = _run(world, _inventoried(world))
    assert (run["state"], run["error"]) == ("failed", "artifacts_trashed")
    assert len(_imported(world)) == before
    assert {r["status"] for r in _imported(world)} == {"trashed"}
