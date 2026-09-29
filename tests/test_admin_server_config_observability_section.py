"""``observability.otlp.endpoint`` in /admin/server-config: the OTLP trace
collector, editable at runtime; the rest of ``observability`` is not.

  - The section renders one known field and a save reaches
    ``src.observability.otel`` on the next call (``sections_effect: live``).
  - ``content_export`` (a recorded decision) and every other key are refused.
  - An endpoint that is not an http(s) URL with a host is refused; empty clears.
  - The endpoint is a lockable credential endpoint: the vault headers are sent
    there, so ``AGNES_CONFIG_ENDPOINT_LOCKS`` can pin it.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest
import yaml

from src.observability import otel


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    monkeypatch.delenv("AGNES_CONFIG_ENDPOINT_LOCKS", raising=False)
    monkeypatch.delenv("OTEL_EXPORTER_OTLP_ENDPOINT", raising=False)


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _post(seeded_app, observability: dict):
    return seeded_app["client"].post(
        "/api/admin/server-config",
        json={"sections": {"observability": observability}},
        headers=_auth(seeded_app["admin_token"]),
    )


def _get(seeded_app) -> dict:
    r = seeded_app["client"].get("/api/admin/server-config", headers=_auth(seeded_app["admin_token"]))
    assert r.status_code == 200, r.text
    return r.json()


def _overlay() -> dict:
    path = Path(os.environ["DATA_DIR"]) / "state" / "instance.yaml"
    return yaml.safe_load(path.read_text()) if path.exists() else {}


def test_the_section_renders_the_endpoint_only(seeded_app):
    body = _get(seeded_app)
    assert "observability" in body["editable_sections"]
    otlp = body["known_fields"]["observability"]["otlp"]
    assert set(otlp["fields"]) == {"endpoint"}


def test_a_save_turns_export_on_without_a_restart(seeded_app):
    assert otel.collector() is None
    r = _post(seeded_app, {"otlp": {"endpoint": "https://collector.example.com/base"}})
    assert r.status_code == 200, r.text
    assert r.json()["sections_effect"]["observability"] == "live"
    assert otel.configured_endpoint() == "https://collector.example.com/base"
    assert _overlay()["observability"]["otlp"]["endpoint"] == "https://collector.example.com/base"

    assert _post(seeded_app, {"otlp": {"endpoint": ""}}).status_code == 200
    assert otel.collector() is None


@pytest.mark.parametrize(
    "patch",
    [
        {"content_export": {"mode": "full"}},
        {"conversation_export": {"endpoint": "https://sink.example.com"}},
        {"otlp": {"headers": "Authorization=x"}},
        {"otlp": "https://collector.example.com"},
    ],
)
def test_everything_but_the_endpoint_is_refused(seeded_app, patch):
    r = _post(seeded_app, patch)
    assert r.status_code == 422, r.text
    assert "observability" not in _overlay()


@pytest.mark.parametrize(
    "endpoint",
    [
        "collector.example.com",
        "ftp://collector.example.com",
        "https://",
        42,
        "http://collector.example.com",
        "https://user:pass@collector.example.com",
        "https://collector.example.com/base?key=v",
        "https://collector.example.com/base#frag",
        "https://collector.example.com/base?",
        "https://collector.example.com/base#",
        "http://[invalid",
        "https://collector.example.com:99999",
    ],
)
def test_an_endpoint_that_is_not_an_http_url_is_refused(seeded_app, endpoint):
    r = _post(seeded_app, {"otlp": {"endpoint": endpoint}})
    assert r.status_code == 422, r.text


def test_the_endpoint_is_a_lockable_credential_endpoint(seeded_app, monkeypatch):
    assert _post(seeded_app, {"otlp": {"endpoint": "https://admin.example.com"}}).status_code == 200
    monkeypatch.setenv("AGNES_CONFIG_ENDPOINT_LOCKS", "observability.otlp.endpoint=https://pinned.example.com")
    from app.instance_config import reset_cache

    reset_cache()
    assert otel.configured_endpoint() == "https://pinned.example.com"
    field = _get(seeded_app)["known_fields"]["observability"]["otlp"]["fields"]["endpoint"]
    assert field["env_locked"] is True
    assert field["env_var"] == "AGNES_CONFIG_ENDPOINT_LOCKS"
    r = _post(seeded_app, {"otlp": {"endpoint": "https://elsewhere.example.com"}})
    assert r.status_code == 409
    assert r.json()["detail"]["error"] == "field_locked_by_deployment"


def test_the_endpoint_survives_a_config_export_and_apply(seeded_app, monkeypatch):
    """`agnes admin config export` reads the overlay projection and `apply`
    posts it back; a migrated instance must arrive with its collector."""
    endpoint = "https://stream-in.collector.example.com/otlp/1234/instance-agent-otel-traces"
    assert _post(seeded_app, {"otlp": {"endpoint": endpoint}}).status_code == 200
    r = seeded_app["client"].get("/api/admin/server-config/overlay", headers=_auth(seeded_app["admin_token"]))
    assert r.status_code == 200, r.text
    exported = r.json()
    assert exported["sections"]["observability"] == {"otlp": {"endpoint": endpoint}}
    assert not [k for k in exported["omitted_keys"] if k.startswith("observability")]

    assert _post(seeded_app, {"otlp": {"endpoint": ""}}).status_code == 200
    applied = _post(seeded_app, exported["sections"]["observability"])
    assert applied.status_code == 200, applied.text
    assert otel.configured_endpoint() == endpoint


def test_the_export_never_carries_content_export(seeded_app):
    overlay = Path(os.environ["DATA_DIR"]) / "state" / "instance.yaml"
    overlay.parent.mkdir(parents=True, exist_ok=True)
    overlay.write_text(
        "observability:\n  content_export:\n    mode: full\n  otlp:\n    endpoint: https://collector.example.com\n"
    )
    from app.instance_config import reset_cache

    reset_cache()
    r = seeded_app["client"].get("/api/admin/server-config/overlay", headers=_auth(seeded_app["admin_token"]))
    assert r.json()["sections"]["observability"] == {"otlp": {"endpoint": "https://collector.example.com"}}
