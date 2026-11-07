from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from tests.remote import _corpus_agnes_content as content
from tests.remote._admin import delete_action
from tests.remote._client import RemoteClient, brief, json_or_none
from tests.remote._mcp import open_session
from tests.remote.test_cli import AgnesCli

pytestmark = pytest.mark.remote

STORE = "/api/store"
PENDING_REVIEW = ("pending_inline", "pending_llm")
REVIEW_ERROR = "review_error"
PRIVATE_SUBMISSION = "unpublished"
UPLOADED_ID_RX = re.compile(r"Uploaded: id=([0-9a-f]{32})")
VALIDATION_ISSUE_RX = re.compile(r"[a-z_]+(?::[a-z_]+)?")
STORE_IDS = [e["entity_type"] for e in content.store_entries()]


def _body(response) -> dict:
    body = json_or_none(response)
    return body if isinstance(body, dict) else {}


def _validation_issues(response) -> list[str]:
    detail = _body(response).get("detail")
    checks = detail.get("checks") if isinstance(detail, dict) else None
    if not isinstance(checks, dict):
        return []
    issues = [
        issue.get("code") if isinstance(issue, dict) else issue
        for check in ("manifest", "content")
        if isinstance(checks.get(check), dict)
        for issue in checks[check].get("issues") or []
    ]
    return sorted(
        issue if isinstance(issue, str) and VALIDATION_ISSUE_RX.fullmatch(issue) else "unnamed" for issue in issues
    )


def _entry(kind: str) -> dict:
    return next(e for e in content.store_entries() if e["entity_type"] == kind)


def _plugin_name(prefix: str, variant: str) -> str:
    digest = content.sha256(f"{prefix}:{variant}".encode())[:8]
    return f"s-{digest}"


def _track(seeder, admin: RemoteClient, entity_id: str, label: str) -> None:
    seeder.register_cleanup(label, delete_action(admin, f"{STORE}/entities/{entity_id}?hard=true"))


def _owned(client: RemoteClient) -> dict[str, bytes]:
    response = client.get(f"{STORE}/bundle.zip", params={"owner": "me"})
    assert response.status_code == 200, f"store: the owner bundle must download; {brief(response)}"
    return content.zip_listing(response.content)


def _owned_ids(client: RemoteClient) -> set[str]:
    manifest = json.loads(_owned(client).get("manifest.json") or b"{}")
    return {str(e.get("entity_id")) for e in manifest.get("entries") or []}


def _status(client: RemoteClient, entity_id: str) -> dict:
    response = client.get(f"{STORE}/entities/{entity_id}/status")
    assert response.status_code == 200, f"store: the owner must read the review status; {brief(response)}"
    return _body(response)


def _submission_state(client: RemoteClient, entity_id: str) -> str:
    return str((_status(client, entity_id).get("submission") or {}).get("status") or "")


def _wait_for_review(client: RemoteClient, entity_id: str, remote_config) -> str:
    state = content.poll(
        lambda: (s := _submission_state(client, entity_id)) not in PENDING_REVIEW and s,
        timeout_s=remote_config.store_review_s,
        interval_s=remote_config.poll_interval_s,
    )
    return state or _submission_state(client, entity_id)


def _require_approved(client: RemoteClient, entity_id: str, remote_config, step: str) -> None:
    state = _wait_for_review(client, entity_id, remote_config)
    if state in PENDING_REVIEW:
        pytest.skip(
            f"store {step}: the LLM guardrail review did not finish within {remote_config.store_review_s:.0f}s "
            f"(state {state}); the post-review assertions were not run"
        )
    if state == REVIEW_ERROR:
        pytest.skip(f"store {step}: the LLM guardrail review could not run (state {state}); post-review checks skipped")
    assert state == "approved", (
        f"store {step}: the guardrail review ended {state!r} on benign corpus content; "
        "the version, restore and publication checks need an approved submission"
    )


