from __future__ import annotations

import re

import pytest

from src.artifacts.errors import ArtifactError
from tests.db_pg.test_artifact_import_pg import (  # noqa: F401
    _artifacts_env,
    _auth,
    _export,
    _home,
    _import_now,
    _knowledge,
    _one,
    _pg,
    _ref,
    _rewrite,
    _service,
    fake_store,
)

pytestmark = pytest.mark.pg_only

OWNER = {"id": "analyst1", "agent_id": None, "level": "owner"}
PARTS = {
    "design": {"css": ".lead{font-size:1.25em}"},
    "behaviour": "document.getElementById('total').textContent = String(Agnes.dataset('phases').length);",
    "content": (
        '<section><h1>Delivery plan</h1><p class="lead">The pilot takes six weeks.</p><p id="total">0</p>'
        '<agnes-chart data="phases" type="bar" x="phase" y="weeks" label="Phases"></agnes-chart></section>'
    ),
    "data": {"phases": [{"phase": "Discovery", "weeks": 2}, {"phase": "Build", "weeks": 3}]},
}
DATASET_OR_TABLE = re.compile(
    r'<script type="application/json" data-agnes-dataset="[^"]+">.*?</script>|'
    r'<details class="agnes-dataset-table".*?</details>',
    re.S,
)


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
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    made = c.post("/api/artifacts", json={"title": "Plan", "parts": PARTS}, headers=tok)
    assert made.status_code == 201, made.text
    return c, tok, made.json()["id"]


def _edit(aid: str, ops, *, key: str, base: int | None = None, source: int | None = None, take=None):
    from src.artifacts.artifact_edit import ArtifactEditor

    head = _one("SELECT max(number) FROM artifact_versions WHERE artifact_id = :a AND state = 'live'", a=aid)
    return ArtifactEditor(_service()).edit(
        actor=OWNER,
        artifact_id=aid,
        base_version=base or head,
        from_version=source,
        ops=ops,
        idempotency_key=key,
        take=take,
    )


def _page(aid: str, number: int, column: str = "html_key") -> str:
    row = _service().repo.get_version(aid, number)
    return _service().store.get_bytes(row[column]).decode("utf-8")


def _live(aid: str) -> int:
    return _one("SELECT count(*) FROM artifact_versions WHERE artifact_id = :a AND state = 'live'", a=aid)


def test_a_dataset_change_publishes_a_new_version_whose_page_differs_only_in_that_dataset(
    state_backend, seeded_app_both, monkeypatch
):
    _, _, aid = _env(state_backend, seeded_app_both, monkeypatch)

    result = _edit(aid, [{"op": "set_data", "dataset": "phases", "json_pointer": "/1/weeks", "value": 7}], key="d")

    receipt = result["receipt"]
    assert result["published_version"] == 2 and receipt["kind"] == "composed"
    assert receipt["design_unchanged"] and receipt["behaviour_unchanged"] and receipt["structure_unchanged"]
    assert receipt["data_changed"] == ["phases"] and not receipt["parts"]["content"]["changed"]
    before, after = _page(aid, 1), _page(aid, 2)
    assert before != after and DATASET_OR_TABLE.sub("", before) == DATASET_OR_TABLE.sub("", after)
    assert '{"phase":"Build","weeks":7}' in after
    reading = _page(aid, 2, "source_key")
    assert "## Datasets" in reading and '"weeks":7' in reading and "| Build | 7 |" in reading


