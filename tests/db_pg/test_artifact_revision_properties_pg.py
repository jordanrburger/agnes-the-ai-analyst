from __future__ import annotations

import json
import threading

import pytest

from src.artifacts.errors import ArtifactError
from tests.db_pg.test_artifact_import_pg import (  # noqa: F401
    _artifacts_env,
    _auth,
    _export,
    _knowledge,
    _one,
    _pg,
    _post,
    _rewrite,
    _run,
    _sql,
    fake_store,
)

pytestmark = pytest.mark.pg_only

OWNER = {"id": "analyst1", "agent_id": None, "level": "owner"}
KINDS = pytest.mark.parametrize("kind", ["home", "page"])
FIRST = {"kind": "memo", "tags": ["q4"], "score": 1.5, "final": False}


def _create(c, tok, kind: str, **extra) -> tuple[str, str]:
    aid = c.post(
        "/api/artifacts", json={"markdown": "# Plan\n\nBody", **(extra if kind == "home" else {})}, headers=tok
    )
    assert aid.status_code == 201, aid.text
    aid = aid.json()["id"]
    if kind == "home":
        return aid, "home"
    made = c.post(f"/api/artifacts/{aid}/pages", json={"title": "Sub", "markdown": "# Sub", **extra}, headers=tok)
    assert made.status_code == 201, made.text
    return aid, made.json()["id"]


def _publish(c, tok, aid: str, page: str, base: int, **extra):
    url = f"/api/artifacts/{aid}/versions" if page == "home" else f"/api/artifacts/{aid}/pages/{page}/versions"
    return c.post(url, json={"markdown": f"# Plan\n\nrev {base + 1}", "base_version": base, **extra}, headers=tok)


def _stored(aid: str, page: str) -> list:
    if page == "home":
        rows = _sql("SELECT number, properties FROM artifact_versions WHERE artifact_id = :a ORDER BY number", a=aid)
    else:
        rows = _sql("SELECT number, properties FROM artifact_page_versions WHERE page_id = :p ORDER BY number", p=page)
    return [r["properties"] for r in rows]


@KINDS
def test_omitted_inherits_an_object_replaces_whole_and_an_empty_object_clears(
    state_backend, seeded_app_both, monkeypatch, kind
):
    _pg(state_backend)
    _knowledge(monkeypatch)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid, page = _create(c, tok, kind, properties=FIRST)
    assert _stored(aid, page) == [FIRST]

    assert _publish(c, tok, aid, page, 1).status_code == 201
    assert _publish(c, tok, aid, page, 2, properties={"owner": "ann"}).status_code == 201
    assert _publish(c, tok, aid, page, 3).status_code == 201
    assert _publish(c, tok, aid, page, 4, properties={}).status_code == 201
    assert _publish(c, tok, aid, page, 5).status_code == 201

    assert _stored(aid, page) == [FIRST, FIRST, {"owner": "ann"}, {"owner": "ann"}, {}, {}]
    shown = c.get(f"/api/artifacts/{aid}/pages/{page}", headers=tok).json()
    assert shown["properties"] == {}
    versions = c.get(f"/api/artifacts/{aid}/pages/{page}/versions", headers=tok).json()["data"]
    assert {v["number"]: v["properties"] for v in versions}[3] == {"owner": "ann"}


def test_an_omitted_map_comes_from_the_declared_base_not_from_the_pinned_head(
    state_backend, seeded_app_both, monkeypatch
):
    _pg(state_backend)
    _knowledge(monkeypatch)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid, _ = _create(c, tok, "home", properties={"language": "cs"})
    assert _publish(c, tok, aid, "home", 1, properties={"language": "en"}).status_code == 201
    assert c.put(f"/api/artifacts/{aid}/head", json={"mode": "pinned", "number": 1}, headers=tok).status_code == 200
    assert _publish(c, tok, aid, "home", 2).status_code == 201
    assert _stored(aid, "home") == [{"language": "cs"}, {"language": "en"}, {"language": "en"}]


def test_a_retried_page_publish_with_the_same_token_changes_nothing(state_backend, seeded_app_both, monkeypatch):
    _pg(state_backend)
    _knowledge(monkeypatch)
    from src.artifacts.pages import ArtifactPagesService
    from src.artifacts.service import service

    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid, page = _create(c, tok, "page", properties=FIRST)
    pages = ArtifactPagesService(service())

    def send(properties):
        return pages.publish(
            actor=OWNER, artifact_id=aid, page_id=page, markdown="# Two", base_version=1,
            publish_token="wc:1:2", properties=properties,
        )

    first = send({"kind": "kept"})
    again = send({"kind": "other"})
    assert first["number"] == again["number"] == 2
    assert _stored(aid, page) == [FIRST, {"kind": "kept"}]


