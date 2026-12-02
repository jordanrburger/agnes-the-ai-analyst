from __future__ import annotations

import json
import time
from datetime import UTC, datetime, timedelta

import pytest
import sqlalchemy as sa
from cryptography.fernet import Fernet

from tests.db_pg import test_artifacts_data_reader_pg as reader_routes
from tests.db_pg.test_artifacts_data_reader_pg import OWNER, READER, FakeResult, _auth

stack = reader_routes.stack
client = reader_routes.client

VALUE = 918273645.125
OTHER = "artdata-other"


def _origin() -> dict:
    now = int(time.time())
    return {"k": "session", "iat": now - 10, "exp": now + 3600, "person": True}


def _person(stack, user_id: str = READER) -> dict:
    binding = {"sb": "cookie", "sms": int(time.time() * 1000) - 1, "sadm": user_id, "rsid": "rs-test", "org": _origin()}
    return _auth(stack, user_id, binding)


@pytest.fixture
def prepared(stack, pg_engine_at_head, monkeypatch):
    from src.artifacts import code_review as cr
    from src.artifacts import prepared_numbers
    from src.repositories.artifact_prepared_numbers_pg import ArtifactPreparedNumbersPgRepository

    from src import repositories

    repo = ArtifactPreparedNumbersPgRepository(pg_engine_at_head)
    monkeypatch.setitem(repositories._ARG_PROVIDERS, repositories.PG, lambda: pg_engine_at_head)
    monkeypatch.setenv("AGNES_VAULT_KEY", Fernet.generate_key().decode())
    monkeypatch.setattr("src.repositories.artifact_prepared_numbers_repo", lambda: repo)
    monkeypatch.setattr("src.repositories.use_pg", lambda: True)
    monkeypatch.setattr(prepared_numbers, "enabled", lambda: True)
    monkeypatch.setattr("src.artifacts.viewer_authors.is_approved_author", lambda uid: uid == OWNER)
    runner = stack["runner"]

    def run(sql, *, user, **kwargs):
        runner.calls.append({"sql": sql, "user": user})
        return FakeResult(columns=["n"], rows=[[VALUE]])

    monkeypatch.setattr(runner, "run", run)
    with pg_engine_at_head.begin() as conn:
        conn.execute(
            sa.text("INSERT INTO users (id, email, created_at) VALUES (:id, :e, now()) ON CONFLICT DO NOTHING"),
            {"id": OTHER, "e": "other@example.com"},
        )
    stack["repo"].set_data_settings(stack["artifact"]["id"], data_mode="viewer", data_identity_user_id=None)
    stack["artifact"] = stack["repo"].get(stack["artifact"]["id"])
    cr.admin_decide(
        stack["artifact"], number=None, decision="approve", reason="checked", admin_id=OWNER, repo=stack["repo"]
    )
    stack["artifact"] = stack["repo"].get(stack["artifact"]["id"])
    return repo


def _consent(stack, user_id: str = READER) -> dict:
    from src.artifacts import prepared_numbers

    user = {"id": user_id, "email": f"{user_id}@example.com"}
    return prepared_numbers.give_consent(stack["live"], stack["artifact"], user, surface="test")


def _open(client, stack, user_id: str = READER):
    share = stack["artifact"]["share_id"]
    answer = client.post(f"/p/{share}/data/refresh", headers=_person(stack, user_id))
    assert answer.status_code == 200, answer.text
    return answer


def _restart(stack) -> None:
    stack["live"].cache.values.clear()


def test_a_reader_with_consent_sees_their_numbers_after_a_restart_with_no_new_run(client, stack, prepared):
    _consent(stack)
    _open(client, stack)
    calls = len(stack["runner"].calls)
    _restart(stack)

    share = stack["artifact"]["share_id"]
    kept = client.get(f"/p/{share}/prepared", headers=_person(stack))
    assert kept.status_code == 200, kept.text
    body = kept.json()
    assert body["snapshots"]["revenue"]["rows"] == [[VALUE]]
    assert body["prepared_at"] is not None
    assert len(stack["runner"].calls) == calls
    row = prepared.get_result(stack["artifact"]["id"], READER)
    assert str(VALUE).encode() not in bytes(row["ciphertext"])


