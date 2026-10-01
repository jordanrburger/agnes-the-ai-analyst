from __future__ import annotations

import pytest

from src.artifacts.store import ArtifactsStoreUnavailable
from src.artifacts.store_probe import is_store_failure
from tests.artifacts import reader_fixtures as _fx

artifact = _fx.artifact
artifacts_on = _fx.artifacts_on
reader_state = _fx.reader_state
reader_client = _fx.reader_client

SHARE = "sharE1"
DOCUMENT_PATHS = [f"/p/{SHARE}", f"/p/{SHARE}/raw", f"/p/{SHARE}/v/1", f"/p/{SHARE}/review/frame"]
SECRET_TEXT = "AKIASECRETPROVIDERTEXT bucket=internal-bucket"


class EndpointConnectionError(Exception):
    pass


EndpointConnectionError.__module__ = "botocore.exceptions"


class ServiceUnavailable(Exception):
    pass


ServiceUnavailable.__module__ = "google.api_core.exceptions"


def _failing(exc: BaseException):
    def _read(artifact_id, number=None):
        def _gen():
            raise exc
            yield b""

        return _gen()

    return _read


@pytest.fixture
def reads(reader_state, monkeypatch):
    calls: list[dict] = []
    monkeypatch.setattr(reader_state["service"], "record_read", lambda **kw: calls.append(kw) or True, raising=False)
    return calls


@pytest.mark.parametrize(
    "exc",
    [
        ArtifactsStoreUnavailable(SECRET_TEXT),
        EndpointConnectionError(SECRET_TEXT),
        ServiceUnavailable(SECRET_TEXT),
        PermissionError(SECRET_TEXT),
        ConnectionRefusedError(SECRET_TEXT),
    ],
    ids=["unavailable", "botocore", "google", "local-permission", "connection"],
)
@pytest.mark.parametrize("path", DOCUMENT_PATHS)
def test_a_store_failure_is_a_typed_503_without_provider_text(
    reader_client, reader_state, reads, monkeypatch, exc, path
):
    monkeypatch.setattr(reader_state["service"], "read_html", _failing(exc))
    response = reader_client.get(path, headers={"accept": "application/json"})
    assert response.status_code == 503, response.text
    assert response.json()["error"] == "artifacts_store_unavailable"
    assert "AKIA" not in response.text and "internal-bucket" not in response.text
    assert reads == []


def test_a_store_failure_on_a_browser_get_renders_the_error_page(reader_client, reader_state, monkeypatch):
    monkeypatch.setattr(reader_state["service"], "read_html", _failing(ArtifactsStoreUnavailable(SECRET_TEXT)))
    response = reader_client.get(f"/p/{SHARE}", headers={"accept": "text/html"})
    assert response.status_code == 503
    assert "text/html" in response.headers["content-type"]
    assert "AKIA" not in response.text


def test_a_missing_object_is_still_a_404(reader_client, reader_state, monkeypatch):
    monkeypatch.setattr(reader_state["service"], "read_html", _failing(KeyError("artifacts/x/v1/index.html")))
    response = reader_client.get(f"/p/{SHARE}", headers={"accept": "application/json"})
    assert response.status_code == 404


def test_a_store_failure_on_the_source_route_is_a_typed_503(reader_client, reader_state, monkeypatch):
    def _boom(*_a, **_k):
        raise EndpointConnectionError(SECRET_TEXT)

    monkeypatch.setattr(reader_state["service"], "read_source", _boom, raising=False)
    response = reader_client.get(f"/p/{SHARE}/source", headers={"accept": "application/json"})
    assert response.status_code == 503, response.text
    assert response.json()["error"] == "artifacts_store_unavailable"


@pytest.mark.parametrize(
    ("exc", "expected"),
    [
        (ArtifactsStoreUnavailable("x"), True),
        (EndpointConnectionError("x"), True),
        (ServiceUnavailable("x"), True),
        (OSError("x"), True),
        (KeyError("x"), False),
        (ValueError("x"), False),
        (RuntimeError("x"), False),
    ],
)
def test_is_store_failure(exc, expected):
    assert is_store_failure(exc) is expected
