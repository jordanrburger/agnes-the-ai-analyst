import threading
import time
from datetime import UTC, datetime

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
    assert result["error_class"] is None
    checked = datetime.fromisoformat(result["checked_at"])
    assert checked.tzinfo is not None and abs((datetime.now(UTC) - checked).total_seconds()) < 60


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
    assert result["error"] == "auth"
    assert result["error_class"] == "NoCredentials"
    assert "Unable to locate" not in repr(result)


def test_unreachable_endpoint_never_raises_and_never_leaks_secrets():
    class Unreachable(FakeObjectStore):
        def list_keys(self, prefix):
            raise ConnectionError("Could not connect to the endpoint URL")

    result = probe_store(lambda settings, creds: Unreachable())
    assert result["ok"] is False
    assert result["error"] == "unreachable"
    assert result["error_class"] == "ConnectionError"
    assert "Could not connect" not in repr(result)
    assert "topsecretvalue" not in repr(result) and "AKIASECRETKEY" not in repr(result)


def test_unconfigured_bucket(monkeypatch):
    monkeypatch.setattr("app.instance_config.artifacts_object_store_config", lambda: None)
    result = probe_store()
    assert result["ok"] is False
    assert result["credential_source"] == "not_configured"
    assert result["error"] == "misconfigured"
    assert result["error_class"] == "ArtifactsStoreUnavailable"


def test_unknown_backend_is_not_configured(monkeypatch):
    monkeypatch.setattr("app.instance_config.artifacts_object_store_config", lambda: {**CFG, "backend": "azure"})
    result = probe_store()
    assert result["credential_source"] == "not_configured"
    assert result["error"] == "misconfigured"


def test_a_store_that_cannot_be_built_still_reports_its_configured_backend(monkeypatch):
    monkeypatch.setattr("app.instance_config.artifacts_object_store_config", lambda: None)
    monkeypatch.setattr("app.instance_config.artifacts_object_store_backend", lambda: "gcs")
    result = probe_store()
    assert result["ok"] is False
    assert result["error"] == "misconfigured"
    assert result["backend"] == "gcs"
    assert result["endpoint"] is None and result["bucket"] is None


def test_a_backend_change_on_an_unbuildable_store_is_not_served_from_the_cache(monkeypatch):
    configured = {"backend": "s3"}
    monkeypatch.setattr("app.instance_config.artifacts_object_store_config", lambda: None)
    monkeypatch.setattr("app.instance_config.artifacts_object_store_backend", lambda: configured["backend"])

    assert cached_probe_store()["backend"] == "s3"
    configured["backend"] = "gcs"
    assert cached_probe_store()["backend"] == "gcs"


def test_partial_vault_pair_is_reported_without_building(monkeypatch):
    built = []
    monkeypatch.setattr(
        "app.instance_config.artifacts_object_store_credentials", lambda: ArtifactsStoreCredentials("invalid")
    )
    result = probe_store(lambda settings, creds: built.append(1) or FakeObjectStore())
    assert result["ok"] is False
    assert result["credential_source"] == "invalid"
    assert result["error"] == "misconfigured"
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


class _ClientError(Exception):
    def __init__(self, code, status, message):
        super().__init__(message)
        self.response = {"Error": {"Code": code, "Message": message}, "ResponseMetadata": {"HTTPStatusCode": status}}


class ConnectTimeoutError(Exception):
    pass


class EndpointConnectionError(Exception):
    pass


class DefaultCredentialsError(Exception):
    pass


class NotFound(Exception):
    code = 404