def test_the_look_lock_refuses_every_path_that_changes_design_or_behaviour(state_backend, seeded_app_both, monkeypatch):
    from src.artifacts.composed_publish import ComposedArtifacts

    c, tok, aid = _env(state_backend, seeded_app_both, monkeypatch)
    _edit(aid, [{"op": "patch_part", "part": "design", "old": "1.25em", "new": "1.4em"}], key="restyle")
    ComposedArtifacts(_service()).set_lock(actor=OWNER, artifact_id=aid, locked=True)
    attempts = [
        ([{"op": "patch_part", "part": "behaviour", "old": "length", "new": "length + 1"}], None, None),
        ([], None, {"design": 1}),
        ([{"op": "set_text", "block_id": "b2", "text": "Plan"}], 1, None),
    ]
    for index, (ops, source, take) in enumerate(attempts):
        with pytest.raises(ArtifactError) as refused:
            _edit(aid, ops, key=f"locked-{index}", source=source, take=take)
        assert refused.value.code == "look_locked"
    whole = c.post(f"/api/artifacts/{aid}/versions", json={"base_version": 2, "html": "<p>x</p>"}, headers=tok)
    other = {**PARTS, "design": {"css": "body{color:red}"}}
    parts = c.post(f"/api/artifacts/{aid}/versions", json={"base_version": 2, "parts": other}, headers=tok)
    assert [whole.status_code, parts.status_code] == [409, 409]
    assert whole.json()["detail"]["error"] == parts.json()["detail"]["error"] == "look_locked"
    assert _live(aid) == 2
    assert _one("SELECT count(*) FROM artifact_versions WHERE artifact_id = :a AND state <> 'live'", a=aid) == 0
    with pytest.raises(ArtifactError) as pinned:
        _service().set_head(actor=OWNER, artifact_id=aid, mode="pinned", number=1)
    assert pinned.value.code == "look_locked"
    assert _one("SELECT head_version FROM artifacts WHERE id = :a", a=aid) == 2
    text = _edit(aid, [{"op": "set_text", "block_id": "b3", "text": "Eight weeks."}], key="words")
    assert text["published_version"] == 3 and text["receipt"]["design_unchanged"]


def test_an_editor_who_is_not_the_owner_is_told_in_words_that_only_the_owner_locks_the_look(
    state_backend, seeded_app_both, monkeypatch
):
    from app.auth.jwt import create_access_token
    from src.repositories import users_repo

    c, tok, aid = _env(state_backend, seeded_app_both, monkeypatch)
    users_repo().create(id="editor1", email="editor1@test.com", name="Editor One")
    shared = c.put(
        f"/api/sharing/artifact/{aid}", json={"users": [{"email": "editor1@test.com", "level": "manage"}]}, headers=tok
    )
    assert shared.status_code in (200, 202), shared.text
    editor = _auth(create_access_token("editor1", "editor1@test.com"))

    for locked in (True, False):
        refused = c.put(f"/api/artifacts/{aid}/look-lock", json={"locked": locked}, headers=editor)
        assert refused.status_code == 403, refused.text
        detail = refused.json()["detail"]
        assert detail["error"] == "insufficient_level"
        assert detail["message"] == "Only the artifact's owner can lock or unlock its look."
        assert detail["hint"] == "Ask the artifact's owner to lock or unlock it."
    rotate = c.post(f"/api/artifacts/{aid}/rotate-link", headers=editor)
    assert rotate.status_code == 403
    assert rotate.json()["detail"]["message"] == "Only the artifact's owner can do this."


def test_artifact_lock_by_an_editor_answers_the_agent_in_a_sentence_with_the_hint(
    state_backend, seeded_app_both, monkeypatch
):
    import asyncio

    import httpx

    import app.api.mcp_http as mcp_mod
    from app.auth.jwt import create_access_token
    from src.repositories import users_repo

    pytest.importorskip("mcp", reason="mcp package not installed")
    c, tok, aid = _env(state_backend, seeded_app_both, monkeypatch)
    users_repo().create(id="editor1", email="editor1@test.com", name="Editor One")
    shared = c.put(
        f"/api/sharing/artifact/{aid}", json={"users": [{"email": "editor1@test.com", "level": "manage"}]}, headers=tok
    )
    assert shared.status_code in (200, 202), shared.text
    real_client = httpx.AsyncClient
    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda *a, **k: real_client(transport=httpx.ASGITransport(app=c.app), base_url="http://t"),
    )

    token = mcp_mod._current_token.set(create_access_token("editor1", "editor1@test.com"))
    try:
        with pytest.raises(httpx.HTTPStatusError) as refused:
            asyncio.run(mcp_mod.artifact_lock(artifact_id=aid, locked=True))
    finally:
        mcp_mod._current_token.reset(token)

    text = str(refused.value)
    assert text.startswith(
        "403 Forbidden — Only the artifact's owner can lock or unlock its look. "
        "Hint: Ask the artifact's owner to lock or unlock it. (insufficient_level)"
    )
    assert '"message"' not in text and '"hint"' not in text


