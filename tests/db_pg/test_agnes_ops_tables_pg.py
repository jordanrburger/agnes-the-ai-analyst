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
PER_USER_COLUMNS = {
    "id",
    "user_id",
    "username",
    "email",
    "session_id",
    "session_file",
    "turn_id",
    "trace_id",
    "span_id",
    "correlation_id",
    "client_ip",
    "cwd",
    "title",
    "body",
    "params",
    "resource",
    "path",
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


def _call(*, user_id: str, purpose: str = "chat_turn", status: str = "ok", error_type: str | None = None) -> dict:
    record = build_record(
        kind="completion",
        context=LlmCallContext(user_id=user_id, workload="chat", purpose=purpose),
        provider="anthropic",
        upstream="anthropic",
        model_requested="claude-sonnet-5",
        model_response=None,
        usage={"input_tokens": 10, "output_tokens": 20},
        latency_ms=100,
        status=status,
        error_type=error_type,
    )
    return record.to_row()


def _maintainer_token() -> str:
    users_repo().create_service_account(id="ops-bot", email="ops-bot@service.local", name="Ops bot")
    group = user_groups_repo().get_by_name(MAINTAINER_GROUP)
    user_group_members_repo().add_member("ops-bot", group["id"], source="admin", added_by="test")
    return mint_pat("ops-bot", "ops-bot@service.local", CreateTokenRequest(name="ops")).token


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
        ]
    )
    token = _maintainer_token()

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

    activity = _query(
        seeded_app_both, token, "SELECT COALESCE(SUM(active_users), 0), SUM(n) FROM agnes_ops_active_users_daily"
    ).json()
    assert activity["rows"][0][0] == 0
    assert activity["rows"][0][1] >= 1

    summary = _query(seeded_app_both, token, "SELECT accounts_total, persons FROM agnes_ops_users_summary").json()
    assert summary["rows"] == [[users_repo().count_all(), users_repo().count_people()]]
    assert summary["rows"][0][0] > summary["rows"][0][1]


def test_maintainer_cannot_read_per_user_tables(seeded_app_both, switch_on):
    _boot()
    llm_calls_repo().insert_batch([_call(user_id="analyst1")])
    token = _maintainer_token()

    resp = _query(seeded_app_both, token, "SELECT COUNT(*) FROM agnes_llm_calls")

    assert resp.status_code == 403, resp.text
    assert USAGE_PACKAGE_SLUG in resp.json()["detail"]


def test_non_member_is_refused_and_told_how_to_get_access(seeded_app_both, switch_on):
    _boot()

    resp = _query(seeded_app_both, seeded_app_both["analyst_token"], f"SELECT COUNT(*) FROM {LLM_DAILY}")

    assert resp.status_code == 403, resp.text
    assert MAINTAINER_GROUP in resp.json()["detail"]


def test_no_ops_view_has_a_per_user_column(seeded_app_both, switch_on):
    _boot()
    aggregate = [t for t in INTERNAL_TABLES if is_aggregate_table(t.registry_id)]
    assert len(aggregate) == 8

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
            assert not columns & PER_USER_COLUMNS, table.registry_id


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
