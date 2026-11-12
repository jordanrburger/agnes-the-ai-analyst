from __future__ import annotations

from unittest.mock import patch

import pytest

from cli.mcp import server
from cli.v2_client import V2ClientError

SHA = "abcdef0123456789abcdef0123456789abcdef01"


def test_list_passes_the_limit():
    with patch.object(server, "api_get_json", return_value={"deployments": [], "count": 0}) as get:
        server.data_app_deployments_list("demo", limit=5)
    get.assert_called_once_with("/api/data-apps/demo/deployments", limit=5)


def test_get_reads_one_deployment():
    with patch.object(server, "api_get_json", return_value={"id": "d1", "log_tail": "x"}) as get:
        assert server.data_app_deployment_get("demo", "d1")["log_tail"] == "x"
    get.assert_called_once_with("/api/data-apps/demo/deployments/d1")


def test_rollback_posts_when_the_confirmation_matches():
    with (
        patch.object(server, "api_get_json", return_value={"sha": SHA}),
        patch.object(server, "api_post_json", return_value={"state": "running", "deployed_sha": SHA}) as post,
    ):
        result = server.data_app_deployment_rollback("demo", "d1", SHA[:8])
    assert result["deployed_sha"] == SHA
    post.assert_called_once_with("/api/data-apps/demo/deployments/d1/rollback", {})


@pytest.mark.parametrize("confirm", ["", "abc", "0123456", "ffffffff"])
def test_rollback_refuses_a_wrong_or_short_confirmation(confirm):
    with (
        patch.object(server, "api_get_json", return_value={"sha": SHA}),
        patch.object(server, "api_post_json") as post,
        pytest.raises(ValueError, match="confirm_sha"),
    ):
        server.data_app_deployment_rollback("demo", "d1", confirm)
    post.assert_not_called()


def test_rollback_surfaces_a_server_refusal():
    exc = V2ClientError(status_code=409, body={"detail": "rollback_sha_unavailable"})
    with (
        patch.object(server, "api_get_json", return_value={"sha": SHA}),
        patch.object(server, "api_post_json", side_effect=exc),
        pytest.raises(ValueError, match="rollback_sha_unavailable"),
    ):
        server.data_app_deployment_rollback("demo", "d1", SHA[:8])