def test_take_is_refused_when_the_taken_script_needs_what_the_content_no_longer_has(
    state_backend, seeded_app_both, monkeypatch
):
    _, _, aid = _env(state_backend, seeded_app_both, monkeypatch)
    _edit(aid, [{"op": "patch_part", "part": "behaviour", "old": "'phases'", "new": "'plan'"}], key="b")

    with pytest.raises(ArtifactError) as refused:
        _edit(aid, [{"op": "delete_block", "block_id": "total"}], key="t", take={"behaviour": 1})

    assert refused.value.code == "take_incompatible"
    assert refused.value.extra["missing_block_ids"] == ["total"]
    with pytest.raises(ArtifactError) as schema:
        _edit(
            aid,
            [{"op": "put_data", "dataset": "phases", "json": [{"stage": "A"}]}],
            key="s",
            take={"behaviour": 1},
        )
    assert schema.value.extra["changed_dataset_schemas"] == ["phases"]
    assert _edit(aid, [], key="ok", take={"behaviour": 1})["receipt"]["taken"] == {"behaviour": 1}
    adapted = _edit(
        aid,
        [
            {"op": "set_block", "block_id": "total", "html": '<p id="sum">0</p>'},
            {"op": "patch_part", "part": "behaviour", "old": "'total'", "new": "'sum'"},
        ],
        key="adapt",
        take={"behaviour": 1},
    )
    assert adapted["receipt"]["taken"] == {"behaviour": 1}


def test_a_finalize_that_fails_after_the_parts_were_uploaded_leaves_no_version_and_no_parts(
    state_backend, seeded_app_both, monkeypatch, store
):
    import sqlalchemy as sa

    from src.artifacts.composed_publish import is_part_key
    from src.repositories.artifact_parts_pg import ArtifactPartsPgRepository

    _, _, aid = _env(state_backend, seeded_app_both, monkeypatch)
    parts_before = {key for key in store.objects if is_part_key(key)}
    real = ArtifactPartsPgRepository.record_version

    def broken(*_args, **_kwargs):
        raise sa.exc.OperationalError("statement", {}, Exception("canceling statement due to statement timeout"))

    monkeypatch.setattr(ArtifactPartsPgRepository, "record_version", staticmethod(broken))
    with pytest.raises((ArtifactError, sa.exc.OperationalError)):
        _edit(aid, [{"op": "set_text", "block_id": "b3", "text": "Nine weeks."}], key="fail")

    assert _live(aid) == 1
    assert _one("SELECT count(*) FROM artifact_versions WHERE artifact_id = :a AND state <> 'live'", a=aid) == 0
    assert {key for key in store.objects if is_part_key(key)} == parts_before
    monkeypatch.setattr(ArtifactPartsPgRepository, "record_version", staticmethod(real))
    assert _edit(aid, [{"op": "set_text", "block_id": "b3", "text": "Nine weeks."}], key="fail")["published_version"]


def test_a_stale_base_is_refused_and_unreferenced_parts_are_collected(
    state_backend, seeded_app_both, monkeypatch, store
):
    from src.artifacts.composed_publish import is_part_key, sweep_parts

    _, _, aid = _env(state_backend, seeded_app_both, monkeypatch)
    _edit(aid, [{"op": "set_text", "block_id": "b3", "text": "Seven weeks."}], key="first", base=1)

    with pytest.raises(ArtifactError) as stale:
        _edit(aid, [{"op": "set_text", "block_id": "b3", "text": "Eight weeks."}], key="second", base=1)

    assert stale.value.code == "base_not_head"
    old_content = _one(
        "SELECT sha256 FROM artifact_version_parts WHERE artifact_id = :a AND number = 1 AND role = 'content'", a=aid
    )
    _service().delete_live_version(actor=OWNER, artifact_id=aid, number=1)
    sweep_parts(store=store, grace_seconds=0)
    remaining = {key.rsplit("/", 1)[1] for key in store.objects if is_part_key(key)}
    assert old_content not in remaining
    assert _one("SELECT count(*) FROM artifact_parts WHERE artifact_id = :a AND sha256 = :s", a=aid, s=old_content) == 0
    assert _page(aid, 2) and _edit(aid, [{"op": "set_text", "block_id": "b2", "text": "Plan"}], key="after")


