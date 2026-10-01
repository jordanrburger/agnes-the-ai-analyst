from __future__ import annotations

import os

import pytest

from tests.remote import _corpus_agnes_content as content
from tests.remote import _corpus_broken_store as broken_store
from tests.remote._admin import delete_action
from tests.remote._client import brief, json_or_none
from tests.remote.test_content_store import STORE, _create, _entry, _require_approved, _track

pytestmark = pytest.mark.remote

ENV_DISPOSABLE = "AGNES_RC_DISPOSABLE"
DISPOSABLE_REASON = (
    f"leaves store rows, plugin trees or stub users that cleanup cannot remove; runs only on a throwaway "
    f"instance with {ENV_DISPOSABLE}=1"
)
REFUSED = (400, 409, 422)
CONTRIBUTED = "/api/admin/contributed-skills"
REFERENCE_FILE = "references/metric-definitions.md"
REFERENCE_TOKEN = "AGNX-7102"


def _disposable() -> None:
    if os.environ.get(ENV_DISPOSABLE, "").strip() != "1":
        pytest.skip(DISPOSABLE_REASON)


def _body(response) -> dict:
    body = json_or_none(response)
    return body if isinstance(body, dict) else {}


def _import(admin, data: bytes, mode: str = "merge"):
    return admin.post(
        f"{STORE}/import-bundle",
        files={"file": ("bundle.zip", data, "application/zip")},
        data={"mode": mode},
    )


def _live_files(client, entity_id: str) -> set[str]:
    response = client.get(f"{STORE}/entities/{entity_id}/files")
    assert response.status_code == 200, f"store: the owner must list the live bundle files; {brief(response)}"
    return {str(f.get("path")) for f in _body(response).get("files") or []}


def test_rejected_photo_keeps_the_old_photo(analyst_a, admin, seeder, remote_config, tmp_path):
    entry = _entry("skill")
    name = content.prefixed_slug(remote_config.prefix, f"photo-{entry['name']}")
    body = _create(analyst_a, entry, tmp_path, remote_config.prefix, name=name)
    _track(seeder, admin, body["id"], f"store photo ({body['id']})")
    before = analyst_a.get(f"{STORE}/entities/{body['id']}/photo")
    assert before.status_code == 200, f"setup: the uploaded photo must be served; {brief(before)}"
    photo_name, photo = broken_store.photo_variant("jpeg_as_png", token=remote_config.run_id)
    response = analyst_a.put(f"{STORE}/entities/{body['id']}", files=[("photo", (photo_name, photo, "image/png"))])
    assert response.status_code == 415, (
        f"SP-STORE-039: JPEG bytes named .png must be refused with 415 photo_validation_failed; {brief(response)}"
    )
    after = analyst_a.get(f"{STORE}/entities/{body['id']}/photo")
    assert after.status_code == 200 and content.sha256(after.content) == content.sha256(before.content), (
        "SP-STORE-039: a refused photo replacement must leave the old photo in place and served; "
        f"GET /photo now answers {brief(after)}"
    )


@pytest.mark.llm
def test_markdown_edit_keeps_the_bundle_reference_files(analyst_a, admin, seeder, remote_config, tmp_path):
    entry = _entry("skill")
    name = content.prefixed_slug(remote_config.prefix, f"mdref-{entry['name']}")
    body = _create(analyst_a, entry, tmp_path, remote_config.prefix, name=name, access="everyone")
    entity_id = body["id"]
    _track(seeder, admin, entity_id, f"store md-ref ({entity_id})")
    _require_approved(analyst_a, entity_id, remote_config, "SP-STORE-061 v1")
    suffixed = body["synthetic_name"]
    reference = f"skills/{suffixed}/{REFERENCE_FILE}"
    assert reference in _live_files(analyst_a, entity_id), "setup: the approved v1 must carry its references/ file"
    markdown = analyst_a.get(f"{STORE}/entities/{entity_id}/markdown")
    assert markdown.status_code == 200, f"setup: the skill markdown must read back; {brief(markdown)}"
    marker = f"{content.slug_base(remote_config.prefix).upper()}-MDREF"
    edited = analyst_a.put(
        f"{STORE}/entities/{entity_id}/from-markdown",
        json={
            "name": name,
            "description": entry["description"],
            "skill_md": str(_body(markdown).get("skill_md")) + f"\nRevision {marker}.\n",
        },
    )
    if edited.status_code in REFUSED:
        assert reference in _live_files(analyst_a, entity_id), (
            "SP-STORE-061: a refused markdown edit must leave the bundle's references/ file live"
        )
        return
    assert edited.status_code == 200, f"SP-STORE-061: the markdown edit must be accepted or refused; {brief(edited)}"
    _require_approved(analyst_a, entity_id, remote_config, "SP-STORE-061 v2")
    files = _live_files(analyst_a, entity_id)
    plugin, _ = content.entity_bundle_files(
        content.zip_listing(analyst_a.get(f"{STORE}/bundle.zip", params={"owner": "me"}).content), entity_id
    )
    kept = reference in files and REFERENCE_TOKEN in plugin.get(reference, b"").decode("utf-8", "replace")
    assert kept, (
        "SP-STORE-061: PUT /from-markdown on a multi-file skill must keep its sibling files (or refuse the edit); "
        f"the approved v2 serves {sorted(files)}"
    )


