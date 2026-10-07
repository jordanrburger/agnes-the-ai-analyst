import pytest

from src.source_access.refusals import REASONS, SourceAccessRefusal, connect_url


def test_unknown_reason_rejected():
    with pytest.raises(ValueError):
        SourceAccessRefusal("nope")


def test_credential_missing_detail_has_connect_url(monkeypatch):
    monkeypatch.setenv("AGNES_BASE_URL", "https://agnes.example.com")
    d = SourceAccessRefusal("credential_missing", hint="connect").to_detail()
    assert d["reason"] == "credential_missing"
    assert d["connection"] == "bigquery"
    assert d["connect_url"] == "https://agnes.example.com/api/source-credentials/bigquery/connect"
    assert connect_url("bigquery") == d["connect_url"]


def test_default_status_codes():
    assert SourceAccessRefusal("credential_missing").status_code == 403
    assert SourceAccessRefusal("cross_source_passthrough_unsupported").status_code == 400
    assert SourceAccessRefusal("source_unavailable").status_code == 502
    assert SourceAccessRefusal("local_copy_forbidden", status_code=409).status_code == 409
    assert "protected_in_source" in REASONS


def test_extra_keys_in_detail():
    d = SourceAccessRefusal("protected_in_source", object="ds.t", columns=["a", "b"]).to_detail()
    assert d["object"] == "ds.t" and d["columns"] == ["a", "b"]


@pytest.fixture
def _invoke(shared_app):
    def invoke(exc, path="/_boom", user=None):
        return _run_handler(shared_app, exc, path, user)

    return invoke


def _run_handler(app, exc, path, user):
    import asyncio
    import json

    from starlette.requests import Request

    handler = app.exception_handlers[SourceAccessRefusal]
    req = Request({"type": "http", "method": "GET", "path": path, "headers": [], "query_string": b""})
    if user is not None:
        req.state.user = user
    resp = asyncio.run(handler(req, exc))
    return resp.status_code, json.loads(resp.body)


def test_handler_maps_to_403_json_and_audits(monkeypatch, _invoke):
    calls = []
    monkeypatch.setattr("src.audit_helpers.log_safe", lambda **kw: calls.append(kw))
    status, body = _invoke(SourceAccessRefusal("credential_missing", hint="h"))
    assert status == 403
    assert body["detail"]["reason"] == "credential_missing"
    assert calls and calls[0]["action"] == "source_access.refused"
    assert calls[0]["params"] == {"reason": "credential_missing", "connection": "bigquery", "path": "/_boom"}


def test_handler_cross_source_is_400(monkeypatch, _invoke):
    monkeypatch.setattr("src.audit_helpers.log_safe", lambda **kw: None)
    status, _ = _invoke(SourceAccessRefusal("cross_source_passthrough_unsupported"))
    assert status == 400


def test_audit_user_from_request_state(monkeypatch, _invoke):
    calls = []
    monkeypatch.setattr("src.audit_helpers.log_safe", lambda **kw: calls.append(kw))
    _invoke(SourceAccessRefusal("credential_missing", user_id="fallback"), user={"id": "u1"})
    assert calls[0]["user_id"] == "u1"


def test_audit_user_constructor_fallback_and_not_serialised(monkeypatch, _invoke):
    calls = []
    monkeypatch.setattr("src.audit_helpers.log_safe", lambda **kw: calls.append(kw))
    exc = SourceAccessRefusal("credential_missing", user_id="fallback")
    _, body = _invoke(exc)
    assert calls[0]["user_id"] == "fallback"
    assert "user_id" not in exc.to_detail() and "user_id" not in body["detail"]


@pytest.mark.parametrize("reason", sorted(REASONS))
def test_every_reason_has_default_hint(reason):
    assert SourceAccessRefusal(reason).to_detail()["hint"]


def test_explicit_hint_wins():
    assert SourceAccessRefusal("source_unavailable", hint="x").to_detail()["hint"] == "x"


@pytest.mark.parametrize("key", ["access_token", "Secret", "password", "Authorization", "credential_id"])
def test_secret_looking_extra_rejected(key):
    with pytest.raises(ValueError):
        SourceAccessRefusal("protected_in_source", **{key: "v"})


