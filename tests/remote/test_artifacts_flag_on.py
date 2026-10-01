from __future__ import annotations

from urllib.parse import urlsplit

import pytest

from tests.remote._artifacts import (
    ARTIFACT_API_PATHS,
    ARTIFACT_APPROVAL_PROBE,
    ARTIFACT_MENU_MARKER,
    ARTIFACT_PLUGIN,
    ARTIFACTS_PATH,
    artifact_plugins,
    create_artifact,
    put_tool_approvals,
    tool_approvals,
)
from tests.remote._client import brief, error_code, json_or_none
from tests.remote._mcp import open_session

pytestmark = pytest.mark.remote

ARTIFACT_CORE_TOOLS = ("artifact_create", "artifact_list")
ARTIFACT_PAGES = ("/artifacts", "/me/artifact-watches")
LIST_LIMIT = 200


@pytest.fixture(scope="module", autouse=True)
def artifacts_flag_is_on(artifacts_enabled):
    if not artifacts_enabled:
        pytest.skip("artifacts feature flag is OFF on this instance; test_artifacts_flag_off.py covers it")


def _body(response) -> dict:
    body = json_or_none(response)
    return body if isinstance(body, dict) else {}


def test_mcp_tools_list_offers_artifact_tools(analyst_a):
    names = set(open_session(analyst_a).tool_names())
    missing = sorted(set(ARTIFACT_CORE_TOOLS) - names)
    assert not missing, f"R1-A: with artifacts on, tools/list must offer the artifact tools; missing {missing}"


def test_my_stack_has_artifact_publisher(analyst_a):
    hits = artifact_plugins(analyst_a, "R1-B")
    assert hits and all(h.get("enabled") is True for h in hits), (
        f"R1-B: with artifacts on, the {ARTIFACT_PLUGIN} plugin must be enabled in the stack; {hits}"
    )


@pytest.mark.parametrize("path", ARTIFACT_API_PATHS, ids=ARTIFACT_API_PATHS)
def test_artifact_api_answers(analyst_a, path):
    response = analyst_a.get(path)
    assert response.status_code == 200, f"R1-C: with artifacts on, {path} must answer 200; {brief(response)}"


@pytest.mark.parametrize("path", ARTIFACT_PAGES, ids=ARTIFACT_PAGES)
def test_artifact_pages_render(analyst_a, path):
    response = analyst_a.get(path)
    assert response.status_code == 200, f"R1-D: with artifacts on, {path} must render; {brief(response)}"


def test_chat_menu_offers_artifact_entry(analyst_a):
    response = analyst_a.get("/chat")
    if response.is_redirect:
        pytest.skip(f"chat is not available to the persona; {brief(response)}")
    assert response.status_code == 200, f"R1-F: /chat must render; {brief(response)}"
    assert ARTIFACT_MENU_MARKER in response.text, "R1-F: with artifacts on, the composer '+' menu must offer Artifact"


def test_tool_approvals_offer_artifact_tools(analyst_a_session, analyst_agent):
    _, available = tool_approvals(analyst_a_session, analyst_agent.id)
    assert ARTIFACT_APPROVAL_PROBE in available, (
        f"R1-E: with artifacts on, unattended approvals must offer {ARTIFACT_APPROVAL_PROBE}"
    )


def test_tool_approvals_accept_artifact_tools(analyst_a_session, analyst_agent):
    approvals, _ = tool_approvals(analyst_a_session, analyst_agent.id)
    response = put_tool_approvals(analyst_a_session, analyst_agent.id, [*approvals, ARTIFACT_APPROVAL_PROBE])
    try:
        assert response.status_code == 200, (
            f"R1-E: with artifacts on, the owner may approve {ARTIFACT_APPROVAL_PROBE}; {brief(response)}"
        )
        assert ARTIFACT_APPROVAL_PROBE in (_body(response).get("approvals") or []), (
            f"R1-E: the stored approvals must include {ARTIFACT_APPROVAL_PROBE}"
        )
    finally:
        if response.status_code == 200:
            restored = put_tool_approvals(analyst_a_session, analyst_agent.id, approvals)
            assert restored.status_code == 200, f"cleanup: restore the agent's tool approvals; {brief(restored)}"


def _content(client, artifact_id: str) -> str:
    response = client.get(f"{ARTIFACTS_PATH}/{artifact_id}/content")
    assert response.status_code == 200, f"artifact content must answer 200; {brief(response)}"
    return str(_body(response).get("content") or "")


