"""New `response_model`s for the six `/api/data-apps*` routes the `/apps`
and `/apps/detail/{slug}` SPA pages consume — list, detail, patch, deploy,
stop, logs — must serialize exactly what the handlers returned before they
were typed. FastAPI's `response_model` FILTERS the returned dict to its
declared fields, so a narrower model would silently drop a key from the
wire response with no error anywhere. This pins the representative rows
these routes actually build against the new models, keyed on the raw
serializer output rather than an HTTP call, so it holds regardless of which
app-state backend is active.
"""

from __future__ import annotations

from datetime import UTC, datetime

from app.api.data_apps import (
    DataAppDeployOut,
    DataAppDetailOut,
    DataAppLogsOut,
    DataAppOut,
    DataAppPatchOut,
    DataAppStopOut,
    _serialize,
)


def _app_row(**overrides: object) -> dict:
    now = datetime.now(UTC)
    row = {
        "id": "app_1",
        "slug": "my-app",
        "name": "My App",
        "description": "a hosted app",
        "owner_user_id": "user_1",
        "repo_mode": "internal",
        "repo_url": "",
        "repo_branch": "main",
        "deployed_sha": "abc123",
        "runtime_tag": "",
        "state": "stopped",
        "state_detail": "",
        "env": "{}",
        "cpu_limit": "",
        "mem_limit": "",
        "idle_timeout_s": 1800,
        "sleep_mode": "recreate",
        "parent_app_id": "",
        "is_draft": False,
        "draft_branch": "",
        "external_url": None,
        "source_ref": None,
        "managed": False,
        "description_override": None,
        "last_request_at": now,
        "last_deploy_at": now,
        "created_at": now,
        "updated_at": now,
    }
    row.update(overrides)
    return row


def test_data_app_out_keeps_every_field_serialize_returns():
    row = _app_row()
    expected = {**_serialize(row, {"subdomain_base": ""}), "owner_email": "owner@example.com"}

    dumped = DataAppOut.model_validate(expected).model_dump()

    assert dumped == expected


def test_data_app_detail_out_keeps_drafts_and_visibility():
    row = _app_row()
    expected = {
        **_serialize(row, {"subdomain_base": ""}),
        "owner_email": "owner@example.com",
        "visibility": "shared",
        "drafts": [
            {"id": "draft_1", "slug": "my-app--init", "branch": "init", "state": "stopped", "url": "https://x"}
        ],
    }

    dumped = DataAppDetailOut.model_validate(expected).model_dump(exclude_unset=True)

    assert dumped == expected


def test_data_app_detail_out_allows_no_drafts_key():
    row = _app_row(repo_mode="linked", external_url="https://example.com/app", state="linked")
    expected = {**_serialize(row, {"subdomain_base": ""}), "owner_email": "keboola", "visibility": "private"}

    dumped = DataAppDetailOut.model_validate(expected).model_dump(exclude_unset=True)

    assert dumped == expected


def test_data_app_patch_out_keeps_the_bare_serialize_shape():
    row = _app_row(data_identity="viewer")
    expected = {**_serialize(row, {"subdomain_base": ""}), "redeploy": {"triggered": True, "ok": True}}

    dumped = DataAppPatchOut.model_validate(expected).model_dump(exclude_unset=True)

    assert dumped == expected


def test_data_app_patch_out_allows_no_redeploy_key():
    row = _app_row()
    expected = _serialize(row, {"subdomain_base": ""})

    dumped = DataAppPatchOut.model_validate(expected).model_dump(exclude_unset=True)

    assert dumped == expected


def test_data_app_deploy_out_keeps_tables_and_deploy_check():
    expected = {
        "state": "running",
        "deployed_sha": "abc123",
        "tables": {"status": "applied", "created": ["t1"]},
        "deploy_check": {"status": "clean", "findings": []},
    }

    dumped = DataAppDeployOut.model_validate(expected).model_dump(exclude_unset=True)

    assert dumped == expected


def test_data_app_deploy_out_allows_no_deploy_check_key():
    expected = {"state": "running", "deployed_sha": "abc123", "tables": {"status": "skipped"}}

    dumped = DataAppDeployOut.model_validate(expected).model_dump(exclude_unset=True)

    assert dumped == expected


def test_data_app_stop_out_keeps_its_one_field():
    expected = {"state": "stopped"}

    dumped = DataAppStopOut.model_validate(expected).model_dump()

    assert dumped == expected


def test_data_app_logs_out_keeps_its_one_field():
    expected = {"logs": "line 1\nline 2\n"}

    dumped = DataAppLogsOut.model_validate(expected).model_dump()

    assert dumped == expected
