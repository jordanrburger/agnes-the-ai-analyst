from __future__ import annotations

import pytest
import sqlalchemy as sa

from app.api.tokens import CreateTokenRequest, mint_pat
from app.api.v2_sample import build_sample
from app.api.v2_schema import build_schema
from app.auth.session_principal import (
    AgentPrincipal,
    DataAppViewerPrincipal,
    SessionPrincipal,
)
from app.chat.types import Surface
from connectors.internal.access import INTERNAL_TABLES, is_aggregate_table
from connectors.internal.registry import (
    MAINTAINER_GROUP,
    OPS_PACKAGE_SLUG,
    USAGE_PACKAGE_SLUG,
    ensure_internal_package_seeded,
    ensure_internal_tables_registered,
)
from src.agent_scope_intersection import reach_resolver
from src.db_pg import get_engine
from src.observability.llm_context import PERSONAL_PURPOSES, LlmCallContext
from src.observability.llm_record import build_record
from src.rbac import can_access_table, get_accessible_tables
from src.repositories import (
    chat_session_repo,
    data_packages_repo,
    llm_calls_repo,
    resource_grants_repo,
    table_registry_repo,
    user_group_members_repo,
    user_groups_repo,
    users_repo,
)

pytestmark = pytest.mark.pg_only

LLM_DAILY = "agnes_ops_llm_daily"
FORBIDDEN_COLUMNS = {
    "user_id",
    "username",
    "email",
    "session_file",
    "cwd",
    "client_ip",
    "title",
    "body",
    "params",
    "path",
    "statement",
    "subject",
    "question",
    "evidence_quote",
    "task_summary",
    "task_label",
    "improvement_suggestion",
    "explicit_feedback",
    "prompt",
    "message",
    "name",
    "reason",
    "error",
}


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _query(app, token: str, sql: str):
    return app["client"].post("/api/query", json={"sql": sql}, headers=_auth(token))


@pytest.fixture
def switch_on(monkeypatch):
    from app import switches

    real = switches.switch_value
    monkeypatch.setattr(switches, "switch_value", lambda name: True if name == "maintainer_ops" else real(name))


def _boot() -> None:
    ensure_internal_package_seeded(newly_registered=ensure_internal_tables_registered())


def _call(
    *,
    user_id: str,
    purpose: str = "chat_turn",
    status: str = "ok",
    error_type: str | None = None,
    model: str = "claude-sonnet-5",
    turn_id: str | None = None,
    session_id: str | None = None,
) -> dict:
    record = build_record(
        kind="completion",
        context=LlmCallContext(
            user_id=user_id, workload="chat", purpose=purpose, turn_id=turn_id, session_id=session_id
        ),
        provider="anthropic",
        upstream="anthropic",
        model_requested=model,
        model_response=None,
        usage={"input_tokens": 10, "output_tokens": 20},
        latency_ms=100,
        status=status,
        error_type=error_type,
    )
    return record.to_row()


def _maintainer(app, kind: str = "service") -> tuple[str, str]:
    group = user_groups_repo().get_by_name(MAINTAINER_GROUP)
    if kind == "human":
        user_group_members_repo().add_member("analyst1", group["id"], source="admin", added_by="test")
        return app["analyst_token"], "analyst1"
    users_repo().create_service_account(id="ops-bot", email="ops-bot@service.local", name="Ops bot")
    user_group_members_repo().add_member("ops-bot", group["id"], source="admin", added_by="test")
    return mint_pat("ops-bot", "ops-bot@service.local", CreateTokenRequest(name="ops")).token, "ops-bot"


def _maintainer_token(app=None, kind: str = "service") -> str:
    return _maintainer(app, kind)[0]


def _grant_usage_package_to(user_id: str) -> None:
    group = user_groups_repo().create(name="usage-readers", description="test", created_by="test")
    user_group_members_repo().add_member(user_id, group["id"], source="admin", added_by="test")
    usage = data_packages_repo().get_by_slug(USAGE_PACKAGE_SLUG)
    resource_grants_repo().create(
        group_id=group["id"],
        resource_type="data_package",
        resource_id=usage["id"],
        assigned_by="test",
        requirement="required",
    )