def test_with_the_switch_off_composed_writes_are_refused_and_published_versions_still_serve(
    state_backend, seeded_app_both, monkeypatch
):
    c, tok, aid = _env(state_backend, seeded_app_both, monkeypatch)
    _switch(monkeypatch, on=False)

    created = c.post("/api/artifacts", json={"parts": PARTS}, headers=tok)
    updated = c.post(f"/api/artifacts/{aid}/versions", json={"base_version": 1, "parts": PARTS}, headers=tok)
    locked = c.put(f"/api/artifacts/{aid}/look-lock", json={"locked": True}, headers=tok)
    part = c.get(f"/api/artifacts/{aid}/versions/1/parts/content", headers=tok)

    for response in (created, updated, locked, part):
        assert response.status_code == 404
        assert response.json()["detail"]["error"] == "artifact_content_and_design_separation_disabled"
    assert "Delivery plan" in _service().read_html_text(aid, 1)
    assert "## Datasets" in _service().read_source(aid, 1)[1]


def test_a_reused_part_whose_blob_is_gone_is_restored_and_a_failed_update_leaves_no_reservation(
    state_backend, seeded_app_both, monkeypatch, store
):
    import sqlalchemy as sa

    from src.artifacts.composed_publish import ComposedArtifacts, part_key
    from src.repositories.artifact_parts_pg import ArtifactPartsPgRepository

    c, tok, aid = _env(state_backend, seeded_app_both, monkeypatch)
    design = _one(
        "SELECT sha256 FROM artifact_version_parts WHERE artifact_id = :a AND number = 1 AND role = 'design'", a=aid
    )
    _edit(aid, [{"op": "patch_part", "part": "design", "old": "1.25em", "new": "1.4em"}], key="away")
    _service().delete_live_version(actor=OWNER, artifact_id=aid, number=1)
    store.delete_object(part_key(aid, design))

    _edit(aid, [{"op": "patch_part", "part": "design", "old": "1.4em", "new": "1.25em"}], key="back")

    assert part_key(aid, design) in store.objects
    real = ArtifactPartsPgRepository.record_version

    def broken(*_args, **_kwargs):
        raise sa.exc.OperationalError("statement", {}, Exception("canceling statement due to statement timeout"))

    monkeypatch.setattr(ArtifactPartsPgRepository, "record_version", staticmethod(broken))
    changed = {**PARTS, "content": PARTS["content"].replace("six", "seven")}
    with pytest.raises((ArtifactError, sa.exc.OperationalError)):
        ComposedArtifacts(_service()).update(
            actor=OWNER, artifact_id=aid, raw_parts=changed, base_version=3, title=None, note=None
        )
    assert _one("SELECT count(*) FROM artifact_versions WHERE artifact_id = :a AND state <> 'live'", a=aid) == 0
    monkeypatch.setattr(ArtifactPartsPgRepository, "record_version", staticmethod(real))
    retried = c.post(f"/api/artifacts/{aid}/versions", json={"base_version": 3, "parts": changed}, headers=tok)
    assert retried.status_code == 201, retried.text


def test_imported_parts_are_kept_only_when_they_compile_to_the_imported_page(
    state_backend, seeded_app_both, monkeypatch, store
):
    from src.artifacts.composed_publish import ComposedArtifacts, part_key

    _, _, aid = _env(state_backend, seeded_app_both, monkeypatch)
    rows = _sql_rows(aid)
    blobs = {
        (f"data-{row['name']}" if row["role"] == "data" else row["role"]): store.objects[part_key(aid, row["sha256"])]
        for row in rows
    }
    page = _service().repo.get_version(aid, 1)
    composed = ComposedArtifacts(_service())

    assert composed._imported_build(blobs, page["html_sha256"], page["title"]) is not None
    tampered = {**blobs, "design": b'{"bundle":null,"css":"body{color:red}","system":null}'}
    assert composed._imported_build(tampered, page["html_sha256"], page["title"]) is None


GOOGLE_FONT = "https://fonts.googleapis.com/css2?family=Inter&display=swap"


def _bundled_parts() -> dict:
    import json

    import app.api.design_systems as ds_api

    bundle = json.loads((ds_api.EXAMPLE_DESIGN_SYSTEMS_DIR / "tech-docs.json").read_text())["bundle"]
    bundle = json.loads(json.dumps(bundle, sort_keys=True))
    return {**PARTS, "design": {"bundle": bundle, "css": PARTS["design"]["css"]}}


