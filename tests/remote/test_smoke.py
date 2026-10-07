from __future__ import annotations

import pytest

from tests.remote._client import brief, json_or_none

pytestmark = pytest.mark.remote


def test_health_is_ok(anonymous):
    response = anonymous.get("/api/health")
    assert response.status_code == 200, f"SMOKE: /api/health must answer 200 anonymously; {brief(response)}"
    status = (json_or_none(response) or {}).get("status")
    assert status == "ok", f"SMOKE: /api/health status must be ok, got status={status!r}"


def test_version_matches_expected(anonymous, remote_config):
    response = anonymous.get("/api/version")
    assert response.status_code == 200, f"SMOKE: /api/version must answer 200; {brief(response)}"
    version = str((json_or_none(response) or {}).get("version") or "")
    assert version, "SMOKE: /api/version must report a non-empty version"
    if remote_config.expected_version:
        assert version.startswith(remote_config.expected_version), (
            f"SMOKE: deployed version {version!r} must start with AGNES_RC_EXPECTED_VERSION "
            f"{remote_config.expected_version!r} (the suite is testing the wrong build otherwise)"
        )


def test_admin_token_is_admin(admin):
    response = admin.get("/api/me")
    assert response.status_code == 200, f"SMOKE: admin PAT must authenticate on /api/me; {brief(response)}"
    assert (json_or_none(response) or {}).get("is_admin") is True, "SMOKE: AGNES_RC_TOKEN must belong to an admin"


def test_anonymous_api_me_is_unauthorized(anonymous):
    response = anonymous.get("/api/me")
    assert response.status_code == 401, f"SMOKE: anonymous /api/me must be 401; {brief(response)}"


def test_openapi_requires_authentication(anonymous):
    response = anonymous.get("/openapi.json")
    assert response.status_code == 401, f"SMOKE: anonymous /openapi.json must be 401; {brief(response)}"
