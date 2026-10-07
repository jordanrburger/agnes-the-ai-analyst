from __future__ import annotations

import pytest

from src.sql_length import DEFAULT_MAX_SQL_BYTES, SqlTooLongError, check_sql_length, max_sql_bytes


@pytest.fixture
def cap(monkeypatch):
    from app import instance_config

    real = instance_config.get_value

    def _set(value):
        def _get_value(*keys, default=None):
            if keys == ("query", "max_sql_bytes"):
                return value
            return real(*keys, default=default)

        monkeypatch.setattr(instance_config, "get_value", _get_value)

    return _set


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _padded(size: int) -> str:
    head = "SELECT 1 AS x -- "
    return head + "x" * (size - len(head))


def test_default_cap_is_one_mebibyte():
    assert max_sql_bytes() == DEFAULT_MAX_SQL_BYTES == 1_048_576


@pytest.mark.parametrize("configured", [None, "", "not-a-number", 0, -5])
def test_an_unusable_setting_falls_back_to_the_default(cap, configured):
    cap(configured)
    assert max_sql_bytes() == DEFAULT_MAX_SQL_BYTES


def test_the_cap_counts_utf8_bytes_not_characters(cap):
    cap(30)
    check_sql_length("SELECT " + "a" * 23)
    with pytest.raises(SqlTooLongError) as refused:
        check_sql_length("SELECT " + "\u200b" * 8)
    assert refused.value.size == 31
    assert refused.value.limit == 30


def test_query_over_the_default_cap_is_refused_with_413(seeded_app):
    r = seeded_app["client"].post(
        "/api/query",
        json={"sql": _padded(DEFAULT_MAX_SQL_BYTES + 1)},
        headers=_auth(seeded_app["analyst_token"]),
    )
    assert r.status_code == 413, r.text
    detail = r.json()["detail"]
    assert detail["error"] == "sql_too_long"
    assert detail["max_sql_bytes"] == DEFAULT_MAX_SQL_BYTES
    assert "query.max_sql_bytes" in detail["message"]


def test_the_configured_cap_is_read_per_request(seeded_app, cap):
    client = seeded_app["client"]
    headers = _auth(seeded_app["analyst_token"])
    cap(100)
    assert client.post("/api/query", json={"sql": _padded(101)}, headers=headers).status_code == 413
    assert client.post("/api/query", json={"sql": _padded(100)}, headers=headers).status_code == 200
    cap(200)
    assert client.post("/api/query", json={"sql": _padded(101)}, headers=headers).status_code == 200


@pytest.mark.parametrize("field", ["where", "from_query"])
@pytest.mark.parametrize("path", ["/api/v2/scan", "/api/v2/scan/estimate"])
def test_scan_sql_over_the_cap_is_refused_with_413(seeded_app, cap, path, field):
    cap(100)
    body = {"table_id": "t", field: "x = '" + "y" * 200 + "'"}
    r = seeded_app["client"].post(path, json=body, headers=_auth(seeded_app["analyst_token"]))
    assert r.status_code == 413, r.text
    assert r.json()["detail"]["error"] == "sql_too_long"


def test_hybrid_sql_over_the_cap_is_refused_with_413(seeded_app, cap):
    cap(100)
    r = seeded_app["client"].post(
        "/api/query/hybrid",
        json={"sql": "SELECT 1", "register_bq": {"a": _padded(101)}},
        headers=_auth(seeded_app["admin_token"]),
    )
    assert r.status_code == 413, r.text
    assert r.json()["detail"]["error"] == "sql_too_long"


def test_an_access_policy_body_over_the_cap_is_refused(cap):
    from src.access_policy_validate import PolicyValidationError, validate_policy_sql

    cap(100)
    with pytest.raises(PolicyValidationError) as refused:
        validate_policy_sql(
            "SELECT * FROM orders WHERE region = '" + "r" * 200 + "'",
            table_id="orders",
            table_name="orders",
            mapping_table_names=set(),
            for_remote=False,
        )
    assert refused.value.reason == "sql_too_long"


def test_the_guard_scanner_refuses_text_over_the_cap(cap):
    from fastapi import HTTPException

    from app.api.query import _mask_sql_for_guard, _mask_sql_noise

    cap(100)
    with pytest.raises(HTTPException) as refused:
        _mask_sql_for_guard(_padded(101), mask_comments=True)
    assert refused.value.status_code == 413
    assert _mask_sql_noise(_padded(101)).startswith("SELECT 1 AS x")
