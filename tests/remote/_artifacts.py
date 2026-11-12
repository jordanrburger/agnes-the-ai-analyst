from __future__ import annotations

from collections.abc import Callable

import httpx
import pytest

from tests.remote._admin import SERVER_CONFIG_PATH
from tests.remote._client import RemoteClient, brief, json_or_none
from tests.remote._seed import CLEANUP_OK_STATUSES, Seeder, SeedError

ARTIFACTS_FLAG = "artifacts"
ARTIFACTS_PATH = "/api/artifacts"
ARTIFACT_TOOL_PREFIXES = ("artifact_", "design_system_", "admin_artifacts_")
ARTIFACT_PLUGIN = "artifact-publisher"
ARTIFACT_API_PATHS = ("/api/artifacts", "/api/artifacts/tags", "/api/me/artifact-watches", "/api/artifacts/people?q=ab")
ARTIFACT_MENU_PROBE = "/api/artifacts?view=mine&limit=1"
ARTIFACT_APPROVAL_PREFIX = "agnes:artifact_"
ARTIFACT_APPROVAL_PROBE = "agnes:artifact_create"
READER_HOST_PREFIX = "artifacts."
READER_SCHEME = "https"
READER_PORTS = (None, 443)


def artifacts_flag_effective(admin: RemoteClient) -> bool:
    response = admin.get(SERVER_CONFIG_PATH)
    if response.status_code != 200:
        pytest.skip(f"cannot read the artifacts feature flag; {brief(response)}")
    flags = (json_or_none(response) or {}).get("feature_flags") or []
    flag = next((f for f in flags if isinstance(f, dict) and f.get("name") == ARTIFACTS_FLAG), None)
    if flag is None:
        pytest.skip(f"server-config lists no {ARTIFACTS_FLAG!r} feature flag")
    return flag.get("effective") is True


def reader_url(label: str, url: object, instance_url: str | None) -> str:
    try:
        instance_host = httpx.URL(instance_url or "").host
    except httpx.InvalidURL:
        instance_host = ""
    if not instance_host:
        pytest.skip("the instance URL has no host, so no reader host can be trusted with credentials")
    expected = f"{READER_HOST_PREFIX}{instance_host}"
    if not isinstance(url, str) or not url:
        pytest.fail(f"with artifacts on, an artifact must carry its {label}")
    try:
        parsed = httpx.URL(url)
    except httpx.InvalidURL:
        pytest.fail(f"{label} is not a valid URL; no credentials were sent to it")
    if parsed.host != expected:
        pytest.skip(f"{label} host is not {expected}; credentials go only to the instance's own hosts")
    if parsed.scheme != READER_SCHEME or parsed.port not in READER_PORTS or parsed.userinfo:
        pytest.fail(
            f"{label} must be {READER_SCHEME}://{expected} on the default port without userinfo, got "
            f"scheme {parsed.scheme!r} port {parsed.port!r}; no credentials were sent to it"
        )
    return url


def artifact_plugins(client: RemoteClient, finding: str) -> list[dict]:
    response = client.get("/api/my-stack")
    assert response.status_code == 200, f"{finding}: /api/my-stack must answer 200; {brief(response)}"
    curated = (json_or_none(response) or {}).get("curated") or []
    return [
        {k: p.get(k) for k in ("plugin_name", "enabled", "is_required")}
        for p in curated
        if isinstance(p, dict) and ARTIFACT_PLUGIN in (str(p.get("plugin_name")), str(p.get("manifest_name")))
    ]


def tool_approvals(owner_session: RemoteClient, agent_id: str) -> tuple[list[str], list[str]]:
    response = owner_session.get(f"/api/v1/agents/{agent_id}/tool-approvals")
    if response.status_code == 501:
        pytest.skip(f"unattended tool approvals need the Postgres backend; {brief(response)}")
    assert response.status_code == 200, f"setup: read the agent's tool approvals; {brief(response)}"
    body = json_or_none(response) or {}
    approvals = [str(k) for k in body.get("approvals") or []]
    available = [str(a.get("key")) for a in body.get("available") or [] if isinstance(a, dict)]
    return approvals, available


def put_tool_approvals(owner_session: RemoteClient, agent_id: str, approvals: list[str]) -> httpx.Response:
    return owner_session.put(f"/api/v1/agents/{agent_id}/tool-approvals", json={"approvals": approvals})


def remove_artifact(client: RemoteClient, artifact_id: str) -> Callable[[], None]:
    def run() -> None:
        trashed = client.delete(f"{ARTIFACTS_PATH}/{artifact_id}")
        if trashed.status_code not in CLEANUP_OK_STATUSES:
            raise SeedError(brief(trashed))
        purged = client.delete(f"{ARTIFACTS_PATH}/{artifact_id}/purge")
        if purged.status_code not in CLEANUP_OK_STATUSES:
            raise SeedError(brief(purged))

    return run


def create_artifact(client: RemoteClient, seeder: Seeder, title: str, markdown: str) -> dict:
    response = client.post(
        ARTIFACTS_PATH,
        json={"title": title, "markdown": markdown, "visibility": "instance", "instance_audience": "shared"},
    )
    assert response.status_code == 201, f"artifact create must answer 201; {brief(response)}"
    created = json_or_none(response) or {}
    artifact_id = created.get("id")
    assert isinstance(artifact_id, str) and artifact_id, "artifact create returned no id"
    seeder.register_cleanup(f"artifact {title} ({artifact_id})", remove_artifact(seeder.admin, artifact_id))
    return created