@pytest.mark.parametrize(
    ("exc", "code"),
    [
        (_ClientError("AccessDenied", 403, "denied for arn:aws:iam::123:user/x"), "auth"),
        (_ClientError("InvalidAccessKeyId", 403, "key AKIA0000 does not exist"), "auth"),
        (_ClientError("NoSuchBucket", 404, "bucket pubs missing"), "not_found"),
        (_ClientError("Weird", 500, "internal"), "unknown"),
        (NotFound("gs://pubs not found"), "not_found"),
        (DefaultCredentialsError("no ADC at /home/agnes"), "auth"),
        (ConnectTimeoutError("connect timed out to 10.0.0.5"), "timeout"),
        (TimeoutError("read timed out"), "timeout"),
        (EndpointConnectionError("Could not connect to http://seaweedfs:8333"), "unreachable"),
        (PermissionError("/srv/store denied"), "auth"),
        (FileNotFoundError("/srv/store missing"), "not_found"),
        (ValueError("bad endpoint"), "misconfigured"),
        (RuntimeError("something"), "unknown"),
    ],
)
def test_errors_map_to_a_closed_set_without_provider_text(exc, code):
    class Failing(FakeObjectStore):
        def list_keys(self, prefix):
            raise exc

    result = probe_store(lambda settings, creds: Failing())
    assert result["error"] == code
    assert result["error"] in store_probe.ERROR_CODES
    assert result["error_class"] == type(exc).__name__
    assert str(exc) not in repr(result)


@pytest.mark.parametrize(
    ("endpoint", "expected"),
    [
        ("https://user:pass@s3.example.com:9000/x", "https://s3.example.com:9000/x"),
        ("http://token@seaweedfs:8333", "http://seaweedfs:8333"),
        ("https://s3.example.com", "https://s3.example.com"),
        (None, None),
    ],
)
def test_endpoint_userinfo_is_stripped(monkeypatch, endpoint, expected):
    monkeypatch.setattr("app.instance_config.artifacts_object_store_config", lambda: {**CFG, "endpoint_url": endpoint})
    result = probe_store(lambda settings, creds: FakeObjectStore())
    assert result["endpoint"] == expected
    assert "pass" not in repr(result) and "token@" not in repr(result)


def test_concurrent_callers_share_one_in_flight_probe(monkeypatch):
    calls = []
    release = threading.Event()

    def slow_probe():
        calls.append(1)
        release.wait(5)
        return {"ok": True, "error": None}

    monkeypatch.setattr(store_probe, "probe_store", slow_probe)
    results = []
    threads = [threading.Thread(target=lambda: results.append(cached_probe_store())) for _ in range(5)]
    for thread in threads:
        thread.start()
    time.sleep(0.2)
    release.set()
    for thread in threads:
        thread.join(10)

    assert len(calls) == 1
    assert len(results) == 5 and all(r["ok"] for r in results)


def test_a_failed_in_flight_probe_does_not_wedge_later_callers(monkeypatch):
    def boom():
        raise RuntimeError("probe crashed")

    monkeypatch.setattr(store_probe, "probe_store", boom)
    with pytest.raises(RuntimeError):
        cached_probe_store()
    monkeypatch.setattr(store_probe, "probe_store", lambda: {"ok": True, "error": None})
    assert cached_probe_store()["ok"] is True


@pytest.mark.parametrize("configured", [True, False])
def test_probe_result_fits_the_usage_response_model(monkeypatch, configured):
    from app.api.artifacts_models import ArtifactStoreStatus

    if not configured:
        monkeypatch.setattr("app.instance_config.artifacts_object_store_config", lambda: None)
    result = probe_store(lambda settings, creds: FakeObjectStore())
    status = ArtifactStoreStatus.model_validate(result).model_dump(mode="json")
    assert status["checked_at"] and status["credential_source"] == result["credential_source"]
    assert status["error"] == result["error"] and status["error_class"] == result["error_class"]


def test_the_default_probe_never_writes():
    store = FakeObjectStore()
    result = probe_store(lambda settings, creds: store)
    assert result["ok"] is True
    assert result["write_checked"] is False
    assert store.objects == {} and store.deleted == []


def test_the_write_probe_puts_reads_back_and_deletes_one_object():
    store = FakeObjectStore()
    result = probe_store(lambda settings, creds: store, write=True)
    assert result["ok"] is True
    assert result["write_checked"] is True
    assert store.objects == {}
    assert len(store.deleted) == 1 and store.deleted[0].startswith("_probe/")


