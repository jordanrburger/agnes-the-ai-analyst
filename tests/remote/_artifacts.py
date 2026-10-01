from __future__ import annotations

from collections.abc import Callable

import httpx
import pytest

from tests.remote._client import RemoteClient, brief, json_or_none
from tests.remote._seed import CLEANUP_OK_STATUSES, Seeder, SeedError

SERVER_CONFIG_PATH = "/api/admin/server-config"
ARTIFACTS_FLAG = "artifacts"
ARTIFACTS_PATH = "/api/artifacts"
ARTIFACT_TOOL_PREFIXES = ("artifact_", "design_system_", "admin_artifacts_")
ARTIFACT_PLUGIN = "artifact-publisher"
ARTIFACT_API_PATHS = ("/api/artifacts", "/api/artifacts/tags", "/api/me/artifact-watches", "/api/artifacts/people?q=ab")
ARTIFACT_MENU_MARKER = 'data-upload-action="artifact"'
ARTIFACT_APPROVAL_PREFIX = "agnes:artifact_"
ARTIFACT_APPROVAL_PROBE = "agnes:artifact_create"


def artifacts_flag_effective(admin: RemoteClient) -> bool:
    response = admin.get(SERVER_CONFIG_PATH)
    if response.status_code != 200:
        pytest.skip(f"cannot read the artifacts feature flag; {brief(response)}")
    flags = (json_or_none(response) or {}).get("feature_flags") or []
    flag = next((f for f in flags if isinstance(f, dict) and f.get("name") == ARTIFACTS_FLAG), None)
    if flag is None:
        pytest.skip(f"server-config lists no {ARTIFACTS_FLAG!r} feature flag")
    return flag.get("effective") is True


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


def _remove_artifact(admin: RemoteClient, artifact_id: str) -> Callable[[], None]:
    def run() -> None:
        trashed = admin.delete(f"{ARTIFACTS_PATH}/{artifact_id}")
        if trashed.status_code not in CLEANUP_OK_STATUSES:
            raise SeedError(brief(trashed))
        purged = admin.delete(f"{ARTIFACTS_PATH}/{artifact_id}/purge")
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
    seeder.register_cleanup(f"artifact {title} ({artifact_id})", _remove_artifact(seeder.admin, artifact_id))
    return created