def test_maintainer_service_account_reads_aggregates_only(seeded_app_both, switch_on):
    _boot()
    personal_purposes = [*sorted(PERSONAL_PURPOSES), "personal_future_pass"]
    llm_calls_repo().insert_batch(
        [
            _call(user_id="analyst1"),
            _call(user_id="admin1"),
            _call(user_id="analyst1", status="error", error_type="ConnectionError"),
            _call(user_id="analyst1", status="error", error_type="could not parse alice@example.com's table"),
            *[_call(user_id="analyst1", purpose=p) for p in personal_purposes],
            _call(user_id="analyst1", purpose="model_labels", model="claude-haiku-4-5@20251001"),
            _call(user_id="analyst1", purpose="model_labels", model="alice@example.com"),
            _call(user_id="analyst1", purpose="model_labels", model="alice@20251001"),
            _call(user_id="analyst1", purpose="model_labels", model="claude-alice.smith@20251001"),
        ]
    )
    token = _maintainer_token(seeded_app_both)

    resp = _query(
        seeded_app_both,
        token,
        "SELECT purpose, error_type, SUM(calls) AS calls FROM agnes_ops_llm_daily GROUP BY ALL ORDER BY 1, 2",
    )

    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["row_scope"] is None
    rows = {(r[0], r[1]): r[2] for r in body["rows"]}
    assert rows[("chat_turn", None)] == 2
    assert rows[("chat_turn", "ConnectionError")] == 1
    assert rows[("chat_turn", "other")] == 1
    assert rows[("personal_memory", None)] == len(personal_purposes)
    assert {r[0] for r in body["rows"]}.isdisjoint(personal_purposes)
    labels = _query(
        seeded_app_both,
        token,
        "SELECT model, SUM(calls) FROM agnes_ops_llm_daily WHERE purpose = 'model_labels' GROUP BY 1 ORDER BY 1",
    ).json()["rows"]
    assert [(r[0], r[1]) for r in labels] == [("claude-haiku-4-5@20251001", 1), ("other", 3)]

    activity = _query(
        seeded_app_both, token, "SELECT COALESCE(SUM(active_users), 0), SUM(n) FROM agnes_ops_active_users_daily"
    ).json()
    assert activity["rows"][0][0] == 0
    assert activity["rows"][0][1] >= 1

    summary = _query(seeded_app_both, token, "SELECT accounts_total, persons FROM agnes_ops_users_summary").json()
    assert summary["rows"] == [[users_repo().count_all(), users_repo().count_people()]]
    assert summary["rows"][0][0] > summary["rows"][0][1]


@pytest.mark.parametrize("kind", ["service", "human"])
def test_maintainer_cannot_read_per_user_tables(seeded_app_both, switch_on, kind):
    _boot()
    llm_calls_repo().insert_batch([_call(user_id="analyst1")])
    token = _maintainer_token(seeded_app_both, kind)

    resp = _query(seeded_app_both, token, "SELECT COUNT(*) FROM agnes_llm_calls")

    assert resp.status_code == 403, resp.text
    assert USAGE_PACKAGE_SLUG in resp.json()["detail"]


@pytest.mark.parametrize("kind", ["service", "human"])
def test_maintainer_with_the_usage_package_still_sees_only_own_rows(seeded_app_both, switch_on, kind):
    _boot()
    llm_calls_repo().insert_batch([_call(user_id="analyst1"), _call(user_id="admin1"), _call(user_id="admin1")])
    token, user_id = _maintainer(seeded_app_both, kind)
    _grant_usage_package_to(user_id)

    resp = _query(seeded_app_both, token, "SELECT COUNT(*) FROM agnes_llm_calls")

    assert resp.status_code == 200, resp.text
    assert resp.json()["rows"] == [[1 if kind == "human" else 0]]


@pytest.mark.parametrize("kind", ["service", "human"])
def test_non_member_is_refused_and_told_how_to_get_access(seeded_app_both, switch_on, kind):
    _boot()
    if kind == "service":
        users_repo().create_service_account(id="other-bot", email="other-bot@service.local", name="Other bot")
        token = mint_pat("other-bot", "other-bot@service.local", CreateTokenRequest(name="other")).token
    else:
        token = seeded_app_both["analyst_token"]

    for table in (t for t in INTERNAL_TABLES if is_aggregate_table(t.registry_id)):
        resp = _query(seeded_app_both, token, f"SELECT COUNT(*) FROM {table.registry_id}")
        assert resp.status_code == 403, (table.registry_id, resp.text)
        assert MAINTAINER_GROUP in resp.json()["detail"]


