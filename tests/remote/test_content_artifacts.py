from __future__ import annotations

import pytest

from tests.remote import _corpus_agnes_content as content
from tests.remote._admin import delete_action, feature_flags
from tests.remote._artifacts import remove_artifact
from tests.remote._client import brief, error_code, json_or_none

pytestmark = pytest.mark.remote

ARTIFACTS = "/api/artifacts"
DESIGN_SYSTEMS = "/api/design-systems"
ARTIFACT_ENTRIES = content.agnes_entries("artifact")
ARTIFACT_IDS = [e["path"].rsplit("/", 1)[-1] for e in ARTIFACT_ENTRIES]
DESIGN_ENTRY = content.agnes_entry("design_system")


def _body(response) -> dict:
    body = json_or_none(response)
    return body if isinstance(body, dict) else {}


@pytest.fixture(scope="module", autouse=True)
def artifacts_enabled(admin):
    flag = feature_flags(admin).get("artifacts")
    if flag is None:
        pytest.skip("server-config lists no 'artifacts' feature flag")
    if flag.get("effective") is not True:
        pytest.skip(
            f"artifacts are disabled on this instance (effective={flag.get('effective')!r}, "
            f"source={flag.get('source')!r}); the artifact and design-system happy paths need the feature on"
        )


def _content_text(client, artifact_id: str, version: int | None = None) -> str:
    params = {"version": version} if version is not None else {}
    response = client.get(f"{ARTIFACTS}/{artifact_id}/content", params=params)
    assert response.status_code == 200, f"artifacts: content must be readable; {brief(response)}"
    return str(_body(response).get("content") or "")


def _publish(client, seeder, remote_config, entry: dict, **extra) -> dict:
    payload = {**content.artifact_payload(entry, prefix=remote_config.prefix), **extra}
    response = client.post(ARTIFACTS, json=payload)
    assert response.status_code == 201, f"artifacts: publish {entry['path']}; {brief(response)}"
    body = _body(response)
    seeder.register_cleanup(f"artifact ({body['id']})", remove_artifact(client, body["id"]))
    return body


@pytest.mark.parametrize("entry", ARTIFACT_ENTRIES, ids=ARTIFACT_IDS)
def test_artifact_publish_version_pin_trash_restore_purge(
    entry, analyst_a_session, seeder, remote_config, persona_clients
):
    client = analyst_a_session
    body = _publish(client, seeder, remote_config, entry)
    artifact_id = body["id"]
    assert body.get("title") == content.prefixed_label(remote_config.prefix, entry["title"]), "artifacts: title kept"
    first = _content_text(client, artifact_id)
    missing = [t for t in content.planted_tokens(entry) if t not in first]
    assert not missing, f"artifacts: planted tokens missing from the published content: {missing}"
    field = content.artifact_field(entry)
    marker = f"{content.slug_base(remote_config.prefix).upper()}-A2"
    revised = content.revised_text(entry, content.artifact_payload(entry, prefix=remote_config.prefix)[field], marker)
    version = client.post(
        f"{ARTIFACTS}/{artifact_id}/versions", json={field: revised, "base_version": 1, "note": "RC regression v2"}
    )
    assert version.status_code == 201, f"artifacts: a second version must publish; {brief(version)}"
    assert _body(version).get("number") == 2, "artifacts: the second version must be number 2"
    versions = _body(client.get(f"{ARTIFACTS}/{artifact_id}/versions"))
    assert sorted(v.get("number") for v in versions.get("data") or []) == [1, 2], "artifacts: both versions listed"
    found = marker in _content_text(client, artifact_id, 2)
    assert found, "artifacts: version 2 must carry the revision"
    pinned = client.put(f"{ARTIFACTS}/{artifact_id}/head", json={"mode": "pinned", "number": 1})
    assert pinned.status_code == 200, f"artifacts: pinning the head to v1 must succeed; {brief(pinned)}"
    assert _body(pinned).get("head_version") == 1, "artifacts: the pinned head must be version 1"
    found = marker not in _content_text(client, artifact_id)
    assert found, "artifacts: the pinned head must serve version 1"
    other = persona_clients["analyst_b"].get(f"{ARTIFACTS}/{artifact_id}")
    assert other.status_code in (403, 404), f"artifacts: a non-shared analyst must not open it; {brief(other)}"
    trashed = client.delete(f"{ARTIFACTS}/{artifact_id}")
    assert trashed.status_code == 204, f"artifacts: trash must succeed; {brief(trashed)}"
    restored = client.post(f"{ARTIFACTS}/{artifact_id}/restore")
    assert restored.status_code == 200, f"artifacts: restore from trash must succeed; {brief(restored)}"
    found = content.planted_tokens(entry)[0] in _content_text(client, artifact_id)
    assert found, "artifacts: restore keeps content"
    refused = client.delete(f"{ARTIFACTS}/{artifact_id}/purge")
    assert (refused.status_code, error_code(refused)) == (409, "invalid_state"), (
        f"artifacts: only a trashed artifact can be purged; {brief(refused)}"
    )
    retrashed = client.delete(f"{ARTIFACTS}/{artifact_id}")
    assert retrashed.status_code == 204, f"artifacts: a restored artifact must trash again; {brief(retrashed)}"
    purged = client.delete(f"{ARTIFACTS}/{artifact_id}/purge")
    assert purged.status_code == 204, f"artifacts: purge must succeed; {brief(purged)}"
    gone = client.get(f"{ARTIFACTS}/{artifact_id}")
    assert gone.status_code == 404, f"artifacts: a purged artifact must be gone; {brief(gone)}"