def test_an_import_keeps_composed_parts_whose_bundle_lists_an_external_font(
    state_backend, seeded_app_both, monkeypatch, store
):
    import json

    from src.artifacts.composed_publish import ComposedArtifacts, part_key

    _pg(state_backend)
    _switch(monkeypatch)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    made = c.post("/api/artifacts", json={"title": "Plan", "parts": _bundled_parts()}, headers=tok)
    assert made.status_code == 201, made.text
    aid = made.json()["id"]
    blobs = {
        (f"data-{row['name']}" if row["role"] == "data" else row["role"]): store.objects[part_key(aid, row["sha256"])]
        for row in _sql_rows(aid)
    }
    design = json.loads(blobs["design"].decode("utf-8"))
    design["bundle"]["fonts"].append({"href": GOOGLE_FONT})
    legacy = {**blobs, "design": json.dumps(design).encode("utf-8")}
    page = _service().repo.get_version(aid, 1)
    composed = ComposedArtifacts(_service())
    assert composed._imported_build(blobs, page["html_sha256"], page["title"]) is not None

    built = composed._imported_build(legacy, page["html_sha256"], page["title"])

    assert built is not None
    assert "fonts.googleapis.com" not in built.html


def test_complete_parts_whose_bundle_lists_an_external_font_publish_a_new_version(
    state_backend, seeded_app_both, monkeypatch
):
    import copy

    _pg(state_backend)
    _switch(monkeypatch)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    parts = _bundled_parts()
    made = c.post("/api/artifacts", json={"title": "Plan", "parts": parts}, headers=tok)
    assert made.status_code == 201, made.text
    aid = made.json()["id"]
    resent = copy.deepcopy(parts)
    resent["design"]["bundle"]["fonts"].append({"href": GOOGLE_FONT})
    resent["content"] = parts["content"].replace("six weeks", "seven weeks")

    r = c.post(f"/api/artifacts/{aid}/versions", json={"base_version": 1, "parts": resent}, headers=tok)

    assert r.status_code == 201, r.text
    page = _page(aid, 2)
    assert "seven weeks" in page and "fonts.googleapis.com" not in page
    assert page.count('href="/_static/fonts/fonts.css"') == 1


def test_a_repeated_bundled_font_link_is_kept_so_the_page_and_its_import_do_not_change(
    state_backend, seeded_app_both, monkeypatch, store
):
    import hashlib
    import json

    from src.artifacts import composed as model
    from src.artifacts.composed_publish import ComposedArtifacts, part_key

    _pg(state_backend)
    _switch(monkeypatch)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    parts = _bundled_parts()
    parts["design"]["bundle"]["fonts"] = [{"href": "/_static/fonts/fonts.css"}] * 2
    made = c.post("/api/artifacts", json={"title": "Plan", "parts": parts}, headers=tok)
    assert made.status_code == 201, made.text
    aid = made.json()["id"]
    assert _page(aid, 1).count('href="/_static/fonts/fonts.css"') == 2
    blobs = {
        (f"data-{row['name']}" if row["role"] == "data" else row["role"]): store.objects[part_key(aid, row["sha256"])]
        for row in _sql_rows(aid)
    }
    page = _service().repo.get_version(aid, 1)
    composed = ComposedArtifacts(_service())
    assert composed._imported_build(blobs, page["html_sha256"], page["title"]) is not None

    design = json.loads(blobs["design"].decode("utf-8"))
    design["bundle"]["fonts"] = [{"href": "/_static/fonts/fonts.css"}] * 3
    stored = model.Parts(
        design=design,
        behaviour=blobs["behaviour"].decode("utf-8"),
        content=blobs["content"].decode("utf-8"),
        data={label[len("data-") :]: json.loads(raw) for label, raw in blobs.items() if label.startswith("data-")},
    )
    resolved = model.resolve_design(design, _service().design_systems, _service().store)
    legacy_sha = hashlib.sha256(model.compile_html(stored, page["title"], resolved).encode("utf-8")).hexdigest()
    legacy = {**blobs, "design": json.dumps(design).encode("utf-8")}

    assert composed._imported_build(legacy, legacy_sha, page["title"]) is not None


UNSORTED_BUNDLE = {
    "tokens": {"color": {"$type": "color", "text": {"$value": "#111111"}, "accent": {"$value": "#0055ff"}}},
    "roles": {},
    "guidance": "# G",
}