def test_no_ops_view_has_a_per_user_or_text_column(seeded_app_both, switch_on):
    _boot()
    aggregate = [t for t in INTERNAL_TABLES if is_aggregate_table(t.registry_id)]
    assert aggregate

    with get_engine().connect() as conn:
        for table in aggregate:
            columns = {
                r[0]
                for r in conn.execute(
                    sa.text("SELECT column_name FROM information_schema.columns WHERE table_name = :t"),
                    {"t": table.source_table},
                )
            }
            assert columns, table.registry_id
            assert columns == set(table.column_descriptions), table.registry_id
            assert not columns & FORBIDDEN_COLUMNS, table.registry_id


@pytest.mark.parametrize("kind", ["service", "human"])
def test_maintainer_reads_every_ops_table(seeded_app_both, switch_on, kind):
    _boot()
    token = _maintainer_token(seeded_app_both, kind)

    for table in (t for t in INTERNAL_TABLES if is_aggregate_table(t.registry_id)):
        resp = _query(seeded_app_both, token, f"SELECT * FROM {table.registry_id}")
        assert resp.status_code == 200, (table.registry_id, resp.text)
        assert resp.json()["row_scope"] is None
        assert set(resp.json()["columns"]) == set(table.column_descriptions), table.registry_id


def test_per_row_views_never_carry_free_text_or_personal_calls(seeded_app_both, switch_on):
    _boot()
    personal = min(PERSONAL_PURPOSES)
    llm_calls_repo().insert_batch(
        [
            _call(user_id="analyst1", status="error", error_type="could not parse alice@example.com's table"),
            _call(user_id="analyst1", status="error", error_type="ConnectionError"),
            _call(user_id="analyst1", status="error", error_type="ConnectionError", purpose=personal),
        ]
    )
    with get_engine().begin() as conn:
        conn.execute(
            sa.text(
                'INSERT INTO audit_log (id, "timestamp", user_id, action, resource, result, correlation_id) VALUES '
                "('a1', now(), 'analyst1', 'table.read', 'my secret plan', 'error: bad alice@example.com', 'corr-1'), "
                "('a2', now(), 'analyst1', 'table.read', 'table:orders', 'denied', 'corr-2')"
            )
        )
    token = _maintainer_token(seeded_app_both)

    errors = _query(seeded_app_both, token, "SELECT error_type FROM agnes_ops_llm_errors_recent ORDER BY 1").json()
    calls = _query(seeded_app_both, token, "SELECT purpose FROM agnes_ops_llm_calls_recent").json()
    audit = _query(
        seeded_app_both, token, "SELECT result, resource, correlation_id FROM agnes_ops_audit_errors_recent ORDER BY 3"
    ).json()

    assert errors["rows"] == [["ConnectionError"], ["other"]]
    assert personal not in {r[0] for r in calls["rows"]}
    assert len(calls["rows"]) == 2
    assert audit["rows"] == [["other", None, "corr-1"], ["denied", "table", "corr-2"]]