def test_protected_in_source_audit_names_object_and_columns(monkeypatch, _invoke):
    calls = []
    monkeypatch.setattr("src.audit_helpers.log_safe", lambda **kw: calls.append(kw))
    _invoke(SourceAccessRefusal("protected_in_source", object="p.ds.t", columns=["ssn", "salary"]))
    assert calls[0]["params"] == {
        "reason": "protected_in_source",
        "connection": "bigquery",
        "path": "/_boom",
        "object": "p.ds.t",
        "columns": ["ssn", "salary"],
    }


def test_protected_in_source_audit_without_known_columns(monkeypatch, _invoke):
    calls = []
    monkeypatch.setattr("src.audit_helpers.log_safe", lambda **kw: calls.append(kw))
    _invoke(SourceAccessRefusal("protected_in_source", object="p.ds.t"))
    assert calls[0]["params"]["object"] == "p.ds.t"
    assert "columns" not in calls[0]["params"]


def test_mixed_enforcement_is_a_400_with_both_table_lists(monkeypatch, _invoke):
    from src.source_access.refusals import mixed_enforcement_refusal

    monkeypatch.setattr("src.audit_helpers.log_safe", lambda **kw: None)
    exc = mixed_enforcement_refusal(None, passthrough=["b", "a"], service=["s"])
    assert exc.reason == "mixed_enforcement_unsupported"
    status, body = _invoke(exc)
    assert status == 400
    detail = body["detail"]
    assert detail["passthrough_tables"] == ["a", "b"]
    assert detail["service_tables"] == ["s"]
    assert "split" in detail["hint"].lower()


def test_cli_renders_mixed_enforcement_with_its_next_step():
    from cli.error_render import render_error
    from src.source_access.refusals import mixed_enforcement_refusal

    detail = mixed_enforcement_refusal(None, passthrough=["ue"], service=["svc"]).to_detail()
    out = render_error(400, {"detail": detail})
    assert "mixed_enforcement_unsupported" in out
    assert "ue" in out and "svc" in out
    assert "same enforcement mode" in out


@pytest.mark.parametrize(
    ("reason", "phrase"), [("session_not_private", "Start your own conversation"), ("session_private", "only they")]
)
def test_cli_renders_the_session_audience_refusals_with_their_next_step(reason, phrase):
    from cli.error_render import render_error

    detail = SourceAccessRefusal(reason, session_id="chat_1").to_detail()
    out = render_error(403, {"detail": detail})
    assert reason in out
    assert phrase in out


@pytest.fixture
def _no_public_url(monkeypatch):
    for key in ("PUBLIC_URL", "AGNES_BASE_URL", "SERVER_URL"):
        monkeypatch.delenv(key, raising=False)
    from app.instance_config import reset_cache

    reset_cache()
    yield
    reset_cache()


def test_connect_url_follows_public_url(monkeypatch, _no_public_url):
    monkeypatch.setenv("PUBLIC_URL", "https://public.example.com")
    monkeypatch.setenv("SERVER_URL", "http://localhost:8000")
    assert connect_url("bigquery") == "https://public.example.com/api/source-credentials/bigquery/connect"


def test_connect_url_follows_server_public_url_overlay(monkeypatch, _no_public_url):
    monkeypatch.setenv("SERVER_URL", "http://localhost:8000")
    monkeypatch.setattr(
        "app.instance_config.get_value",
        lambda section, key, default=None: (
            "https://yaml.example.com" if (section, key) == ("server", "public_url") else default
        ),
    )
    assert connect_url("bigquery") == "https://yaml.example.com/api/source-credentials/bigquery/connect"


def test_connect_url_is_root_relative_without_a_public_url(_no_public_url):
    assert connect_url("bigquery") == "/api/source-credentials/bigquery/connect"
    detail = SourceAccessRefusal("credential_expired").to_detail()
    assert detail["connect_url"] == "/api/source-credentials/bigquery/connect"
    assert "localhost" not in detail["connect_url"]
