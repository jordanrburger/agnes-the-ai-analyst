from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import pytest

from app.api.server_config_layout import AREAS, CARDS, FIELDS
from app.api.server_config_overview import (
    HISTORY_ACTIONS,
    build_history_response,
    compute_pending_restart,
)
from tests.db_pg.conftest import (  # noqa: F401
    _pg_engine_session,
    _pg_url,
    pg_backend,
    pg_engine,
    seeded_app_both,
    state_backend,
)

OVERVIEW_URL = "/api/admin/server-config/overview"
HISTORY_URL = "/api/admin/server-config/history"


def _auth(seeded_app) -> dict:
    return {"Authorization": f"Bearer {seeded_app['admin_token']}"}


def _overview(seeded_app) -> dict:
    response = seeded_app["client"].get(OVERVIEW_URL, headers=_auth(seeded_app))
    assert response.status_code == 200, response.text
    return response.json()


def _attention(body: dict) -> dict[str, dict]:
    return {item["id"]: item for item in body["attention"]}


@pytest.fixture
def quiet(monkeypatch):
    monkeypatch.setattr("app.auth.providers.google.is_available", lambda: True)
    monkeypatch.setattr("app.instance_config.get_allowed_domains", lambda: ["example.com"])
    monkeypatch.setattr("app.instance_config.get_guardrails_llm_provider_ready", lambda: True)
    monkeypatch.setattr("app.auth._common.smtp_configured", lambda: True)
    monkeypatch.setattr("app.web.source_state.keboola_credentialed", lambda: False)
    monkeypatch.setattr("app.web.source_state.bigquery_credentialed", lambda: False)
    monkeypatch.setattr("app.api.server_config_overview._slack_connected", lambda: False)
    monkeypatch.delenv("AGNES_CHAT_ENABLED", raising=False)


def _row(action, params, *, minutes_ago=1, user_id="u1", row_id="r1"):
    return {
        "id": row_id,
        "timestamp": datetime.now(UTC).replace(tzinfo=None) - timedelta(minutes=minutes_ago),
        "user_id": user_id,
        "action": action,
        "params": params,
    }


@pytest.mark.parametrize("url", [OVERVIEW_URL, HISTORY_URL])
def test_requires_auth_and_admin(seeded_app, url):
    client = seeded_app["client"]
    assert client.get(url).status_code == 401
    analyst = {"Authorization": f"Bearer {seeded_app['analyst_token']}"}
    assert client.get(url, headers=analyst).status_code == 403


def test_healthy_instance_has_nothing_needing_attention(seeded_app, quiet):
    assert _overview(seeded_app)["attention"] == []


def test_signin_open_only_when_google_is_on_and_no_domain(seeded_app, quiet, monkeypatch):
    monkeypatch.setattr("app.instance_config.get_allowed_domains", list)
    body = _overview(seeded_app)
    item = _attention(body)["signin_open"]
    assert item["severity"] == "bad" and item["area"] == "access" and item["target"] == "auth.allowed_domain"
    assert body["areas"]["access"] == {"status": "bad", "summary": "Open to any Google account"}
    monkeypatch.setattr("app.auth.providers.google.is_available", lambda: False)
    assert "signin_open" not in _attention(_overview(seeded_app))


def test_ai_key_missing(seeded_app, quiet, monkeypatch):
    monkeypatch.setattr("app.instance_config.get_guardrails_llm_provider_ready", lambda: False)
    body = _overview(seeded_app)
    assert _attention(body)["ai_key_missing"]["severity"] == "bad"
    assert body["areas"]["ai"] == {"status": "bad", "summary": "Agnes's own work has no AI key. Chat is off"}
    steps = {s["id"]: s for s in body["setup"]}
    assert steps["ai_key"]["done"] is False


def test_email_relay_warning(seeded_app, quiet, monkeypatch):
    monkeypatch.setattr("app.auth._common.smtp_configured", lambda: False)
    body = _overview(seeded_app)
    assert _attention(body)["email_relay"]["severity"] == "warn"
    assert "Email can't send" in body["areas"]["integrations"]["summary"]


def test_a_failing_check_is_reported_not_raised(seeded_app, quiet, monkeypatch):
    def broken():
        raise RuntimeError("relay probe exploded")

    monkeypatch.setattr("app.auth._common.smtp_configured", broken)
    body = _overview(seeded_app)
    item = _attention(body)["unchecked_email"]
    assert item["severity"] == "warn"
    assert item["text"].startswith("Couldn't check email")
    assert "email_relay" not in _attention(body)


def test_google_excluded_from_providers_is_not_open_sign_in(seeded_app, quiet, monkeypatch):
    monkeypatch.setattr("app.instance_config.get_allowed_domains", list)
    monkeypatch.setattr("app.auth.provider_registry.provider_allowed", lambda name: name != "google")
    assert "signin_open" not in _attention(_overview(seeded_app))


def _chat_on(monkeypatch):
    monkeypatch.setenv("AGNES_CHAT_ENABLED", "1")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test-key-value")