def test_turn_outcomes_and_error_links(seeded_app_both, switch_on):
    _boot()
    sessions = chat_session_repo()
    sessions.create_session(user_email="analyst1@example.com", surface=Surface.WEB, session_id="s-open")
    sessions.create_session(
        user_email="analyst1@example.com", surface=Surface.WEB, session_id="s-private", private=True
    )
    with get_engine().begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO chat_turns (chat_id, turn_id, seq, generation, user_email, exec_state, outcome, "
                "outcome_reason, outcome_at, created_at) VALUES "
                "('s-open', 't-open', 1, 1, 'analyst1@example.com', 'ended', 'failed', 'engine_error: bob', "
                "now(), now() - interval '5 seconds'), "
                "('s-private', 't-private', 1, 1, 'analyst1@example.com', 'ended', 'failed', 'x', now(), now())"
            )
        )
    llm_calls_repo().insert_batch(
        [
            _call(user_id="analyst1", purpose="completion", status="error", turn_id="t-open", session_id="s-open"),
            _call(user_id="analyst1", purpose="completion", turn_id="t-open", session_id="s-open"),
            _call(user_id="analyst1", purpose="memory_check", status="error"),
            _call(
                user_id="analyst1", purpose="completion", status="error", turn_id="t-private", session_id="s-private"
            ),
        ]
    )
    token = _maintainer_token(seeded_app_both)

    turns = _query(
        seeded_app_both,
        token,
        "SELECT turn_id, session_id, outcome, outcome_reason, calls, failed_calls, model, input_tokens, output_tokens "
        "FROM agnes_ops_turn_outcomes_recent",
    ).json()
    links = _query(
        seeded_app_both,
        token,
        "SELECT turn_id, calls_same_purpose_in_turn, ok_after FROM agnes_ops_llm_error_links_recent "
        "ORDER BY turn_id NULLS LAST",
    ).json()

    daily = _query(
        seeded_app_both,
        token,
        "SELECT outcome, outcome_reason, turns, turns_with_failed_calls, calls, failed_calls "
        "FROM agnes_ops_turn_outcomes_daily",
    ).json()

    assert turns["rows"] == [["t-open", "s-open", "failed", "other", 2, 1, "claude-sonnet-5", 20, 40]]
    assert daily["rows"] == [["failed", "other", 1, 1, 2, 1]]
    assert links["rows"] == [
        ["t-open", 2, 1],
        [None, None, None],
        [None, None, None],
    ]


def test_cost_columns_and_check_cost_views(seeded_app_both, switch_on):
    _boot()
    usage = {"input_tokens": 10, "output_tokens": 20, "cache_read_tokens": 400, "cache_creation_tokens": 50}

    def cached_call(batch: bool) -> dict:
        return build_record(
            kind="completion",
            context=LlmCallContext(user_id="analyst1", workload="session_analysis", purpose="cached_probe"),
            provider="anthropic",
            upstream="anthropic",
            model_requested="claude-sonnet-5",
            model_response=None,
            usage=usage,
            latency_ms=100,
            status="ok",
            batch=batch,
        ).to_row()

    calls = [cached_call(False), cached_call(True)]
    llm_calls_repo().insert_batch(calls)
    cache_cost = sum(
        (400 * c["priced_as"]["cache_read_per_mtok"] + 50 * c["priced_as"]["cache_write_per_mtok"])
        / 1_000_000
        * c["priced_as"]["batch_multiplier"]
        for c in calls
    )
    with get_engine().begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO improvement_proposals (id, action, status, subject, payload) VALUES "
                "('prop-org', 'create', 'unverified', 's', CAST('{\"scope\": \"all\"}' AS jsonb)), "
                "('prop-own', 'create', 'unverified', 's', CAST('{\"scope\": \"user:analyst1\"}' AS jsonb))"
            )
        )
        conn.execute(
            sa.text(
                "INSERT INTO memory_checks (id, question, expectations, origin, proposal_id, status, runs_per_check) "
                "VALUES ('chk-org', 'q', CAST('{}' AS jsonb), 'authored', 'prop-org', 'active', 3), "
                "('chk-own', 'q', CAST('{}' AS jsonb), 'authored', 'prop-own', 'active', 3)"
            )
        )
        conn.execute(
            sa.text(
                "INSERT INTO memory_check_evaluations (id, proposal_id, trigger, status, runs_per_arm, margin, "
                "baseline_rate, candidate_rate, cost_usd) VALUES "
                "('ev-org', 'prop-org', 'proposal', 'unverified', 3, 0.1, 0, 0, 0.5), "
                "('ev-own', 'prop-own', 'proposal', 'unverified', 3, 0.1, 0, 0, 9)"
            )
        )
        conn.execute(
            sa.text(
                "INSERT INTO memory_check_runs (id, evaluation_id, check_id, arm, role, passes, attempts) VALUES "
                "('run-org', 'ev-org', 'chk-org', 'baseline', 'proposal', 0, 3), "
                "('run-org-c', 'ev-org', 'chk-org', 'candidate', 'proposal', 0, 2), "
                "('run-own', 'ev-own', 'chk-own', 'baseline', 'proposal', 0, 3)"
            )
        )
    token = _maintainer_token(seeded_app_both)

    daily = _query(
        seeded_app_both,
        token,
        "SELECT calls, cache_read_tokens, cache_creation_tokens, provider, batch_calls, cache_cost_usd "
        "FROM agnes_ops_llm_daily WHERE purpose = 'cached_probe'",
    ).json()
    recent = _query(
        seeded_app_both,
        token,
        "SELECT batch, cache_read_tokens, provider FROM agnes_ops_llm_calls_recent "
        "WHERE purpose = 'cached_probe' ORDER BY batch",
    ).json()
    proposals = _query(
        seeded_app_both,
        token,
        "SELECT id, check_evaluations, check_runs_per_arm, check_attempts, check_cost_usd, "
        "check_samples_baseline, check_samples_candidate FROM agnes_ops_proposals_recent",
    ).json()
    checks = _query(
        seeded_app_both,
        token,
        "SELECT trigger_kind, status, evaluations, no_signal, attempts, cost_usd FROM agnes_ops_memory_checks_daily",
    ).json()

    assert daily["rows"] == [[2, 800, 100, "anthropic", 1, pytest.approx(cache_cost, abs=1e-6)]]
    assert recent["rows"] == [[False, 400, "anthropic"], [True, 400, "anthropic"]]
    assert proposals["rows"] == [["prop-org", 1, 3, 5, 0.5, 3, 2]]
    assert checks["rows"] == [["proposal", "unverified", 1, 1, 5, 0.5]]


