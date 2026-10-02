from __future__ import annotations

import base64
import json

import httpx
import pytest

from tests.remote._client import brief, error_code


def _b64(obj: dict) -> str:
    return base64.urlsafe_b64encode(json.dumps(obj).encode()).decode().rstrip("=")


FAKE_JWT = f"{_b64({'alg': 'HS256', 'typ': 'JWT'})}.{_b64({'sub': 'u-1', 'typ': 'pat'})}.c2lnbmF0dXJlLW5vdC1yZWFs"


def _response(detail: object, status: int = 401) -> httpx.Response:
    return httpx.Response(
        status, json={"detail": detail}, request=httpx.Request("GET", "https://instance.example.com/api/me")
    )


@pytest.mark.parametrize(
    "detail",
    [
        f"invalid token {FAKE_JWT}",
        {"code": f"token {FAKE_JWT} expired"},
        {"reason": f"Bearer {FAKE_JWT}"},
    ],
)
def test_a_credential_echoed_in_the_error_detail_is_redacted(detail: object) -> None:
    response = _response(detail)
    assert FAKE_JWT not in (error_code(response) or "")
    assert FAKE_JWT not in brief(response)
    assert "[redacted:" in brief(response)


def test_a_credential_cut_by_the_length_limit_is_still_redacted() -> None:
    detail = "x" * 150 + f" {FAKE_JWT}"
    code = error_code(_response(detail)) or ""
    assert FAKE_JWT[:8] not in code
    assert len(code) <= 160


def test_an_ordinary_error_code_is_kept() -> None:
    assert error_code(_response({"code": "artifacts_disabled"}, status=404)) == "artifacts_disabled"
    assert "detail='artifacts_disabled'" in brief(_response({"code": "artifacts_disabled"}, status=404))