def test_a_read_only_key_fails_the_write_probe():
    class ReadOnly(FakeObjectStore):
        def put_bytes(self, key, data, md5):
            raise PermissionError("AccessDenied: AKIASECRETKEY may not write")

    result = probe_store(lambda settings, creds: ReadOnly(), write=True)
    assert result["ok"] is False
    assert result["error"] == "auth"
    assert result["write_checked"] is True
    assert "AKIASECRETKEY" not in repr(result)


def test_a_write_that_does_not_read_back_fails_the_probe():
    class Lossy(FakeObjectStore):
        def get_bytes(self, key):
            return b"other"

    store = Lossy()
    result = probe_store(lambda settings, creds: store, write=True)
    assert result["ok"] is False
    assert result["error"] == "unknown"
    assert len(store.deleted) == 1


def test_the_cached_health_probe_never_writes(monkeypatch):
    seen = []
    monkeypatch.setattr(store_probe, "probe_store", lambda **kw: seen.append(kw) or {"ok": True})
    cached_probe_store()
    assert seen == [{}]


def _detailed_health(seeded_app, monkeypatch, token_key):
    monkeypatch.setattr("app.instance_config.artifacts_config", lambda: {"enabled": True})
    monkeypatch.setattr(store_probe, "probe_store", lambda: probe_store(lambda settings, creds: FakeObjectStore()))
    response = seeded_app["client"].get(
        "/api/health/detailed", headers={"Authorization": f"Bearer {seeded_app[token_key]}"}
    )
    assert response.status_code == 200, response.text
    return response.json()["services"]["artifacts_store"]


def test_detailed_health_shows_store_detail_to_an_admin(seeded_app, monkeypatch):
    check = _detailed_health(seeded_app, monkeypatch, "admin_token")
    assert check["backend"] == "s3"
    assert check["bucket"] == "pubs"
    assert check["endpoint"] == "https://s3.example.com"
    assert check["credential_source"] == "vault"


def test_detailed_health_shows_only_status_to_a_non_admin(seeded_app, monkeypatch):
    check = _detailed_health(seeded_app, monkeypatch, "analyst_token")
    assert check == {"status": "ok", "audience": "operator"}


def _post_probe(seeded_app, token_key):
    return seeded_app["client"].post(
        "/api/admin/artifacts/store-probe", headers={"Authorization": f"Bearer {seeded_app[token_key]}"}
    )


def test_the_admin_store_probe_writes_and_audits(seeded_app, monkeypatch):
    from src.repositories import audit_repo

    store = FakeObjectStore()
    real = probe_store
    monkeypatch.setattr(store_probe, "probe_store", lambda **kw: real(lambda settings, creds: store, **kw))
    response = _post_probe(seeded_app, "admin_token")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["ok"] is True and body["write_checked"] is True
    assert "topsecretvalue" not in response.text and "AKIASECRETKEY" not in response.text
    assert len(store.deleted) == 1
    rows, _ = audit_repo().query(action="artifact.store.probe", limit=5)
    assert len(rows) == 1
    assert rows[0]["params"] in ({"ok": True, "error": None}, '{"ok": true, "error": null}')


def test_the_admin_store_probe_reports_a_read_only_key(seeded_app, monkeypatch):
    class ReadOnly(FakeObjectStore):
        def put_bytes(self, key, data, md5):
            raise PermissionError("AccessDenied")

    real = probe_store
    monkeypatch.setattr(store_probe, "probe_store", lambda **kw: real(lambda settings, creds: ReadOnly(), **kw))
    response = _post_probe(seeded_app, "admin_token")
    assert response.status_code == 200, response.text
    assert response.json()["ok"] is False and response.json()["error"] == "auth"


def test_the_admin_store_probe_requires_admin(seeded_app):
    assert _post_probe(seeded_app, "analyst_token").status_code == 403
