import pytest

from app.api import health
from app.instance_config import ArtifactsStoreCredentials
from src.artifacts import store_probe
from src.artifacts.store_probe import cached_probe_store, probe_store, reset_probe_cache
from tests.artifacts.fakes import FakeObjectStore

CFG = {
    "backend": "s3",
    "bucket": "pubs",
    "endpoint_url": "https://s3.example.com",
    "prefix": "agnes/artifacts",
    "region": None,
}
VAULT = ArtifactsStoreCredentials("vault", "AKIASECRETKEY", "topsecretvalue")


@pytest.fixture(autouse=True)
def _reset(monkeypatch):
    monkeypatch.setattr("app.instance_config.artifacts_object_store_config", lambda: dict(CFG))
    monkeypatch.setattr("app.instance_config.artifacts_object_store_credentials", lambda: VAULT)
    reset_probe_cache()
    yield
    reset_probe_cache()


def test_ok_store():
    result = probe_store(lambda settings, creds: FakeObjectStore())
    assert result["ok"] is True
    assert result["error"] is None
    assert result["bucket"] == "pubs"
    assert result["endpoint"] == "https://s3.example.com"
    assert result["credential_source"] == "vault"
    assert result["backend"] == "s3"
    assert isinstance(result["latency_ms"], int)


def test_missing_credentials(monkeypatch):
    class NoCredentials(Exception):
        pass

    def opener(settings, creds):
        raise NoCredentials("Unable to locate credentials")

    monkeypatch.setattr(
        "app.instance_config.artifacts_object_store_credentials",
        lambda: ArtifactsStoreCredentials("default_chain"),
    )
    result = probe_store(opener)
    assert result["ok"] is False
    assert result["credential_source"] == "default_chain"
    assert "Unable to locate credentials" in result["error"]


def test_unreachable_endpoint_never_raises_and_never_leaks_secrets():
    class Unreachable(FakeObjectStore):
        def list_keys(self, prefix):
            raise ConnectionError("Could not connect to the endpoint URL")

    result = probe_store(lambda settings, creds: Unreachable())
    assert result["ok"] is False
    assert "Could not connect" in result["error"]
    assert "topsecretvalue" not in repr(result) and "AKIASECRETKEY" not in repr(result)


def test_unconfigured_bucket(monkeypatch):
    monkeypatch.setattr("app.instance_config.artifacts_object_store_config", lambda: None)
    result = probe_store()
    assert result["ok"] is False
    assert result["credential_source"] == "none"


def test_partial_vault_pair_is_reported_without_building(monkeypatch):
    built = []
    monkeypatch.setattr(
        "app.instance_config.artifacts_object_store_credentials", lambda: ArtifactsStoreCredentials("invalid")
    )
    result = probe_store(lambda settings, creds: built.append(1) or FakeObjectStore())
    assert result["ok"] is False
    assert result["credential_source"] == "invalid"
    assert built == []


def test_cache_reuses_result_then_expires(monkeypatch):
    calls = []

    def fake_probe():
        calls.append(1)
        return {"ok": True}

    monkeypatch.setattr(store_probe, "probe_store", fake_probe)
    cached_probe_store()
    cached_probe_store()
    assert len(calls) == 1
    monkeypatch.setattr(store_probe, "PROBE_CACHE_TTL_S", 0.0)
    cached_probe_store()
    assert len(calls) == 2


def test_health_section_absent_when_disabled(monkeypatch):
    monkeypatch.setattr("app.instance_config.artifacts_config", lambda: {"enabled": False})
    assert health._check_artifacts_store() is None


def test_health_section_warns_when_probe_fails(monkeypatch):
    monkeypatch.setattr("app.instance_config.artifacts_config", lambda: {"enabled": True})
    monkeypatch.setattr(store_probe, "probe_store", lambda: {"ok": False, "error": "boom"})
    check = health._check_artifacts_store()
    assert check["status"] == "warning"
    monkeypatch.setattr(store_probe, "probe_store", lambda: {"ok": True, "error": None})
    reset_probe_cache()
    assert health._check_artifacts_store()["status"] == "ok"