@KINDS
def test_a_section_replacement_carries_the_map_of_the_revision_it_edits(
    state_backend, seeded_app_both, monkeypatch, kind
):
    _pg(state_backend)
    _knowledge(monkeypatch)
    from src.artifacts.pages import ArtifactPagesService
    from src.artifacts.section_edit import SectionEditor
    from src.artifacts.service import service

    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid, page = _create(c, tok, kind, properties=FIRST)
    outline = c.get(f"/api/artifacts/{aid}/pages/{page}/outline", headers=tok).json()
    section = outline["sections"][0]
    SectionEditor(ArtifactPagesService(service())).replace(
        actor=OWNER,
        artifact_id=aid,
        page_id=page,
        section_id=section["id"],
        expected_sha256=section["sha256"],
        markdown="# Plan\n\nchanged",
        base_version=1,
        idempotency_key="k1",
    )
    assert _stored(aid, page) == [FIRST, FIRST]


def test_a_working_copy_publish_keeps_the_map(state_backend, seeded_app_both, monkeypatch):
    _pg(state_backend)
    _knowledge(monkeypatch)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid, _ = _create(c, tok, "home", properties=FIRST)
    from app import switches

    real = switches.switch_value
    monkeypatch.setattr(switches, "switch_value", lambda name: True if name == "artifact_web_editor" else real(name))
    monkeypatch.setenv("PUBLIC_URL", "https://agnes.example.com")
    base = "/api/artifacts/working-copies"
    wc = c.post(base, json={"artifact_id": aid}, headers=tok).json()
    saved = c.put(
        f"{base}/{wc['id']}",
        json={
            "markdown": "# Plan\n\nedited",
            "title": wc["title"],
            "mode": "document",
            "expected_revision": wc["revision"],
        },
        headers=tok,
    ).json()
    published = c.post(f"{base}/{wc['id']}/publish", json={"revision": saved["revision"]}, headers=tok)
    assert published.status_code == 200, published.text
    again = c.post(f"{base}/{wc['id']}/publish", json={"revision": saved["revision"]}, headers=tok)
    assert again.status_code == 200, again.text
    assert _stored(aid, "home") == [FIRST, FIRST]


@pytest.mark.parametrize(
    "value",
    [None, {"x": 1}, [1], float("inf"), "x" * 2001, ["y" * 501], list("abcdefghijklmnopqrstuvwxyz" * 3)],
    ids=["null", "nested", "number-list", "infinity", "long-text", "long-item", "long-list"],
)
def test_an_unstorable_value_is_refused_before_anything_is_saved(state_backend, seeded_app_both, monkeypatch, value):
    _pg(state_backend)
    _knowledge(monkeypatch)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid, _ = _create(c, tok, "home")
    body = json.dumps({"markdown": "# Two", "base_version": 1, "properties": {"k": value}}, allow_nan=True)
    refused = c.post(
        f"/api/artifacts/{aid}/versions", content=body, headers={**tok, "Content-Type": "application/json"}
    )
    assert refused.status_code in (400, 422), refused.text
    assert _stored(aid, "home") == [{}]
    assert _one("SELECT count(*) FROM artifact_versions WHERE artifact_id = :a", a=aid) == 1


def test_reserved_keys_are_refused_and_owner_and_status_keys_change_nothing(
    state_backend, seeded_app_both, monkeypatch
):
    _pg(state_backend)
    _knowledge(monkeypatch)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid, _ = _create(c, tok, "home")
    for key in ("agnes", "agnes-x", "agnes_x", "system", "Bad", "1a"):
        assert _publish(c, tok, aid, "home", 1, properties={key: "v"}).status_code == 400, key
    before = c.get(f"/api/artifacts/{aid}", headers=tok).json()
    ok = _publish(c, tok, aid, "home", 1, properties={"owner": "somebody-else", "status": "final"})
    assert ok.status_code == 201, ok.text
    after = c.get(f"/api/artifacts/{aid}", headers=tok).json()
    assert (after["owner_user_id"], after["status"], after["visibility"]) == (
        before["owner_user_id"],
        before["status"],
        before["visibility"],
    )


