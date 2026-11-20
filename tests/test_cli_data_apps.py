from __future__ import annotations

import io
import json
from unittest.mock import MagicMock, patch

import pytest

from cli.main import app
from tests._cli import CliRunner

runner = CliRunner()


def _mock_response(status_code, json_body, text=""):
    resp = MagicMock()
    resp.status_code = status_code
    resp.json.return_value = json_body
    resp.text = text or str(json_body)
    return resp


# ---------------------------------------------------------------------------
# list
# ---------------------------------------------------------------------------


def test_list_human_readable():
    fake = _mock_response(
        200,
        [
            {"slug": "sapp", "name": "S App", "state": "running", "url": "/apps/sapp/"},
            {"slug": "bapp", "name": "B App", "state": "stopped", "url": "/apps/bapp/"},
        ],
    )
    with patch("cli.commands.data_apps.api_get", return_value=fake) as mock_get:
        result = runner.invoke(app, ["app", "list"])
    assert result.exit_code == 0, result.output
    assert "sapp" in result.stdout
    assert "running" in result.stdout
    mock_get.assert_called_once()
    assert mock_get.call_args.args[0] == "/api/data-apps"


def test_list_json():
    fake = _mock_response(200, [{"slug": "sapp", "name": "S", "state": "running", "url": "/apps/sapp/"}])
    with patch("cli.commands.data_apps.api_get", return_value=fake):
        result = runner.invoke(app, ["app", "list", "--json"])
    assert result.exit_code == 0
    assert '"slug": "sapp"' in result.stdout


def test_list_empty_hints_create():
    fake = _mock_response(200, [])
    with patch("cli.commands.data_apps.api_get", return_value=fake):
        result = runner.invoke(app, ["app", "list"])
    assert result.exit_code == 0
    assert "agnes app create" in result.stdout


def test_list_respects_limit():
    fake = _mock_response(
        200,
        [{"slug": f"a{i}", "name": f"A{i}", "state": "running", "url": ""} for i in range(5)],
    )
    with patch("cli.commands.data_apps.api_get", return_value=fake):
        result = runner.invoke(app, ["app", "list", "--limit", "2", "--json"])
    assert result.exit_code == 0
    import json as json_lib

    body = json_lib.loads(result.stdout)
    assert len(body) == 2


# ---------------------------------------------------------------------------
# show
# ---------------------------------------------------------------------------


def test_show_found():
    fake = _mock_response(
        200, {"slug": "sapp", "name": "S App", "state": "running", "url": "/apps/sapp/", "description": "desc"}
    )
    with patch("cli.commands.data_apps.api_get", return_value=fake) as mock_get:
        result = runner.invoke(app, ["app", "show", "sapp"])
    assert result.exit_code == 0
    assert "S App" in result.stdout
    assert "running" in result.stdout
    assert mock_get.call_args.args[0] == "/api/data-apps/sapp"


def test_show_json():
    fake = _mock_response(200, {"slug": "sapp", "name": "S", "state": "running", "url": "/apps/sapp/"})
    with patch("cli.commands.data_apps.api_get", return_value=fake):
        result = runner.invoke(app, ["app", "show", "sapp", "--json"])
    assert result.exit_code == 0
    assert '"state": "running"' in result.stdout


def test_show_not_found_hints_list():
    fake = _mock_response(404, {"detail": "data_app_not_found"})
    with patch("cli.commands.data_apps.api_get", return_value=fake):
        result = runner.invoke(app, ["app", "show", "nope"])
    assert result.exit_code == 1
    output = result.output + str(result.stderr_bytes or b"")
    assert "not found" in output.lower()
    assert "agnes app list" in output


# ---------------------------------------------------------------------------
# create
# ---------------------------------------------------------------------------


def test_create_internal_default():
    fake = _mock_response(201, {"id": "id1", "slug": "myapp", "git_url": "https://server/data-apps.git/myapp"})
    with patch("cli.commands.data_apps.api_post", return_value=fake) as mock_post:
        result = runner.invoke(app, ["app", "create", "myapp", "My App"])
    assert result.exit_code == 0, result.output
    assert "myapp" in result.stdout
    assert "data-apps.git/myapp" in result.stdout
    assert mock_post.call_args.args[0] == "/api/data-apps"
    payload = mock_post.call_args.kwargs["json"]
    assert payload["slug"] == "myapp"
    assert payload["name"] == "My App"
    assert "repo_mode" not in payload  # let the server default to internal


def test_create_external_repo_mode():
    fake = _mock_response(201, {"id": "id1", "slug": "ext1", "git_url": "https://server/data-apps.git/ext1"})
    with patch("cli.commands.data_apps.api_post", return_value=fake) as mock_post:
        result = runner.invoke(
            app,
            [
                "app",
                "create",
                "ext1",
                "External App",
                "--repo-url",
                "https://github.com/acme/app.git",
                "--repo-branch",
                "release",
            ],
        )
    assert result.exit_code == 0, result.output
    payload = mock_post.call_args.kwargs["json"]
    assert payload["repo_mode"] == "external"
    assert payload["repo_url"] == "https://github.com/acme/app.git"
    assert payload["repo_branch"] == "release"


def test_create_quota_exceeded_friendly_message():
    fake = _mock_response(403, {"detail": "app_quota_exceeded"})
    with patch("cli.commands.data_apps.api_post", return_value=fake):
        result = runner.invoke(app, ["app", "create", "toomany", "Too Many"])
    assert result.exit_code == 1
    output = result.output + str(result.stderr_bytes or b"")
    assert "quota" in output.lower()
    assert "app_quota_exceeded" not in output  # mapped to a human message, not the raw code


def test_create_unknown_error_falls_back_to_raw_detail():
    fake = _mock_response(400, {"detail": "some_unmapped_detail"})
    with patch("cli.commands.data_apps.api_post", return_value=fake):
        result = runner.invoke(app, ["app", "create", "x", "X"])
    assert result.exit_code == 1
    output = result.output + str(result.stderr_bytes or b"")
    assert "some_unmapped_detail" in output


# ---------------------------------------------------------------------------
# deploy
# ---------------------------------------------------------------------------


def test_deploy_default():
    fake = _mock_response(200, {"state": "running", "deployed_sha": "abc123"})
    with patch("cli.commands.data_apps.api_post", return_value=fake) as mock_post:
        result = runner.invoke(app, ["app", "deploy", "sapp"])
    assert result.exit_code == 0, result.output
    assert "running" in result.stdout
    assert "abc123" in result.stdout
    assert mock_post.call_args.args[0] == "/api/data-apps/sapp/deploy"
    assert mock_post.call_args.kwargs["json"] == {}


def test_deploy_202_still_starting_is_success_with_a_hint():
    fake = _mock_response(202, {"state": "deploying", "ready": False, "deployed_sha": "abc123"})
    with patch("cli.commands.data_apps.api_post", return_value=fake):
        result = runner.invoke(app, ["app", "deploy", "sapp"])
    assert result.exit_code == 0, result.output
    assert "deploying" in result.stdout
    assert "--wait" in result.stdout


def test_deploy_app_failed_to_start_is_a_failure():
    fake = _mock_response(502, {"detail": {"error": "app_failed_to_start", "state": "error"}})
    with patch("cli.commands.data_apps.api_post", return_value=fake):
        result = runner.invoke(app, ["app", "deploy", "sapp"])
    assert result.exit_code == 1
    output = result.output + str(result.stderr_bytes or b"")
    assert "did not start" in output
    assert "agnes app logs" in output


def test_deploy_wait_polls_readiness_until_running():
    post = _mock_response(202, {"state": "deploying", "ready": False, "deployed_sha": "abc123"})
    polls = [
        _mock_response(200, {"state": "deploying", "ready": False}),
        _mock_response(200, {"state": "running", "ready": True}),
    ]
    with (
        patch("cli.commands.data_apps.api_post", return_value=post),
        patch("cli.commands.data_apps.api_get", side_effect=polls) as mock_get,
        patch("cli.commands.data_apps.time.sleep"),
    ):
        result = runner.invoke(app, ["app", "deploy", "sapp", "--wait"])
    assert result.exit_code == 0, result.output
    assert mock_get.call_args.args[0] == "/api/data-apps/sapp/readiness"
    assert "running" in result.stdout


def test_deploy_wait_fails_when_the_app_lands_in_error():
    post = _mock_response(202, {"state": "deploying", "ready": False, "deployed_sha": "abc123"})
    poll = _mock_response(200, {"state": "error", "ready": False})
    with (
        patch("cli.commands.data_apps.api_post", return_value=post),
        patch("cli.commands.data_apps.api_get", return_value=poll),
        patch("cli.commands.data_apps.time.sleep"),
    ):
        result = runner.invoke(app, ["app", "deploy", "sapp", "--wait"])
    assert result.exit_code == 1
    assert "agnes app logs" in (result.output + str(result.stderr_bytes or b""))


def test_deploy_wait_times_out_nonzero():
    post = _mock_response(202, {"state": "deploying", "ready": False, "deployed_sha": "abc123"})
    poll = _mock_response(200, {"state": "deploying", "ready": False})
    clock = iter([0, 1, 2, 10_000, 10_001])
    with (
        patch("cli.commands.data_apps.api_post", return_value=post),
        patch("cli.commands.data_apps.api_get", return_value=poll),
        patch("cli.commands.data_apps.time.sleep"),
        patch("cli.commands.data_apps.time.monotonic", side_effect=lambda: next(clock)),
    ):
        result = runner.invoke(app, ["app", "deploy", "sapp", "--wait"])
    assert result.exit_code == 1
    assert "still starting" in (result.output + str(result.stderr_bytes or b""))