def _upload_files(
    entry: dict, tmp: Path, prefix: str, *, with_assets: bool
) -> list[tuple[str, tuple[str, bytes, str]]]:
    bundle = content.store_bundle_zip(entry, tmp / "bundle", prefix=prefix)
    parts = [("file", (bundle.name, bundle.read_bytes(), "application/zip"))]
    if with_assets:
        photo = content.corpus_path(content.PHOTO_ASSET)
        parts.append(("photo", (photo.name, photo.read_bytes(), "image/png")))
        for doc in content.store_doc_files(tmp / "docs"):
            parts.append(("docs", (doc.name, doc.read_bytes(), "application/octet-stream")))
    return parts


def _create(client: RemoteClient, entry: dict, tmp: Path, prefix: str, *, name: str, access: str = "private") -> dict:
    response = client.post(
        f"{STORE}/entities",
        files=_upload_files(entry, tmp, prefix, with_assets=True),
        data={
            "type": entry["entity_type"],
            "name": name,
            "description": entry["description"],
            "title": content.prefixed_label(prefix, entry["name"]),
            "tagline": "RC regression corpus upload",
            "access": access,
        },
    )
    assert response.status_code == 201, (
        f"store: POST /entities must create the {entry['entity_type']}; {brief(response)} "
        f"issues={_validation_issues(response)}"
    )
    return _body(response)


@pytest.fixture(scope="module")
def store_items(analyst_a, admin, seeder, remote_config, tmp_path_factory):
    cache: dict[str, dict] = {}

    def get(kind: str) -> dict:
        if kind not in cache:
            entry = _entry(kind)
            tmp = tmp_path_factory.mktemp(f"store-{kind}")
            name = (
                _plugin_name(remote_config.prefix, kind)
                if kind == "plugin"
                else content.store_name(entry, prefix=remote_config.prefix)
            )
            body = _create(analyst_a, entry, tmp, remote_config.prefix, name=name)
            _track(seeder, admin, body["id"], f"store {kind} ({body['id']})")
            cache[kind] = {"entry": entry, "body": body, "name": name, "tmp": tmp}
        return cache[kind]

    return get


@pytest.mark.parametrize("kind", STORE_IDS)
def test_preview_and_dryrun_write_nothing(kind, analyst_a, remote_config, tmp_path):
    entry = _entry(kind)
    name = (
        _plugin_name(remote_config.prefix, f"dry-{kind}")
        if kind == "plugin"
        else content.prefixed_slug(remote_config.prefix, f"dry-{entry['name']}")
    )
    before = _owned_ids(analyst_a)
    bundle = content.store_bundle_zip(entry, tmp_path, prefix=remote_config.prefix)
    preview = analyst_a.post(
        f"{STORE}/entities/preview",
        files={"file": (bundle.name, bundle.read_bytes(), "application/zip")},
        data={"type": kind, "name": name, "description": entry["description"]},
    )
    assert preview.status_code == 200, f"store: preview must validate the corpus {kind}; {brief(preview)}"
    shown = _body(preview)
    assert shown.get("name") == entry["name"], "store: preview must read the name from the bundle manifest"
    assert shown.get("description") == entry["description"], "store: preview must read the bundle description"
    assert not shown.get("field_issues"), f"store: preview reports field issues {shown.get('field_issues')}"
    assert shown.get("components") and all(c.get("ok") for c in shown["components"]), (
        "store: every component of the corpus bundle must pass the preview"
    )
    dryrun = analyst_a.post(
        f"{STORE}/entities/dryrun",
        files={"file": (bundle.name, bundle.read_bytes(), "application/zip")},
        data={"type": kind, "description": entry["description"], "lint_only": "true"},
    )
    assert dryrun.status_code == 200, f"store: dryrun must run the inline checks; {brief(dryrun)}"
    checks = _body(dryrun).get("inline_checks") or {}
    for tier in ("manifest", "content"):
        assert (checks.get(tier) or {}).get("status") == "pass", f"store: dryrun {tier} check must pass for {kind}"
    assert _owned_ids(analyst_a) == before, "store: preview and dryrun must not create an entity"