def test_with_the_switch_off_a_write_is_refused_and_a_plain_publish_still_carries_the_map(
    state_backend, seeded_app_both, monkeypatch
):
    _pg(state_backend)
    _knowledge(monkeypatch)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid, _ = _create(c, tok, "home", properties=FIRST)
    _knowledge(monkeypatch, on=False)
    refused = _publish(c, tok, aid, "home", 1, properties={"a": 1})
    assert refused.status_code == 404 and refused.json()["detail"]["error"] == "artifact_knowledge_spaces_disabled"
    created = c.post("/api/artifacts", json={"markdown": "# X", "properties": {"a": 1}}, headers=tok)
    assert created.status_code == 404
    assert _publish(c, tok, aid, "home", 1).status_code == 201
    assert _stored(aid, "home") == [FIRST, FIRST]


def test_a_switch_turned_off_while_a_page_publish_uploads_publishes_nothing(
    state_backend, seeded_app_both, monkeypatch
):
    _pg(state_backend)
    _knowledge(monkeypatch)
    from src.artifacts.service import ArtifactsService

    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid, page = _create(c, tok, "page", properties=FIRST)
    real = ArtifactsService._upload_version_blobs

    def flip(self, **kwargs):
        real(self, **kwargs)
        _knowledge(monkeypatch, on=False)

    monkeypatch.setattr(ArtifactsService, "_upload_version_blobs", flip)
    refused = _publish(c, tok, aid, page, 1, properties={"kind": "late"})
    assert refused.status_code == 404
    assert _one("SELECT count(*) FROM artifact_page_versions WHERE page_id = :p AND state = 'live'", p=page) == 1
    assert _stored(aid, page) == [FIRST]


def test_two_publishes_on_one_base_leave_one_revision_with_the_winners_map(state_backend, seeded_app_both, monkeypatch):
    _pg(state_backend)
    _knowledge(monkeypatch)
    from src.artifacts.pages import ArtifactPagesService
    from src.artifacts.service import service

    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid, page = _create(c, tok, "page", properties=FIRST)
    pages = ArtifactPagesService(service())
    barrier = threading.Barrier(2)
    results: dict[str, object] = {}

    def attempt(name: str) -> None:
        barrier.wait()
        try:
            results[name] = pages.publish(
                actor=OWNER,
                artifact_id=aid,
                page_id=page,
                markdown=f"# {name}",
                base_version=1,
                properties={"who": name},
            )
        except ArtifactError as exc:
            results[name] = exc

    workers = [threading.Thread(target=attempt, args=(n,)) for n in ("a", "b")]
    [w.start() for w in workers]
    [w.join() for w in workers]
    winners = [n for n, r in results.items() if isinstance(r, dict)]
    assert len(winners) == 1
    assert _stored(aid, page) == [FIRST, {"who": winners[0]}]


def test_an_archive_keeps_each_historical_map_an_explicit_clear_and_declares_the_capability(
    state_backend, seeded_app_both, monkeypatch
):
    _pg(state_backend)
    _knowledge(monkeypatch)
    import io
    import zipfile

    c = seeded_app_both["client"]
    owner, importer = _auth(seeded_app_both["analyst_token"]), _auth(seeded_app_both["admin_token"])
    aid, page = _create(c, owner, "page", properties=FIRST)
    assert _publish(c, owner, aid, page, 1, properties={}).status_code == 201
    assert _publish(c, owner, aid, page, 2, properties={"later": "yes"}).status_code == 201
    assert _publish(c, owner, aid, "home", 1, properties={"home": 1}).status_code == 201
    assert _publish(c, owner, aid, "home", 2, properties={}).status_code == 201

    archive = _export(c, owner, aid)
    manifest = json.loads(zipfile.ZipFile(io.BytesIO(archive)).read(".agnes/manifest.json"))
    assert manifest["required_capabilities"] == ["properties"]

    accepted = _post(c, importer, archive)
    assert accepted.status_code == 202, accepted.text
    new = accepted.json()["artifact_id"]
    assert _run(new)["status"] == "complete"
    assert _stored(new, "home") == [{}, {"home": 1}, {}]
    copied = _sql(
        "SELECT pv.properties FROM artifact_page_versions pv JOIN artifact_pages p ON p.id = pv.page_id "
        "WHERE p.artifact_id = :a AND p.kind = 'page' ORDER BY pv.number",
        a=new,
    )
    assert [r["properties"] for r in copied] == [FIRST, {}, {"later": "yes"}]