def test_deploy_request_outlives_the_server_side_wait():
    post = _mock_response(200, {"state": "running", "ready": True, "deployed_sha": "abc123"})
    with patch("cli.commands.data_apps.api_post", return_value=post) as mock_post:
        result = runner.invoke(app, ["app", "deploy", "sapp"])
    assert result.exit_code == 0, result.output
    assert mock_post.call_args.kwargs["timeout"] >= 120 + 30


def test_deploy_wait_clock_starts_before_the_deploy_request():
    post = _mock_response(202, {"state": "deploying", "ready": False, "deployed_sha": "abc123"})
    poll = _mock_response(200, {"state": "deploying", "ready": False})
    clock = iter([0, 500, 501])
    with (
        patch("cli.commands.data_apps.api_post", return_value=post),
        patch("cli.commands.data_apps.api_get", return_value=poll) as mock_get,
        patch("cli.commands.data_apps.time.sleep"),
        patch("cli.commands.data_apps.time.monotonic", side_effect=lambda: next(clock)),
    ):
        result = runner.invoke(app, ["app", "deploy", "sapp", "--wait"])
    assert result.exit_code == 1
    mock_get.assert_not_called()


def test_deploy_wait_is_a_noop_when_the_deploy_is_already_running():
    post = _mock_response(200, {"state": "running", "ready": True, "deployed_sha": "abc123"})
    with (
        patch("cli.commands.data_apps.api_post", return_value=post),
        patch("cli.commands.data_apps.api_get") as mock_get,
    ):
        result = runner.invoke(app, ["app", "deploy", "sapp", "--wait"])
    assert result.exit_code == 0, result.output
    mock_get.assert_not_called()


def test_deploy_with_sha():
    fake = _mock_response(200, {"state": "running", "deployed_sha": "deadbeef"})
    with patch("cli.commands.data_apps.api_post", return_value=fake) as mock_post:
        result = runner.invoke(app, ["app", "deploy", "sapp", "--sha", "deadbeef"])
    assert result.exit_code == 0
    assert mock_post.call_args.kwargs["json"] == {"sha": "deadbeef"}


def test_deploy_empty_repo_friendly_message():
    fake = _mock_response(409, {"detail": "deploy_empty_repo"})
    with patch("cli.commands.data_apps.api_post", return_value=fake):
        result = runner.invoke(app, ["app", "deploy", "sapp"])
    assert result.exit_code == 1
    output = result.output + str(result.stderr_bytes or b"")
    assert "no commits" in output.lower() or "empty" in output.lower()


def test_deploy_not_found():
    fake = _mock_response(404, {"detail": "data_app_not_found"})
    with patch("cli.commands.data_apps.api_post", return_value=fake):
        result = runner.invoke(app, ["app", "deploy", "nope"])
    assert result.exit_code == 1
    output = result.output + str(result.stderr_bytes or b"")
    assert "agnes app list" in output


def test_deploy_with_mode_dev():
    fake = _mock_response(200, {"state": "running", "deployed_sha": ""})
    with patch("cli.commands.data_apps.api_post", return_value=fake) as mock_post:
        result = runner.invoke(app, ["app", "deploy", "sapp--init", "--mode", "dev"])
    assert result.exit_code == 0
    assert mock_post.call_args.kwargs["json"] == {"mode": "dev"}


def test_deploy_prod_on_draft_friendly_message():
    fake = _mock_response(400, {"detail": "prod_on_draft"})
    with patch("cli.commands.data_apps.api_post", return_value=fake):
        result = runner.invoke(app, ["app", "deploy", "sapp--init"])
    assert result.exit_code == 1
    output = result.output + str(result.stderr_bytes or b"")
    assert "--mode dev" in output


def test_deploy_dev_requires_draft_friendly_message():
    fake = _mock_response(400, {"detail": "dev_requires_draft"})
    with patch("cli.commands.data_apps.api_post", return_value=fake):
        result = runner.invoke(app, ["app", "deploy", "sapp", "--mode", "dev"])
    assert result.exit_code == 1
    output = result.output + str(result.stderr_bytes or b"")
    assert "draft" in output.lower()


# ---------------------------------------------------------------------------
# deploy-time `agnes-config/tables.json` apply (task F)
# ---------------------------------------------------------------------------


def test_deploy_prints_created_tables():
    fake = _mock_response(
        200,
        {
            "state": "running",
            "deployed_sha": "abc123",
            "tables": {
                "status": "applied",
                "created": ["answers"],
                "columns_added": {},
                "type_conflict": {},
                "invalid": {},
                "unchanged": [],
            },
        },
    )
    with patch("cli.commands.data_apps.api_post", return_value=fake):
        result = runner.invoke(app, ["app", "deploy", "sapp"])
    assert result.exit_code == 0, result.output
    assert "Tables:" in result.stdout
    assert "created: answers" in result.stdout


def test_deploy_prints_tables_apply_error():
    fake = _mock_response(
        200,
        {
            "state": "running",
            "deployed_sha": "abc123",
            "tables": {"status": "error", "error": "tables_file_invalid_json", "detail": {}},
        },
    )
    with patch("cli.commands.data_apps.api_post", return_value=fake):
        result = runner.invoke(app, ["app", "deploy", "sapp"])
    assert result.exit_code == 0
    assert "Tables:" in result.stdout
    assert "tables_file_invalid_json" in result.stdout


def test_deploy_skipped_tables_prints_nothing_extra():
    fake = _mock_response(
        200,
        {"state": "running", "deployed_sha": "abc123", "tables": {"status": "skipped", "reason": "no_file"}},
    )
    with patch("cli.commands.data_apps.api_post", return_value=fake):
        result = runner.invoke(app, ["app", "deploy", "sapp"])
    assert result.exit_code == 0
    assert "Tables:" not in result.stdout


# ---------------------------------------------------------------------------
# deploy-time exposure check (#1946)
# ---------------------------------------------------------------------------


def test_deploy_warn_findings_printed_after_state_line():
    body = {
        "state": "running",
        "deployed_sha": "abc123",
        "deploy_check": {
            "status": "warn",
            "findings": [
                {
                    "rule_id": "DA001",
                    "severity": "warn",
                    "message": "Static file server root exposes the project root.",
                    "file": "server/index.ts",
                    "line": 3,
                    "snippet": "app.use(express.static(__dirname));",
                    "doc_url": "/docs/architecture.md#da001",
                }
            ],
            "rules_run": ["DA001"],
            "files_scanned": 1,
            "skipped": None,
        },
    }
    fake = _mock_response(200, body)
    with patch("cli.commands.data_apps.api_post", return_value=fake):
        result = runner.invoke(app, ["app", "deploy", "sapp"])
    assert result.exit_code == 0, result.output
    assert "running" in result.stdout
    assert "DA001" in result.stdout
    assert "server/index.ts:3" in result.stdout


def test_deploy_pass_prints_nothing_extra():
    body = {
        "state": "running",
        "deployed_sha": "abc123",
        "deploy_check": {"status": "pass", "findings": [], "rules_run": ["DA001"], "files_scanned": 3, "skipped": None},
    }
    fake = _mock_response(200, body)
    with patch("cli.commands.data_apps.api_post", return_value=fake):
        result = runner.invoke(app, ["app", "deploy", "sapp"])
    assert result.exit_code == 0
    assert "DA0" not in result.stdout


def test_deploy_off_mode_prints_nothing_extra():
    fake = _mock_response(200, {"state": "running", "deployed_sha": "abc123"})
    with patch("cli.commands.data_apps.api_post", return_value=fake):
        result = runner.invoke(app, ["app", "deploy", "sapp"])
    assert result.exit_code == 0
    assert "DA0" not in result.stdout


def test_deploy_block_mode_prints_findings_and_fails():
    body = {
        "detail": {
            "error": "deploy_check_failed",
            "deploy_check": {
                "status": "warn",
                "findings": [
                    {
                        "rule_id": "DA004",
                        "severity": "warn",
                        "message": "The whole process environment appears to be serialized.",
                        "file": "server/index.ts",
                        "line": 10,
                        "snippet": "res.json(process.env);",
                        "doc_url": "/docs/architecture.md#da004",
                    }
                ],
                "rules_run": ["DA004"],
                "files_scanned": 1,
                "skipped": None,
            },
        }
    }
    fake = _mock_response(422, body)
    with patch("cli.commands.data_apps.api_post", return_value=fake):
        result = runner.invoke(app, ["app", "deploy", "sapp"])
    assert result.exit_code == 1
    output = result.output + str(result.stderr_bytes or b"")
    assert "DA004" in output
    assert "server/index.ts:10" in output


def test_deploy_external_repo_unavailable_friendly_message():
    fake = _mock_response(422, {"detail": {"error": "deploy_check_unavailable_external_repo"}})
    with patch("cli.commands.data_apps.api_post", return_value=fake):
        result = runner.invoke(app, ["app", "deploy", "eapp"])
    assert result.exit_code == 1
    output = result.output + str(result.stderr_bytes or b"")
    assert "can't be scanned" in output