def test_memory_views_show_organisation_memory_only(seeded_app_both, switch_on):
    _boot()
    with get_engine().begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO memory_signals (id, source, thread_id, signal_ordinal, prompt_version, signal_kind, subject, "
                "statement, origin, owner_user_id) VALUES "
                "('sig-org', 'chat', 't1', 0, 5, 'correction', 'secret subject', 'secret statement', 'session_analysis', NULL), "
                "('sig-own', 'chat', 't2', 0, 6, 'correction', 'mine', 'mine', 'personal_capture', 'analyst1'), "
                "('sig-orphan', 'chat', 't3', 0, 6, 'correction', 'mine', 'mine', 'personal_capture', NULL)"
            )
        )
        conn.execute(sa.text("UPDATE memory_signals SET consumed_by_proposal_id = 'prop-own' WHERE id = 'sig-org'"))
        conn.execute(
            sa.text(
                "INSERT INTO improvement_proposals (id, action, status, subject, payload) VALUES "
                "('prop-org', 'create', 'unverified', 'secret subject', "
                'CAST(\'{"scope": "all", "title": "secret title"}\' AS jsonb)), '
                "('prop-own', 'create', 'unverified', 'mine', CAST('{\"scope\": \"user:analyst1\"}' AS jsonb))"
            )
        )
        conn.execute(
            sa.text(
                "INSERT INTO improvement_proposals (id, action, status, subject, payload) VALUES "
                "('prop-gone', 'create', 'unverified', 'mine', CAST('{\"scope\": \"user:analyst1\"}' AS jsonb))"
            )
        )
        conn.execute(
            sa.text(
                "INSERT INTO memory_items (id, current_revision, provenance, scope_kind, scope_user_id) VALUES "
                "('item-org', 1, 'session', 'all', NULL), ('item-own', 1, 'session', 'user', 'analyst1')"
            )
        )
        conn.execute(
            sa.text(
                "INSERT INTO memory_item_revisions (id, item_id, revision, title, statement, scope, proposal_id) VALUES "
                "('rev-org', 'item-org', 1, 'secret title', 'secret statement', 'all', 'prop-org'), "
                "('rev-own', 'item-own', 1, 'mine', 'mine', 'user:analyst1', 'prop-own')"
            )
        )
        conn.execute(
            sa.text(
                "INSERT INTO memory_checks (id, question, expectations, origin, proposal_id, item_id, status, "
                "runs_per_check) VALUES "
                "('chk-org', 'q', CAST('{}' AS jsonb), 'authored', 'prop-org', NULL, 'active', 1), "
                "('chk-own', 'q', CAST('{}' AS jsonb), 'authored', 'prop-own', NULL, 'active', 1), "
                "('chk-mixed', 'q', CAST('{}' AS jsonb), 'authored', 'prop-own', 'item-org', 'active', 1), "
                "('chk-gone', 'q', CAST('{}' AS jsonb), 'authored', 'prop-gone', NULL, 'active', 1), "
                "('chk-none', 'q', CAST('{}' AS jsonb), 'authored', NULL, NULL, 'active', 1)"
            )
        )
        conn.execute(sa.text("DELETE FROM improvement_proposals WHERE id = 'prop-gone'"))
        conn.execute(
            sa.text(
                "INSERT INTO memory_item_usage (source, thread_id, item_id, revision, kind) VALUES "
                "('chat', 'u1', 'item-org', 1, 'delivered'), ('chat', 'u2', 'item-own', 1, 'delivered')"
            )
        )
    token = _maintainer_token(seeded_app_both)

    signals = _query(seeded_app_both, token, "SELECT id FROM agnes_ops_signals_recent").json()
    counts = _query(seeded_app_both, token, "SELECT SUM(n) FROM agnes_ops_signal_counts").json()
    proposals = _query(seeded_app_both, token, "SELECT id, scope FROM agnes_ops_proposals_recent").json()
    items = _query(seeded_app_both, token, "SELECT id, scope, proposal_id FROM agnes_ops_memory_items_recent").json()
    checks = _query(seeded_app_both, token, "SELECT id FROM agnes_ops_memory_checks_active ORDER BY 1").json()
    consumed = _query(seeded_app_both, token, "SELECT consumed_by_proposal_id FROM agnes_ops_signals_recent").json()
    delivered = _query(
        seeded_app_both, token, "SELECT SUM(items_delivered) FROM agnes_ops_memory_delivered_daily"
    ).json()

    assert signals["rows"] == [["sig-org"]]
    assert counts["rows"] == [[1]]
    assert proposals["rows"] == [["prop-org", "all"]]
    assert items["rows"] == [["item-org", "all", "prop-org"]]
    assert checks["rows"] == [["chk-org"]]
    assert consumed["rows"] == [[None]]
    assert delivered["rows"] == [[1]]


