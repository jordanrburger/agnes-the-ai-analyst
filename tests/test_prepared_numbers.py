from __future__ import annotations

import os
from datetime import UTC, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from src.artifacts import prepared_numbers

ROOT = Path(__file__).resolve().parents[1]
TABLES = ("artifact_prepared_consents", "artifact_prepared_results")
TABLE_OWNERS = {
    "src/repositories/artifact_prepared_numbers_pg.py",
    "src/models/artifact_prepared_numbers.py",
    "scripts/migrate_duckdb_to_pg/__init__.py",
}
REPO_USERS = {
    "src/repositories/__init__.py",
    "src/artifacts/prepared_numbers.py",
    "app/api/me_prepared_numbers.py",
}


def _sources() -> list[Path]:
    found: list[Path] = []
    for top in ("app", "src", "services", "cli", "connectors", "scripts"):
        found.extend(path for path in (ROOT / top).rglob("*.py") if "node_modules" not in path.parts)
    return found


def test_only_the_owning_module_names_the_prepared_numbers_tables():
    offenders = []
    for path in _sources():
        text = path.read_text(encoding="utf-8", errors="ignore")
        relative = path.relative_to(ROOT).as_posix()
        if any(table in text for table in TABLES) and relative not in TABLE_OWNERS:
            offenders.append(relative)
        if "artifact_prepared_numbers_repo" in text and relative not in REPO_USERS:
            offenders.append(relative)
        if "ArtifactPreparedNumbersPgRepository" in text and relative not in TABLE_OWNERS | REPO_USERS:
            offenders.append(relative)
    assert offenders == []


def test_sealed_numbers_open_only_with_the_same_key_and_binding():
    key = os.urandom(32)
    aad = prepared_numbers._aad("art_1", "user_a", 2, "binding")
    plaintext = b'{"results":{"revenue":{"rows":[[918273645.125]]}}}'
    nonce, ciphertext = prepared_numbers.seal(plaintext, key, aad)

    assert b"918273645" not in ciphertext
    assert prepared_numbers.unseal(nonce, ciphertext, key, aad) == plaintext
    from cryptography.exceptions import InvalidTag

    for wrong in (
        prepared_numbers._aad("art_1", "user_b", 2, "binding"),
        prepared_numbers._aad("art_1", "user_a", 3, "binding"),
        prepared_numbers._aad("art_1", "user_a", 2, "other"),
    ):
        with pytest.raises(InvalidTag):
            prepared_numbers.unseal(nonce, ciphertext, key, wrong)
    with pytest.raises(InvalidTag):
        prepared_numbers.unseal(nonce, ciphertext, os.urandom(32), aad)


def test_a_job_result_keeps_only_counts_codes_and_durations():
    from app.worker.kinds_artifact_prepare import allowed_result

    raw = {
        "status": "prepared",
        "error_code": "budget_exhausted",
        "duration_ms": 1200,
        "calls": 136,
        "queries": 34,
        "rows": [[918273645.125]],
        "message": "upstream said 918273645.125 is wrong",
        "sql": "SELECT 918273645",
        "reason": "value 918273645",
    }
    kept = allowed_result(raw)
    assert kept == {
        "status": "prepared",
        "error_code": "budget_exhausted",
        "duration_ms": 1200,
        "calls": 136,
        "queries": 34,
    }
    assert "918273645" not in repr(kept)


def _consent(user: str, opened: datetime | None, calls: int = 0, state: str = "active") -> dict:
    return {
        "artifact_id": "art_1",
        "user_id": user,
        "generation": 1,
        "state": state,
        "last_open_at": opened,
        "last_call_count": calls,
    }


def test_capacity_prepares_the_most_recent_openers_first_and_skips_the_rest():
    zone = ZoneInfo("Europe/Prague")
    now = datetime(2026, 12, 2, 5, 30, tzinfo=zone)
    consents = [
        _consent("old", now - timedelta(days=1, hours=5), calls=40),
        _consent("newest", now - timedelta(hours=10), calls=40),
        _consent("middle", now - timedelta(hours=20), calls=40),
    ]
    chosen, skipped, inactive = prepared_numbers.plan(
        consents, now=now, zone=zone, inactive_days=3, cap_for=lambda _a: 100, used_for=lambda _a: 10
    )
    assert [c.user_id for c in chosen] == ["newest", "middle"]
    assert [c.user_id for c in skipped] == ["old"]
    assert inactive == []