def _overview_both(seeded_app_both) -> dict:  # noqa: F811
    headers = {"Authorization": f"Bearer {seeded_app_both['admin_token']}"}
    response = seeded_app_both["client"].get(OVERVIEW_URL, headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


def _ledger_row(model, *, turn_id, minute, input_tokens, agent_id=None, status="ok", workload="chat"):
    from src.observability.llm_context import LlmCallContext
    from src.observability.llm_record import build_record

    return build_record(
        kind="completion",
        context=LlmCallContext(
            workload=workload, purpose="completion", session_id="chat-1", turn_id=turn_id, agent_id=agent_id
        ),
        provider="anthropic",
        upstream="anthropic",
        model_requested=model,
        model_response=None,
        usage={"input_tokens": input_tokens, "output_tokens": 20, "cache_read_tokens": 0, "cache_creation_tokens": 0},
        latency_ms=5,
        status=status,
        created_at=datetime(2026, 10, 12, 9, minute, tzinfo=UTC),
    ).to_row()


def _record_turns(rows):
    from src.repositories import llm_calls_repo

    llm_calls_repo().insert_batch(rows)


def test_chat_model_is_the_dominant_model_of_the_last_turn(seeded_app_both, quiet, monkeypatch):  # noqa: F811
    _chat_on(monkeypatch)
    if seeded_app_both["backend"] == "duckdb":
        body = _overview_both(seeded_app_both)
        assert body["chat_model"] is None and body["areas"]["chat"] == {"status": "ok", "summary": "On"}
        return
    _record_turns(
        [
            _ledger_row("claude-opus-5-5", turn_id="t1", minute=0, input_tokens=50_000),
            _ledger_row("claude-opus-4-6", turn_id="t2", minute=5, input_tokens=40_000),
            _ledger_row("claude-opus-4-6", turn_id="t2", minute=6, input_tokens=45_000),
            _ledger_row("claude-haiku-4-5-20251001", turn_id="t2", minute=7, input_tokens=300),
            _ledger_row("claude-sonnet-5", turn_id="t2", minute=8, input_tokens=90_000, status="error"),
            _ledger_row("claude-sonnet-5", turn_id="t3", minute=9, input_tokens=60_000, agent_id="agent-1"),
            _ledger_row(
                "claude-haiku-4-5-20251001", turn_id="t4", minute=10, input_tokens=60_000, workload="agent_api"
            ),
        ]
    )
    body = _overview_both(seeded_app_both)
    item = _attention(body)["chat_model_outdated"]
    assert item["severity"] == "warn" and item["area"] == "chat" and "claude-opus-4-6" in item["text"]
    assert body["areas"]["chat"]["status"] == "warn"
    assert body["chat_model"] == {
        "model": "claude-opus-4-6",
        "name": "Claude Opus 4.6",
        "current": False,
        "seen_at": "2026-10-12T09:06:00+00:00",
    }


def test_chat_model_current_is_shown_without_warning(seeded_app_both, quiet, monkeypatch):  # noqa: F811
    if seeded_app_both["backend"] == "duckdb":
        return
    _chat_on(monkeypatch)
    _record_turns(
        [
            _ledger_row("claude-opus-4-6", turn_id="t1", minute=0, input_tokens=50_000),
            _ledger_row("claude-opus-5-5-20260901", turn_id="t2", minute=5, input_tokens=50_000),
        ]
    )
    body = _overview_both(seeded_app_both)
    assert "chat_model_outdated" not in _attention(body)
    assert body["areas"]["chat"]["status"] == "ok"
    assert body["chat_model"]["name"] in body["areas"]["chat"]["summary"]
    assert body["chat_model"]["current"] is True


def test_chat_model_absent_for_docker_provider_or_chat_off(seeded_app_both, quiet, monkeypatch):  # noqa: F811
    if seeded_app_both["backend"] == "duckdb":
        return
    _chat_on(monkeypatch)
    _record_turns([_ledger_row("claude-opus-4-6", turn_id="t1", minute=0, input_tokens=50_000)])
    monkeypatch.setenv("AGNES_CHAT_PROVIDER", "docker")
    body = _overview_both(seeded_app_both)
    assert body["chat_model"] is None and "chat_model_outdated" not in _attention(body)
    monkeypatch.delenv("AGNES_CHAT_PROVIDER")
    monkeypatch.setenv("AGNES_CHAT_ENABLED", "0")
    body = _overview_both(seeded_app_both)
    assert body["chat_model"] is None and "chat_model_outdated" not in _attention(body)


def test_chat_without_key_warns_and_chat_off_does_not(seeded_app, quiet, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    assert "chat_no_key" not in _attention(_overview(seeded_app))
    monkeypatch.setenv("AGNES_CHAT_ENABLED", "1")
    body = _overview(seeded_app)
    assert _attention(body)["chat_no_key"]["target"] == "card:chat-section"
    assert body["areas"]["chat"] == {"status": "warn", "summary": "On, but has no key"}
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test-key-value")
    body = _overview(seeded_app)
    assert "chat_no_key" not in _attention(body)
    assert body["areas"]["chat"] == {"status": "ok", "summary": "On"}
    assert {s["id"]: s["done"] for s in body["setup"]}["chat_on"] is True


_OPENAI = {"provider": "openai", "models": ["gpt-5-mini"]}
_CLAUDE_FREE = ("ai_settings_redesign", "llm_model_routing", "inprocess_llm_runtime")


@pytest.mark.parametrize(
    ("work", "refused_at_start", "item", "target"),
    [
        pytest.param(
            "claude-opus-5-5", False, "chat_no_key", "chat.copilot.work.model", id="agent-runs-still-on-claude"
        ),
        pytest.param("gpt-5-mini", True, "chat_start_restart", "card:chat-section", id="needs-a-restart"),
    ],
)
def test_chat_without_a_claude_provider_says_what_stops_it(
    seeded_app, quiet, monkeypatch, work, refused_at_start, item, target
):
    from app.api import admin

    real_get, real_switch = (
        __import__("app.instance_config", fromlist=["get_value"]).get_value,
        __import__("app.switches", fromlist=["switch_value"]).switch_value,
    )
    config = {
        **admin._load_current_instance_yaml(),
        "ai": {"providers": {"oai": _OPENAI}},
        "chat": {
            "enabled": True,
            "provider": "docker",
            "harness": "copilot",
            "copilot": {"conversation": {"model": "gpt-5-mini"}, "work": {"model": work}},
        },
    }

    def get_value(*path, default=None):
        if path[0] not in ("ai", "chat"):
            return real_get(*path, default=default)
        node = config
        for part in path:
            node = node.get(part) if isinstance(node, dict) else None
        return default if node is None else node

    def switch_value(name):
        return True if name in _CLAUDE_FREE else real_switch(name)

    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setattr("app.api.admin._load_current_instance_yaml", lambda: config)
    monkeypatch.setattr("app.instance_config.get_value", get_value)
    monkeypatch.setattr("app.switches.switch_value", switch_value)
    monkeypatch.setattr("app.api.server_config_overview.switch_value", switch_value)
    monkeypatch.setattr("app.chat.llm_main.start_refused_without_claude", lambda: refused_at_start)
    body = _overview(seeded_app)
    attention = _attention(body)
    assert attention[item]["target"] == target
    assert ({"chat_no_key", "chat_start_restart"} - {item}) & set(attention) == set()
    assert body["areas"]["chat"]["status"] == "warn"


def test_attention_targets_exist_in_the_layout(seeded_app, monkeypatch):
    monkeypatch.setattr("app.instance_config.get_allowed_domains", list)
    monkeypatch.setattr("app.auth.providers.google.is_available", lambda: True)
    monkeypatch.setattr("app.instance_config.get_guardrails_llm_provider_ready", lambda: False)
    monkeypatch.setattr("app.auth._common.smtp_configured", lambda: False)
    monkeypatch.setenv("AGNES_CHAT_ENABLED", "1")
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    body = _overview(seeded_app)
    card_ids = {c["card_id"] for c in CARDS}
    targets = [i["target"] for i in body["attention"]] + [s["target"] for s in body["setup"]]
    assert len(body["attention"]) == 4
    for target in targets:
        assert target in FIELDS or target.removeprefix("card:") in card_ids, target


def test_every_area_has_a_status(seeded_app, quiet):
    body = _overview(seeded_app)
    assert set(body["areas"]) == {a["id"] for a in AREAS}
    for area in body["areas"].values():
        assert area["status"] in ("ok", "warn", "bad", "off")
        assert area["summary"]


def test_access_summary_counts_domains(seeded_app, quiet, monkeypatch):
    assert _overview(seeded_app)["areas"]["access"]["summary"] == "1 domain allowed"
    monkeypatch.setattr("app.instance_config.get_allowed_domains", lambda: ["a.com", "b.com"])
    assert _overview(seeded_app)["areas"]["access"]["summary"] == "2 domains allowed"


def test_data_area_and_setup_step_follow_the_connection_probes(seeded_app, quiet, monkeypatch):
    body = _overview(seeded_app)
    assert body["areas"]["data"] == {"status": "off", "summary": "No data source connected"}
    assert {s["id"]: s["done"] for s in body["setup"]}["data_source"] is False
    monkeypatch.setattr("app.web.source_state.keboola_credentialed", lambda: True)
    body = _overview(seeded_app)
    assert body["areas"]["data"] == {"status": "ok", "summary": "Keboola set up"}
    monkeypatch.setattr("app.web.source_state.bigquery_credentialed", lambda: True)
    assert _overview(seeded_app)["areas"]["data"]["summary"] == "Keboola and BigQuery set up"


def test_a_chosen_but_unconnected_source_needs_attention(seeded_app, quiet, monkeypatch):
    real = __import__("app.instance_config", fromlist=["get_value"]).get_value

    def chosen(*path, default=None):
        return "keboola" if path == ("data_source", "type") else real(*path, default=default)

    monkeypatch.setattr("app.instance_config.get_value", chosen)
    item = _attention(_overview(seeded_app))["data_not_connected"]
    assert item["severity"] == "warn"
    assert item["area"] == "data"
    assert item["target"] == "card:source-keboola"
    monkeypatch.setattr("app.web.source_state.keboola_credentialed", lambda: True)
    assert "data_not_connected" not in _attention(_overview(seeded_app))


def test_a_source_connected_on_the_data_sources_page_counts_as_connected(seeded_app, quiet, monkeypatch):
    real = __import__("app.instance_config", fromlist=["get_value"]).get_value

    def chosen(*path, default=None):
        return "keboola" if path == ("data_source", "type") else real(*path, default=default)

    monkeypatch.setattr("app.instance_config.get_value", chosen)
    monkeypatch.setattr("app.web.source_state.keboola_credentialed", lambda: False)
    monkeypatch.setattr("app.api.server_config_overview._has_connection", lambda source_type: source_type == "keboola")
    assert "data_not_connected" not in _attention(_overview(seeded_app))


def test_slack_connected_shows_in_integrations(seeded_app, quiet, monkeypatch):
    monkeypatch.setattr("app.api.server_config_overview._slack_connected", lambda: True)
    assert _overview(seeded_app)["areas"]["integrations"] == {
        "status": "ok",
        "summary": "Slack connected, Email relay set up",
    }


def test_privacy_summary_for_forever_and_days(seeded_app, quiet, monkeypatch):
    assert _overview(seeded_app)["areas"]["privacy"]["status"] == "off"
    assert "retention_forever" not in _attention(_overview(seeded_app))
    real = __import__("app.instance_config", fromlist=["get_value"]).get_value

    def fake(*keys, default=None):
        return 30 if keys == ("retention", "session_transcripts_days") else real(*keys, default=default)

    monkeypatch.setattr("app.instance_config.get_value", fake)
    privacy = _overview(seeded_app)["areas"]["privacy"]
    assert privacy["status"] == "ok"
    assert "30 days" in privacy["summary"]


def test_setup_has_six_steps_and_a_default_spend_limit_is_not_done(seeded_app, quiet):
    steps = _overview(seeded_app)["setup"]
    assert [s["id"] for s in steps] == [
        "branding",
        "data_source",
        "signin_restricted",
        "ai_key",
        "spend_limit",
        "chat_on",
    ]
    done = {s["id"]: s["done"] for s in steps}
    assert done["spend_limit"] is False
    assert done["signin_restricted"] is True
    assert done["chat_on"] is False
    assert {s["area"] for s in steps} <= {a["id"] for a in AREAS}


def test_costs_summary_shows_the_daily_cap(seeded_app, quiet):
    assert _overview(seeded_app)["areas"]["costs"]["summary"] == "$20 per person a day"


_STARTED = datetime.now(UTC) - timedelta(hours=1)


def _diff(*items):
    return {"diff": [{"path": p, "before": b, "after": a} for p, b, a in items]}


def test_pending_restart_from_a_postgres_style_dict_row():
    rows = [_row("instance_config.update", _diff(("chat.enabled", False, True)))]
    pending = compute_pending_restart(rows, _STARTED)
    assert [(p.key, p.label, p.area) for p in pending] == [("chat.enabled", FIELDS["chat.enabled"]["label"], "chat")]
    assert pending[0].saved_by == "Unknown"


def test_pending_restart_from_a_duckdb_style_json_string_row():
    rows = [_row("instance_config.update", json.dumps(_diff(("auth.allowed_domain", "", "example.com"))))]
    assert [p.key for p in compute_pending_restart(rows, _STARTED)] == ["auth.allowed_domain"]


def test_live_changes_and_old_saves_are_not_pending():
    rows = [
        _row("instance_config.update", _diff(("instance.name", "A", "B"))),
        _row("instance_config.update", _diff(("auth.allowed_domain", "", "x.com")), minutes_ago=24 * 60),
    ]
    assert compute_pending_restart(rows, _STARTED) == []


def test_pending_restart_keeps_the_latest_save_per_key():
    rows = [
        _row("instance_config.update", _diff(("auth.allowed_domain", "a.com", "b.com")), minutes_ago=1, row_id="new"),
        _row("instance_config.update", _diff(("auth.allowed_domain", "", "a.com")), minutes_ago=30, row_id="old"),
    ]
    pending = compute_pending_restart(rows, _STARTED)
    assert len(pending) == 1
    assert datetime.fromisoformat(pending[0].saved_at) > datetime.now(UTC) - timedelta(minutes=5)
    assert pending[0].targets == ["api"]


def test_a_change_saved_back_to_the_running_value_is_not_pending():
    rows = [
        _row("instance_config.update", _diff(("auth.allowed_domain", "a.com", None)), minutes_ago=1),
        _row("instance_config.update", _diff(("auth.allowed_domain", "", "a.com")), minutes_ago=30),
    ]
    assert compute_pending_restart(rows, _STARTED) == []


def test_a_rotated_secret_stays_pending_even_though_both_sides_are_masked():
    rows = [_row("instance_config.update", _diff(("auth.keboola.client_secret", "***", "***")))]
    assert [p.key for p in compute_pending_restart(rows, _STARTED)] == ["auth.keboola.client_secret"]


def test_worker_changes_saved_before_the_api_started_stay_pending_with_restart_acks(monkeypatch):
    monkeypatch.setattr("src.repositories.use_pg", lambda: True)

    class NoRequests:
        def list_recent(self, *, limit):
            return []

    monkeypatch.setattr("src.repositories.process_restart_requests_repo", lambda: NoRequests())
    before_start = _STARTED - timedelta(minutes=10)
    minutes = int((datetime.now(UTC) - before_start).total_seconds() // 60)
    rows = [_row("instance_config.update", _diff(("data_source.type", "local", "keboola")), minutes_ago=minutes)]
    pending = compute_pending_restart(rows, _STARTED, acks=True)
    assert [p.targets for p in pending] == [["scheduler", "worker"]]
    assert compute_pending_restart(rows, _STARTED) == []


def test_a_section_saved_before_a_single_process_restart_is_live_without_an_ack(monkeypatch):
    monkeypatch.setattr("src.repositories.use_pg", lambda: True)
    monkeypatch.setattr("app.startup_guards.is_multi_process", lambda: False)

    class NoRequests:
        def list_recent(self, *, limit):
            return []

    monkeypatch.setattr("src.repositories.process_restart_requests_repo", lambda: NoRequests())
    before_start = _STARTED - timedelta(minutes=10)
    minutes = int((datetime.now(UTC) - before_start).total_seconds() // 60)
    rows = [_row("instance_config.update", _diff(("chat.enabled", False, True)), minutes_ago=minutes)]
    assert compute_pending_restart(rows, _STARTED, acks=True) == []


def test_a_role_split_still_needs_an_ack_for_a_multi_target_section(monkeypatch):
    monkeypatch.setattr("src.repositories.use_pg", lambda: True)
    monkeypatch.setattr("app.startup_guards.is_multi_process", lambda: True)

    class NoRequests:
        def list_recent(self, *, limit):
            return []

    monkeypatch.setattr("src.repositories.process_restart_requests_repo", lambda: NoRequests())
    before_start = _STARTED - timedelta(minutes=10)
    minutes = int((datetime.now(UTC) - before_start).total_seconds() // 60)
    rows = [_row("instance_config.update", _diff(("chat.enabled", False, True)), minutes_ago=minutes)]
    assert [p.key for p in compute_pending_restart(rows, _STARTED, acks=True)] == ["chat.enabled"]


def test_a_redis_backed_multi_replica_cluster_still_needs_an_ack(monkeypatch):
    monkeypatch.setattr("src.repositories.use_pg", lambda: True)
    monkeypatch.setattr("app.startup_guards._coordination_backend", lambda: "redis")

    class NoRequests:
        def list_recent(self, *, limit):
            return []

    monkeypatch.setattr("src.repositories.process_restart_requests_repo", lambda: NoRequests())
    before_start = _STARTED - timedelta(minutes=10)
    minutes = int((datetime.now(UTC) - before_start).total_seconds() // 60)
    rows = [_row("instance_config.update", _diff(("chat.enabled", False, True)), minutes_ago=minutes)]
    assert [p.key for p in compute_pending_restart(rows, _STARTED, acks=True)] == ["chat.enabled"]


def test_a_scheduler_backed_section_still_needs_an_ack_even_single_process(monkeypatch):
    monkeypatch.setattr("src.repositories.use_pg", lambda: True)
    monkeypatch.setattr("app.startup_guards.is_multi_process", lambda: False)

    class NoRequests:
        def list_recent(self, *, limit):
            return []

    monkeypatch.setattr("src.repositories.process_restart_requests_repo", lambda: NoRequests())
    before_start = _STARTED - timedelta(minutes=10)
    minutes = int((datetime.now(UTC) - before_start).total_seconds() // 60)
    rows = [_row("instance_config.update", _diff(("data_source.type", "local", "keboola")), minutes_ago=minutes)]
    pending = compute_pending_restart(rows, _STARTED, acks=True)
    assert [p.targets for p in pending] == [["scheduler", "worker"]]


def test_chat_key_update_is_pending():
    pending = compute_pending_restart([_row("chat.secrets.update", {"changed": ["anthropic_api_key"]})], _STARTED)
    assert [(p.key, p.label, p.area) for p in pending] == [("card:chat-section", "Chat key", "chat")]


def test_pending_restart_drops_items_acknowledged_as_restarting(monkeypatch):
    class FakeRepo:
        def list_recent(self, *, limit):
            at = (datetime.now(UTC) + timedelta(minutes=1)).isoformat()
            return [{"target": t, "requested_at": at, "acks": [{"outcome": "restarting"}]} for t in ("api", "gateway")]

    monkeypatch.setattr("src.repositories.use_pg", lambda: True)
    monkeypatch.setattr("src.repositories.process_restart_requests_repo", lambda: FakeRepo())
    rows = [_row("instance_config.update", _diff(("chat.enabled", False, True)))]
    assert compute_pending_restart(rows, _STARTED) == []


def test_pending_restart_is_kept_on_duckdb(monkeypatch):
    monkeypatch.setattr("src.repositories.use_pg", lambda: False)
    rows = [_row("instance_config.update", _diff(("chat.enabled", False, True)))]
    assert len(compute_pending_restart(rows, _STARTED)) == 1


def test_restart_block_on_duckdb_cannot_restart_and_a_saved_change_shows_up(seeded_app, quiet, monkeypatch):
    from src.repositories import audit_repo, use_pg

    if use_pg():
        pytest.skip("DuckDB-only expectation")
    audit_repo().log(
        user_id="admin1",
        action="instance_config.update",
        resource="instance.yaml",
        params=_diff(("chat.enabled", False, True)),
    )
    body = _overview(seeded_app)
    restart = body["restart"]
    assert restart["can_restart"] is False
    assert restart["reason"]
    assert restart["last_started_at"]
    assert [p["key"] for p in restart["pending"]] == ["chat.enabled"]
    assert body["areas"]["server"] == {"status": "warn", "summary": "Restart needed"}
    assert body["areas"]["chat"]["summary"] in ("On after restart", "Off after restart")


def test_overview_is_audited_as_a_server_config_read(seeded_app, quiet):
    from src.repositories import audit_repo

    _overview(seeded_app)
    rows, _ = audit_repo().query(action="server_config.read", limit=20)
    assert any("overview" in str(r.get("params")) for r in rows)


def _log(action, params, user_id=None):
    from src.repositories import audit_repo

    audit_repo().log(user_id=user_id, action=action, resource="instance.yaml", params=params)


def _history(seeded_app, **query) -> list[dict]:
    response = seeded_app["client"].get(HISTORY_URL, params=query, headers=_auth(seeded_app))
    assert response.status_code == 200, response.text
    return response.json()["entries"]


def test_history_formats_config_diffs_with_layout_labels(seeded_app):
    _log(
        "instance_config.update",
        _diff(
            ("chat.enabled", False, True),
            ("instance.name", "Old", "New Co"),
            ("auth.allowed_domain", "", "example.com"),
            ("auth.keboola.client_secret", "***", "***"),
        ),
    )
    entries = _history(seeded_app)
    assert len(entries) == 1
    items = entries[0]["items"]
    assert f"{FIELDS['chat.enabled']['label']}: off → on" in items
    assert f"{FIELDS['instance.name']['label']}: Old → New Co" in items
    assert f"{FIELDS['auth.allowed_domain']['label']}: not set → example.com" in items
    assert f"{FIELDS['auth.keboola.client_secret']['label']}: updated" in items
    assert entries[0]["area"] is None
    assert entries[0]["at"]


@pytest.mark.parametrize(
    ("path", "before", "after", "expected"),
    [
        pytest.param(
            "agent_conversations.max_open_topics_per_agent",
            None,
            2147483648,
            "not set → 2147483648",
            id="TEAG-918-large-integer",
        ),
        pytest.param(
            "memory.rules_budget_tokens",
            0,
            1500000000000,
            "0 tokens → 1500000000000 tokens",
            id="TEAG-918-legacy-budget",
        ),
        pytest.param("agent_conversations.max_open_topics_per_agent", 20, None, "20 → not set", id="ordinary-and-null"),
        pytest.param(
            "memory.rules_share_organisation",
            0.1234567890123456,
            0.0000001,
            "0.1234567890123456 → 0.0000001",
            id="fraction-precision",
        ),
        pytest.param("memory.rules_budget_tokens", None, 0, "not set → 0 tokens", id="default-budget"),
        pytest.param(
            "data_apps.host_memory_reserve_bytes", None, 322122547, "not set → 0.3 GiB", id="scaled-matches-editor"
        ),
        pytest.param(
            "data_apps.host_memory_reserve_bytes", None, 67108864, "not set → 0.063 GiB", id="scaled-halfway-rounds-up"
        ),
    ],
)
def test_history_retains_saved_numeric_precision(seeded_app, path, before, after, expected):
    _log("instance_config.update", _diff((path, before, after)))
    assert _history(seeded_app)[0]["items"] == [f"{FIELDS[path]['label']}: {expected}"]


def test_history_card_actions_use_fixed_phrases(seeded_app):
    _log("slack.secret.set", {})
    _log("chat.secrets.update", {"changed": ["anthropic_api_key"]})
    _log("process.restart.request", {"target": "worker"})
    _log("slack.secret.read", {})
    items = [i for e in _history(seeded_app) for i in e["items"]]
    assert "Slack secret: updated" in items
    assert "Chat key: updated" in items
    assert "Restart requested: worker" in items
    assert len(items) == 3


def test_history_leaves_out_refused_requests(seeded_app):
    from src.repositories import audit_repo

    saved = audit_repo().log(
        user_id=None, action="ai.key.update", resource="instance.yaml", params={"removed": ["api_key"]}
    )
    for _ in range(4):
        _log("ai.key.update", {"status": 403})
    _log("chat.secrets.update", {"status": 403})
    assert [e["id"] for e in _history(seeded_app, limit=1)] == [saved]
    assert [e["id"] for e in _history(seeded_app)] == [saved]


def test_history_area_filter_and_limit(seeded_app):
    _log("slack.secret.set", {})
    _log("instance_config.update", _diff(("instance.name", "A", "B")))
    _log("chat.secrets.update", {"changed": ["anthropic_api_key"]})
    assert {e["area"] for e in _history(seeded_app, area="integrations")} == {"integrations"}
    assert {e["area"] for e in _history(seeded_app, area="look")} == {"look"}
    assert _history(seeded_app, area="privacy") == []
    assert len(_history(seeded_app)) == 3
    assert len(_history(seeded_app, limit=2)) == 2


def test_history_skips_saves_with_no_changes(seeded_app):
    _log("instance_config.update", {"diff": [], "diff_count": 0})
    assert _history(seeded_app) == []


def test_history_resolves_who_from_the_users_table(seeded_app):
    _log("slack.secret.set", {}, user_id=seeded_app.get("admin_id"))
    entries = _history(seeded_app)
    assert entries[0]["who"]


def test_history_actions_cover_the_card_actions():
    assert "instance_config.update" in HISTORY_ACTIONS
    assert "process.restart.request" in HISTORY_ACTIONS
    assert all(not a.endswith((".read", ".test")) for a in HISTORY_ACTIONS)


def test_history_builder_works_through_the_repository_factory(seeded_app):
    _log("jira.secret.clear", {})
    assert build_history_response().entries[0].items == ["Jira secret: removed"]


def test_history_is_audited_as_a_server_config_read(seeded_app):
    from src.repositories import audit_repo

    _history(seeded_app)
    rows, _ = audit_repo().query(action="server_config.read", limit=20)
    assert any("history" in str(r.get("params")) for r in rows)


def test_a_key_saved_on_the_page_counts_as_an_ai_key(seeded_app, quiet, monkeypatch):
    monkeypatch.setattr("app.instance_config.get_guardrails_llm_provider_ready", lambda: False)
    real = __import__("app.instance_config", fromlist=["get_value"]).get_value

    def saved(*path, default=None):
        return "sk-ant-saved" if path == ("ai", "api_key") else real(*path, default=default)

    monkeypatch.setattr("app.instance_config.get_value", saved)
    assert "ai_key_missing" not in _attention(_overview(seeded_app))

    def env_ref(*path, default=None):
        return "${UNSET_VAR}" if path == ("ai", "api_key") else real(*path, default=default)

    monkeypatch.setattr("app.instance_config.get_value", env_ref)
    assert "ai_key_missing" in _attention(_overview(seeded_app))


TESTS_URL = "/api/admin/server-config/connection-tests"


def test_connection_tests_are_admin_only(seeded_app):
    client = seeded_app["client"]
    analyst = {"Authorization": f"Bearer {seeded_app['analyst_token']}"}
    assert client.get(TESTS_URL).status_code == 401
    assert client.get(TESTS_URL, headers=analyst).status_code == 403
    body = {"connection": "card-chat-section", "ok": True, "text": "Chat can reach the AI company."}
    assert client.post(TESTS_URL, json=body, headers=analyst).status_code == 403


def test_a_recorded_test_is_read_back_and_the_newest_wins(seeded_app):
    client, auth = seeded_app["client"], _auth(seeded_app)
    first = {"connection": "card-source-keboola", "ok": False, "text": "Keboola turned the key down."}
    second = {"connection": "card-source-keboola", "ok": True, "text": "Agnes reached Keboola."}
    assert client.post(TESTS_URL, json=first, headers=auth).status_code == 201
    saved = client.post(TESTS_URL, json=second, headers=auth)
    assert saved.status_code == 201
    assert saved.json()["ok"] is True
    results = client.get(TESTS_URL, headers=auth).json()["results"]
    assert results["card-source-keboola"]["ok"] is True
    assert results["card-source-keboola"]["text"] == "Agnes reached Keboola."
    assert results["card-source-keboola"]["at"]


@pytest.mark.parametrize("connection", ["", "Card With Spaces", "x" * 80, "../etc"])
def test_a_connection_id_must_be_a_card_id(seeded_app, connection):
    body = {"connection": connection, "ok": True, "text": ""}
    response = seeded_app["client"].post(TESTS_URL, json=body, headers=_auth(seeded_app))
    assert response.status_code == 422


def test_history_lines_carry_their_area_and_setting(seeded_app):
    from src.repositories import audit_repo

    audit_repo().log(
        user_id="admin1",
        action="instance_config.update",
        resource="instance.yaml",
        params={"diff": [{"path": "chat.enabled", "before": False, "after": True}]},
    )
    entry = _history(seeded_app)[0]
    assert entry["changes"][0]["key"] == "chat.enabled"
    assert entry["changes"][0]["area"] == "chat"
    assert entry["changes"][0]["text"] == entry["items"][0]


def test_history_lines_for_a_hidden_setting_link_nowhere(seeded_app):
    from src.repositories import audit_repo

    audit_repo().log(
        user_id="admin1",
        action="instance_config.update",
        resource="instance.yaml",
        params={"diff": [{"path": "server.hostname", "before": "", "after": "agnes.example.com"}]},
    )
    change = _history(seeded_app)[0]["changes"][0]
    assert change["key"] is None
    assert change["text"]


def test_only_known_connection_cards_can_be_recorded(seeded_app):
    body = {"connection": "card-not-on-the-page", "ok": True, "text": "Working."}
    r = seeded_app["client"].post(TESTS_URL, json=body, headers=_auth(seeded_app))
    assert r.status_code == 422


def test_recorded_results_never_keep_anything_key_like(seeded_app):
    body = {
        "connection": "card-chat-section",
        "ok": False,
        "text": "Rejected sk-ant-api03-abcdefghijklmnopqrstuvwxyz0123 for this account.",
    }
    r = seeded_app["client"].post(TESTS_URL, json=body, headers=_auth(seeded_app))
    assert r.json()["text"] == "Rejected [hidden] for this account."


def test_a_failed_test_stops_needing_attention_once_its_area_changes(seeded_app, quiet):
    from src.repositories import audit_repo

    body = {"connection": "card-chat-section", "ok": False, "text": "The key was turned down."}
    seeded_app["client"].post(TESTS_URL, json=body, headers=_auth(seeded_app))
    assert "test_failed:card-chat-section" in _attention(_overview(seeded_app))
    audit_repo().log(
        user_id="admin1", action="chat.secrets.update", resource="chat", params={"removed": ["anthropic_api_key"]}
    )
    assert "test_failed:card-chat-section" not in _attention(_overview(seeded_app))


def test_a_failed_google_group_sync_test_needs_attention_only_while_its_switch_is_on(seeded_app):
    client, auth = seeded_app["client"], _auth(seeded_app)

    def switch(on: bool) -> None:
        patch = {"sections": {"features": {"google_group_source": on}}, "confirm_danger": True}
        assert client.post("/api/admin/server-config", json=patch, headers=auth).status_code == 200

    def search_cards() -> set[str]:
        settings = client.get("/api/admin/server-config/settings", headers=auth).json()
        return {card["card_id"] for card in settings["cards"]}

    item = "test_failed:card-google-group-source-section"
    switch(True)
    try:
        body = {"connection": "card-google-group-source-section", "ok": False, "text": "Google turned the key down."}
        client.post(TESTS_URL, json=body, headers=auth)
        assert item in _attention(_overview(seeded_app))
        assert "google-group-source-section" in search_cards()
    finally:
        switch(False)
    assert item not in _attention(_overview(seeded_app))
    assert "google-group-source-section" not in search_cards()


def test_a_test_result_goes_stale_only_when_its_own_connection_changes(seeded_app, quiet):
    from src.repositories import audit_repo

    for connection in (
        "card-chat-section",
        "card-slack-secrets-section",
        "card-source-keboola",
        "card-source-bigquery",
    ):
        body = {"connection": connection, "ok": True, "text": "Working."}
        seeded_app["client"].post(TESTS_URL, json=body, headers=_auth(seeded_app))
    audit_repo().log(user_id="analyst1", action="chat.secrets.update", resource="chat", params={"status": 403})
    results = seeded_app["client"].get(TESTS_URL, headers=_auth(seeded_app)).json()["results"]
    assert results["card-chat-section"]["stale"] is False
    audit_repo().log(
        user_id="admin1", action="chat.secrets.update", resource="chat", params={"changed": ["anthropic_api_key"]}
    )
    audit_repo().log(user_id="admin1", action="jira.secret.set", resource="jira", params={})
    audit_repo().log(
        user_id="admin1",
        action="datasource.secret.set",
        resource="datasource_secret:KEBOOLA_STORAGE_TOKEN",
        params={},
    )
    results = seeded_app["client"].get(TESTS_URL, headers=_auth(seeded_app)).json()["results"]
    assert results["card-chat-section"]["stale"] is True
    assert results["card-slack-secrets-section"]["stale"] is False
    assert results["card-source-keboola"]["stale"] is True
    assert results["card-source-bigquery"]["stale"] is False


def test_only_a_usable_connection_counts_as_connected(seeded_app, monkeypatch):
    from app.api.server_config_overview import _has_connection
    from src.repositories import source_connections_repo

    repo = source_connections_repo()
    repo.create(id="kbc-empty", name="Unfinished", source_type="keboola", config={})
    assert _has_connection("keboola") is False
    repo.create(
        id="kbc-ready",
        name="Sales",
        source_type="keboola",
        config={"stack_url": "https://connection.example.com"},
        token_env="KEBOOLA_STORAGE_TOKEN",
    )
    monkeypatch.delenv("KEBOOLA_STORAGE_TOKEN", raising=False)
    assert _has_connection("keboola") is False
    monkeypatch.setenv("KEBOOLA_STORAGE_TOKEN", "kbc-token")
    assert _has_connection("keboola") is True
    repo.create(id="bq-empty", name="BQ", source_type="bigquery", config={})
    assert _has_connection("bigquery") is False


def test_a_chat_key_does_not_stand_in_for_a_gateway_ai_key(seeded_app, quiet, monkeypatch):
    real = __import__("app.instance_config", fromlist=["get_value"]).get_value

    def gateway(*path, default=None):
        if path == ("ai", "provider"):
            return "openai_compat"
        if path in (("ai", "api_key"), ("ai", "anthropic_api_key")):
            return ""
        return real(*path, default=default)

    monkeypatch.setattr("app.instance_config.get_value", gateway)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-chat-only")
    assert "ai_key_missing" in _attention(_overview(seeded_app))


def test_the_computers_area_says_whether_computers_can_take_a_conversation(monkeypatch):
    from types import SimpleNamespace

    from app.api import server_config_overview as overview
    from app.version import APP_VERSION

    class Runner:
        reachable = False
        images: list[str] = []

        def probe(self):
            if not self.reachable:
                raise OSError("no sidecar")
            return {"kvm": False, "images": self.images}

    runner = Runner()
    rows = [{"status": "running"}, {"status": "hibernated"}]
    monkeypatch.setattr("src.computers.runner_client.runner_client", lambda: runner)
    monkeypatch.setattr("src.repositories.computers_repo", lambda: SimpleNamespace(list_all=lambda: rows))
    docker = SimpleNamespace(provider="docker")
    monkeypatch.setattr(overview, "switch_value", lambda name: False)
    assert overview._computers_area(docker).status == "off"
    monkeypatch.setattr(overview, "switch_value", lambda name: name == "computers")
    assert overview._computers_area(SimpleNamespace(provider="kai-agent")).status == "warn"
    assert "setting computers up" in overview._computers_area(docker).summary
    runner.reachable = True
    runner.images = [f"agnes-computer/{APP_VERSION.replace('+', '_')}"]
    assert overview._computers_area(docker).status == "warn"
    runner.images.append(f"{runner.images[0]}/container")
    assert overview._computers_area(docker).model_dump() == {"status": "ok", "summary": "On, 2 computers, 1 running"}


def _signals(**overrides):
    from app.api.server_config_ai_providers import ProviderSignals

    base = {
        "routing": False,
        "chat_on": False,
        "main_key": False,
        "chat_key": False,
        "chat_keyless": False,
        "named_keys": {},
    }
    return ProviderSignals(**{**base, **overrides})


_ROUTER = {"provider": "openai_compat", "base_url": "https://llm.example.com/v1", "models": ["open-large"]}
_COPILOT_CHAT = {
    "harness": "copilot",
    "copilot": {"conversation": {"model": "open-large"}, "work": {"model": "claude-sonnet-5-5"}},
}


@pytest.mark.parametrize(
    ("config", "signals", "expected"),
    [
        pytest.param({}, {}, [("main", "anthropic", "missing", ["Agnes's own AI calls"])], id="defaults"),
        pytest.param(
            {"ai": {"provider": "vertex", "providers": {"router": _ROUTER}}},
            {"main_key": True},
            [("main", "vertex", "not_needed", ["Agnes's own AI calls"])],
            id="named-providers-hidden-while-routing-off",
        ),
        pytest.param(
            {
                "ai": {
                    "providers": {"router": _ROUTER},
                    "tiers": {"heavy": "open-large", "light": "claude-haiku-4-5"},
                    "routes": {"session_analysis": "heavy", "knowledge_digest": "claude-sonnet-5-5"},
                    "cascades": {"session_analysis": "open-large"},
                    "fallbacks": {"knowledge_digest": "open-large, claude-haiku-4-5"},
                }
            },
            {"routing": True, "main_key": True, "named_keys": {"router": False}},
            [
                (
                    "main",
                    "anthropic",
                    "stored",
                    [
                        "Agnes's own AI calls",
                        "Model tier: light",
                        "Model route: knowledge_digest",
                        "Model fallback: knowledge_digest",
                    ],
                ),
                (
                    "named:router",
                    "openai_compat",
                    "missing",
                    [
                        "Model tier: heavy",
                        "Model route: session_analysis",
                        "Model cascade: session_analysis",
                        "Model fallback: knowledge_digest",
                    ],
                ),
            ],
            id="tiers-routes-cascades-and-fallbacks-go-to-the-provider-serving-their-model",
        ),
        pytest.param(
            {"ai": {"providers": {"router": _ROUTER}}, "chat": {"llm": {"provider": "vertex"}, **_COPILOT_CHAT}},
            {"routing": True, "chat_on": True, "engine": "copilot", "chat_keyless": True},
            [
                ("main", "anthropic", "missing", ["Agnes's own AI calls"]),
                ("named:router", "openai_compat", "unknown", ["Model for chat"]),
                ("chat", "vertex", "not_needed", ["Chat's Claude calls", "Model for agent runs"]),
            ],
            id="chat-row-and-copilot-models",
        ),
        pytest.param(
            {"ai": {"providers": {"router": _ROUTER}}, "chat": _COPILOT_CHAT},
            {"routing": True, "chat_on": True, "engine": "copilot", "chat_key": True, "named_keys": {"router": True}},
            [
                ("main", "anthropic", "missing", ["Agnes's own AI calls"]),
                ("named:router", "openai_compat", "stored", ["Model for chat"]),
                ("chat", "anthropic", "stored", ["Chat's Claude calls", "Model for agent runs"]),
            ],
            id="a-chat-setting-counts-for-its-provider-while-copilot-on-named-providers-is-off",
        ),
        pytest.param(
            {"ai": {"providers": {"router": _ROUTER}}, "chat": _COPILOT_CHAT},
            {
                "routing": True,
                "chat_on": True,
                "engine": "copilot",
                "claude": False,
                "claude_needed": False,
                "named_keys": {"router": True},
            },
            [
                ("main", "anthropic", "missing", ["Agnes's own AI calls"]),
                ("named:router", "openai_compat", "stored", ["Model for chat"]),
            ],
            id="no-chat-row-while-chat-runs-without-claude",
        ),
        pytest.param(
            {"chat": {"llm": {"provider": "main"}}},
            {"chat_on": True, "main_key": True, "chat_key": True, "chat_follows_main": True},
            [("main", "anthropic", "stored", ["Agnes's own AI calls", "Chat's Claude calls"])],
            id="chat-following-the-main-provider-is-one-row",
        ),
        pytest.param(
            {
                "ai": {"providers": {"router": {**_ROUTER, "anthropic_base_url": "https://llm.example.com"}}},
                "chat": {"llm": {"provider": "gateway", "gateway": {"provider": "router"}}},
            },
            {"chat_on": True, "chat_gateway_provider": "router", "named_keys": {"router": True}},
            [
                ("main", "anthropic", "missing", ["Agnes's own AI calls"]),
                ("named:router", "openai_compat", "stored", ["Chat's Claude calls"]),
            ],
            id="a-gateway-provider-carries-chat-and-chat-has-no-row-of-its-own",
        ),
    ],
)
def test_ai_provider_rows_say_what_uses_each_provider(config, signals, expected):
    from app.api.server_config_ai_providers import ai_provider_rows

    rows = ai_provider_rows(config, _signals(**signals))
    assert [(r.id, r.kind, r.key, [u.label for u in r.uses]) for r in rows] == expected


@pytest.mark.parametrize(
    ("config", "main_key", "dispatcher", "blocked"),
    [
        ({}, True, "", None),
        ({}, False, "", "chat_main_provider_no_key"),
        ({"ai": {"provider": "vertex", "vertex": {"project_id": "main-proj"}}}, False, "", None),
        ({"ai": {"provider": "vertex"}}, False, "", "chat_main_provider_no_project"),
        ({"ai": {"provider": "openai"}}, True, "", "chat_main_provider_not_claude"),
        ({"chat": {"llm": {"auth": "workload_identity"}}}, True, "", "chat_main_provider_workload_identity"),
        ({}, True, "http://dispatcher:8600", "chat_main_provider_dispatcher"),
    ],
)
def test_chat_can_follow_the_main_provider_only_when_it_can_run_chat(
    monkeypatch, config, main_key, dispatcher, blocked
):
    from app.api.server_config_ai_providers import chat_main

    monkeypatch.setenv("LLM_DISPATCHER_URL", dispatcher)
    monkeypatch.delenv("ANTHROPIC_VERTEX_PROJECT_ID", raising=False)
    result = chat_main(config, _signals(main_key=main_key))
    assert result.blocked == blocked
    assert (result.reason is None) == (blocked is None)


_CLAUDE = [("claude-haiku-5-5", None), ("claude-sonnet-5-5", None), ("claude-opus-5-5", None)]
_ON = {"routing": True, "runtime": True, "chat_on": True, "engine": "copilot"}
_MIXED = {
    "router": _ROUTER,
    "oai": {"provider": "openai", "models": ["gpt-5-mini"]},
    "gem": {"provider": "google", "models": ["gemini-flash"]},
    "twin": {"provider": "openai_compat", "base_url": "https://two.example.com/v1", "models": ["open-large"]},
}


@pytest.mark.parametrize(
    ("engine", "providers", "switches", "expected"),
    [
        pytest.param("kai-agent", {"router": _ROUTER}, {}, None, id="kai-agent-sets-no-models"),
        pytest.param("claude-code", {"router": _ROUTER}, {}, None, id="claude-code-sets-no-models"),
        pytest.param("copilot", {}, {}, _CLAUDE, id="copilot-claude-only"),
        pytest.param("copilot", {"router": _ROUTER}, {}, [*_CLAUDE, ("open-large", None)], id="all-switches-on"),
        pytest.param(
            "copilot",
            {"router": _ROUTER},
            {"routing": False},
            [*_CLAUDE, ("open-large", "providers_off")],
            id="named-model-needs-routing",
        ),
        pytest.param(
            "copilot",
            {"oai": _MIXED["oai"], "router": _ROUTER},
            {"runtime": False},
            [*_CLAUDE, ("gpt-5-mini", "runtime_off"), ("open-large", None)],
            id="openai-model-needs-the-runtime",
        ),
        pytest.param(
            "copilot",
            _MIXED,
            {},
            [*_CLAUDE, ("gemini-flash", "provider_kind"), ("gpt-5-mini", None), ("open-large", "listed_twice")],
            id="unservable-models-say-why",
        ),
        pytest.param(
            "copilot",
            {"router": _ROUTER},
            {"claude": False},
            [(model, "chat_no_claude_provider") for model, _ in _CLAUDE] + [("open-large", None)],
            id="claude-unavailable-without-a-claude-provider",
        ),
    ],
)
def test_chat_models_offer_what_a_save_accepts(engine, providers, switches, expected):
    from app.api.server_config_ai_providers import chat_models

    config = {"ai": {"providers": providers}, "chat": {"provider": "docker", "harness": engine}}
    chat = chat_models(config, _signals(**{**_ON, "engine": engine, **switches}))
    assert chat.sets_models is (expected is not None)
    assert [(o.id, o.blocked) for o in chat.options] == (expected or [])
    assert all((o.unavailable is None) is (o.blocked is None) for o in chat.options)
    assert (chat.automatic_unavailable is None) is switches.get("claude", True)


def test_a_refused_chat_start_is_read_back_from_the_audit_trail(seeded_app, monkeypatch):
    from app.chat.llm_main import record_claude_gate, start_refused_without_claude

    assert start_refused_without_claude() is False
    record_claude_gate(refused=True)
    assert start_refused_without_claude() is True
    record_claude_gate(refused=False)
    assert start_refused_without_claude() is False


@pytest.mark.parametrize(
    ("model", "key", "refused"),
    [
        ("claude-sonnet-5-5", "", True),
        ("claude-sonnet-5-5", "sk-ant", False),
        ("open-large", "", False),
        (None, "", False),
    ],
)
def test_an_agent_cannot_be_pinned_to_claude_while_chat_has_no_claude_provider(
    e2e_env, monkeypatch, model, key, refused
):
    import yaml

    from app import instance_config
    from app.api.server_config_ai_providers import claude_model_refusal

    config = {
        "ai": {"providers": {"router": _ROUTER}},
        "chat": {"enabled": True, "provider": "docker", "harness": "copilot"},
    }
    (e2e_env["data_dir"] / "state" / "instance.yaml").write_text(yaml.dump(config))
    instance_config._instance_config = None
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    if key:
        monkeypatch.setenv("ANTHROPIC_API_KEY", key)
    reason = claude_model_refusal(model)
    assert (reason is not None) is refused
    if refused:
        assert "no Claude provider" in reason