@pytest.mark.parametrize("kind", STORE_IDS)
def test_upload_keeps_private_item_owner_only(kind, store_items, analyst_a, persona_clients):
    uploaded = store_items(kind)
    body = uploaded["body"]
    assert body.get("name") == uploaded["name"], "store: the typed name must win over the bundle manifest name"
    assert body.get("visibility_status") == "hidden", (
        f"store: a private upload must be hidden at once, got {body.get('visibility_status')!r}"
    )
    status = _status(analyst_a, body["id"])
    assert (status.get("submission") or {}).get("status") == PRIVATE_SUBMISSION, (
        f"store: a private upload is not submitted for review, got {(status.get('submission') or {}).get('status')!r}"
    )
    other = persona_clients["analyst_b"].get(f"{STORE}/entities/{body['id']}")
    assert other.status_code == 404, f"store: another analyst must not see a private item; {brief(other)}"
    owner = analyst_a.get(f"{STORE}/entities/{body['id']}")
    assert owner.status_code == 200, f"store: the owner must read the private item; {brief(owner)}"


@pytest.mark.parametrize("kind", STORE_IDS)
def test_bundle_roundtrip_matches_upload(kind, store_items, analyst_a):
    uploaded = store_items(kind)
    entry, body = uploaded["entry"], uploaded["body"]
    suffixed = body.get("synthetic_name")
    assert suffixed, "store: the created entity must report its synthetic name"
    expected = content.expected_plugin_tree(entry, suffixed)
    listed = analyst_a.get(f"{STORE}/entities/{body['id']}/files")
    assert listed.status_code == 200, f"store: the owner must list the bundle files; {brief(listed)}"
    assert {f["path"] for f in _body(listed).get("files") or []} == set(expected), (
        "store: the served file list must equal the uploaded bundle mapped onto the plugin layout"
    )
    plugin, assets = content.entity_bundle_files(_owned(analyst_a), body["id"])
    assert set(plugin) == set(expected), "store: bundle.zip must carry exactly the uploaded files"
    for path, digest in expected.items():
        if digest is not None:
            assert content.sha256(plugin[path]) == digest, f"store: bundle.zip changed the bytes of {path}"
    text = "\n".join(data.decode("utf-8", errors="replace") for data in plugin.values())
    missing = [t for t in content.planted_tokens(entry) if t not in text]
    assert not missing, f"store: planted tokens missing from the downloaded bundle: {missing}"
    photo = content.corpus_path(content.PHOTO_ASSET).read_bytes()
    assert content.sha256(assets.get("photo.png") or b"") == content.sha256(photo), "store: photo bytes changed"
    docs = {p.name: p.read_bytes() for p in content.store_doc_files(uploaded["tmp"] / "docs-check")}
    assert sorted(body.get("doc_paths") or []) == sorted(f"assets/docs/{n}" for n in docs), (
        f"store: all three doc types must be stored, got {body.get('doc_paths')}"
    )
    for doc_name, data in docs.items():
        assert content.sha256(assets.get(f"docs/{doc_name}") or b"") == content.sha256(data), (
            f"store: bundle.zip changed the doc {doc_name}"
        )
        served = analyst_a.get(f"{STORE}/entities/{body['id']}/docs/{doc_name}")
        assert served.status_code == 200, f"store: the doc {doc_name} must be readable; {brief(served)}"
        assert content.sha256(served.content) == content.sha256(data), f"store: served doc {doc_name} differs"
    served_photo = analyst_a.get(f"{STORE}/entities/{body['id']}/photo")
    assert served_photo.status_code == 200, f"store: the photo must be readable; {brief(served_photo)}"
    assert content.sha256(served_photo.content) == content.sha256(photo), "store: the served photo differs"