# ---------------------------------------------------------------------------
# git-credential
# ---------------------------------------------------------------------------


def test_git_credential_prints_url():
    fake = _mock_response(200, {"git_clone_url": "https://x:tok@example.com/data-apps/sapp.git"})
    with patch("cli.commands.data_apps.api_post", return_value=fake) as mock_post:
        result = runner.invoke(app, ["app", "git-credential", "sapp"])
    assert result.exit_code == 0
    assert result.stdout.strip() == "https://x:tok@example.com/data-apps/sapp.git"
    assert mock_post.call_args.args[0] == "/api/data-apps/sapp/git-credential"


def test_git_credential_json():
    fake = _mock_response(200, {"git_clone_url": "https://x:tok@example.com/data-apps/sapp.git"})
    with patch("cli.commands.data_apps.api_post", return_value=fake):
        result = runner.invoke(app, ["app", "git-credential", "sapp", "--json"])
    assert result.exit_code == 0
    assert '"git_clone_url"' in result.stdout


def test_git_credential_not_found():
    fake = _mock_response(404, {"detail": "data_app_not_found"})
    with patch("cli.commands.data_apps.api_post", return_value=fake):
        result = runner.invoke(app, ["app", "git-credential", "nope"])
    assert result.exit_code == 1
    output = result.output + str(result.stderr_bytes or b"")
    assert "agnes app list" in output


# ---------------------------------------------------------------------------
# draft create/delete
# ---------------------------------------------------------------------------


def test_draft_publish_posts_and_reports():
    fake = _mock_response(200, {"sha": "abcdef1234", "deployment_id": None, "draft_removed": True})
    with patch("cli.commands.data_apps.api_post", return_value=fake) as mock_post:
        result = runner.invoke(app, ["app", "draft", "publish", "sapp", "sapp--init", "--expected-head", "abc"])
    assert result.exit_code == 0, result.output
    assert "abcdef1" in result.stdout
    assert mock_post.call_args.args[0] == "/api/data-apps/sapp/drafts/sapp--init/publish"
    assert mock_post.call_args.kwargs["json"] == {"expected_head": "abc"}
    starting = _mock_response(
        202, {"sha": "abcdef1234", "deployment_id": "d1", "deploying": True, "draft_removed": False}
    )
    with patch("cli.commands.data_apps.api_post", return_value=starting):
        result = runner.invoke(app, ["app", "draft", "publish", "sapp", "sapp--init"])
    assert result.exit_code == 0, result.output
    assert "abcdef1" in result.stdout


def test_draft_publish_behind_friendly_message():
    fake = _mock_response(409, {"detail": "draft_behind"})
    with patch("cli.commands.data_apps.api_post", return_value=fake):
        result = runner.invoke(app, ["app", "draft", "publish", "sapp", "sapp--init"])
    assert result.exit_code == 1
    assert "Update the draft" in result.output + str(result.stderr_bytes or b"")


def test_draft_create_default_branch():
    fake = _mock_response(
        201,
        {
            "id": "app_draft1",
            "slug": "sapp--init",
            "branch": "init",
            "git_clone_url": "https://x:tok@example.com/data-apps/sapp.git",
        },
    )
    with patch("cli.commands.data_apps.api_post", return_value=fake) as mock_post:
        result = runner.invoke(app, ["app", "draft", "create", "sapp"])
    assert result.exit_code == 0, result.output
    assert "sapp--init" in result.stdout
    assert mock_post.call_args.args[0] == "/api/data-apps/sapp/drafts"
    assert mock_post.call_args.kwargs["json"] == {"branch": "init"}


def test_draft_create_custom_branch():
    fake = _mock_response(
        201,
        {"id": "app_draft2", "slug": "sapp--feature-x", "branch": "feature-x", "git_clone_url": "https://x/y"},
    )
    with patch("cli.commands.data_apps.api_post", return_value=fake) as mock_post:
        result = runner.invoke(app, ["app", "draft", "create", "sapp", "--branch", "feature-x"])
    assert result.exit_code == 0
    assert mock_post.call_args.kwargs["json"] == {"branch": "feature-x"}


def test_draft_create_json():
    fake = _mock_response(
        201, {"id": "app_draft1", "slug": "sapp--init", "branch": "init", "git_clone_url": "https://x/y"}
    )
    with patch("cli.commands.data_apps.api_post", return_value=fake):
        result = runner.invoke(app, ["app", "draft", "create", "sapp", "--json"])
    assert result.exit_code == 0
    assert '"slug": "sapp--init"' in result.stdout


def test_draft_create_parent_is_draft_friendly_message():
    fake = _mock_response(400, {"detail": "parent_is_draft"})
    with patch("cli.commands.data_apps.api_post", return_value=fake):
        result = runner.invoke(app, ["app", "draft", "create", "sapp--init"])
    assert result.exit_code == 1
    output = result.output + str(result.stderr_bytes or b"")
    assert "draft" in output.lower()


def test_draft_create_not_found():
    fake = _mock_response(404, {"detail": "data_app_not_found"})
    with patch("cli.commands.data_apps.api_post", return_value=fake):
        result = runner.invoke(app, ["app", "draft", "create", "nope"])
    assert result.exit_code == 1
    output = result.output + str(result.stderr_bytes or b"")
    assert "agnes app list" in output


def test_draft_delete_happy_path():
    fake = _mock_response(204, None)
    with patch("cli.commands.data_apps.api_delete", return_value=fake) as mock_delete:
        result = runner.invoke(app, ["app", "draft", "delete", "sapp", "sapp--init"])
    assert result.exit_code == 0, result.output
    assert "sapp--init" in result.stdout
    assert mock_delete.call_args.args[0] == "/api/data-apps/sapp/drafts/sapp--init"


def test_draft_delete_not_a_draft_friendly_message():
    fake = _mock_response(400, {"detail": "not_a_draft"})
    with patch("cli.commands.data_apps.api_delete", return_value=fake):
        result = runner.invoke(app, ["app", "draft", "delete", "sapp", "other-app"])
    assert result.exit_code == 1
    output = result.output + str(result.stderr_bytes or b"")
    assert "draft" in output.lower()


def test_draft_delete_not_found():
    fake = _mock_response(404, {"detail": "data_app_not_found"})
    with patch("cli.commands.data_apps.api_delete", return_value=fake):
        result = runner.invoke(app, ["app", "draft", "delete", "sapp", "nope"])
    assert result.exit_code == 1
    output = result.output + str(result.stderr_bytes or b"")
    assert "agnes app list" in output


# ---------------------------------------------------------------------------
# logs
# ---------------------------------------------------------------------------


def test_logs_default_tail():
    fake = _mock_response(200, {"logs": "line 1\nline 2\n"})
    with patch("cli.commands.data_apps.api_get", return_value=fake) as mock_get:
        result = runner.invoke(app, ["app", "logs", "sapp"])
    assert result.exit_code == 0
    assert "line 1" in result.stdout
    assert mock_get.call_args.args[0] == "/api/data-apps/sapp/logs"
    assert mock_get.call_args.kwargs["params"]["tail"] == 200


def test_logs_custom_tail():
    fake = _mock_response(200, {"logs": "x\n"})
    with patch("cli.commands.data_apps.api_get", return_value=fake) as mock_get:
        result = runner.invoke(app, ["app", "logs", "sapp", "--tail", "50"])
    assert result.exit_code == 0
    assert mock_get.call_args.kwargs["params"]["tail"] == 50


def test_logs_runner_unavailable():
    fake = _mock_response(502, {"detail": "runner_unavailable"})
    with patch("cli.commands.data_apps.api_get", return_value=fake):
        result = runner.invoke(app, ["app", "logs", "sapp"])
    assert result.exit_code == 1
    output = result.output + str(result.stderr_bytes or b"")
    assert "unavailable" in output.lower()


def test_logs_runner_error_names_what_the_runner_said():
    """`runner_error: <code>` must not be reduced to "unavailable".

    The sidecar answered; telling the operator it is unavailable points the
    investigation at a healthy process. Its own code is the lead.
    """
    fake = _mock_response(502, {"detail": "runner_error: image_not_found"})
    with patch("cli.commands.data_apps.api_get", return_value=fake):
        result = runner.invoke(app, ["app", "logs", "sapp"])
    assert result.exit_code == 1
    output = (result.output + str(result.stderr_bytes or b"")).lower()
    assert "image_not_found" in output, f"the runner's own code must survive; got: {output}"
    assert "unavailable" not in output, f"the sidecar answered — do not call it unavailable: {output}"


def test_show_prints_the_error_detail():
    """A failed deploy records `state_detail`, and the REST detail endpoint
    already returns it — but `agnes app show` printed only `State: error`,
    so the one recorded explanation stayed invisible on every surface."""
    fake = _mock_response(
        200, {"slug": "sapp", "name": "S", "state": "error", "state_detail": "image_not_found", "url": "/apps/sapp/"}
    )
    with patch("cli.commands.data_apps.api_get", return_value=fake):
        result = runner.invoke(app, ["app", "show", "sapp"])
    assert result.exit_code == 0
    assert "image_not_found" in result.output, f"state_detail must be shown; got: {result.output}"