def test_nobody_but_the_reader_gets_the_readers_numbers(client, stack, prepared):
    _consent(stack)
    _open(client, stack)
    share = stack["artifact"]["share_id"]

    for user_id in (OTHER, OWNER):
        other = client.get(f"/p/{share}/prepared", headers=_person(stack, user_id))
        assert other.status_code == 200
        assert str(VALUE) not in other.text and other.json()["prepared_at"] is None

    pat = _auth(stack, READER, {"sb": "pat", "pjti": "pat-1"})
    view_as = _auth(stack, READER, {"sb": "cookie", "sms": 1, "sadm": OWNER, "rsid": "rs", "org": _origin()})
    chat = _auth(stack, READER, {"sb": "cookie", "sms": 1, "sadm": READER, "rsid": "rs", "org": {"k": "session"}})
    for headers in (pat, view_as, chat):
        refused = client.get(f"/p/{share}/prepared", headers=headers)
        assert refused.status_code in (403, 404), refused.text
        assert str(VALUE) not in refused.text
    assert client.get(f"/p/{share}/prepared").status_code in (401, 403)


def test_switching_off_during_a_preparation_stops_it_and_drops_a_late_write(client, stack, prepared):
    from src.artifacts import prepared_numbers

    consent = _consent(stack)
    _open(client, stack)
    captured = prepared_numbers.capture(stack["live"], stack["artifact"], {"id": READER})
    authority = prepared_numbers.PreparationAuthority(
        stack["artifact"]["id"], READER, consent["generation"], consent["computation_digest"]
    )
    assert authority.proceed() is True

    prepared_numbers.withdraw(stack["artifact"], READER, surface="test")

    assert authority.proceed() is False
    late = prepared_numbers.keep(
        stack["live"],
        stack["artifact"],
        {"id": READER},
        captured,
        generation=consent["generation"],
        digest=consent["computation_digest"],
    )
    assert late is False
    assert prepared.get_result(stack["artifact"]["id"], READER) is None
    assert prepared.get_consent(stack["artifact"]["id"], READER) is None


def test_a_write_from_an_older_consent_generation_is_fenced_out(client, stack, prepared):
    from src.artifacts import prepared_numbers

    first = _consent(stack)
    _open(client, stack)
    captured = prepared_numbers.capture(stack["live"], stack["artifact"], {"id": READER})
    _restart(stack)
    second = _consent(stack)
    assert second["generation"] > first["generation"]
    assert prepared.get_result(stack["artifact"]["id"], READER) is None

    stale = prepared_numbers.keep(
        stack["live"], stack["artifact"], {"id": READER}, captured, generation=first["generation"]
    )
    assert stale is False
    assert prepared.get_result(stack["artifact"]["id"], READER) is None
    assert prepared_numbers.keep(
        stack["live"], stack["artifact"], {"id": READER}, captured, generation=second["generation"]
    )


def test_removing_every_mcp_input_asks_to_confirm_again_not_to_reconnect(client, stack, prepared, monkeypatch):
    from src.artifacts import prepared_numbers

    monkeypatch.setattr(prepared_numbers, "credential_identity", lambda *a: ("crm-account", ["src-crm"]))
    _consent(stack)
    monkeypatch.setattr(prepared_numbers, "credential_identity", lambda *a: (None, []))
    monkeypatch.setattr(prepared_numbers, "computation_digest", lambda *a: "warehouse-only-now")
    monkeypatch.setattr(prepared_numbers, "_signed_out", lambda *a: True)

    state = prepared_numbers.state_of(stack["live"], stack["artifact"], READER)
    assert state["state"] == "needs_reconsent"