def test_an_archive_without_any_map_declares_no_capability_and_a_bad_map_is_refused(
    state_backend, seeded_app_both, monkeypatch
):
    _pg(state_backend)
    _knowledge(monkeypatch)
    import io
    import zipfile

    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid, _ = _create(c, tok, "home")
    archive = _export(c, tok, aid)
    manifest = json.loads(zipfile.ZipFile(io.BytesIO(archive)).read(".agnes/manifest.json"))
    assert manifest["required_capabilities"] == []

    def poison(files, manifest):
        manifest["revisions"][0]["properties"] = {"agnes": "x"}

    before = _one("SELECT count(*) FROM artifacts")
    refused = _post(c, tok, _rewrite(archive, poison))
    assert refused.status_code == 422, refused.text
    assert _one("SELECT count(*) FROM artifacts") == before


def test_the_downgrade_refuses_while_a_revision_holds_properties(state_backend, pg_engine):
    _pg(state_backend)
    import sqlalchemy as sa
    from alembic import command

    from tests.db_pg.test_artifact_home_page_pg import _cfg

    cfg = _cfg(str(pg_engine.url))
    command.upgrade(cfg, "0479_artifact_rev_properties")
    with pg_engine.begin() as conn:
        conn.execute(sa.text("INSERT INTO users (id, email) VALUES ('u9', 'u9@example.com') ON CONFLICT DO NOTHING"))
        conn.execute(
            sa.text(
                "INSERT INTO artifacts (id, share_id, owner_user_id, title, visibility, instance_audience, "
                "reader_menu) VALUES ('dg', 'dg', 'u9', 't', 'instance', 'shared', true)"
            )
        )
        conn.execute(
            sa.text(
                "INSERT INTO artifact_versions (artifact_id, number, state, title, source_type, html_key, properties) "
                "VALUES ('dg', 1, 'live', 't', 'markdown', 'k', '{\"a\": 1}'::jsonb)"
            )
        )
    with pytest.raises(Exception, match="carry properties"):
        command.downgrade(cfg, "0478_artifact_assets")
    with pg_engine.begin() as conn:
        conn.execute(sa.text("UPDATE artifact_versions SET properties = '{}'::jsonb"))
    command.downgrade(cfg, "0478_artifact_assets")
    command.upgrade(cfg, "head")


BAD_MAPS = {
    "newline-key": {"system\n": "x"},
    "surrogate": {"x": "\ud800"},
    "nul": {"x": "\u0000"},
    "nul-in-list": {"x": ["a\u0000"]},
    "too-many-keys": {f"k{n}": n for n in range(51)},
    "over-16-kib": {f"k{n}": "y" * 1999 for n in range(9)},
}


@pytest.mark.parametrize("name", list(BAD_MAPS))
def test_a_map_the_database_or_the_limits_cannot_hold_is_refused_as_invalid_content(
    state_backend, seeded_app_both, monkeypatch, name
):
    _pg(state_backend)
    _knowledge(monkeypatch)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid, page = _create(c, tok, "page")
    refused = c.post(
        f"/api/artifacts/{aid}/pages/{page}/versions",
        content=json.dumps({"markdown": "# Two", "base_version": 1, "properties": BAD_MAPS[name]}),
        headers={**tok, "Content-Type": "application/json"},
    )
    assert refused.status_code == 400, refused.text
    assert refused.json()["detail"]["error"] == "invalid_content"
    assert _stored(aid, page) == [{}]


def test_nan_is_refused_and_a_boolean_stays_a_boolean(state_backend, seeded_app_both, monkeypatch):
    _pg(state_backend)
    _knowledge(monkeypatch)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid, _ = _create(c, tok, "home")
    nan = c.post(
        f"/api/artifacts/{aid}/versions",
        content='{"markdown": "# Two", "base_version": 1, "properties": {"k": NaN}}',
        headers={**tok, "Content-Type": "application/json"},
    )
    assert nan.status_code == 400, nan.text
    assert _publish(c, tok, aid, "home", 1, properties={"flag": True, "off": False, "one": 1}).status_code == 201
    stored = _sql("SELECT properties FROM artifact_versions WHERE artifact_id = :a AND number = 2", a=aid)[0]
    assert stored["properties"] == {"flag": True, "off": False, "one": 1}
    assert stored["properties"]["flag"] is True and stored["properties"]["one"] is not True