def test_show_stays_quiet_when_there_is_no_error_detail():
    fake = _mock_response(
        200, {"slug": "sapp", "name": "S", "state": "running", "state_detail": "", "url": "/apps/sapp/"}
    )
    with patch("cli.commands.data_apps.api_get", return_value=fake):
        result = runner.invoke(app, ["app", "show", "sapp"])
    assert result.exit_code == 0
    assert "Detail:" not in result.output


# ---------------------------------------------------------------------------
# open
# ---------------------------------------------------------------------------


def test_open_prints_url_only():
    fake = _mock_response(200, {"slug": "sapp", "name": "S", "state": "running", "url": "https://sapp.example.com/"})
    with patch("cli.commands.data_apps.api_get", return_value=fake):
        result = runner.invoke(app, ["app", "open", "sapp"])
    assert result.exit_code == 0
    assert result.stdout.strip() == "https://sapp.example.com/"


def test_open_not_found():
    fake = _mock_response(404, {"detail": "data_app_not_found"})
    with patch("cli.commands.data_apps.api_get", return_value=fake):
        result = runner.invoke(app, ["app", "open", "nope"])
    assert result.exit_code == 1


# ---------------------------------------------------------------------------
# stop
# ---------------------------------------------------------------------------


def test_stop_happy_path():
    fake = _mock_response(200, {"state": "stopped"})
    with patch("cli.commands.data_apps.api_post", return_value=fake) as mock_post:
        result = runner.invoke(app, ["app", "stop", "sapp"])
    assert result.exit_code == 0
    assert "stopped" in result.stdout
    assert mock_post.call_args.args[0] == "/api/data-apps/sapp/stop"


def test_stop_not_found():
    fake = _mock_response(404, {"detail": "data_app_not_found"})
    with patch("cli.commands.data_apps.api_post", return_value=fake):
        result = runner.invoke(app, ["app", "stop", "nope"])
    assert result.exit_code == 1
    output = result.output + str(result.stderr_bytes or b"")
    assert "agnes app list" in output


# ---------------------------------------------------------------------------
# delete
# ---------------------------------------------------------------------------


def test_delete_with_yes_flag_skips_confirmation():
    fake = _mock_response(204, None)
    with patch("cli.commands.data_apps.api_delete", return_value=fake) as mock_delete:
        result = runner.invoke(app, ["app", "delete", "sapp", "--yes"])
    assert result.exit_code == 0, result.output
    assert "Deleted" in result.stdout
    mock_delete.assert_called_once()
    assert mock_delete.call_args.args[0] == "/api/data-apps/sapp"


def test_delete_confirm_accept():
    fake = _mock_response(204, None)
    with patch("cli.commands.data_apps.api_delete", return_value=fake) as mock_delete:
        result = runner.invoke(app, ["app", "delete", "sapp"], input="y\n")
    assert result.exit_code == 0, result.output
    mock_delete.assert_called_once()


def test_delete_confirm_abort():
    with patch("cli.commands.data_apps.api_delete") as mock_delete:
        result = runner.invoke(app, ["app", "delete", "sapp"], input="n\n")
    assert result.exit_code != 0
    mock_delete.assert_not_called()


def test_delete_not_found():
    fake = _mock_response(404, {"detail": "data_app_not_found"})
    with patch("cli.commands.data_apps.api_delete", return_value=fake):
        result = runner.invoke(app, ["app", "delete", "nope", "--yes"])
    assert result.exit_code == 1


# ---------------------------------------------------------------------------
# linked apps (v108): --linked filter + set-description
# ---------------------------------------------------------------------------


def test_list_linked_filter_passes_kind():
    fake = _mock_response(
        200,
        [{"slug": "kbc-x", "name": "X", "kind": "linked", "state": "linked", "url": "https://example.com/x"}],
    )
    with patch("cli.commands.data_apps.api_get", return_value=fake) as mock_get:
        result = runner.invoke(app, ["app", "list", "--linked"])
    assert result.exit_code == 0, result.output
    assert "kbc-x" in result.stdout
    assert "linked" in result.stdout
    assert mock_get.call_args.args[0] == "/api/data-apps"
    assert mock_get.call_args.kwargs.get("params") == {"kind": "linked"}


def test_set_description_calls_patch():
    fake = _mock_response(200, {"slug": "kbc-x", "effective_description": "new desc"})
    with patch("cli.commands.data_apps.api_patch", return_value=fake) as mock_patch:
        result = runner.invoke(app, ["app", "set-description", "kbc-x", "new desc"])
    assert result.exit_code == 0, result.output
    assert "new desc" in result.stdout
    assert mock_patch.call_args.args[0] == "/api/data-apps/kbc-x"
    assert mock_patch.call_args.kwargs.get("json") == {"description": "new desc"}


def test_set_description_reports_failure():
    fake = _mock_response(409, {}, text="not_managed")
    with patch("cli.commands.data_apps.api_patch", return_value=fake):
        result = runner.invoke(app, ["app", "set-description", "hosted-x", "x"])
    assert result.exit_code != 0


# ---------------------------------------------------------------------------
# link (#2345) — catalogue an app that runs outside Agnes
# ---------------------------------------------------------------------------


def test_link_posts_the_linked_shape():
    fake = _mock_response(201, {"id": "app_1", "slug": "legacy-bi", "kind": "linked", "url": "https://bi.example.com/"})
    with patch("cli.commands.data_apps.api_post", return_value=fake) as mock_post:
        result = runner.invoke(
            app,
            ["app", "link", "legacy-bi", "Legacy BI", "--url", "https://bi.example.com/", "--description", "BI"],
        )
    assert result.exit_code == 0, result.output
    assert mock_post.call_args.args[0] == "/api/data-apps"
    assert mock_post.call_args.kwargs["json"] == {
        "slug": "legacy-bi",
        "name": "Legacy BI",
        "description": "BI",
        "repo_mode": "linked",
        "external_url": "https://bi.example.com/",
    }
    assert "https://bi.example.com/" in result.stdout
    # the next step an operator almost always wants
    assert "agnes app share legacy-bi" in result.stdout


def test_link_never_sends_repo_fields():
    """`create --repo-url` means "clone this and host a copy" — the opposite of
    a link. The two commands must not bleed into each other's payload."""
    fake = _mock_response(201, {"id": "app_1", "slug": "l", "kind": "linked", "url": "https://x.example.com/"})
    with patch("cli.commands.data_apps.api_post", return_value=fake) as mock_post:
        result = runner.invoke(app, ["app", "link", "l", "L", "--url", "https://x.example.com/"])
    assert result.exit_code == 0, result.output
    payload = mock_post.call_args.kwargs["json"]
    assert "repo_url" not in payload and "repo_branch" not in payload


def test_link_json_output():
    body = {"id": "app_1", "slug": "legacy-bi", "kind": "linked", "url": "https://bi.example.com/"}
    with patch("cli.commands.data_apps.api_post", return_value=_mock_response(201, body)):
        result = runner.invoke(
            app, ["app", "link", "legacy-bi", "Legacy BI", "--url", "https://bi.example.com/", "--json"]
        )
    assert result.exit_code == 0, result.output
    assert '"kind": "linked"' in result.stdout


def test_link_requires_the_url_option():
    """A link with no URL is not a link — Typer must refuse it before any call."""
    with patch("cli.commands.data_apps.api_post") as mock_post:
        result = runner.invoke(app, ["app", "link", "legacy-bi", "Legacy BI"])
    assert result.exit_code != 0
    mock_post.assert_not_called()


@pytest.mark.parametrize(
    "detail,expected",
    [
        ("external_url_required", "--url"),
        ("invalid_external_url", "http"),
        ("external_url_requires_linked", "agnes app link"),
    ],
)
def test_link_error_codes_get_an_actionable_message(detail, expected):
    with patch("cli.commands.data_apps.api_post", return_value=_mock_response(400, {"detail": detail})):
        result = runner.invoke(app, ["app", "link", "l", "L", "--url", "https://x.example.com/"])
    assert result.exit_code == 1
    output = result.output + str(result.stderr_bytes or b"")
    assert expected in output
    assert detail not in output, "the raw error code must be mapped to a human message"


def test_link_hosted_field_refusal_keeps_the_fields_name():
    """The server names the offending field in the detail; the CLI has no
    mapping for the compound string and must print it rather than swallow it."""
    detail = "linked_app_has_no_runtime: 'repo_url' does not apply to a linked app"
    with patch("cli.commands.data_apps.api_post", return_value=_mock_response(400, {"detail": detail})):
        result = runner.invoke(app, ["app", "link", "l", "L", "--url", "https://x.example.com/"])
    assert result.exit_code == 1
    output = result.output + str(result.stderr_bytes or b"")
    assert "repo_url" in output


# ---------------------------------------------------------------------------
# share (owner-scoped sharing, TCRD-291)
# ---------------------------------------------------------------------------

_SHARE_GROUPS = [
    {"id": "g1", "name": "Analysts", "is_everyone": False},
    {"id": "everyone", "name": "Everyone", "is_everyone": True},
]