def test_artifact_lifecycle(analyst_a, seeder, remote_config):
    title = f"{remote_config.prefix}lifecycle"
    created = create_artifact(analyst_a, seeder, title, f"# {title}\n\n{title}-first\n")
    artifact_id = created["id"]
    path = f"{ARTIFACTS_PATH}/{artifact_id}"
    head = created.get("head_version")
    assert isinstance(head, int), f"a created artifact must have a live version; head_version={head!r}"

    detail = analyst_a.get(path)
    assert detail.status_code == 200 and _body(detail).get("title") == title, f"owner reads it; {brief(detail)}"

    listed = analyst_a.get(ARTIFACTS_PATH, params={"view": "mine", "limit": LIST_LIMIT})
    assert listed.status_code == 200, f"owner lists artifacts; {brief(listed)}"
    assert artifact_id in [row.get("id") for row in _body(listed).get("data") or []], "the list must include it"

    assert f"{title}-first" in _content(analyst_a, artifact_id), "content must be the published text"

    renamed = analyst_a.patch(path, json={"title": f"{title}-renamed"})
    assert renamed.status_code == 200 and _body(renamed).get("title") == f"{title}-renamed", (
        f"owner renames it; {brief(renamed)}"
    )

    published = analyst_a.post(
        f"{path}/versions", json={"markdown": f"# {title}\n\n{title}-second\n", "base_version": head}
    )
    assert published.status_code == 201, f"owner publishes a second version; {brief(published)}"
    assert _body(published).get("number") == head + 1, "the new version must follow the head"

    versions = analyst_a.get(f"{path}/versions")
    assert versions.status_code == 200, f"owner lists versions; {brief(versions)}"
    assert _body(versions).get("head_version") == head + 1, "the new version must become the head"
    text = _content(analyst_a, artifact_id)
    assert f"{title}-second" in text and f"{title}-first" not in text, "content must follow the head version"

    page = analyst_a.get(f"/artifacts/{artifact_id}")
    assert page.status_code == 200, f"the artifact page must render for its owner; {brief(page)}"

    trashed = analyst_a.delete(path)
    assert trashed.status_code == 204, f"owner trashes it; {brief(trashed)}"
    in_bin = analyst_a.get(path)
    assert in_bin.status_code == 200 and _body(in_bin).get("status") == "trashed", f"it is in the bin; {brief(in_bin)}"

    purged = analyst_a.delete(f"{path}/purge")
    assert purged.status_code == 204, f"owner purges it; {brief(purged)}"
    gone = analyst_a.get(path)
    assert gone.status_code == 404, f"a purged artifact is gone; {brief(gone)}"


def test_artifact_access_follows_direct_grants(analyst_a, analyst_b, seeder, remote_config):
    title = f"{remote_config.prefix}grants"
    created = create_artifact(analyst_a, seeder, title, f"# {title}\n\n{title}-text\n")
    path = f"{ARTIFACTS_PATH}/{created['id']}"

    before = analyst_b.get(path)
    assert before.status_code == 404 and error_code(before) == "artifact_not_found", (
        f"an artifact shared with nobody must not exist for another member; {brief(before)}"
    )

    shared = analyst_a.put(
        f"/api/sharing/artifact/{created['id']}",
        json={"users": [{"email": remote_config.persona_email("analyst_b"), "level": "read"}]},
    )
    assert shared.status_code == 200, f"owner shares it with one person as Reader; {brief(shared)}"

    after = analyst_b.get(path)
    assert after.status_code == 200, f"a Reader reads it; {brief(after)}"
    assert f"{title}-text" in _content(analyst_b, created["id"]), "a Reader reads its content"

    publish = analyst_b.post(
        f"{path}/versions", json={"markdown": f"# {title}\n\nby a reader\n", "base_version": created["head_version"]}
    )
    assert publish.status_code == 403 and error_code(publish) == "insufficient_level", (
        f"a Reader must not publish a version; {brief(publish)}"
    )
    trash = analyst_b.delete(path)
    assert trash.status_code == 403, f"a Reader must not trash it; {brief(trash)}"


def test_artifact_renders_on_reader_host(analyst_a, analyst_b, anonymous, seeder, remote_config):
    title = f"{remote_config.prefix}render"
    marker = f"{title}-marker"
    created = create_artifact(analyst_a, seeder, title, f"# {title}\n\n{marker}\n")
    url, raw_url = created.get("url"), created.get("raw_url")
    assert url and raw_url, "with artifacts on, an artifact must carry its reader-host links"
    reader_host = urlsplit(url).hostname
    expected_host = f"artifacts.{urlsplit(remote_config.base_url or '').hostname}"
    if reader_host != expected_host:
        pytest.skip(f"reader host is not {expected_host}; credentials go only to the instance's own hosts")

    health = anonymous.get(f"https://{reader_host}/health")
    assert health.status_code == 200 and _body(health).get("surface") == "artifacts", (
        f"the reader host must answer its health check; {brief(health)}"
    )

    page = analyst_a.get(url)
    assert page.status_code == 200 and marker in page.text, f"the owner's reader page shows the text; {brief(page)}"
    assert "text/html" in page.headers.get("content-type", ""), "the reader page must be HTML"
    assert "sandbox" in page.headers.get("content-security-policy", ""), "the document must be served sandboxed"

    raw = analyst_a.get(raw_url)
    assert raw.status_code == 200 and marker in raw.text, f"the raw link serves the stored text; {brief(raw)}"

    for label, client in (("another member", analyst_b), ("an anonymous visitor", anonymous)):
        response = client.get(url)
        assert response.status_code != 200 and marker not in response.text, (
            f"{label} must not read an artifact shared with nobody; {brief(response)}"
        )
