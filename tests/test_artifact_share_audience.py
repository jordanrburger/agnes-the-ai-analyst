from __future__ import annotations

import asyncio
from unittest.mock import MagicMock

import pytest

from app.api import sharing
from app.services import library_sharing
from cli.main import app
from tests._cli import CliRunner


class _ArtifactsRepo:
    def __init__(self, row, grants=()):
        self.row = row
        self.grants = list(grants)

    def get(self, artifact_id):
        return self.row

    def share_user_ids(self, artifact_id):
        return []

    def grants_for(self, artifact_id):
        return [{"group_id": g, "level": "read"} for g in self.grants]


def _install(monkeypatch, row, group_ids=()):
    repo = _ArtifactsRepo(row, group_ids)
    monkeypatch.setattr("src.repositories.artifacts_repo", lambda: repo)
    grants = _Grants(
        [
            *({"group_id": g, "resource_type": "artifact", "resource_id": "A1"} for g in group_ids),
            {"group_id": "elsewhere", "resource_type": "artifact", "resource_id": "A2"},
        ]
    )
    monkeypatch.setattr("src.repositories.resource_grants_repo", lambda: grants)
    monkeypatch.setattr("src.repositories.user_groups_repo", lambda: _NoGroups())
    return repo


class _Grants:
    def __init__(self, rows):
        self.rows = rows

    def list_all(self, resource_type=None, resource_id=None):
        return [
            r
            for r in self.rows
            if r["resource_type"] == resource_type and (resource_id is None or r["resource_id"] == resource_id)
        ]


class _NoGroups:
    def get_by_name(self, name):
        return None


def _stub_share_state_helpers(monkeypatch):
    monkeypatch.setattr(sharing, "_require_owned", lambda *a, **k: None)
    monkeypatch.setattr(sharing, "pending_share_group_ids", lambda *a, **k: set())
    monkeypatch.setattr(sharing, "_artifact_levels", lambda rid: {})
    monkeypatch.setattr(sharing, "_share_users", lambda rid: [])
    monkeypatch.setattr(sharing, "_locked_groups", lambda *a, **k: None)


@pytest.mark.parametrize("groups", [(), ("g1",)])
def test_everyone_audience_is_workspace_with_or_without_grants(monkeypatch, groups):
    _install(monkeypatch, {"visibility": "instance", "instance_audience": "everyone"}, groups)
    assert library_sharing.visibility_for("artifact", "A1") == "workspace"
    assert library_sharing.artifact_audience("A1") == "everyone"


@pytest.mark.parametrize("groups", [(), ("g1",)])
def test_public_link_is_not_reported_as_workspace(monkeypatch, groups):
    _install(monkeypatch, {"visibility": "public", "instance_audience": "everyone"}, groups)
    assert library_sharing.visibility_for("artifact", "A1") == ("shared" if groups else "private")
    assert library_sharing.artifact_audience("A1") == "public_link"


def test_shared_audience_with_no_grants_stays_private(monkeypatch):
    _install(monkeypatch, {"visibility": "instance", "instance_audience": "shared"})
    assert library_sharing.visibility_for("artifact", "A1") == "private"
    assert library_sharing.artifact_audience("A1") is None


@pytest.mark.parametrize("groups", [(), ("g1",)])
def test_rest_share_state_reports_workspace_and_audience(monkeypatch, groups):
    _install(monkeypatch, {"visibility": "instance", "instance_audience": "everyone"}, groups)
    _stub_share_state_helpers(monkeypatch)
    state = asyncio.run(sharing.get_share_state("artifact", "A1", {"id": "u1"}))
    assert state["visibility"] == "workspace"
    assert state["audience"] == "everyone"
    assert state["group_ids"] == list(groups)


def test_rest_share_state_public_link_is_not_workspace(monkeypatch):
    _install(monkeypatch, {"visibility": "public", "instance_audience": "everyone"})
    _stub_share_state_helpers(monkeypatch)
    state = asyncio.run(sharing.get_share_state("artifact", "A1", {"id": "u1"}))
    assert state["visibility"] == "private"
    assert state["audience"] == "public_link"


def test_non_artifact_share_state_has_no_audience(monkeypatch):
    _stub_share_state_helpers(monkeypatch)
    monkeypatch.setattr(sharing, "unseen_declines", lambda *a, **k: None)
    monkeypatch.setattr(sharing, "current_share_group_ids", lambda *a, **k: set())
    monkeypatch.setattr(sharing, "visibility_for", lambda *a, **k: "private")
    state = asyncio.run(sharing.get_share_state("collection", "C1", {"id": "u1"}))
    assert state["audience"] is None


def _resp(status_code, body=None):
    resp = MagicMock()
    resp.status_code = status_code
    resp.json = lambda: body or {}
    return resp