def test_skill_file_upload(analyst_a, admin, seeder, remote_config, tmp_path):
    entry = _entry("skill")
    path = content.store_skill_file(entry, tmp_path, prefix=remote_config.prefix)
    name = content.prefixed_slug(remote_config.prefix, f"file-{entry['name']}")
    response = analyst_a.post(
        f"{STORE}/entities",
        files={"file": (path.name, path.read_bytes(), "application/octet-stream")},
        data={"type": "skill", "name": name, "access": "private"},
    )
    assert response.status_code == 201, f"store: a single .skill file must upload; {brief(response)}"
    body = _body(response)
    _track(seeder, admin, body["id"], f"store .skill ({body['id']})")
    suffixed = body.get("synthetic_name")
    listed = analyst_a.get(f"{STORE}/entities/{body['id']}/files")
    assert {f["path"] for f in _body(listed).get("files") or []} == {
        content.PLUGIN_JSON,
        f"skills/{suffixed}/SKILL.md",
    }, "store: a .skill upload must bake into one SKILL.md plus the plugin manifest"
    plugin, _ = content.entity_bundle_files(_owned(analyst_a), body["id"])
    skill_md = plugin.get(f"skills/{suffixed}/SKILL.md", b"").decode("utf-8")
    found = "AGNX-7101" in skill_md
    assert found, "store: the .skill body must survive the upload"
    found = f"name: {suffixed}" in skill_md
    assert found, "store: the served SKILL.md must carry the namespaced name"


def test_put_replaces_docs(store_items, analyst_a):
    uploaded = store_items("agent")
    body = uploaded["body"]
    doc = uploaded["tmp"] / "guide-v2.md"
    doc.write_bytes(content.corpus_path("agnes/store/assets/guide.md").read_bytes() + b"\nSecond edition.\n")
    response = analyst_a.put(
        f"{STORE}/entities/{body['id']}",
        files=[("docs", (doc.name, doc.read_bytes(), "text/markdown"))],
        data={"tagline": "RC regression corpus upload, docs replaced"},
    )
    assert response.status_code == 200, f"store: PUT must accept a metadata edit; {brief(response)}"
    after = analyst_a.get(f"{STORE}/entities/{body['id']}")
    doc_paths = _body(after).get("doc_paths") or []
    assert f"assets/docs/{doc.name}" in doc_paths, (
        f"N07: PUT /entities/{{id}} must be able to replace the item's docs; doc_paths stayed {doc_paths}"
    )
    served = analyst_a.get(f"{STORE}/entities/{body['id']}/docs/{doc.name}")
    assert served.status_code == 200 and served.content == doc.read_bytes(), (
        f"N07: the replacement doc must be served; {brief(served)}"
    )


@pytest.mark.llm
def test_put_new_version_of_a_private_item(analyst_a, admin, seeder, remote_config, tmp_path):
    entry = _entry("skill")
    name = content.prefixed_slug(remote_config.prefix, f"v2-{entry['name']}")
    body = _create(analyst_a, entry, tmp_path / "v1", remote_config.prefix, name=name)
    _track(seeder, admin, body["id"], f"store private v2 ({body['id']})")
    marker = f"{content.slug_base(remote_config.prefix).upper()}-V2"
    members = content.bundle_members(entry)
    members["SKILL.md"] = members["SKILL.md"] + f"\nRevision marker {marker}.\n".encode()
    bundle = content.store_bundle_zip(entry, tmp_path / "v2", prefix=remote_config.prefix, members=members)
    response = analyst_a.put(
        f"{STORE}/entities/{body['id']}",
        files={"file": (bundle.name, bundle.read_bytes(), "application/zip")},
    )
    assert response.status_code == 200, f"store: PUT with a new bundle must be accepted; {brief(response)}"
    _require_approved(analyst_a, body["id"], remote_config, "private v2")
    after = _body(analyst_a.get(f"{STORE}/entities/{body['id']}"))
    plugin, _ = content.entity_bundle_files(_owned(analyst_a), body["id"])
    live = plugin.get(f"skills/{body['synthetic_name']}/SKILL.md", b"").decode("utf-8")
    found = marker in live and after.get("visibility_status") == "hidden"
    assert found, (
        "NEW-STORE-1: an approved new version of a private item must go live and stay private; "
        f"live has marker={marker in live}, visibility={after.get('visibility_status')!r}, "
        f"status version_no={_status(analyst_a, body['id']).get('version_no')}"
    )