@pytest.mark.parametrize("change", ["account", "computation", "mode"])
def test_a_changed_account_computation_or_mode_needs_the_reader_to_confirm_again(
    client, stack, prepared, monkeypatch, change
):
    from src.artifacts import prepared_numbers

    _consent(stack)
    _open(client, stack)
    assert prepared.get_result(stack["artifact"]["id"], READER) is not None
    if change == "account":
        monkeypatch.setattr(prepared_numbers, "credential_identity", lambda *a: ("another-account", ["src"]))
    elif change == "computation":
        monkeypatch.setattr(prepared_numbers, "computation_digest", lambda *a: "another-computation")
    else:
        with prepared.engine.begin() as conn:
            conn.execute(
                sa.text("UPDATE artifact_prepared_consents SET data_mode = 'shared' WHERE user_id = :u"),
                {"u": READER},
            )

    state = prepared_numbers.state_of(stack["live"], stack["artifact"], READER)
    assert state["state"] == "needs_reconsent"
    assert prepared.get_result(stack["artifact"]["id"], READER) is None
    share = stack["artifact"]["share_id"]
    assert client.get(f"/p/{share}/prepared", headers=_person(stack)).json()["prepared_at"] is None


def test_kept_numbers_live_at_most_72_hours_and_the_sweep_deletes_them(client, stack, prepared):
    from src.artifacts import prepared_numbers

    _consent(stack)
    _open(client, stack)
    now = datetime.now(UTC)
    with prepared.engine.begin() as conn:
        conn.execute(
            sa.text(
                "UPDATE artifact_prepared_results SET computed_at = :computed, expires_at = :expires WHERE user_id = :u"
            ),
            {"computed": now - timedelta(hours=73), "expires": now + timedelta(hours=1), "u": READER},
        )
    share = stack["artifact"]["share_id"]
    assert client.get(f"/p/{share}/prepared", headers=_person(stack)).json()["prepared_at"] is None

    with prepared.engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE artifact_prepared_results SET expires_at = :expires WHERE user_id = :u"),
            {"expires": now - timedelta(minutes=1), "u": READER},
        )
    prepared_numbers.sweep(now)
    assert prepared.get_result(stack["artifact"]["id"], READER) is None


def test_a_preparation_writes_only_to_the_prepared_store_and_leaks_no_value(
    client, stack, prepared, monkeypatch, pg_engine_at_head, caplog
):
    from src.artifacts import prepared_numbers
    from src.artifacts.live_data import LiveDataService

    consent = _consent(stack)
    base = stack["live"]
    store = prepared_numbers._PreparationStore(base.cache)
    live = LiveDataService(
        repo=base.repo,
        data_repo=base.data_repo,
        store=base.store,
        runner=base.runner,
        cache=store,
        limits=base.limits,
        users_repo=base._users,
        jobs_repo=base._jobs,
        table_access=lambda user, table_id: True,
    )
    monkeypatch.setattr(prepared_numbers, "preparation_service", lambda: live)
    monkeypatch.setattr("app.artifacts.reader_auth.reader_level", lambda user, artifact: "read")

    from app.worker.kinds_artifact_prepare import allowed_result

    result = allowed_result(
        prepared_numbers.prepare(stack["artifact"]["id"], READER, consent["generation"], day="2026-12-02")
    )
    assert result["status"] == "prepared", result
    assert not any(key.startswith("artdata:") for key in base.cache.values)
    assert base.viewer_snapshots(stack["artifact"], viewer={"id": READER}) == {"revenue": None}
    assert prepared.get_result(stack["artifact"]["id"], READER) is not None

    share = stack["artifact"]["share_id"]
    kept = client.get(f"/p/{share}/prepared", headers=_person(stack)).json()
    assert kept["snapshots"]["revenue"]["rows"] == [[VALUE]]

    needle = "918273645"
    assert needle not in json.dumps(result)
    assert needle not in caplog.text
    with pg_engine_at_head.connect() as conn:
        audit = conn.execute(sa.text("SELECT CAST(params AS TEXT) FROM audit_log")).scalars().all()
        dumped = conn.execute(sa.text("SELECT ciphertext, wrapped_key FROM artifact_prepared_results")).all()
    assert all(needle not in (row or "") for row in audit)
    assert all(needle.encode() not in bytes(cell) for row in dumped for cell in row)