def test_usage_package_never_carries_an_ops_table(seeded_app_both, switch_on):
    ops_ids = {t.registry_id for t in INTERNAL_TABLES if is_aggregate_table(t.registry_id)}
    _boot()
    usage = data_packages_repo().get_by_slug(USAGE_PACKAGE_SLUG)
    assert {t["id"] for t in data_packages_repo().list_tables(usage["id"])}.isdisjoint(ops_ids)

    ensure_internal_package_seeded(newly_registered={t.registry_id for t in INTERNAL_TABLES})

    assert {t["id"] for t in data_packages_repo().list_tables(usage["id"])}.isdisjoint(ops_ids)
    ops = data_packages_repo().get_by_slug(OPS_PACKAGE_SLUG)
    assert {t["id"] for t in data_packages_repo().list_tables(ops["id"])} == ops_ids


def test_switch_off_registers_nothing_and_refuses_an_admin(seeded_app_both):
    _boot()

    assert table_registry_repo().get(LLM_DAILY) is None
    assert data_packages_repo().get_by_slug(OPS_PACKAGE_SLUG) is None
    assert user_groups_repo().get_by_name(MAINTAINER_GROUP) is None
    resp = _query(seeded_app_both, seeded_app_both["admin_token"], f"SELECT COUNT(*) FROM {LLM_DAILY}")
    assert resp.status_code == 403, resp.text


def test_a_group_already_named_maintainer_is_not_granted_ops_data(seeded_app_both, switch_on):
    mine = user_groups_repo().create(name=MAINTAINER_GROUP, description="mine", created_by="admin@test.com")

    _boot()

    ops = data_packages_repo().get_by_slug(OPS_PACKAGE_SLUG)
    assert ops is not None
    assert not resource_grants_repo().has_grant([mine["id"]], "data_package", ops["id"], include_everyone=False)
    assert not user_groups_repo().get(mine["id"])["is_system"]


