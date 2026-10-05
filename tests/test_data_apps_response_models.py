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
        "drafts": [{"id": "draft_1", "slug": "my-app--init", "branch": "init", "state": "stopped", "url": "https://x"}],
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
        "state_label": "running",
        "ready": True,
        "deployed_sha": "abc123",
        "tables": {"status": "applied", "created": ["t1"]},
        "deploy_check": {"status": "clean", "findings": []},
    }

    dumped = DataAppDeployOut.model_validate(expected).model_dump(exclude_unset=True)

    assert dumped == expected


def test_data_app_deploy_out_allows_no_deploy_check_key():
    expected = {
        "state": "running",
        "state_label": "running",
        "ready": True,
        "deployed_sha": "abc123",
        "tables": {"status": "skipped"},
    }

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


def test_serialize_reports_the_effective_size_and_resources():
    out = _serialize(_app_row(), {"subdomain_base": ""})
    assert out["size"] == "small"
    assert out["resources"] == {"memory": "1g", "cpus": 1.0}
    out = _serialize(_app_row(size="large"), {"subdomain_base": ""})
    assert (out["size"], out["resources"]) == ("large", {"memory": "4g", "cpus": 4.0})


def test_serialize_reports_custom_for_legacy_raw_limits():
    out = _serialize(_app_row(mem_limit="3g", cpu_limit="1.5"), {"subdomain_base": ""})
    assert out["size"] == "custom"
    assert out["resources"] == {"memory": "3g", "cpus": 1.5}


def test_serialize_survives_an_unparseable_legacy_cpu_limit():
    out = _serialize(_app_row(cpu_limit="lots"), {"subdomain_base": ""})
    assert out["size"] == "custom"
    assert out["resources"]["cpus"] is None


def test_serialize_has_no_size_for_a_linked_app():
    out = _serialize(_app_row(repo_mode="linked", external_url="https://example.com"), {"subdomain_base": ""})
    assert out["size"] is None
    assert out["resources"] is None