def test_the_planner_skips_a_pair_over_capacity_and_marks_it(stack, prepared, monkeypatch):
    from src.artifacts import prepared_numbers

    _consent(stack)
    _consent(stack, OTHER)
    with prepared.engine.begin() as conn:
        conn.execute(
            sa.text(
                "UPDATE artifact_prepared_consents SET last_call_count = 80, last_open_at = :at WHERE user_id = :u"
            ),
            {"at": datetime.now(UTC) - timedelta(hours=1), "u": READER},
        )
        conn.execute(
            sa.text(
                "UPDATE artifact_prepared_consents SET last_call_count = 80, last_open_at = :at WHERE user_id = :u"
            ),
            {"at": datetime.now(UTC) - timedelta(hours=2), "u": OTHER},
        )
    monkeypatch.setattr(prepared_numbers, "window", lambda now: (True, "2026-12-02", UTC))
    monkeypatch.setattr(prepared_numbers, "_call_cap", lambda artifact_id: 100)
    monkeypatch.setattr(prepared_numbers, "sweep", lambda now=None: {})
    enqueued: list[dict] = []

    class Jobs:
        def enqueue(self, kind, payload, **kwargs):
            enqueued.append(payload)
            return {"id": "job", "deduped": False}

    monkeypatch.setattr("src.repositories.jobs_repo", lambda: Jobs())
    summary = prepared_numbers.schedule(datetime.now(UTC))
    assert summary["enqueued"] == 1 and summary["capacity"] == 1
    assert [p["user_id"] for p in enqueued] == [READER]
    assert prepared.get_consent(stack["artifact"]["id"], OTHER)["state"] == "paused_capacity"


def test_a_run_from_before_a_withdraw_and_reconsent_cannot_write(client, stack, prepared):
    from src.artifacts import prepared_numbers

    first = _consent(stack)
    _open(client, stack)
    captured = prepared_numbers.capture(stack["live"], stack["artifact"], {"id": READER})
    running = prepared_numbers.PreparationAuthority(
        stack["artifact"]["id"], READER, first["generation"], first["computation_digest"]
    )
    assert running.proceed() is True

    prepared_numbers.withdraw(stack["artifact"], READER, surface="test")
    _restart(stack)
    again = _consent(stack)

    assert again["generation"] != first["generation"]
    assert running.proceed() is False
    assert (
        prepared_numbers.keep(
            stack["live"],
            stack["artifact"],
            {"id": READER},
            captured,
            generation=first["generation"],
            digest=first["computation_digest"],
        )
        is False
    )
    assert prepared.get_result(stack["artifact"]["id"], READER) is None


def test_a_failed_enqueue_releases_the_days_plan_so_the_next_tick_retries(stack, prepared, monkeypatch):
    from src.artifacts import prepared_numbers

    _consent(stack)
    monkeypatch.setattr(prepared_numbers, "window", lambda now: (True, "2026-12-02", UTC))
    monkeypatch.setattr(prepared_numbers, "_call_cap", lambda artifact_id: None)
    monkeypatch.setattr(prepared_numbers, "sweep", lambda now=None: {})
    calls: list[dict] = []

    class Broken:
        def enqueue(self, kind, payload, **kwargs):
            raise RuntimeError("queue down")

    class Jobs:
        def enqueue(self, kind, payload, **kwargs):
            calls.append(payload)
            return {"id": "job", "deduped": False}

    monkeypatch.setattr("src.repositories.jobs_repo", lambda: Broken())
    assert prepared_numbers.schedule(datetime.now(UTC))["enqueued"] == 0
    assert prepared.get_consent(stack["artifact"]["id"], READER)["planned_on"] is None

    monkeypatch.setattr("src.repositories.jobs_repo", lambda: Jobs())
    assert prepared_numbers.schedule(datetime.now(UTC))["enqueued"] == 1
    assert [payload["user_id"] for payload in calls] == [READER]