def _cli_share(monkeypatch, state):
    def fake_get(path, **kw):
        return _resp(200, state) if path == "/api/sharing/artifact/A1" else _resp(404)

    monkeypatch.setattr("cli.commands.artifact.api_get", fake_get)
    return CliRunner().invoke(app, ["artifact", "share", "A1"])


def test_cli_everyone_audience_is_not_described_as_unshared(monkeypatch):
    result = _cli_share(monkeypatch, {"visibility": "workspace", "audience": "everyone", "group_ids": []})
    assert result.exit_code == 0, result.output
    assert "visibility=workspace" in result.output
    assert "Every signed-in user can open this artifact." in result.output
    assert "Not shared with any group" not in result.output


def test_cli_everyone_audience_with_grants_lists_them(monkeypatch):
    result = _cli_share(
        monkeypatch, {"visibility": "workspace", "audience": "everyone", "group_ids": ["g1"], "levels": {}}
    )
    assert "visibility=workspace" in result.output
    assert "Every signed-in user can open this artifact." in result.output
    assert "g1" in result.output


def test_cli_public_link_is_not_called_signed_in_wide(monkeypatch):
    result = _cli_share(monkeypatch, {"visibility": "private", "audience": "public_link", "group_ids": []})
    assert "Anyone with the link can open this artifact" in result.output
    assert "Every signed-in user" not in result.output
    assert "Not shared with any group" not in result.output


def test_cli_closed_artifact_still_says_not_shared(monkeypatch):
    result = _cli_share(monkeypatch, {"visibility": "private", "audience": None, "group_ids": []})
    assert "Not shared with any group" in result.output


def test_mcp_share_state_carries_audience():
    from app.api.mcp.foundation_tools import _share_state_dict

    out = _share_state_dict({"visibility": "workspace", "audience": "everyone", "group_ids": []}, [])
    assert out["audience"] == "everyone"
    assert out["visibility"] == "workspace"
    assert _share_state_dict({"visibility": "private"}, [])["audience"] is None


@pytest.mark.parametrize("visibility,audience", [("instance", "everyone"), ("public", "everyone")])
def test_trashed_artifact_claims_no_audience(monkeypatch, visibility, audience):
    _install(monkeypatch, {"status": "trashed", "visibility": visibility, "instance_audience": audience})
    assert library_sharing.artifact_audience("A1") is None
    assert library_sharing.visibility_for("artifact", "A1") == "private"


def test_trashed_everyone_artifact_with_grants_is_grant_derived(monkeypatch):
    _install(monkeypatch, {"status": "trashed", "visibility": "instance", "instance_audience": "everyone"}, ("g1",))
    assert library_sharing.visibility_for("artifact", "A1") == "shared"


@pytest.mark.parametrize(
    "row,visibility,audience",
    [
        ({"visibility": "instance", "instance_audience": "everyone"}, "workspace", "everyone"),
        ({"visibility": "public", "instance_audience": "everyone"}, "private", "public_link"),
        ({"status": "trashed", "visibility": "instance", "instance_audience": "everyone"}, "private", None),
    ],
)
def test_authenticated_http_share_state_serializes_audience(seeded_app, monkeypatch, row, visibility, audience):
    _install(monkeypatch, row)
    _stub_share_state_helpers(monkeypatch)
    resp = seeded_app["client"].get(
        "/api/sharing/artifact/A1", headers={"Authorization": f"Bearer {seeded_app['admin_token']}"}
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["visibility"] == visibility
    assert resp.json()["audience"] == audience


def test_http_put_share_state_reports_the_same_audience_as_get(seeded_app, monkeypatch):
    _install(monkeypatch, {"visibility": "instance", "instance_audience": "everyone"})
    _stub_share_state_helpers(monkeypatch)
    written = {
        "visibility": "workspace",
        "group_ids": ["g1"],
        "pending_group_ids": [],
        "queued_group_ids": [],
        "added": [],
        "removed": [],
    }
    monkeypatch.setattr(sharing, "_locked_validate_and_write_shares", lambda *a, **k: (written, None))
    monkeypatch.setattr(sharing, "_after_share_commit", lambda *a, **k: None)
    monkeypatch.setattr(sharing, "_emit_share_telemetry", lambda *a, **k: None)
    headers = {"Authorization": f"Bearer {seeded_app['admin_token']}"}
    client = seeded_app["client"]
    put = client.put("/api/sharing/artifact/A1", json={"group_ids": ["g1"]}, headers=headers)
    assert put.status_code == 200, put.text
    got = client.get("/api/sharing/artifact/A1", headers=headers)
    assert put.json()["audience"] == got.json()["audience"] == "everyone"


def test_unauthenticated_http_share_state_is_refused(seeded_app):
    assert seeded_app["client"].get("/api/sharing/artifact/A1").status_code in (401, 403)