def test_share_no_flags_shows_state_with_resolved_names():
    state = _mock_response(
        200,
        {
            "resource_type": "data_app",
            "resource_id": "kbc-x",
            "visibility": "shared",
            "group_ids": ["g1"],
            "pending_group_ids": [],
        },
    )
    groups = _mock_response(200, _SHARE_GROUPS)
    with patch("cli.commands.data_apps.api_get", side_effect=[state, groups]) as mock_get:
        result = runner.invoke(app, ["app", "share", "kbc-x"])
    assert result.exit_code == 0, result.output
    assert "shared" in result.stdout
    assert "Analysts" in result.stdout
    assert mock_get.call_args_list[0].args[0] == "/api/sharing/data_app/kbc-x"
    assert mock_get.call_args_list[1].args[0] == "/api/sharing/groups"


def test_share_no_flags_unknown_group_id_printed_raw():
    state = _mock_response(
        200,
        {
            "resource_type": "data_app",
            "resource_id": "kbc-x",
            "visibility": "shared",
            "group_ids": ["ghost-id"],
            "pending_group_ids": [],
        },
    )
    groups = _mock_response(200, _SHARE_GROUPS)
    with patch("cli.commands.data_apps.api_get", side_effect=[state, groups]):
        result = runner.invoke(app, ["app", "share", "kbc-x"])
    assert result.exit_code == 0, result.output
    assert "ghost-id" in result.stdout


def test_share_no_flags_json():
    state_body = {
        "resource_type": "data_app",
        "resource_id": "kbc-x",
        "visibility": "private",
        "group_ids": [],
        "pending_group_ids": [],
    }
    state = _mock_response(200, state_body)
    with patch("cli.commands.data_apps.api_get", return_value=state) as mock_get:
        result = runner.invoke(app, ["app", "share", "kbc-x", "--json"])
    assert result.exit_code == 0, result.output
    assert '"visibility": "private"' in result.stdout
    # --json returns the raw state without resolving names, so only ONE GET is made.
    mock_get.assert_called_once()


def test_share_not_found_hints_owner_only():
    fake = _mock_response(404, {"detail": "resource_not_found"})
    with patch("cli.commands.data_apps.api_get", return_value=fake):
        result = runner.invoke(app, ["app", "share", "nope"])
    assert result.exit_code != 0
    output = result.output + str(result.stderr_bytes or b"")
    assert "not found or not yours" in output
    assert "owner" in output.lower()


def test_share_group_resolves_name_to_id_and_puts():
    groups = _mock_response(200, _SHARE_GROUPS)
    put_resp = _mock_response(
        200,
        {
            "resource_type": "data_app",
            "resource_id": "kbc-x",
            "visibility": "shared",
            "group_ids": ["g1"],
            "pending_group_ids": [],
        },
    )
    with (
        patch("cli.commands.data_apps.api_get", return_value=groups) as mock_get,
        patch("cli.commands.data_apps.api_put", return_value=put_resp) as mock_put,
    ):
        result = runner.invoke(app, ["app", "share", "kbc-x", "--group", "analysts"])
    assert result.exit_code == 0, result.output
    mock_get.assert_called_once_with("/api/sharing/groups")
    assert mock_put.call_args.args[0] == "/api/sharing/data_app/kbc-x"
    assert mock_put.call_args.kwargs.get("json") == {"group_ids": ["g1"], "confirm_broad_share": False}


def test_share_group_accepts_raw_id():
    groups = _mock_response(200, _SHARE_GROUPS)
    put_resp = _mock_response(200, {"visibility": "shared", "group_ids": ["g1"], "pending_group_ids": []})
    with (
        patch("cli.commands.data_apps.api_get", return_value=groups),
        patch("cli.commands.data_apps.api_put", return_value=put_resp) as mock_put,
    ):
        result = runner.invoke(app, ["app", "share", "kbc-x", "--group", "g1"])
    assert result.exit_code == 0, result.output
    assert mock_put.call_args.kwargs.get("json") == {"group_ids": ["g1"], "confirm_broad_share": False}


def test_share_everyone_sends_sentinel():
    groups = _mock_response(200, _SHARE_GROUPS)
    put_resp = _mock_response(200, {"visibility": "workspace", "group_ids": ["everyone"], "pending_group_ids": []})
    with (
        patch("cli.commands.data_apps.api_get", return_value=groups),
        patch("cli.commands.data_apps.api_put", return_value=put_resp) as mock_put,
    ):
        result = runner.invoke(app, ["app", "share", "kbc-x", "--everyone"])
    assert result.exit_code == 0, result.output
    assert mock_put.call_args.kwargs.get("json") == {"group_ids": ["everyone"], "confirm_broad_share": False}


def test_share_private_sends_empty_list():
    groups = _mock_response(200, _SHARE_GROUPS)
    put_resp = _mock_response(200, {"visibility": "private", "group_ids": [], "pending_group_ids": []})
    with (
        patch("cli.commands.data_apps.api_get", return_value=groups),
        patch("cli.commands.data_apps.api_put", return_value=put_resp) as mock_put,
    ):
        result = runner.invoke(app, ["app", "share", "kbc-x", "--private"])
    assert result.exit_code == 0, result.output
    assert mock_put.call_args.kwargs.get("json") == {"group_ids": [], "confirm_broad_share": False}


def test_share_private_conflicts_with_group():
    with (
        patch("cli.commands.data_apps.api_get") as mock_get,
        patch("cli.commands.data_apps.api_put") as mock_put,
    ):
        result = runner.invoke(app, ["app", "share", "kbc-x", "--group", "analysts", "--private"])
    assert result.exit_code != 0
    mock_get.assert_not_called()
    mock_put.assert_not_called()


def test_share_unknown_group_hints_available_names():
    groups = _mock_response(200, _SHARE_GROUPS)
    with (
        patch("cli.commands.data_apps.api_get", return_value=groups),
        patch("cli.commands.data_apps.api_put") as mock_put,
    ):
        result = runner.invoke(app, ["app", "share", "kbc-x", "--group", "NoSuchGroup"])
    assert result.exit_code != 0
    output = result.output + str(result.stderr_bytes or b"")
    assert "NoSuchGroup" in output
    assert "Analysts" in output
    mock_put.assert_not_called()


def test_share_queued_prints_pending_note():
    groups = _mock_response(200, _SHARE_GROUPS)
    put_resp = _mock_response(
        202, {"visibility": "private", "group_ids": [], "pending_group_ids": ["g1"]}, text="queued"
    )
    with (
        patch("cli.commands.data_apps.api_get", return_value=groups),
        patch("cli.commands.data_apps.api_put", return_value=put_resp),
    ):
        result = runner.invoke(app, ["app", "share", "kbc-x", "--group", "analysts"])
    assert result.exit_code == 0, result.output
    assert "Pending approval" in result.stdout
    assert "Analysts" in result.stdout
    assert "pending" in result.stdout.lower()


def test_share_forbidden_group_reports_friendly_message():
    groups = _mock_response(200, _SHARE_GROUPS)
    put_resp = _mock_response(403, {"detail": "group_not_shareable"})
    with (
        patch("cli.commands.data_apps.api_get", return_value=groups),
        patch("cli.commands.data_apps.api_put", return_value=put_resp),
    ):
        result = runner.invoke(app, ["app", "share", "kbc-x", "--group", "analysts"])
    assert result.exit_code != 0
    output = result.output + str(result.stderr_bytes or b"")
    assert "share with a group you belong to" in output


def test_share_confirm_broad_share_flag_is_sent():
    groups = _mock_response(200, _SHARE_GROUPS)
    put_resp = _mock_response(200, {"visibility": "shared", "group_ids": ["g1"], "pending_group_ids": []})
    with (
        patch("cli.commands.data_apps.api_get", return_value=groups),
        patch("cli.commands.data_apps.api_put", return_value=put_resp) as mock_put,
    ):
        result = runner.invoke(app, ["app", "share", "kbc-x", "--group", "analysts", "--confirm-broad-share"])
    assert result.exit_code == 0, result.output
    assert mock_put.call_args.kwargs.get("json") == {"group_ids": ["g1"], "confirm_broad_share": True}


def test_share_broad_share_needs_confirmation_reports_friendly_message():
    """Issue #2554 guardrail: sharing broadly on an app with declared data
    packages still in 'owner' identity is refused with a 409 the CLI must
    surface as a clear next step, not a raw error dump."""
    groups = _mock_response(200, _SHARE_GROUPS)
    put_resp = _mock_response(
        409,
        {
            "detail": {
                "error": "broad_share_needs_confirmation",
                "data_package_ids": ["pkg_aaa"],
                "hint": "...",
            }
        },
    )
    with (
        patch("cli.commands.data_apps.api_get", return_value=groups),
        patch("cli.commands.data_apps.api_put", return_value=put_resp),
    ):
        result = runner.invoke(app, ["app", "share", "kbc-x", "--group", "analysts"])
    assert result.exit_code != 0
    output = result.output + str(result.stderr_bytes or b"")
    assert "--confirm-broad-share" in output