def test_bundle_round_trip_keeps_title_tagline_and_privacy(analyst_a, admin, seeder, personas, remote_config, tmp_path):
    _disposable()
    entry = _entry("skill")
    name = content.prefixed_slug(remote_config.prefix, f"trip-{entry['name']}")
    body = _create(analyst_a, entry, tmp_path, remote_config.prefix, name=name)
    entity_id = body["id"]
    _track(seeder, admin, entity_id, f"store round trip ({entity_id})")
    exported = admin.get(f"{STORE}/bundle.zip", params={"owner": personas["analyst_a"].user_id})
    assert exported.status_code == 200, f"setup: admin bundle export; {brief(exported)}"
    subset = broken_store.subset_bundle(exported.content, {entity_id})
    deleted = admin.delete(f"{STORE}/entities/{entity_id}", params={"hard": "true"})
    assert deleted.status_code in (200, 204), f"setup: admin hard delete; {brief(deleted)}"
    imported = _import(admin, subset)
    assert imported.status_code == 200 and _body(imported).get("imported") == 1, (
        f"SP-STORE-067: re-importing the exported item must import it; {brief(imported)}"
    )
    after = analyst_a.get(f"{STORE}/entities/{entity_id}")
    assert after.status_code == 200, f"SP-STORE-067: the owner must read the restored item; {brief(after)}"
    restored = _body(after)
    lost = {
        k: (body.get(k), restored.get(k))
        for k in ("title", "tagline", "visibility_status", "owner_user_id")
        if body.get(k) != restored.get(k)
    }
    assert not lost, f"SP-STORE-067: an export and re-import must keep title, tagline and privacy; changed {lost}"


def test_bundle_import_is_atomic_when_one_entry_fails(admin, seeder, personas, remote_config):
    _disposable()
    variant = broken_store.bundle_variant(
        "missing_dir",
        prefix=remote_config.prefix,
        owner_email=personas["analyst_a"].email,
        owner_username=personas["analyst_a"].email.split("@")[0],
    )
    first, second = variant.entity_ids
    for entity_id in variant.entity_ids:
        seeder.register_cleanup(
            f"store bundle entry ({entity_id})", delete_action(admin, f"{STORE}/entities/{entity_id}?hard=true")
        )
    response = _import(admin, variant.data)
    assert response.status_code < 500, (
        f"SP-STORE-069: a bundle with a missing entry dir must not 5xx; {brief(response)}"
    )
    written = admin.get(f"{STORE}/entities/{first}")
    if response.status_code != 200:
        assert written.status_code == 404, (
            f"SP-STORE-069: an import refused with {response.status_code} must not leave entry A written; "
            f"GET A answers {written.status_code}"
        )
        return
    errors = _body(response).get("errors") or []
    assert any(second in str(e) for e in errors), (
        f"SP-STORE-069: a 200 import must report entry B's missing directory in errors; got {errors}"
    )


def test_contributing_an_existing_skill_name_does_not_overwrite_it(admin, seeder, remote_config):
    name = content.prefixed_slug(remote_config.prefix, "rc-x")
    seeder.register_cleanup(f"contributed skill {name}", delete_action(admin, f"{CONTRIBUTED}/{name}"))
    first = broken_store.skill_md(name, f"First contribution {remote_config.run_id}-ONE", "SP074-ONE").decode()
    created = admin.post(CONTRIBUTED, json={"skill_md": first})
    assert created.status_code == 201, f"setup: the first contribution must publish; {brief(created)}"
    again = admin.post(
        CONTRIBUTED,
        json={"skill_md": broken_store.skill_md(name, "Second contribution TWO", "SP074-TWO").decode()},
    )
    spaced = name.upper().replace("-", " ")
    collide = admin.post(
        CONTRIBUTED,
        json={"skill_md": broken_store.skill_md(spaced, "Slug collision THREE", "SP074-THREE").decode()},
    )
    listed = admin.get(CONTRIBUTED)
    assert listed.status_code == 200, f"contributed skill list; {brief(listed)}"
    row = next((p for p in _body(listed).get("plugins") or [] if p.get("name") == name), {})
    assert again.status_code == 409, (
        f"SP-STORE-074: re-contributing an existing skill name must answer 409, not overwrite; {brief(again)}"
    )
    assert collide.status_code == 409, (
        f"SP-STORE-074: a name that slugifies to an existing skill ({spaced!r}) must answer 409; {brief(collide)}"
    )
    assert str(row.get("description") or "").endswith("-ONE"), (
        f"SP-STORE-074: the first contribution must stay live; description is {row.get('description')!r}"
    )