def test_numbers_prepared_yesterday_morning_are_served_today_after_their_cache_expiry(client, stack, prepared):
    from src.artifacts import prepared_numbers

    consent = _consent(stack)
    _open(client, stack)
    captured = prepared_numbers.capture(stack["live"], stack["artifact"], {"id": READER})
    yesterday = (datetime.now(UTC) - timedelta(days=1)).replace(hour=6, minute=0, second=0, microsecond=0)
    stale = {
        name: {
            **entry,
            "refreshed_at": yesterday.isoformat(),
            "last_attempt_at": yesterday.isoformat(),
            "expires_at": (yesterday + timedelta(hours=2)).isoformat(),
        }
        for name, entry in captured["results"].items()
    }
    prepared.delete_result(stack["artifact"]["id"], READER)
    assert prepared_numbers.keep(
        stack["live"],
        stack["artifact"],
        {"id": READER},
        {**captured, "results": stale},
        generation=consent["generation"],
    )
    _restart(stack)
    stack["live"].limits = {**stack["live"].limits, "viewer_result_retention_s": 0}

    share = stack["artifact"]["share_id"]
    kept = client.get(f"/p/{share}/prepared", headers=_person(stack)).json()
    assert kept["snapshots"]["revenue"]["rows"] == [[VALUE]]


def test_a_preparation_that_returns_no_rows_is_kept_and_is_not_a_failure(stack, prepared, monkeypatch):
    from src.artifacts import prepared_numbers
    from src.artifacts.live_data import LiveDataService

    consent = _consent(stack)
    base = stack["live"]
    monkeypatch.setattr(base.runner, "run", lambda *a, **k: FakeResult(columns=["n"], rows=[]))
    live = LiveDataService(
        repo=base.repo,
        data_repo=base.data_repo,
        store=base.store,
        runner=base.runner,
        cache=prepared_numbers._PreparationStore(base.cache),
        limits=base.limits,
        users_repo=base._users,
        jobs_repo=base._jobs,
        table_access=lambda user, table_id: True,
    )
    monkeypatch.setattr(prepared_numbers, "preparation_service", lambda: live)
    monkeypatch.setattr("app.artifacts.reader_auth.reader_level", lambda user, artifact: "read")

    result = prepared_numbers.prepare(stack["artifact"]["id"], READER, consent["generation"], day="2026-12-02")
    assert result["status"] == "prepared", result
    row = prepared.get_consent(stack["artifact"]["id"], READER)
    assert row["state"] == "active" and row["failure_count"] == 0
    assert prepared.get_result(stack["artifact"]["id"], READER) is not None


def test_switching_on_keeps_the_numbers_the_reader_just_waited_for(client, stack, prepared):
    _open(client, stack)
    assert prepared.get_result(stack["artifact"]["id"], READER) is None

    _consent(stack)

    assert prepared.get_result(stack["artifact"]["id"], READER) is not None


def test_a_data_token_cannot_switch_prepared_numbers_off(client, stack, prepared):
    _consent(stack)
    share = stack["artifact"]["share_id"]
    answer = client.delete(f"/p/{share}/prepared/consent", headers=_person(stack))
    assert answer.status_code in (404, 405)
    assert prepared.get_consent(stack["artifact"]["id"], READER) is not None


def test_kept_rows_from_before_a_bigquery_passthrough_cutover_are_not_served(client, stack, prepared, monkeypatch):
    _consent(stack)
    _open(client, stack)
    _restart(stack)
    monkeypatch.setattr(stack["live"], "_enforcement_mode", lambda artifact: "passthrough")

    share = stack["artifact"]["share_id"]
    answer = client.get(f"/p/{share}/prepared", headers=_person(stack))
    assert answer.status_code == 200
    assert answer.json()["prepared_at"] is None
    assert str(VALUE) not in answer.text


def test_the_sweep_drops_consents_of_a_report_no_longer_per_reader_in_one_statement(stack, prepared):
    from src.artifacts import prepared_numbers

    _consent(stack)
    _consent(stack, OTHER)
    stack["repo"].set_data_settings(stack["artifact"]["id"], data_mode="none", data_identity_user_id=None)

    swept = prepared_numbers.sweep(datetime.now(UTC))

    assert swept["withdrawn"] == 2
    assert prepared.get_consent(stack["artifact"]["id"], READER) is None
    assert prepared.get_consent(stack["artifact"]["id"], OTHER) is None