@pytest.mark.parametrize("kind", ["home", "page"])
def test_an_agent_without_editor_level_cannot_set_properties(state_backend, seeded_app_both, monkeypatch, kind):
    _pg(state_backend)
    _knowledge(monkeypatch)
    from src.artifacts.errors import InsufficientLevel
    from src.artifacts.pages import ArtifactPagesService
    from src.artifacts.service import ArtifactsService, service

    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid, page = _create(c, tok, kind, properties=FIRST)

    def deny(self, actor, artifact, required):
        raise InsufficientLevel("this change needs the manage level")

    monkeypatch.setattr(ArtifactsService, "_reauthorize", deny)
    pages = ArtifactPagesService(service())
    with pytest.raises(InsufficientLevel):
        pages.publish(
            actor=OWNER, artifact_id=aid, page_id=page, markdown="# Two", base_version=1, properties={"a": 1}
        )
    if kind == "page":
        with pytest.raises(InsufficientLevel):
            pages.create(actor=OWNER, artifact_id=aid, title="More", markdown="# More", properties={"a": 1})
    assert _stored(aid, page) == [FIRST]


def test_a_switch_turned_off_while_a_home_publish_uploads_publishes_nothing(
    state_backend, seeded_app_both, monkeypatch
):
    _pg(state_backend)
    _knowledge(monkeypatch)
    from src.artifacts.service import ArtifactsService

    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid, _ = _create(c, tok, "home", properties=FIRST)
    real = ArtifactsService._upload_version_blobs

    def flip(self, **kwargs):
        real(self, **kwargs)
        _knowledge(monkeypatch, on=False)

    monkeypatch.setattr(ArtifactsService, "_upload_version_blobs", flip)
    refused = _publish(c, tok, aid, "home", 1, properties={"kind": "late"})
    assert refused.status_code == 404, refused.text
    assert _one("SELECT count(*) FROM artifact_versions WHERE artifact_id = :a AND state = 'live'", a=aid) == 1
    assert _one("SELECT count(*) FROM artifact_versions WHERE artifact_id = :a", a=aid) == 1


def test_a_history_whose_head_is_cleared_still_declares_the_capability(state_backend, seeded_app_both, monkeypatch):
    _pg(state_backend)
    _knowledge(monkeypatch)
    import io
    import zipfile

    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid, _ = _create(c, tok, "home", properties=FIRST)
    assert _publish(c, tok, aid, "home", 1, properties={}).status_code == 201
    manifest = json.loads(zipfile.ZipFile(io.BytesIO(_export(c, tok, aid))).read(".agnes/manifest.json"))
    assert manifest["required_capabilities"] == ["properties"]
    assert [r["properties"] for r in manifest["revisions"]] == [FIRST, {}]


@pytest.mark.parametrize("kind", ["home", "page"])
def test_an_editor_who_loses_manage_during_the_upload_publishes_nothing(
    state_backend, seeded_app_both, monkeypatch, kind
):
    _pg(state_backend)
    _knowledge(monkeypatch)
    from src.artifacts.errors import InsufficientLevel
    from src.artifacts.service import ArtifactsService

    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid, page = _create(c, tok, kind, properties=FIRST)
    revoked = {"on": False}
    real_upload = ArtifactsService._upload_version_blobs
    real_reauthorize = ArtifactsService._reauthorize

    def upload(self, **kwargs):
        real_upload(self, **kwargs)
        revoked["on"] = True

    def reauthorize(self, actor, artifact, required):
        if revoked["on"]:
            raise InsufficientLevel("this change needs the manage level")
        return real_reauthorize(self, actor, artifact, required)

    monkeypatch.setattr(ArtifactsService, "_upload_version_blobs", upload)
    monkeypatch.setattr(ArtifactsService, "_reauthorize", reauthorize)
    refused = _publish(c, tok, aid, page, 1, properties={"kind": "late"})
    assert refused.status_code in (403, 404), refused.text
    assert _stored(aid, page) == [FIRST]
    assert _one(
        "SELECT count(*) FROM artifact_versions WHERE artifact_id = :a AND state = 'reserved'", a=aid
    ) == 0


def test_with_the_switch_off_version_reads_leave_properties_out(state_backend, seeded_app_both, monkeypatch):
    _pg(state_backend)
    _knowledge(monkeypatch)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid, _ = _create(c, tok, "home", properties=FIRST)
    shown = c.get(f"/api/artifacts/{aid}/versions/1", headers=tok).json()
    assert shown["properties"] == FIRST
    _knowledge(monkeypatch, on=False)
    assert "properties" not in c.get(f"/api/artifacts/{aid}/versions/1", headers=tok).json()
    listed = c.get(f"/api/artifacts/{aid}/versions", headers=tok).json()["data"]
    assert all("properties" not in v for v in listed)


def test_the_orm_models_declare_the_properties_columns_the_migration_adds():
    from src.models.artifacts import ArtifactPageVersion, ArtifactVersion

    for model in (ArtifactVersion, ArtifactPageVersion):
        column = model.__table__.c.properties
        assert not column.nullable and "{}" in str(column.server_default.arg)