def _unsorted(state_backend, seeded_app_both, monkeypatch):
    _pg(state_backend)
    _switch(monkeypatch)
    _knowledge(monkeypatch)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    parts = {**PARTS, "design": {"bundle": UNSORTED_BUNDLE}}
    made = c.post("/api/artifacts", json={"title": "Plan", "parts": parts}, headers=tok)
    assert made.status_code == 201, made.text
    return c, tok, made.json()["id"]


def test_a_page_published_from_an_unsorted_bundle_is_what_its_stored_parts_compile_to(
    state_backend, seeded_app_both, monkeypatch, store
):
    from src.artifacts.composed_publish import ComposedArtifacts

    _, _, aid = _unsorted(state_backend, seeded_app_both, monkeypatch)
    composed = ComposedArtifacts(_service())
    loaded = composed.load(aid, 1)
    page = _service().repo.get_version(aid, 1)

    rebuilt = composed.build(loaded.parts, page["title"])
    assert rebuilt.manifest["output_sha256"] == loaded.manifest["output_sha256"] == page["html_sha256"]


def test_an_export_of_a_page_from_an_unsorted_bundle_imports_with_its_parts(
    state_backend, seeded_app_both, monkeypatch, store
):
    from src.artifacts.composed_publish import ComposedArtifacts

    c, tok, aid = _unsorted(state_backend, seeded_app_both, monkeypatch)
    new = _import_now(c, tok, _export(c, tok, aid))

    assert ComposedArtifacts(_service()).is_composed(new, 1)
    assert c.get(f"/api/artifacts/imports/{new}", headers=tok).json()["report"]["parts_not_kept"] == []


def test_an_import_that_drops_composed_parts_lists_the_version_in_the_report(
    state_backend, seeded_app_both, monkeypatch, store
):
    from src.artifacts.composed_publish import ComposedArtifacts

    c, tok, aid = _env(state_backend, seeded_app_both, monkeypatch)
    _knowledge(monkeypatch)
    design = b'{"bundle":null,"css":"body{color:red}","system":null}'

    def tamper(files, manifest):
        ref = _home(manifest)[0]["files"]["parts"]["design"]
        files[ref["path"]] = design
        ref.update(_ref(ref["path"], design))

    new = _import_now(c, tok, _rewrite(_export(c, tok, aid), tamper))

    assert not ComposedArtifacts(_service()).is_composed(new, 1)
    report = c.get(f"/api/artifacts/imports/{new}", headers=tok).json()["report"]
    assert report["parts_not_kept"] == [{"version": 1, "original": 1}]


def test_an_import_without_parts_storage_lists_every_composed_version_in_the_report(
    state_backend, seeded_app_both, monkeypatch, store
):
    c, tok, aid = _env(state_backend, seeded_app_both, monkeypatch)
    _knowledge(monkeypatch)
    archive = _export(c, tok, aid)
    monkeypatch.setattr("src.artifacts.composed_publish.optional_repo", lambda: None)

    new = _import_now(c, tok, archive)

    report = c.get(f"/api/artifacts/imports/{new}", headers=tok).json()["report"]
    assert report["parts_not_kept"] == [{"version": 1, "original": 1}]
    assert _one("SELECT count(*) FROM artifact_version_parts WHERE artifact_id = :a", a=new) == 0


def _sql_rows(aid: str) -> list[dict]:
    from tests.db_pg.test_artifact_import_pg import _sql

    return _sql("SELECT role, name, sha256 FROM artifact_version_parts WHERE artifact_id = :a AND number = 1", a=aid)


def test_a_create_without_a_cover_stores_its_parts_once_under_the_created_artifact(
    state_backend, seeded_app_both, monkeypatch, store
):
    from src.artifacts.composed_publish import is_part_key

    uploads: list[str] = []
    real_put = store.put_bytes

    def recording_put(key, data, md5):
        if is_part_key(key):
            uploads.append(key)
        return real_put(key, data, md5)

    monkeypatch.setattr(store, "put_bytes", recording_put)
    _, _, aid = _env(state_backend, seeded_app_both, monkeypatch)

    stored = [key for key in store.objects if is_part_key(key)]
    rows = _one("SELECT count(*) FROM artifact_parts WHERE artifact_id = :a", a=aid)
    assert stored and all(key.startswith(f"artifacts/{aid}/parts/") for key in stored)
    assert len(stored) == rows and sorted(uploads) == sorted(stored)