def _design_system(analyst_a_session, seeder, remote_config, variant: str) -> dict:
    create, bundle = content.design_system_payload(DESIGN_ENTRY, prefix=remote_config.prefix, variant=variant)
    response = analyst_a_session.post(DESIGN_SYSTEMS, json=create)
    assert response.status_code == 201, f"design systems: create {create['slug']}; {brief(response)}"
    body = _body(response)
    seeder.register_cleanup(
        f"design system {create['slug']}", delete_action(analyst_a_session, f"{DESIGN_SYSTEMS}/{create['slug']}")
    )
    return {"create": create, "bundle": bundle, "body": body}


def test_design_system_version_fork_delete(analyst_a_session, seeder, remote_config):
    client = analyst_a_session
    design_system = _design_system(client, seeder, remote_config, "fork")
    slug = design_system["create"]["slug"]
    version = client.post(f"{DESIGN_SYSTEMS}/{slug}/versions", json={"bundle": design_system["bundle"]})
    assert version.status_code == 201, f"design systems: the corpus bundle must be accepted; {brief(version)}"
    assert _body(version).get("number") == 1 and not _body(version).get("warnings"), (
        "design systems: the corpus bundle must land as version 1 without warnings"
    )
    detail = _body(client.get(f"{DESIGN_SYSTEMS}/{slug}"))
    assert [v.get("number") for v in detail.get("versions") or []] == [1], "design systems: one version listed"
    fork_slug = content.hashed_slug(remote_config.prefix, "kestrel-fork")
    fork = client.post(
        f"{DESIGN_SYSTEMS}/{slug}/fork",
        json={"slug": fork_slug, "name": content.prefixed_label(remote_config.prefix, "Kestrel fork")},
    )
    assert fork.status_code == 201, f"design systems: fork must succeed; {brief(fork)}"
    seeder.register_cleanup(f"design system {fork_slug}", delete_action(client, f"{DESIGN_SYSTEMS}/{fork_slug}"))
    assert (_body(fork).get("forked_from") or {}).get("slug") == slug, "design systems: the fork must name its source"
    for ref in (fork_slug, slug):
        deleted = client.delete(f"{DESIGN_SYSTEMS}/{ref}")
        assert deleted.status_code == 204, f"design systems: delete {ref}; {brief(deleted)}"
        assert client.get(f"{DESIGN_SYSTEMS}/{ref}").status_code == 404, f"design systems: {ref} must be gone"


def test_artifact_uses_the_corpus_design_system(analyst_a_session, seeder, remote_config):
    design_system = _design_system(analyst_a_session, seeder, remote_config, "bind")
    slug = design_system["create"]["slug"]
    version = analyst_a_session.post(f"{DESIGN_SYSTEMS}/{slug}/versions", json={"bundle": design_system["bundle"]})
    assert version.status_code == 201, f"design systems: the corpus bundle must be accepted; {brief(version)}"
    number = _body(version)["number"]
    canonical = f"{design_system['body']['id']}@{number}"
    entry = next(e for e in ARTIFACT_ENTRIES if e["format"] == "html")
    body = _publish(analyst_a_session, seeder, remote_config, entry, design_system=f"{slug}@{number}")
    detail = _body(analyst_a_session.get(f"{ARTIFACTS}/{body['id']}"))
    assert detail.get("design_system_ref") == canonical, (
        f"artifacts: the artifact must record its design system, got {detail.get('design_system_ref')!r}"
    )