@pytest.mark.llm
def test_from_markdown_publish_edit_and_restore(analyst_a, admin, seeder, remote_config):
    entry = _entry("skill")
    name = content.prefixed_slug(remote_config.prefix, f"md-{entry['name']}")
    skill_md = content.bundle_members(entry)["SKILL.md"].decode("utf-8")
    created = analyst_a.post(
        f"{STORE}/entities/from-markdown",
        json={"type": "skill", "name": name, "description": entry["description"], "skill_md": skill_md},
    )
    assert created.status_code == 201, f"store: from-markdown must publish the corpus skill; {brief(created)}"
    entity_id = _body(created)["id"]
    _track(seeder, admin, entity_id, f"store from-markdown ({entity_id})")
    _require_approved(analyst_a, entity_id, remote_config, "from-markdown v1")
    first = _body(analyst_a.get(f"{STORE}/entities/{entity_id}/markdown"))
    found = "AGNX-7101" in str(first.get("skill_md"))
    assert found, "store: the published markdown must read back"
    marker = f"{content.slug_base(remote_config.prefix).upper()}-MD2"
    edited = analyst_a.put(
        f"{STORE}/entities/{entity_id}/from-markdown",
        json={"name": name, "description": entry["description"], "skill_md": skill_md + f"\nRevision {marker}.\n"},
    )
    assert edited.status_code == 200, f"store: from-markdown edit must be accepted; {brief(edited)}"
    _require_approved(analyst_a, entity_id, remote_config, "from-markdown v2")
    second = _body(analyst_a.get(f"{STORE}/entities/{entity_id}/markdown"))
    found = marker in str(second.get("skill_md"))
    assert found, "store: the approved edit must be the live markdown"
    assert _status(analyst_a, entity_id).get("version_no") == 2, "store: the edit must become version 2"
    restored = analyst_a.post(f"{STORE}/entities/{entity_id}/versions/1/restore")
    assert restored.status_code == 200, f"store: restoring version 1 must be accepted; {brief(restored)}"
    _require_approved(analyst_a, entity_id, remote_config, "restore v1")
    third = _body(analyst_a.get(f"{STORE}/entities/{entity_id}/markdown"))
    found = marker not in str(third.get("skill_md")) and "AGNX-7101" in str(third.get("skill_md"))
    assert found, "store: after restoring version 1 the live markdown must be the original again"
    assert _status(analyst_a, entity_id).get("version_no") == 3, "store: a restore must create version 3"


def test_contributed_skill_create_read_delete(admin, seeder, personas, remote_config):
    entry = _entry("skill")
    name = content.prefixed_slug(remote_config.prefix, f"contrib-{entry['name']}")
    text = (
        content.bundle_members(entry)["SKILL.md"].decode("utf-8").replace(f"name: {entry['name']}", f"name: {name}", 1)
    )
    group = f"{remote_config.prefix}A"
    created = admin.post("/api/admin/contributed-skills", json={"skill_md": text, "grant_group": group})
    assert created.status_code == 201, f"contributed skill: admin must publish the corpus SKILL.md; {brief(created)}"
    stored = str(_body(created).get("plugin_name") or "") or name
    seeder.register_cleanup(
        f"contributed skill {stored}", delete_action(admin, f"/api/admin/contributed-skills/{stored}")
    )
    assert name.startswith(stored), (
        f"contributed skill: the stored name must be the submitted one cut to fit; {brief(created)}"
    )
    name = stored
    listed = admin.get("/api/admin/contributed-skills")
    assert listed.status_code == 200, f"contributed skill: the list must answer; {brief(listed)}"
    row = next((p for p in _body(listed).get("plugins") or [] if p.get("name") == name), None)
    assert row is not None, "contributed skill: the published skill must be listed"
    assert row.get("grant_group") == group, (
        f"contributed skill: grant must go to {group}, got {row.get('grant_group')!r}"
    )
    assert row.get("description") == entry["description"], (
        "contributed skill: the description must come from frontmatter"
    )
    deleted = admin.delete(f"/api/admin/contributed-skills/{name}")
    assert deleted.status_code == 204, f"contributed skill: delete must succeed; {brief(deleted)}"
    after = admin.get("/api/admin/contributed-skills")
    assert all(p.get("name") != name for p in _body(after).get("plugins") or []), (
        "contributed skill: a deleted skill must leave the list"
    )