def test_inactivity_counts_whole_working_days_and_ignores_the_weekend():
    zone = ZoneInfo("UTC")
    monday = datetime(2026, 12, 7, 5, 30, tzinfo=UTC)
    friday_open = datetime(2026, 12, 4, 16, 0, tzinfo=UTC)
    wednesday_open = datetime(2026, 12, 2, 16, 0, tzinfo=UTC)
    tuesday_open = datetime(2026, 12, 1, 16, 0, tzinfo=UTC)
    assert prepared_numbers.working_days_between(friday_open, monday, zone) == 0
    assert prepared_numbers.working_days_between(wednesday_open, monday, zone) == 2
    assert prepared_numbers.working_days_between(tuesday_open, monday, zone) == 3
    chosen, _skipped, inactive = prepared_numbers.plan(
        [
            _consent("friday", friday_open),
            _consent("wednesday", wednesday_open),
            _consent("tuesday", tuesday_open),
            _consent("never", None),
        ],
        now=monday,
        zone=zone,
        inactive_days=3,
        cap_for=lambda _a: 0,
        used_for=lambda _a: 0,
    )
    assert [c.user_id for c in chosen] == ["friday", "wednesday"]
    assert sorted(c["user_id"] for c in inactive) == ["never", "tuesday"]


def test_the_morning_window_is_on_working_days_only(monkeypatch):
    values = {("artifacts", "prepared_numbers", "window_start"): "05:00"}
    monkeypatch.setattr("app.instance_config.get_value", lambda *keys, default=None: values.get(tuple(keys), default))
    tuesday = datetime(2026, 12, 1, 5, 15, tzinfo=UTC)
    saturday = datetime(2026, 12, 5, 5, 15, tzinfo=UTC)
    assert prepared_numbers.window(tuesday)[:2] == (True, "2026-12-01")
    assert prepared_numbers.window(tuesday.replace(hour=7, minute=1))[0] is False
    assert prepared_numbers.window(saturday)[0] is False


def test_switching_on_without_a_stable_vault_key_is_refused(monkeypatch):
    from src.artifacts.errors import ArtifactError

    monkeypatch.delenv("AGNES_VAULT_KEY", raising=False)
    monkeypatch.setattr(prepared_numbers, "enabled", lambda: True)
    with pytest.raises(ArtifactError) as refused:
        prepared_numbers.give_consent(object(), {"id": "art_1", "data_mode": "viewer"}, {"id": "u"}, surface="test")
    assert refused.value.code == "vault_key_unstable"


def test_only_a_person_session_of_the_reader_counts_as_presence():
    import time

    origin = {"k": "session", "iat": int(time.time()) - 10, "exp": int(time.time()) + 3600, "person": True}
    user = {"id": "reader", "email": "r@example.com"}
    cookie = {"sb": "cookie", "sadm": "reader", "org": origin}
    assert prepared_numbers.reader_presence_refusal({"bnd": cookie}, user) is None
    assert prepared_numbers.reader_presence_refusal({"bnd": {**cookie, "sb": "pat"}}, user) is not None
    assert prepared_numbers.reader_presence_refusal({"bnd": cookie, "vas": True}, user) is not None
    assert prepared_numbers.reader_presence_refusal({"bnd": {**cookie, "sadm": "admin"}}, user) is not None
    chat = {**origin}
    chat.pop("person")
    assert prepared_numbers.reader_presence_refusal({"bnd": {**cookie, "org": chat}}, user) is not None
    assert prepared_numbers.reader_presence_refusal({}, user) is not None
    assert prepared_numbers.reader_presence_refusal({"bnd": cookie}, None) is not None


def test_new_readers_without_a_measured_run_cannot_push_preparation_past_half_the_budget():
    zone = ZoneInfo("UTC")
    now = datetime(2026, 12, 2, 5, 30, tzinfo=UTC)
    consents = [
        {**_consent(f"new-{index}", now - timedelta(hours=index + 1)), "last_call_count": None} for index in range(10)
    ]
    chosen, skipped, _inactive = prepared_numbers.plan(
        consents,
        now=now,
        zone=zone,
        inactive_days=3,
        cap_for=lambda _a: 100,
        used_for=lambda _a: 0,
        unmeasured_for=lambda _a: 40,
    )
    assert [c.user_id for c in chosen] == ["new-0", "new-1"]
    assert len(skipped) == 8
    assert sum(c.reserve for c in chosen) <= 100


def test_a_running_preparation_stops_before_a_call_past_the_allowance(monkeypatch):
    spent = {"calls": 0}
    authority = prepared_numbers.PreparationAuthority(
        "art_1", "reader", 7, "digest", allowance=100, spent=lambda: spent["calls"]
    )
    monkeypatch.setattr(authority, "holds", lambda: True)
    spent["calls"] = 99
    assert authority.proceed() is True
    spent["calls"] = 100
    assert authority.proceed() is False
    assert authority.over_capacity is True


def test_a_successful_query_with_no_rows_is_a_usable_preparation():
    assert prepared_numbers._usable({"revenue": {"columns": ["n"], "rows": [], "error": None}}) is True
    assert prepared_numbers._usable({"revenue": {"rows": [], "error": "the warehouse refused"}}) is False