def test_seeded_maintainer_group_starts_empty_and_holds_the_ops_package(seeded_app_both, switch_on):
    _boot()
    _boot()

    group = user_groups_repo().get_by_name(MAINTAINER_GROUP)
    ops = data_packages_repo().get_by_slug(OPS_PACKAGE_SLUG)
    assert group["is_system"]
    assert user_group_members_repo().count_members(group["id"]) == 0
    grants = resource_grants_repo().list_all(resource_type="data_package", group_id=group["id"])
    assert [(g["resource_id"], g["requirement"], g["source"]) for g in grants] == [
        (ops["id"], "required", "system_seed")
    ]


def test_principals_of_a_maintainer_are_refused_every_ops_table(seeded_app_both, switch_on):
    _boot()
    group = user_groups_repo().get_by_name(MAINTAINER_GROUP)
    user_group_members_repo().add_member("analyst1", group["id"], source="admin", added_by="test")
    ops_ids = {t.registry_id for t in INTERNAL_TABLES if is_aggregate_table(t.registry_id)}
    reach = reach_resolver(None)("analyst1", "table")
    assert ops_ids <= set(reach)
    intersection = {"table": frozenset(reach)}
    principals = [
        SessionPrincipal(
            session_id="s",
            participant_user_ids=["analyst1"],
            participant_emails=["analyst@test.com"],
            intersection=intersection,
        ),
        AgentPrincipal(
            session_id="s",
            agent_id="a",
            owner_user_id="analyst1",
            owner_email="analyst@test.com",
            intersection=intersection,
        ),
        DataAppViewerPrincipal(
            slug="app",
            app_id="app1",
            owner_user_id="analyst1",
            owner_email="analyst@test.com",
            viewer_user_id="analyst1",
            viewer_email="analyst@test.com",
            intersection=intersection,
        ),
    ]
    for principal in principals:
        assert ops_ids.isdisjoint(get_accessible_tables(principal)), type(principal).__name__
        for table_id in ops_ids:
            assert not can_access_table(principal, table_id), (type(principal).__name__, table_id)
        with pytest.raises(PermissionError):
            build_sample(None, principal, LLM_DAILY, n=2, bq=None)
        with pytest.raises(PermissionError):
            build_schema(None, principal, LLM_DAILY, bq=None)


def test_a_mixed_query_labels_only_the_caller_scoped_tables(seeded_app_both, switch_on):
    _boot()
    token, user_id = _maintainer(seeded_app_both, "human")
    _grant_usage_package_to(user_id)

    mixed = _query(seeded_app_both, token, "SELECT 1 FROM agnes_ops_llm_daily, agnes_sessions LIMIT 1").json()
    ops_only = _query(seeded_app_both, token, "SELECT 1 FROM agnes_ops_llm_daily").json()

    assert mixed["row_scope"]["policied_tables"] == ["agnes_sessions"]
    assert "agnes_ops_llm_daily" not in mixed["row_scope"]["note"]
    assert ops_only["row_scope"] is None


def test_a_failure_between_the_group_and_its_grant_creates_neither(seeded_app_both, switch_on, monkeypatch):
    def fail(self, *args, **kwargs):
        raise RuntimeError("grant write failed")

    with monkeypatch.context() as patched:
        patched.setattr(type(resource_grants_repo()), "create", fail)
        _boot()

    assert user_groups_repo().get_by_name(MAINTAINER_GROUP) is None

    _boot()
    group = user_groups_repo().get_by_name(MAINTAINER_GROUP)
    ops = data_packages_repo().get_by_slug(OPS_PACKAGE_SLUG)
    assert resource_grants_repo().has_grant([group["id"]], "data_package", ops["id"], include_everyone=False)


def test_a_revoked_maintainer_grant_stays_revoked_even_on_an_empty_group(seeded_app_both, switch_on):
    _boot()
    group = user_groups_repo().get_by_name(MAINTAINER_GROUP)
    ops = data_packages_repo().get_by_slug(OPS_PACKAGE_SLUG)
    for grant in resource_grants_repo().list_all(group_id=group["id"]):
        resource_grants_repo().delete(grant["id"])

    _boot()
    _boot()

    assert not resource_grants_repo().has_grant([group["id"]], "data_package", ops["id"], include_everyone=False)