@pytest.fixture
def main_origin(shared_app, stack, prepared, monkeypatch):
    from fastapi.testclient import TestClient

    monkeypatch.setattr("src.artifacts.live_data.live_data_service", lambda: stack["live"])
    test_client = TestClient(shared_app)
    test_client.cookies.set("web_csrf", "page-token")
    return test_client


def _main_session(user_id: str = READER, **claims) -> dict:
    from app.auth.jwt import create_access_token

    token = create_access_token(user_id, f"{user_id}@example.com", extra_claims=claims or None)
    return {"Authorization": f"Bearer {token}", "X-CSRF-Token": "page-token"}


def test_the_reader_switches_on_from_the_viewer_only_with_the_pages_csrf_token(main_origin, stack, prepared):
    path = f"/api/me/prepared-numbers/{stack['artifact']['id']}"
    headers = _main_session()
    without = {k: v for k, v in headers.items() if k != "X-CSRF-Token"}

    refused = main_origin.put(path, headers=without)
    assert refused.status_code == 403 and refused.json()["detail"]["error"] == "csrf_check_failed"
    assert prepared.get_consent(stack["artifact"]["id"], READER) is None

    accepted = main_origin.put(path, headers=headers)
    assert accepted.status_code == 200, accepted.text
    assert accepted.json()["consent"] is True
    assert main_origin.get(path, headers=headers).json()["consent"] is True


@pytest.mark.parametrize("method", ["GET", "PUT"])
def test_a_chat_driven_session_cannot_tell_an_existing_report_from_a_missing_one(main_origin, stack, method):
    driven = _main_session(driving_chat_session_id="chat-session-1")
    existing = main_origin.request(method, f"/api/me/prepared-numbers/{stack['artifact']['id']}", headers=driven)
    missing = main_origin.request(method, "/api/me/prepared-numbers/art_does_not_exist", headers=driven)

    assert existing.status_code == missing.status_code == 404
    assert existing.json() == missing.json()


def test_a_public_link_alone_does_not_open_a_report_for_consent(main_origin, stack, monkeypatch):
    monkeypatch.setattr("app.artifacts.access.effective_level", lambda user, artifact: None)
    monkeypatch.setattr("app.artifacts.access.public_link_active", lambda artifact: True)
    answer = main_origin.get(f"/api/me/prepared-numbers/{stack['artifact']['id']}", headers=_main_session())
    assert answer.status_code == 404
    assert answer.json()["detail"]["error"] == "artifact_not_found"


def test_a_bad_csrf_token_cannot_tell_an_existing_report_from_a_missing_one(main_origin, stack):
    without = {k: v for k, v in _main_session().items() if k != "X-CSRF-Token"}
    existing = main_origin.put(f"/api/me/prepared-numbers/{stack['artifact']['id']}", headers=without)
    missing = main_origin.put("/api/me/prepared-numbers/art_does_not_exist", headers=without)
    assert existing.status_code == missing.status_code == 403
    assert existing.json() == missing.json()


def test_the_reader_switches_off_from_the_viewer_with_the_pages_csrf_token(main_origin, stack, prepared):
    _consent(stack)
    path = f"/api/me/prepared-numbers/{stack['artifact']['id']}"
    answer = main_origin.delete(path, headers=_main_session())
    assert answer.status_code == 204, answer.text
    assert prepared.get_consent(stack["artifact"]["id"], READER) is None


def test_a_kept_bundle_without_any_rows_is_reported_as_nothing_kept(client, stack, prepared):
    from src.artifacts import prepared_numbers

    consent = _consent(stack)
    pointer_only = {
        "refreshed_at": None,
        "enforcement_mode": "service",
        "results": {
            "revenue": {
                "columns": ["n"],
                "row_count": 1,
                "refreshed_at": datetime.now(UTC).isoformat(),
                "run_id": "run-7",
            }
        },
    }
    assert prepared_numbers.keep(
        stack["live"], stack["artifact"], {"id": READER}, pointer_only, generation=consent["generation"]
    )
    share = stack["artifact"]["share_id"]
    answer = client.get(f"/p/{share}/prepared", headers=_person(stack)).json()
    assert answer["prepared_at"] is None and answer["snapshots"] == {}