def test_a_staged_blob_removed_before_finalize_is_restored(state_backend, seeded_app_both, monkeypatch, store):
    from src.artifacts.composed_publish import ComposedArtifacts, is_part_key

    _, _, aid = _env(state_backend, seeded_app_both, monkeypatch)
    real_put = store.put_bytes
    lost: set[str] = set()

    def put_lost_once(key, data, md5):
        if is_part_key(key) and key not in lost:
            lost.add(key)
            return None
        return real_put(key, data, md5)

    monkeypatch.setattr(store, "put_bytes", put_lost_once)
    _edit(aid, [{"op": "set_text", "block_id": "b3", "text": "Eleven weeks."}], key="lost")

    loaded = ComposedArtifacts(_service()).load(aid, 2)
    assert loaded is not None and "Eleven weeks." in loaded.parts.content


def test_r11_set_meta_on_a_composed_version_lands_in_the_same_version_as_the_part_edit(
    state_backend, seeded_app_both, monkeypatch
):
    _, _, aid = _env(state_backend, seeded_app_both, monkeypatch)
    _service().set_version_summary(actor=OWNER, artifact_id=aid, number=1, summary="Plan", keywords=["pilot"])

    both = _edit(
        aid,
        [
            {"op": "set_data", "dataset": "phases", "json_pointer": "/1/weeks", "value": 7},
            {"op": "set_meta", "title": "Delivery plan v2", "summary": "Longer build"},
        ],
        key="m-1",
    )
    alone = _edit(aid, [{"op": "set_meta", "keywords": ["pilot", "build"]}], key="m-2")

    receipt = both["receipt"]
    assert (both["published_version"], receipt["kind"], receipt["data_changed"]) == (2, "composed", ["phases"])
    assert receipt["metadata_changed"] == ["title", "summary"]
    version = _service().repo.get_version(aid, 2)
    assert (version["title"], version["summary"], list(version["keywords"])) == (
        "Delivery plan v2",
        "Longer build",
        ["pilot"],
    )
    assert _service().repo.get(aid)["title"] == "Delivery plan v2"
    assert (alone["published_version"], alone["receipt"]["metadata_changed"]) == (3, ["keywords"])
    assert alone["receipt"]["design_unchanged"] and not alone["receipt"]["data_changed"]
    assert _service().repo.get_version(aid, 3)["summary"] == "Longer build"
    with pytest.raises(ArtifactError) as nothing:
        _edit(aid, [{"op": "set_meta", "keywords": ["pilot", "build"]}], key="m-3")
    assert (nothing.value.code, _live(aid)) == ("invalid_edit", 3)


def test_r11_a_set_meta_title_with_repeated_spaces_keeps_its_parts_through_export_and_import(
    state_backend, seeded_app_both, monkeypatch, store
):
    from src.artifacts.composed_publish import ComposedArtifacts

    c, tok, aid = _env(state_backend, seeded_app_both, monkeypatch)
    _knowledge(monkeypatch)

    _edit(aid, [{"op": "set_meta", "title": "Q4   Review "}], key="spaces")

    assert _service().repo.get_version(aid, 2)["title"] == "Q4 Review"
    new = _import_now(c, tok, _export(c, tok, aid))
    assert ComposedArtifacts(_service()).is_composed(new, 2)
    assert c.get(f"/api/artifacts/imports/{new}", headers=tok).json()["report"]["parts_not_kept"] == []


def test_r11_set_meta_counts_on_a_composed_version_when_its_text_replacement_changes_nothing(
    state_backend, seeded_app_both, monkeypatch
):
    _, _, aid = _env(state_backend, seeded_app_both, monkeypatch)

    saved = _edit(
        aid,
        [
            {"op": "replace_text", "old": "The pilot takes six weeks.", "new": "The pilot takes six weeks."},
            {"op": "set_meta", "keywords": ["pilot"]},
        ],
        key="same-text",
    )

    assert (saved["published_version"], saved["receipt"]["metadata_changed"]) == (2, ["keywords"])
    assert saved["receipt"]["text_changes"] == 0 and not saved["receipt"]["parts"]["content"]["changed"]
    with pytest.raises(ArtifactError) as nothing:
        _edit(
            aid,
            [{"op": "replace_text", "old": "The pilot takes six weeks.", "new": "The pilot takes six weeks."}],
            key="same-only",
        )
    assert (nothing.value.code, _live(aid)) == ("invalid_edit", 2)