def test_share_recipient_missing_package_grant_reports_the_server_hint():
    """Issue #2554 phase 4 guardrail: unlike broad_share_needs_confirmation,
    this error code has no static CLI message — the WHICH package/group pair
    is missing a grant is only known server-side, so the CLI must surface the
    server's own hint rather than the bare error code (Devin Review on #2599)."""
    groups = _mock_response(200, _SHARE_GROUPS)
    put_resp = _mock_response(
        409,
        {
            "detail": {
                "error": "recipient_missing_package_grant",
                "missing_package_grants": {"pkg_sales": ["analysts"]},
                "hint": (
                    "This app is already shared broadly, and this update would newly declare data "
                    "package(s) that one or more of the existing audience's groups do not hold a grant "
                    "on: pkg_sales (missing for analysts). Resend with confirm_broad_share=true to "
                    "proceed anyway, or grant those groups access to the missing package(s) first."
                ),
            }
        },
    )
    with (
        patch("cli.commands.data_apps.api_get", return_value=groups),
        patch("cli.commands.data_apps.api_put", return_value=put_resp),
    ):
        result = runner.invoke(app, ["app", "share", "kbc-x", "--group", "analysts"])
    assert result.exit_code != 0
    output = result.output + str(result.stderr_bytes or b"")
    assert "pkg_sales" in output
    assert "analysts" in output
    assert "recipient_missing_package_grant" not in output
    assert "--confirm-broad-share" in output
    assert "confirm_broad_share=true" not in output


# ---------------------------------------------------------------------------
# set-data-packages (issue #2554)
# ---------------------------------------------------------------------------


def test_set_data_packages_calls_patch_and_prints_packages():
    fake = _mock_response(200, {"slug": "linked-x", "data_package_ids": ["pkg_aaa", "pkg_bbb"]})
    with patch("cli.commands.data_apps.api_patch", return_value=fake) as mock_patch:
        result = runner.invoke(app, ["app", "set-data-packages", "linked-x", "pkg_aaa", "pkg_bbb"])
    assert result.exit_code == 0, result.output
    mock_patch.assert_called_once_with(
        "/api/data-apps/linked-x",
        json={"data_package_ids": ["pkg_aaa", "pkg_bbb"], "confirm_broad_share": False},
    )
    assert "pkg_aaa" in result.stdout and "pkg_bbb" in result.stdout


def test_set_data_packages_rejects_on_hosted_app():
    fake = _mock_response(400, {"detail": "hosted_app_data_package_ids_via_deploy"})
    with patch("cli.commands.data_apps.api_patch", return_value=fake):
        result = runner.invoke(app, ["app", "set-data-packages", "hosted-x", "pkg_aaa"])
    assert result.exit_code != 0
    output = result.output + str(result.stderr_bytes or b"")
    assert "agnes-config/tables.json" in output


def test_set_data_packages_501_friendly_message():
    fake = _mock_response(
        501,
        {"error": "requires_postgres_backend", "detail": "needs postgres", "feature": "data_app.data_package_ids"},
    )
    with patch("cli.commands.data_apps.api_patch", return_value=fake):
        result = runner.invoke(app, ["app", "set-data-packages", "linked-x", "pkg_aaa"])
    assert result.exit_code != 0
    output = result.output + str(result.stderr_bytes or b"")
    assert "Postgres app-state backend" in output


def test_set_data_packages_not_found():
    fake = _mock_response(404, {"detail": "data_app_not_found"})
    with patch("cli.commands.data_apps.api_patch", return_value=fake):
        result = runner.invoke(app, ["app", "set-data-packages", "nope", "pkg_aaa"])
    assert result.exit_code != 0
    output = result.output + str(result.stderr_bytes or b"")
    assert "not found" in output.lower()


def test_set_data_packages_clear_sends_empty_list():
    """`--clear` with no positional package args is the CLI's way to reach
    the API's documented `{"data_package_ids": []}` clear-the-declaration
    shape — Typer's variadic Argument otherwise refuses zero args."""
    fake = _mock_response(200, {"slug": "linked-x", "data_package_ids": []})
    with patch("cli.commands.data_apps.api_patch", return_value=fake) as mock_patch:
        result = runner.invoke(app, ["app", "set-data-packages", "linked-x", "--clear"])
    assert result.exit_code == 0, result.output
    mock_patch.assert_called_once_with(
        "/api/data-apps/linked-x",
        json={"data_package_ids": [], "confirm_broad_share": False},
    )


def test_set_data_packages_clear_rejects_package_args():
    with patch("cli.commands.data_apps.api_patch") as mock_patch:
        result = runner.invoke(app, ["app", "set-data-packages", "linked-x", "pkg_aaa", "--clear"])
    assert result.exit_code != 0
    mock_patch.assert_not_called()
    output = result.output + str(result.stderr_bytes or b"")
    assert "--clear" in output


def test_set_data_packages_requires_package_or_clear():
    with patch("cli.commands.data_apps.api_patch") as mock_patch:
        result = runner.invoke(app, ["app", "set-data-packages", "linked-x"])
    assert result.exit_code != 0
    mock_patch.assert_not_called()


# ---------------------------------------------------------------------------
# set-identity (TCRD-291)
# ---------------------------------------------------------------------------


def test_set_identity_calls_patch_and_prints_redeploy():
    fake = _mock_response(
        200,
        {"slug": "kbc-x", "data_identity": "viewer", "redeploy": {"triggered": True, "ok": True}},
    )
    with patch("cli.commands.data_apps.api_patch", return_value=fake) as mock_patch:
        result = runner.invoke(app, ["app", "set-identity", "kbc-x", "viewer"])
    assert result.exit_code == 0, result.output
    assert "Data identity: viewer" in result.stdout
    assert "Redeploy: triggered" in result.stdout
    assert mock_patch.call_args.args[0] == "/api/data-apps/kbc-x"
    assert mock_patch.call_args.kwargs.get("json") == {"data_identity": "viewer", "confirm_broad_share": False}


def test_set_identity_redeploy_failed_prints_detail():
    fake = _mock_response(
        200,
        {
            "slug": "kbc-x",
            "data_identity": "owner",
            "redeploy": {"triggered": True, "ok": False, "detail": "runner_unavailable"},
        },
    )
    with patch("cli.commands.data_apps.api_patch", return_value=fake):
        result = runner.invoke(app, ["app", "set-identity", "kbc-x", "owner"])
    assert result.exit_code == 0, result.output
    assert "Redeploy: triggered, failed" in result.stdout
    assert "runner_unavailable" in result.stdout


def test_set_identity_not_deployed_prints_no_redeploy():
    fake = _mock_response(
        200,
        {"slug": "kbc-x", "data_identity": "viewer", "redeploy": {"triggered": False}},
    )
    with patch("cli.commands.data_apps.api_patch", return_value=fake):
        result = runner.invoke(app, ["app", "set-identity", "kbc-x", "viewer"])
    assert result.exit_code == 0, result.output
    assert "not triggered" in result.stdout.lower()


def test_set_identity_rejects_invalid_value():
    with patch("cli.commands.data_apps.api_patch") as mock_patch:
        result = runner.invoke(app, ["app", "set-identity", "kbc-x", "bogus"])
    assert result.exit_code != 0
    mock_patch.assert_not_called()


def test_set_identity_501_friendly_message():
    fake = _mock_response(
        501,
        {
            "detail": "'data_identity' requires the Postgres app-state backend.",
            "error": "requires_postgres_backend",
            "feature": "data_identity",
        },
    )
    with patch("cli.commands.data_apps.api_patch", return_value=fake):
        result = runner.invoke(app, ["app", "set-identity", "kbc-x", "viewer"])
    assert result.exit_code != 0
    output = result.output + str(result.stderr_bytes or b"")
    assert "Requires the Postgres app-state backend" in output


def test_set_identity_not_found():
    fake = _mock_response(404, {"detail": "data_app_not_found"})
    with patch("cli.commands.data_apps.api_patch", return_value=fake):
        result = runner.invoke(app, ["app", "set-identity", "nope", "viewer"])
    assert result.exit_code != 0
    output = result.output + str(result.stderr_bytes or b"")
    assert "not found" in output.lower()


def test_set_identity_json():
    fake = _mock_response(200, {"slug": "kbc-x", "data_identity": "owner", "redeploy": {"triggered": False}})
    with patch("cli.commands.data_apps.api_patch", return_value=fake):
        result = runner.invoke(app, ["app", "set-identity", "kbc-x", "owner", "--json"])
    assert result.exit_code == 0, result.output
    assert '"data_identity": "owner"' in result.stdout


# ---------------------------------------------------------------------------
# tables (app-owned tables, data-apps write-back path, task C)
# ---------------------------------------------------------------------------


def test_tables_list_human_readable():
    fake = _mock_response(
        200,
        {"tables": [{"table_name": "answers", "row_count": 3, "size_bytes": 512, "part_count": 1}]},
    )
    with patch("cli.commands.data_apps.api_get", return_value=fake) as mock_get:
        result = runner.invoke(app, ["app", "tables", "list", "demo"])
    assert result.exit_code == 0, result.output
    assert "answers" in result.stdout
    mock_get.assert_called_once_with("/api/data-apps/demo/tables")


def test_tables_list_empty_hints_declare():
    fake = _mock_response(200, {"tables": []})
    with patch("cli.commands.data_apps.api_get", return_value=fake):
        result = runner.invoke(app, ["app", "tables", "list", "demo"])
    assert result.exit_code == 0
    assert "agnes app tables declare demo" in result.stdout


def test_tables_list_not_found_hints_forward():
    fake = _mock_response(404, {"detail": "data_app_not_found"})
    with patch("cli.commands.data_apps.api_get", return_value=fake):
        result = runner.invoke(app, ["app", "tables", "list", "ghost"])
    assert result.exit_code != 0
    assert "agnes app list" in result.output