@pytest.mark.llm
def test_cli_upload_mine_delete(analyst_a, admin, seeder, personas, remote_config, tmp_path):
    entry = _entry("agent")
    cli = AgnesCli(tmp_path / "cli", remote_config.base_url)
    cli.sign_in(personas["analyst_a"].pat)
    name = content.prefixed_slug(remote_config.prefix, f"cli-{entry['name']}")
    bundle = content.store_bundle_zip(entry, tmp_path / "bundle", prefix=remote_config.prefix)
    upload = cli.run("store", "upload", "agent", str(bundle), "--name", name, "--description", entry["description"])
    assert upload.code == 0, f"CLI: store upload must succeed; {upload.summary()}"
    match = UPLOADED_ID_RX.search(upload.stdout)
    assert match, "CLI: store upload must print the new entity id"
    entity_id = match.group(1)
    _track(seeder, admin, entity_id, f"store CLI ({entity_id})")
    unpack = tmp_path / "mine"
    mine = cli.run("store", "mine", "--unpack", str(unpack), "--json")
    assert mine.code == 0, f"CLI: store mine must succeed; {mine.summary()}"
    agent_files = list((unpack / "entities" / entity_id / "plugin" / "agents").glob("*.md"))
    assert len(agent_files) == 1, "CLI: store mine must unpack the uploaded agent"
    found = "AGNX-7201" in agent_files[0].read_text(encoding="utf-8")
    assert found, "CLI: the unpacked agent lost its content"
    deleted = cli.run("store", "delete", entity_id, "--yes")
    assert deleted.code == 0, f"CLI: store delete must succeed; {deleted.summary()}"
    after = analyst_a.get(f"{STORE}/entities/{entity_id}")
    assert _body(after).get("visibility_status") == "archived", (
        f"CLI: store delete must archive the entity; {brief(after)}"
    )


@pytest.mark.llm
def test_mcp_publish_markdown_and_delete(analyst_a, admin, seeder, remote_config):
    entry = _entry("agent")
    name = content.prefixed_slug(remote_config.prefix, f"mcp-{entry['name']}")
    agent_md = content.bundle_members(entry)["churn-watcher.md"].decode("utf-8")
    session = open_session(analyst_a)
    published = session.call(
        "store_publish_markdown",
        {"name": name, "skill_md": agent_md, "type": "agent", "description": entry["description"]},
    )
    assert not published.is_error and isinstance(published.payload, dict), (
        "MCP: store_publish_markdown must publish the corpus agent"
    )
    entity_id = str(published.payload.get("id"))
    _track(seeder, admin, entity_id, f"store MCP ({entity_id})")
    assert published.payload.get("name") == name, "MCP: the published entity must carry the requested name"
    markdown = _body(analyst_a.get(f"{STORE}/entities/{entity_id}/markdown"))
    found = "AGNX-7201" in str(markdown.get("skill_md"))
    assert found, "MCP: the published agent markdown must read back over REST"
    deleted = session.call("store_delete", {"entity_id": entity_id})
    assert not deleted.is_error and (deleted.payload or {}).get("deleted") is True, "MCP: store_delete must succeed"
    after = analyst_a.get(f"{STORE}/entities/{entity_id}")
    assert _body(after).get("visibility_status") == "archived", f"MCP: store_delete must archive; {brief(after)}"


@pytest.mark.parametrize("kind", STORE_IDS)
def test_archive_delete(kind, store_items, analyst_a, persona_clients):
    uploaded = store_items(kind)
    body = uploaded["body"]
    response = analyst_a.delete(f"{STORE}/entities/{body['id']}")
    assert response.status_code == 204, f"store: the owner must archive a private item; {brief(response)}"
    after = analyst_a.get(f"{STORE}/entities/{body['id']}")
    assert after.status_code == 200, f"store: an archived item stays readable by its owner; {brief(after)}"
    assert _body(after).get("visibility_status") == "archived", "store: DELETE must archive, not hard-delete"
    other = persona_clients["analyst_b"].get(f"{STORE}/entities/{body['id']}")
    assert other.status_code == 404, f"store: an archived private item stays hidden from others; {brief(other)}"