def test_tables_show_human_readable():
    fake = _mock_response(
        200,
        {
            "table_name": "answers",
            "view_name": "app_demo_answers",
            "row_count": 2,
            "size_bytes": 128,
            "part_count": 1,
            "columns": [{"name": "q1", "type": "VARCHAR"}],
        },
    )
    with patch("cli.commands.data_apps.api_get", return_value=fake) as mock_get:
        result = runner.invoke(app, ["app", "tables", "show", "demo", "answers"])
    assert result.exit_code == 0, result.output
    assert "app_demo_answers" in result.stdout
    assert "q1: VARCHAR" in result.stdout
    mock_get.assert_called_once_with("/api/data-apps/demo/tables/answers")


def test_tables_show_table_not_declared_hints_declare():
    fake = _mock_response(404, {"detail": "table_not_declared"})
    with patch("cli.commands.data_apps.api_get", return_value=fake):
        result = runner.invoke(app, ["app", "tables", "show", "demo", "ghost"])
    assert result.exit_code != 0
    assert "agnes app tables declare demo <table>" in result.output


def test_tables_declare_with_column_flags():
    fake = _mock_response(201, {"created": True, "columns_added": ["q1"], "view": "app_demo_answers"})
    with patch("cli.commands.data_apps.api_put", return_value=fake) as mock_put:
        result = runner.invoke(app, ["app", "tables", "declare", "demo", "answers", "--column", "q1:VARCHAR"])
    assert result.exit_code == 0, result.output
    assert "Created answers" in result.stdout
    assert mock_put.call_args.args[0] == "/api/data-apps/demo/tables/answers"
    assert mock_put.call_args.kwargs["json"] == {"columns": [{"name": "q1", "type": "VARCHAR"}]}


def _declare_read_timeout():
    import httpx

    from cli.client import AgnesTransportError

    exc = AgnesTransportError("Server didn't respond within the read timeout (30s).")
    exc.__cause__ = httpx.ReadTimeout("timed out")
    return exc


def test_tables_declare_the_server_accepted_is_not_reported_as_failed_after_a_read_timeout(monkeypatch):
    from src.data_apps import tables

    monkeypatch.setattr(tables, "DECLARE_READ_BACK_EVERY_S", 0.0)
    landed = _mock_response(
        200,
        {"table_name": "answers", "view_name": "app_demo_answers", "columns": [{"name": "q1", "type": "VARCHAR"}]},
    )
    with (
        patch("cli.commands.data_apps.api_put", side_effect=_declare_read_timeout()),
        patch("cli.commands.data_apps.api_get", side_effect=[_mock_response(404, {}), landed]) as mock_get,
    ):
        result = runner.invoke(app, ["app", "tables", "declare", "demo", "answers", "--column", "q1:VARCHAR"])
    assert result.exit_code == 0, result.output
    assert "Declared answers (view=app_demo_answers)" in result.stdout
    assert mock_get.call_args.args[0] == "/api/data-apps/demo/tables/answers"


def test_tables_declare_a_read_back_of_the_old_schema_is_still_a_failure(monkeypatch):
    from src.data_apps import tables

    monkeypatch.setattr(tables, "DECLARE_READ_BACK_S", 0.0)
    stale = _mock_response(200, {"table_name": "answers", "columns": [{"name": "q1", "type": "VARCHAR"}]})
    with (
        patch("cli.commands.data_apps.api_put", side_effect=_declare_read_timeout()),
        patch("cli.commands.data_apps.api_get", return_value=stale),
    ):
        result = runner.invoke(app, ["app", "tables", "declare", "demo", "answers", "--column", "q1:INTEGER"])
    assert result.exit_code != 0


def test_tables_declare_evolve_reports_columns_added():
    fake = _mock_response(200, {"created": False, "columns_added": ["score"], "view": "app_demo_answers"})
    with patch("cli.commands.data_apps.api_put", return_value=fake):
        result = runner.invoke(app, ["app", "tables", "declare", "demo", "answers", "--column", "score:INTEGER"])
    assert result.exit_code == 0, result.output
    assert "Updated answers" in result.stdout
    assert "score" in result.stdout


def test_tables_declare_with_schema_file(tmp_path):
    schema_file = tmp_path / "schema.json"
    schema_file.write_text('{"columns": [{"name": "q1", "type": "VARCHAR"}], "primary_key": ["q1"]}')
    fake = _mock_response(201, {"created": True, "columns_added": ["q1"], "view": "app_demo_answers"})
    with patch("cli.commands.data_apps.api_put", return_value=fake) as mock_put:
        result = runner.invoke(app, ["app", "tables", "declare", "demo", "answers", "--schema-file", str(schema_file)])
    assert result.exit_code == 0, result.output
    assert mock_put.call_args.kwargs["json"]["primary_key"] == ["q1"]


def test_tables_declare_requires_columns_or_schema_file():
    result = runner.invoke(app, ["app", "tables", "declare", "demo", "answers"])
    assert result.exit_code != 0
    assert "--schema-file" in result.output


def test_tables_declare_invalid_column_syntax():
    result = runner.invoke(app, ["app", "tables", "declare", "demo", "answers", "--column", "no-colon-here"])
    assert result.exit_code != 0
    assert "name:TYPE" in result.output


def test_tables_declare_schema_incompatible_prints_conflicts():
    fake = _mock_response(
        409,
        {
            "detail": {
                "error": "schema_incompatible",
                "conflicts": [{"name": "q1", "existing_type": "VARCHAR", "requested_type": "INTEGER"}],
                "removals": [],
            }
        },
    )
    with patch("cli.commands.data_apps.api_put", return_value=fake):
        result = runner.invoke(app, ["app", "tables", "declare", "demo", "answers", "--column", "q1:INTEGER"])
    assert result.exit_code != 0
    assert "conflict: q1 VARCHAR -> INTEGER" in result.output


def test_tables_append_with_row_flags():
    fake = _mock_response(200, {"table": "app_demo_answers", "rows_written": 1, "part": "part1.parquet"})
    with patch("cli.commands.data_apps.api_post", return_value=fake) as mock_post:
        result = runner.invoke(app, ["app", "tables", "append", "demo", "answers", "--row", '{"q1": "hi"}'])
    assert result.exit_code == 0, result.output
    assert "Appended 1 row(s)" in result.stdout
    assert mock_post.call_args.args[0] == "/api/data-apps/demo/tables/answers/rows"
    assert mock_post.call_args.kwargs["json"] == {"rows": [{"q1": "hi"}]}


def test_tables_append_from_stdin_ndjson():
    fake = _mock_response(200, {"table": "app_demo_answers", "rows_written": 2, "part": "part1.parquet"})
    with patch("cli.commands.data_apps.api_post", return_value=fake) as mock_post:
        result = runner.invoke(
            app,
            ["app", "tables", "append", "demo", "answers"],
            input='{"q1": "a"}\n{"q1": "b"}\n',
        )
    assert result.exit_code == 0, result.output
    assert mock_post.call_args.kwargs["json"] == {"rows": [{"q1": "a"}, {"q1": "b"}]}


def test_tables_append_row_cast_failed_reports_column():
    fake = _mock_response(
        422, {"detail": {"error": "row_cast_failed", "row_index": 0, "column": "score", "message": "bad cast"}}
    )
    with patch("cli.commands.data_apps.api_post", return_value=fake):
        result = runner.invoke(app, ["app", "tables", "append", "demo", "answers", "--row", '{"score": "x"}'])
    assert result.exit_code != 0
    assert "row 0, column score" in result.output


def test_tables_append_no_input_source_fails():
    result = runner.invoke(app, ["app", "tables", "append", "demo", "answers"])
    assert result.exit_code != 0
    assert "--rows-file" in result.output


POLISH = "Zażółć gęślą jaźń, Łódź"


@pytest.fixture
def cp1252_locale(monkeypatch):
    real = io.text_encoding
    monkeypatch.setattr(io, "text_encoding", lambda enc, stacklevel=2: "cp1252" if enc is None else real(enc))


@pytest.mark.parametrize(
    ("flag", "command", "content", "sent"),
    [
        ("--rows-file", "append", [{"q1": POLISH}], lambda call: call.kwargs["json"]["rows"][0]["q1"]),
        (
            "--schema-file",
            "declare",
            {"columns": [{"name": "q1", "type": "VARCHAR"}], "description": POLISH},
            lambda call: call.kwargs["json"]["description"],
        ),
    ],
)
def test_tables_input_file_is_utf8_whatever_the_locale(tmp_path, cp1252_locale, flag, command, content, sent):
    path = tmp_path / "input.json"
    path.write_bytes(json.dumps(content, ensure_ascii=False).encode("utf-8"))
    fake = _mock_response(200, {"rows_written": 1})
    with (
        patch("cli.commands.data_apps.api_post", return_value=fake) as post,
        patch("cli.commands.data_apps.api_put", return_value=fake) as put,
    ):
        result = runner.invoke(app, ["app", "tables", command, "demo", "answers", flag, str(path)])
    assert result.exit_code == 0, result.output
    assert sent((post if command == "append" else put).call_args) == POLISH


@pytest.mark.parametrize("encoding", ["utf-8-sig", "utf-16"])
def test_tables_append_rows_file_with_a_bom_parses(tmp_path, encoding):
    path = tmp_path / "rows.json"
    path.write_bytes(json.dumps([{"q1": POLISH}], ensure_ascii=False).encode(encoding))
    fake = _mock_response(200, {"rows_written": 1})
    with patch("cli.commands.data_apps.api_post", return_value=fake) as post:
        result = runner.invoke(app, ["app", "tables", "append", "demo", "answers", "--rows-file", str(path)])
    assert result.exit_code == 0, result.output
    assert post.call_args.kwargs["json"] == {"rows": [{"q1": POLISH}]}


@pytest.mark.parametrize("source", ["file", "stdin"])
def test_tables_append_input_that_is_not_utf8_is_refused_in_one_line(tmp_path, source):
    raw = '{"q1": "café"}'.encode("cp1252")
    path = tmp_path / "rows.json"
    path.write_bytes(b"[" + raw + b"]")
    args = ["--rows-file", str(path)] if source == "file" else []
    with patch("cli.commands.data_apps.api_post") as post:
        result = runner.invoke(app, ["app", "tables", "append", "demo", "answers", *args], input=raw + b"\n")
    name = path if source == "file" else "stdin"
    assert (result.exit_code, result.stderr) == (
        1,
        f"Error: {name} is not UTF-8 text (byte 0xe9); save it as UTF-8 and try again\n",
    )
    post.assert_not_called()


def test_tables_delete_with_yes():
    fake = _mock_response(204, {})
    with patch("cli.commands.data_apps.api_delete", return_value=fake) as mock_delete:
        result = runner.invoke(app, ["app", "tables", "delete", "demo", "answers", "--yes"])
    assert result.exit_code == 0, result.output
    assert "Deleted answers" in result.stdout
    mock_delete.assert_called_once_with("/api/data-apps/demo/tables/answers")


def test_tables_delete_service_token_refused():
    fake = _mock_response(403, {"detail": "service_token_cannot_delete"})
    with patch("cli.commands.data_apps.api_delete", return_value=fake):
        result = runner.invoke(app, ["app", "tables", "delete", "demo", "answers", "--yes"])
    assert result.exit_code != 0
    assert "owner/Admin credential" in result.output


def test_tables_delete_without_yes_prompts():
    with patch("cli.commands.data_apps.api_delete") as mock_delete:
        result = runner.invoke(app, ["app", "tables", "delete", "demo", "answers"], input="n\n")
    assert result.exit_code != 0
    mock_delete.assert_not_called()


def test_share_broad_share_with_row_policy_packages_prints_the_server_hint():
    groups = _mock_response(200, _SHARE_GROUPS)
    put_resp = _mock_response(
        409,
        {
            "detail": {
                "error": "broad_share_needs_confirmation",
                "data_package_ids": ["pkg_sales", "pkg_kpi"],
                "rls_package_ids": ["pkg_sales"],
                "hint": (
                    "This app is shared broadly while still in 'owner' data identity. "
                    "Row-level access policies apply to: pkg_sales. "
                    "Resend with confirm_broad_share=true to share anyway."
                ),
            }
        },
    )
    with (
        patch("cli.commands.data_apps.api_get", return_value=groups),
        patch("cli.commands.data_apps.api_put", return_value=put_resp),
    ):
        result = runner.invoke(app, ["app", "share", "kbc-x", "--group", "analysts"])
    assert result.exit_code != 0
    output = result.output + str(result.stderr_bytes or b"")
    assert "pkg_sales" in output
    assert "--confirm-broad-share" in output
    assert "confirm_broad_share=true" not in output


def test_show_prefers_the_friendly_state_label():
    fake = _mock_response(
        200,
        {"slug": "sapp", "name": "S", "state": "created", "state_label": "not deployed", "url": "/apps/sapp/"},
    )
    with patch("cli.commands.data_apps.api_get", return_value=fake):
        result = runner.invoke(app, ["app", "show", "sapp"])
    assert result.exit_code == 0
    assert "not deployed" in result.stdout


def test_list_shows_not_deployed_for_a_never_deployed_app():
    fake = _mock_response(
        200,
        [{"slug": "sapp", "name": "S", "state": "created", "state_label": "not deployed", "url": "/apps/sapp/"}],
    )
    with patch("cli.commands.data_apps.api_get", return_value=fake):
        result = runner.invoke(app, ["app", "list"])
    assert result.exit_code == 0
    assert "not deployed" in result.stdout
    assert "created" not in result.stdout


def test_code_show_prints_text_and_source():
    fake = _mock_response(
        200,
        {"path": "public/app.js", "sha": "a" * 40, "size": 2, "binary": False, "too_large": False, "text": "hi"},
    )
    with patch("cli.commands.data_apps.api_get", return_value=fake) as mock_get:
        result = runner.invoke(app, ["app", "code", "show", "wac", "public/app.js"])
    assert result.exit_code == 0, result.output
    assert mock_get.call_args.args[0] == "/api/data-apps/wac/code/file"
    assert mock_get.call_args.kwargs["params"] == {"path": "public/app.js"}
    assert result.stdout.rstrip().endswith("source: server")


def test_code_put_skips_node_modules_and_env(tmp_path):
    root = tmp_path / "site"
    (root / "node_modules" / "x").mkdir(parents=True)
    (root / "node_modules" / "x" / "i.js").write_text("n")
    (root / ".git").mkdir()
    (root / ".git" / "HEAD").write_text("g")
    (root / "src").mkdir()
    (root / "src" / "app.js").write_text("a")
    (root / ".env").write_text("S=1")
    (root / ".env.local").write_text("S=2")
    (root / ".DS_Store").write_text("d")
    (root / "index.html").write_text("<p>")
    tree = _mock_response(200, {"sha": "a" * 40})
    saved = _mock_response(200, {"sha": "b" * 40, "reload": "restart"})
    with (
        patch("cli.commands.data_apps.api_get", return_value=tree),
        patch("cli.commands.data_apps.api_post", return_value=saved) as mock_post,
    ):
        result = runner.invoke(app, ["app", "code", "put", "d--zs", str(root), "--to", "web", "-m", "Add site"])
    assert result.exit_code == 0, result.output
    args, kwargs = mock_post.call_args
    assert args[0] == "/api/data-apps/d--zs/code/commit"
    manifest = json.loads(kwargs["data"]["manifest"])
    assert manifest["base"] == "a" * 40 and manifest["message"] == "Add site"
    assert sorted(op["path"] for op in manifest["ops"]) == ["web/index.html", "web/src/app.js"]
    assert set(kwargs["files"]) == {op["part"] for op in manifest["ops"]}


def test_code_update_sends_takes_and_prints_conflicts():
    tree = _mock_response(200, {"sha": "a" * 40})
    conflict = _mock_response(
        409, {"detail": "update_conflicts", "conflicts": [{"path": "a.txt", "kind": "content"}], "merged": []}
    )
    with (
        patch("cli.commands.data_apps.api_get", return_value=tree),
        patch("cli.commands.data_apps.api_post", return_value=conflict) as mock_post,
    ):
        result = runner.invoke(app, ["app", "code", "update", "d--zs", "--take", "live:b.txt"])
    assert result.exit_code == 1
    assert "a.txt (content)" in result.output
    args, kwargs = mock_post.call_args
    assert args[0] == "/api/data-apps/d--zs/code/update"
    assert kwargs["json"] == {"base": "a" * 40, "main": "a" * 40, "resolutions": {"b.txt": {"take": "live"}}}


def test_secrets_copy_from_live_sends_null_lists_by_default():
    fake = _mock_response(
        200, {"copied_variables": ["A"], "copied_secrets": ["B"], "skipped": [], "redeploy_required": False}
    )
    with patch("cli.commands.data_apps.api_post", return_value=fake) as mock_post:
        result = runner.invoke(app, ["app", "secrets", "copy-from-live", "wac--zs"])
    assert result.exit_code == 0
    assert mock_post.call_args.args[0] == "/api/data-apps/wac--zs/secrets/copy-from-live"
    assert mock_post.call_args.kwargs["json"] == {"variables": None, "secrets": None}
    assert "Copied 1 variables and 1 secrets" in result.stdout


def test_secrets_copy_from_live_sorts_named_values_into_variables_and_secrets():
    draft = _mock_response(200, {"slug": "wac--zs", "parent_slug": "wac"})
    live = _mock_response(200, {"slug": "wac", "env": json.dumps({"REGION": "eu"})})
    live_secrets = _mock_response(200, {"secrets": [{"name": "API_KEY", "updated_at": None}]})
    posted = _mock_response(
        200, {"copied_variables": ["REGION"], "copied_secrets": ["API_KEY"], "skipped": [], "redeploy_required": False}
    )
    with (
        patch("cli.commands.data_apps.api_get", side_effect=[draft, live, live_secrets]),
        patch("cli.commands.data_apps.api_post", return_value=posted) as mock_post,
    ):
        result = runner.invoke(
            app, ["app", "secrets", "copy-from-live", "wac--zs", "--name", "REGION", "--name", "API_KEY", "--json"]
        )
    assert result.exit_code == 0
    assert mock_post.call_args.kwargs["json"] == {"variables": ["REGION"], "secrets": ["API_KEY"]}
    assert json.loads(result.stdout)["copied_secrets"] == ["API_KEY"]
