from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.auth.jwt import create_access_token, verify_token
from app.auth.scoring_identity import ScoringAuthorityLost, ScoringBinding, revalidate
from src.source_access.session_origin import BRAIN_SCORE_HINT

pytestmark = pytest.mark.pg_only

INITIATOR = "admin1"
PERSONA = "analyst1"
SECOND_PERSONA = "viewer1"
TOOL_ID = "src_crm.crm_query"
WRITE_TOOL_ID = "src_shared.update_note"
UNMARKED_TOOL_ID = "src_shared.list_notes"
READ_TOOL_ID = "src_shared.read_note"


def _admin_group_id() -> str:
    from src.repositories import user_groups_repo

    return next(g["id"] for g in user_groups_repo().list_all() if g["name"] == "Admin")


def remove_admin_membership(user_id: str) -> None:
    from src.repositories import user_group_members_repo

    user_group_members_repo().remove_member(user_id, _admin_group_id())


def restore_admin_membership(user_id: str) -> None:
    from src.repositories import user_group_members_repo

    user_group_members_repo().add_member(user_id, _admin_group_id(), source="system_seed")


def _seed_tables() -> None:
    from src.db import close_analytics_db, get_analytics_db
    from src.repositories import (
        data_packages_repo,
        resource_grants_repo,
        table_registry_repo,
        user_group_members_repo,
        user_groups_repo,
    )

    registry = table_registry_repo()
    registry.register(id="orders", name="orders", source_type="local", query_mode="local", server_only=True)
    registry.register(id="salaries", name="salaries", source_type="local", query_mode="local", server_only=True)
    registry.set_access_policy("orders", "SELECT * FROM orders WHERE region_owner = $user_email", None, "t")
    conn = get_analytics_db()
    conn.execute("CREATE OR REPLACE TABLE orders (id INTEGER, region_owner VARCHAR)")
    conn.executemany(
        "INSERT INTO orders VALUES (?, ?)", [(1, "analyst@test.com"), (2, "admin@test.com"), (3, "viewer@test.com")]
    )
    conn.execute("CREATE OR REPLACE TABLE salaries (id INTEGER, amount INTEGER)")
    conn.execute("INSERT INTO salaries VALUES (1, 100)")
    close_analytics_db()
    package = data_packages_repo().create(
        name="orders-pkg", slug="orders-pkg", description=None, icon=None, color=None, created_by="t"
    )
    data_packages_repo().add_table(package, "orders", added_by="t")
    group = user_groups_repo().create(name="orders-readers", description="t", created_by="t")
    user_group_members_repo().add_member(PERSONA, group["id"], source="admin", added_by="t")
    resource_grants_repo().create(group["id"], "data_package", package, "t", "required")
    resource_grants_repo().create(group["id"], "chat", "chat", "t")
    everyone = user_groups_repo().get_by_name("Everyone")
    user_group_members_repo().add_member(PERSONA, everyone["id"], source="system_seed")
    admins_tools = user_groups_repo().create(name="crm-admins", description="t", created_by="t")
    user_group_members_repo().add_member(INITIATOR, admins_tools["id"], source="admin", added_by="t")
    _seed_personal_source(group["id"], admins_tools["id"])


def _seed_personal_source(*group_ids: str) -> None:
    from src.repositories import mcp_sources_repo, per_user_secrets_repo, tool_registry_repo
    from src.repositories.tool_registry import PASSTHROUGH

    mcp_sources_repo().upsert(
        id="src_crm", name="crm", transport="http", url="https://crm.example.com/mcp", scope="per_user"
    )
    tools = tool_registry_repo()
    tools.upsert(
        tool_id=TOOL_ID,
        source_id="src_crm",
        original_name="crm_query",
        exposed_name="crm_query",
        mode=PASSTHROUGH,
        mutating=False,
        read_only_hint=True,
    )
    for group_id in group_ids:
        tools.add_grant(TOOL_ID, group_id)
    per_user_secrets_repo().upsert("src_crm", PERSONA, "analyst-token")
    mcp_sources_repo().upsert(id="src_shared", name="shared", transport="http", url="https://shared.example.com/mcp")
    tools.upsert(
        tool_id=WRITE_TOOL_ID,
        source_id="src_shared",
        original_name="update_note",
        exposed_name="update_note",
        mode=PASSTHROUGH,
        mutating=True,
    )
    for group_id in group_ids:
        tools.add_grant(WRITE_TOOL_ID, group_id, allow_mutating=True)
    for tool_id, read_only_hint in ((UNMARKED_TOOL_ID, None), (READ_TOOL_ID, True)):
        tools.upsert(
            tool_id=tool_id,
            source_id="src_shared",
            original_name=tool_id.split(".", 1)[1],
            exposed_name=tool_id.split(".", 1)[1],
            mode=PASSTHROUGH,
            mutating=False,
            read_only_hint=read_only_hint,
        )
        for group_id in group_ids:
            tools.add_grant(tool_id, group_id)


@pytest.fixture
def scoring_world(state_backend, seeded_app_both, monkeypatch):
    if state_backend != "pg":
        pytest.skip("Brain Score is Postgres-only")
    from cryptography.fernet import Fernet

    from app.api import broker, sandbox_foundation
    from app.api.mcp_policy import reset_rate_buckets_for_tests
    from app.auth.system_users import BRAIN_SCORE_RUNNER_USER_EMAIL, ensure_brain_score_runner_user
    from app.chat.types import Surface
    from app.secrets_vault import _reset_ephemeral_key_for_tests
    from src.repositories import chat_session_repo, users_repo

    monkeypatch.setenv("AGNES_VAULT_KEY", Fernet.generate_key().decode())
    _reset_ephemeral_key_for_tests()
    reset_rate_buckets_for_tests()
    users_repo().create(id=SECOND_PERSONA, email="viewer@test.com", name="Viewer")
    runner = ensure_brain_score_runner_user()
    _seed_tables()
    private_session_id = (
        chat_session_repo().create_session(user_email="analyst@test.com", surface=Surface.WEB, private=True).id
    )

    def bind(persona: str = PERSONA, attempt: str = "att1", agent_id: str | None = None) -> str:
        return (
            chat_session_repo()
            .create_session(
                user_email=BRAIN_SCORE_RUNNER_USER_EMAIL,
                surface=Surface.API,
                origin="brain_score",
                agent_id=agent_id,
                acting_user_id=persona,
                brain_score_run_id="run1",
                brain_score_attempt_id=attempt,
                initiator_user_id=INITIATOR,
            )
            .id
        )

    session_id = bind()
    client = seeded_app_both["client"]

    def chat_headers(session: str | None = None) -> dict:
        return {"Authorization": f"Bearer {broker._mint_identity_jwt(session or session_id)}"}

    def query(sql: str) -> list[dict]:
        response = client.post("/api/query", headers=chat_headers(), json={"sql": sql})
        assert response.status_code == 200, response.text
        body = response.json()
        return [dict(zip(body["columns"], row)) for row in body["rows"]]

    def policy_identity() -> tuple:
        from app.auth.pat_resolver import resolve_token_to_user
        from src.access_policy import _resolve_identity

        token = chat_headers()["Authorization"].split(" ", 1)[1]
        persona, _ = resolve_token_to_user(None, token)
        user_id, email, groups = _resolve_identity(persona, table_id="orders")
        return user_id, email, sorted(groups())

    def call_passthrough(tool_id: str, session: str | None = None) -> SimpleNamespace:
        from app.api import mcp_streamable
        from app.api.mcp_policy import agent_call_authority, credential_agent_id
        from app.services.passthrough_call import PassthroughContext, check_passthrough

        bound = session or session_id
        token = sandbox_foundation._mint_mcp_access_token(bound)
        monkeypatch.setattr(mcp_streamable, "get_access_token", lambda: SimpleNamespace(token=token))
        caller = mcp_streamable._current_passthrough_caller()
        assert isinstance(caller, dict) and caller["id"] != runner["id"]
        authority = agent_call_authority(caller, credential_agent_id(caller, chat_session_id=bound))
        outcome = check_passthrough(tool_id, {}, PassthroughContext(authority=authority))
        return SimpleNamespace(reason=outcome.reason, streamable=authorize_streamable(caller, tool_id, bound))

    def authorize_streamable(caller: object, tool_id: str, bound: str | None = None) -> str:
        from app.api.mcp import tools_generator

        try:
            call = tools_generator._authorize_call(
                source=None,
                original_name=None,
                arguments={},
                caller=caller,
                tool_id=tool_id,
                caller_agent_id=None,
                row=None,
                headers=None,
                chat_session_id=bound,
            )
        except tools_generator.PassthroughRefusal as refused:
            return f"refused: {refused}"
        return f"admitted as {call.forward_user_id}"

    def call_foundation_tool(name: str, arguments: dict, session: str | None = None) -> object:
        import asyncio

        from app.api import mcp_streamable

        token = sandbox_foundation._mint_mcp_access_token(session or session_id)
        monkeypatch.setattr(mcp_streamable, "get_access_token", lambda: SimpleNamespace(token=token))
        server = client.app.state.mcp_streamable_instance
        (refuse,) = [m for m in server.middleware if getattr(m, "__name__", "") == "_refuse_scoring_writes"]

        async def reached(ctx):
            return "reached"

        ctx = SimpleNamespace(method="tools/call", params={"name": name, "arguments": arguments})
        return asyncio.run(refuse(ctx, reached))

    def ticket_headers(scope: str, session: str | None = None) -> dict:
        from src.repositories import ticket_repo

        return {"Authorization": f"Bearer {ticket_repo().mint(session or session_id, scope, ttl_seconds=60)}"}

    def live(scoring: bool = True) -> object:
        from datetime import UTC, datetime

        from app.chat.manager import LiveSession, SessionState

        now = datetime.now(UTC)
        return LiveSession(
            chat_id=session_id,
            user_email=BRAIN_SCORE_RUNNER_USER_EMAIL,
            state=SessionState.ACTIVE,
            handle=None,
            started_at=now,
            last_activity=now,
            scoring=scoring,
        )

    return SimpleNamespace(
        client=client,
        runner=runner,
        session_id=session_id,
        private_session_id=private_session_id,
        analyst_headers={"Authorization": f"Bearer {seeded_app_both['analyst_token']}"},
        bind_second_session=bind,
        chat_headers=chat_headers,
        query=query,
        policy_identity=policy_identity,
        call_passthrough=call_passthrough,
        authorize_streamable=authorize_streamable,
        call_foundation_tool=call_foundation_tool,
        ticket_headers=ticket_headers,
        live=live,
    )


def test_demoted_initiator_or_deactivated_persona_fails_revalidate(scoring_world):
    from src.repositories import users_repo
    from src.service_accounts import SYSTEM_IDENTITY_KIND

    assert scoring_world.runner["kind"] == SYSTEM_IDENTITY_KIND
    binding = ScoringBinding("run1", "att1", INITIATOR, PERSONA)
    revalidate(binding)
    remove_admin_membership(INITIATOR)
    with pytest.raises(ScoringAuthorityLost) as lost:
        revalidate(binding)
    assert lost.value.reason == "initiator_not_admin"
    restore_admin_membership(INITIATOR)
    users_repo().update(PERSONA, active=False)
    with pytest.raises(ScoringAuthorityLost) as lost:
        revalidate(binding)
    assert lost.value.reason == "persona_inactive"


def test_initiator_as_themselves_passes_under_a_closed_gate_and_a_system_persona_does_not(
    scoring_world, super_admin_on
):
    from app.auth.admin_gate import close_for_request, reset_for_request

    super_admin_on(["admin@test.com"])
    closed = close_for_request(INITIATOR)
    try:
        revalidate(ScoringBinding("run1", "att2", INITIATOR, INITIATOR))
    finally:
        reset_for_request(closed)
    with pytest.raises(ScoringAuthorityLost) as lost:
        revalidate(ScoringBinding("run1", "att3", INITIATOR, scoring_world.runner["id"]))
    assert lost.value.reason == "persona_missing"


def test_mint_is_persona_with_claim_and_closed_gate_and_mcp_cache_is_per_attempt(scoring_world):
    from app.api import broker, sandbox_foundation
    from src.repositories import chat_session_repo, oauth_clients_repo

    payload = verify_token(broker._mint_identity_jwt(scoring_world.session_id, admin_gate_closed=False))
    assert payload["sub"] == PERSONA and payload["scope"] == "chat"
    assert payload["admin_gate_closed"] is True
    assert payload["brain_score"] == {"run": "run1", "attempt": "att1", "initiator": INITIATOR}
    assert payload["exp"] - payload["iat"] <= 15 * 60
    first = sandbox_foundation._mint_mcp_access_token(scoring_world.session_id)
    assert verify_token(first)["brain_score"]["attempt"] == "att1"
    other = scoring_world.bind_second_session(persona=SECOND_PERSONA, attempt="att2")
    assert verify_token(sandbox_foundation._mint_mcp_access_token(other))["sub"] == SECOND_PERSONA
    assert sandbox_foundation._mint_mcp_access_token(scoring_world.session_id) == first
    sandbox_foundation.drop_mcp_token(scoring_world.session_id)
    assert oauth_clients_repo().get_access_token(first)["revoked_at"] is not None
    chat_session_repo().archive_session(scoring_world.session_id)
    with pytest.raises(HTTPException) as refused:
        broker._mint_identity_jwt(scoring_world.session_id)
    assert refused.value.status_code == 401 and refused.value.detail == "scoring_authority_lost"


def test_content_principal_is_the_persona_and_fails_closed(scoring_world):
    from app.chat.agent_profile import memory_reader_ids
    from app.chat.session_identity import content_principal
    from src.repositories import chat_session_repo
    from src.source_access.principal import is_view_as

    session = chat_session_repo().get_session(scoring_world.session_id)
    principal = content_principal(session, scoring_world.runner)
    assert principal["id"] == PERSONA
    assert is_view_as(principal)
    assert memory_reader_ids(session) == [PERSONA]
    remove_admin_membership(INITIATOR)
    assert content_principal(session, scoring_world.runner) is None


@pytest.fixture
def scoring_workdir(scoring_world, tmp_path, monkeypatch):
    from app.chat import session_context
    from app.chat.persistence import ChatRepository
    from app.chat.workdir import WorkdirManager
    from app.chat.workspace_prompt import render_sandbox_workspace_prompt
    from app.utils import get_data_dir
    from src import claude_md

    monkeypatch.setattr(
        claude_md,
        "_load_default_template",
        lambda: "ADMIN={{ user.is_admin }} TABLES:{% for t in tables %} {{ t.name }}{% endfor %}\n",
    )
    monkeypatch.setattr(session_context, "_data_overview_enabled", lambda: True)
    bundled = tmp_path / "bundled"
    (bundled / ".claude").mkdir(parents=True)
    (bundled / "CLAUDE.md").write_text("default")
    (bundled / ".claude" / "settings.json").write_text("{}")
    return WorkdirManager(
        data_dir=get_data_dir(),
        repo=ChatRepository(None),
        bundled_template_dir=bundled,
        server_url="https://agnes.example",
        agnes_version="0.0.0",
        get_marketplace_sha=lambda: "sha",
        get_template_status=lambda: None,
        render_workspace_prompt=lambda email: render_sandbox_workspace_prompt(
            email, server_url="https://agnes.example"
        ),
    )


def _prepared(workdir, session_id: str):
    from src.repositories import chat_session_repo

    sdir = workdir.prepare_scoring_session_dir(chat_session_repo().get_session(session_id))
    overview = next(sdir.glob(".claude/rules/agnes_data*.md"), None)
    return sdir, (sdir / "CLAUDE.md").read_text(), overview.read_text() if overview else ""


def test_scoring_workspace_is_the_personas_prompt_overview_and_agent(scoring_world, scoring_workdir):
    from app.chat.workspace_prompt import render_sandbox_workspace_prompt
    from src.repositories import agents_repo

    sdir, prompt, overview = _prepared(scoring_workdir, scoring_world.session_id)
    assert "orders" in prompt and "salaries" not in prompt
    assert "orders" in overview and "salaries" not in overview
    assert "ADMIN=True" in (render_sandbox_workspace_prompt("admin@test.com", server_url="https://agnes.example") or "")
    _, admin_prompt, admin_overview = _prepared(
        scoring_workdir, scoring_world.bind_second_session(persona=INITIATOR, attempt="att-admin")
    )
    assert "ADMIN=False" in admin_prompt
    assert "salaries" not in admin_prompt and "salaries" not in admin_overview
    agents_repo().create(
        id="pirate", owner_user_id=PERSONA, name="Pirate", slug="pirate", system_prompt="Answer like a pirate."
    )
    _, agent_prompt, _ = _prepared(
        scoring_workdir, scoring_world.bind_second_session(attempt="att-agent", agent_id="pirate")
    )
    assert "Answer like a pirate." in agent_prompt
    scoring_workdir.purge_scoring_session_dir(sdir.name)


def test_mint_refuses_a_non_passthrough_or_foreign_agent(scoring_world):
    from app.api import broker, sandbox_foundation
    from src.repositories import agents_repo

    agents_repo().create(id="narrowed", owner_user_id=PERSONA, name="Narrowed", slug="narrowed", tables_mode="selected")
    agents_repo().create(id="foreign", owner_user_id=INITIATOR, name="Foreign", slug="foreign")
    for agent_id in ("narrowed", "foreign"):
        session_id = scoring_world.bind_second_session(attempt=f"att-{agent_id}", agent_id=agent_id)
        for mint in (broker._mint_identity_jwt, sandbox_foundation._mint_mcp_access_token):
            with pytest.raises(HTTPException) as refused:
                mint(session_id)
            assert refused.value.status_code == 401 and refused.value.detail == "scoring_agent_not_passthrough"


def test_create_and_message_refuse_outside_the_runner_or_from_an_attempt(scoring_world):
    import asyncio

    from app.auth.scoring_identity import binding_of_session
    from app.chat.manager import ChatManager
    from app.chat.types import Surface
    from src.agent_messages.service import MessageRefused, check_session_kind
    from src.repositories import chat_session_repo

    attempt = chat_session_repo().get_session(scoring_world.session_id)
    manager = SimpleNamespace(_config=SimpleNamespace(enabled=False))
    for kwargs, code in (
        ({"scoring": binding_of_session(attempt)}, "scoring_requires_runner"),
        ({"delegated_from": attempt.id}, "scoring_session_cannot_delegate"),
    ):
        with pytest.raises(ValueError, match=code):
            asyncio.run(
                ChatManager.create_session(manager, user_email="analyst@test.com", surface=Surface.API, **kwargs)
            )
    with pytest.raises(MessageRefused) as refused:
        check_session_kind(attempt)
    assert refused.value.code == "brain_score_attempt"


def test_mint_refuses_a_runner_session_without_a_binding(scoring_world):
    from app.api import broker, sandbox_foundation
    from app.auth.system_users import BRAIN_SCORE_RUNNER_USER_EMAIL
    from app.chat.types import Surface
    from src.repositories import chat_session_repo

    unbound = chat_session_repo().create_session(user_email=BRAIN_SCORE_RUNNER_USER_EMAIL, surface=Surface.API).id
    for mint in (broker._mint_identity_jwt, sandbox_foundation._mint_mcp_access_token):
        with pytest.raises(HTTPException) as refused:
            mint(unbound)
        assert refused.value.status_code == 401 and refused.value.detail == "scoring_authority_lost"


def test_persona_cannot_read_a_table_it_lacks(scoring_world):
    response = scoring_world.client.post(
        "/api/query", headers=scoring_world.chat_headers(), json={"sql": "SELECT * FROM salaries"}
    )
    assert response.status_code == 403
    tables = scoring_world.client.get("/api/catalog/tables", headers=scoring_world.chat_headers())
    assert tables.status_code == 200
    assert "salaries" not in {t["name"] for t in tables.json()["tables"]}


def test_row_policy_binds_persona_email_id_and_groups(scoring_world):
    rows = scoring_world.query("SELECT region_owner FROM orders")
    assert {r["region_owner"] for r in rows} == {"analyst@test.com"}
    assert scoring_world.policy_identity() == ("analyst1", "analyst@test.com", ["Everyone", "orders-readers"])


def test_persona_private_sessions_and_personal_credentials_are_refused(scoring_world):
    from app.api.mcp_policy import caller_authority
    from app.auth.pat_resolver import resolve_token_to_user
    from app.chat.persistence import ChatRepository
    from app.services.passthrough_call import PassthroughContext, check_passthrough

    scoring_world.client.app.state.chat_repo = ChatRepository(None)
    own = scoring_world.client.get("/api/chat/sessions", headers=scoring_world.analyst_headers).json()
    assert scoring_world.private_session_id in {s["id"] for s in own}
    listed = scoring_world.client.get("/api/chat/sessions", headers=scoring_world.chat_headers())
    assert listed.status_code == 200, listed.text
    body = listed.json()
    rows = body["sessions"] if isinstance(body, dict) else body
    assert scoring_world.private_session_id not in {s["id"] for s in rows}
    personal = scoring_world.call_passthrough(TOOL_ID)
    assert personal.reason in {"sign_in_refused", "view_as_personal_credential"}
    assert personal.streamable == f"refused: {BRAIN_SCORE_HINT}"
    assert scoring_world.authorize_streamable(PERSONA, TOOL_ID) == f"admitted as {PERSONA}"
    token = scoring_world.chat_headers()["Authorization"].split(" ", 1)[1]
    persona, _ = resolve_token_to_user(None, token)
    certified_input = PassthroughContext(authority=caller_authority(persona), reader_credential_only=True)
    assert check_passthrough(TOOL_ID, {}, certified_input).reason == "sign_in_refused"
    credentials = scoring_world.client.get("/api/source-credentials", headers=scoring_world.chat_headers())
    assert credentials.status_code == 403


def test_scoring_as_yourself_still_refuses_personal_credentials(scoring_world):
    from src.repositories import per_user_secrets_repo

    per_user_secrets_repo().upsert("src_crm", INITIATOR, "admin-token")
    session = scoring_world.bind_second_session(persona=INITIATOR, attempt="att3")
    headers = scoring_world.chat_headers(session)
    assert scoring_world.client.get("/api/catalog/tables", headers=headers).status_code == 200
    personal = scoring_world.call_passthrough(TOOL_ID, session=session)
    assert personal.reason in {"sign_in_refused", "view_as_personal_credential"}
    assert personal.streamable == f"refused: {BRAIN_SCORE_HINT}"


def test_demoted_initiator_or_deactivated_persona_makes_the_next_request_fail(scoring_world):
    from src.repositories import users_repo

    assert scoring_world.client.get("/api/catalog/tables", headers=scoring_world.chat_headers()).status_code == 200
    headers = scoring_world.chat_headers()
    remove_admin_membership(INITIATOR)
    assert scoring_world.client.get("/api/catalog/tables", headers=headers).status_code == 401
    restore_admin_membership(INITIATOR)
    assert scoring_world.client.get("/api/catalog/tables", headers=headers).status_code == 200
    users_repo().update(PERSONA, active=False)
    assert scoring_world.client.get("/api/catalog/tables", headers=headers).status_code == 401


def test_a_token_after_its_session_closed_or_with_a_forged_binding_is_refused(scoring_world):
    from app.api import sandbox_foundation
    from app.auth.pat_resolver import resolve_token_to_user
    from src.repositories import chat_session_repo

    forged = create_access_token(
        PERSONA,
        "analyst@test.com",
        extra_claims={
            "scope": "chat",
            "chat_session_id": scoring_world.session_id,
            "admin_gate_closed": True,
            "brain_score": {"run": "run1", "attempt": "other", "initiator": INITIATOR},
        },
    )
    refused = scoring_world.client.get("/api/catalog/tables", headers={"Authorization": f"Bearer {forged}"})
    assert refused.status_code == 401
    unclaimed = create_access_token(
        PERSONA, "analyst@test.com", extra_claims={"scope": "chat", "chat_session_id": scoring_world.session_id}
    )
    assert (
        scoring_world.client.get("/api/catalog/tables", headers={"Authorization": f"Bearer {unclaimed}"}).status_code
        == 401
    )
    headers = scoring_world.chat_headers()
    mcp_token = sandbox_foundation._mint_mcp_access_token(scoring_world.session_id)
    assert scoring_world.client.get("/api/catalog/tables", headers=headers).status_code == 200
    chat_session_repo().archive_session(scoring_world.session_id)
    assert scoring_world.client.get("/api/catalog/tables", headers=headers).status_code == 401
    assert resolve_token_to_user(None, mcp_token) == (None, "scoring_authority_lost")


def test_admin_powers_are_off_even_for_an_admin_persona(scoring_world):
    headers = scoring_world.chat_headers(scoring_world.bind_second_session(persona=INITIATOR, attempt="att4"))
    assert scoring_world.client.get("/api/catalog/tables", headers=headers).status_code == 200
    assert scoring_world.client.get("/api/users", headers=headers).status_code == 403


def test_a_mutating_tool_is_refused_on_every_passthrough_path(scoring_world):
    from app.auth.scoring_identity import REFUSAL_CODE

    for tool_id in (WRITE_TOOL_ID, UNMARKED_TOOL_ID):
        assert scoring_world.authorize_streamable(PERSONA, tool_id) == "admitted as analyst1"
        write = scoring_world.call_passthrough(tool_id)
        assert write.reason == "mutating_not_allowed"
        assert write.streamable.startswith("refused: ") and "Brain Score attempt cannot call it" in write.streamable
    assert scoring_world.call_passthrough(READ_TOOL_ID).streamable.startswith("admitted as ")
    unmarked = scoring_world.call_foundation_tool("list_notes", {})
    assert unmarked.is_error and REFUSAL_CODE in unmarked.content[0].text
    assert scoring_world.call_foundation_tool("read_note", {}) == "reached"


def test_the_sse_door_and_the_oauth_connect_get_refuse_a_scoring_token(scoring_world):
    import asyncio

    from app.api.mcp_http import PRINCIPAL_WRONG_SURFACE, _AuthMiddleware

    reached: list[bool] = []

    async def inner(scope, receive, send):
        reached.append(True)

    sent: list[dict] = []

    async def send(message):
        sent.append(message)

    async def receive():
        return {"type": "http.request"}

    token = scoring_world.chat_headers()["Authorization"]
    scope = {"type": "http", "headers": [(b"authorization", token.encode())]}
    asyncio.run(_AuthMiddleware(inner)(scope, receive, send))
    assert reached == [] and sent[0]["status"] == 401
    assert PRINCIPAL_WRONG_SURFACE.encode() in sent[1]["body"]
    connect = scoring_world.client.get(
        "/api/mcp/sources/src_crm/oauth/authorize", headers=scoring_world.chat_headers(), follow_redirects=False
    )
    assert connect.status_code == 403


def test_rest_write_is_refused_under_the_claim(scoring_world):
    from app.auth.scoring_identity import REFUSAL_CODE, request_allowed

    assert request_allowed("POST", "/api/collections/c1/document-counts")
    assert not request_allowed("POST", "/api/collections/c1/exhaustive-query")
    assert not request_allowed("POST", "/api/collections/c1/files")
    assert not request_allowed("POST", "/api/collections/c1/document-counts/x")

    client = scoring_world.client
    refused = client.post("/api/artifacts", headers=scoring_world.chat_headers(), json={"title": "x"})
    assert refused.status_code == 403 and refused.json()["error"] == REFUSAL_CODE
    assert refused.headers["cache-control"] == "no-store"
    assert REFUSAL_CODE not in client.post("/api/artifacts", headers=scoring_world.analyst_headers, json={}).text
    allowed = client.post("/api/query", headers=scoring_world.chat_headers(), json={"sql": "SELECT 1"})
    assert allowed.status_code == 200, allowed.text
    handoff = {"share": "s1", "n": "nonce"}
    minted = client.get("/artifacts/handoff", headers=scoring_world.chat_headers(), params=handoff)
    assert minted.status_code == 403 and minted.json()["error"] == REFUSAL_CODE
    plain = client.get("/artifacts/handoff", headers=scoring_world.analyst_headers, params=handoff)
    assert REFUSAL_CODE not in plain.text


def test_write_mcp_tool_is_refused_under_the_claim(scoring_world):
    from app.auth.scoring_identity import REFUSAL_CODE

    result = scoring_world.call_foundation_tool("remember", {"text": "x"})
    assert result.is_error and REFUSAL_CODE in result.content[0].text
    assert scoring_world.call_foundation_tool("catalog", {}) == "reached"


def test_download_link_tool_is_refused_under_the_claim(scoring_world, monkeypatch):
    from app.auth.scoring_identity import REFUSAL_CODE

    result = scoring_world.call_foundation_tool(
        "agent_session_file_download", {"session_id": scoring_world.session_id, "path": "outputs/a.csv"}
    )
    assert result.is_error and REFUSAL_CODE in result.content[0].text
    card = scoring_world.client.get(
        "/api/v1/chat-connections/card", headers=scoring_world.chat_headers(), params={"service": "Gmail"}
    )
    assert card.status_code == 403 and card.json()["error"] == REFUSAL_CODE
    from app.api import sync

    resolved: list[bool] = []

    def signed_url_context():
        resolved.append(True)
        return None, {}

    monkeypatch.setattr(sync, "_resolve_signed_url_context", signed_url_context)
    manifest = scoring_world.client.get("/api/sync/manifest", headers=scoring_world.chat_headers())
    assert manifest.status_code == 200, manifest.text
    assert resolved == [] and "signed_url" not in manifest.text
    assert scoring_world.client.get("/api/sync/manifest", headers=scoring_world.analyst_headers).status_code == 200
    assert resolved == [True]


def test_data_app_ticket_and_direct_broker_paths_are_refused(scoring_world):
    from app.auth.scoring_identity import REFUSAL_CODE
    from app.chat.manager import ChatManager

    assert set(ChatManager._native_ticket_scopes(scoring_world.live())) == {"main", "mcp", "foundation_mcp"}
    assert "data_apps" in ChatManager._native_ticket_scopes(scoring_world.live(scoring=False))
    client = scoring_world.client
    replay = {"method": "GET", "path": "/api/data-apps"}
    r = client.post("/api/broker/data-apps", headers=scoring_world.ticket_headers("data_apps"), json=replay)
    assert r.status_code == 403 and r.json()["detail"] == REFUSAL_CODE
    r = client.get("/api/broker/data-apps.git/app1/info/refs", headers=scoring_world.ticket_headers("data_apps"))
    assert r.status_code == 403 and r.json()["detail"] == REFUSAL_CODE
    write = {"method": "POST", "path": "/api/artifacts", "body": {"title": "x"}}
    r = client.post("/api/broker/agnes-api", headers=scoring_world.ticket_headers("main"), json=write)
    assert r.status_code == 403 and r.json()["error"] == REFUSAL_CODE


def test_query_audit_row_names_initiator_persona_run_and_quota_charges_runner(scoring_world, monkeypatch):
    import app.api.v2_quota as v2_quota
    from app.auth.system_users import BRAIN_SCORE_RUNNER_USER_EMAIL
    from src.repositories import audit_repo, data_packages_repo, table_registry_repo

    client = scoring_world.client
    response = client.post("/api/query", headers=scoring_world.chat_headers(), json={"sql": "SELECT 1"})
    assert response.status_code == 200, response.text
    (row,), _ = audit_repo().query(action="query.local", limit=1)
    assert row["user_id"] == INITIATOR
    assert row["params"]["viewed_as"] == PERSONA and row["params"]["brain_score_run"] == "run1"
    assert row["params"]["brain_score_attempt"] == "att1"
    client.get("/api/memory/bundle", headers=scoring_world.chat_headers())
    client.get("/api/me/effective-access", headers=scoring_world.chat_headers())
    for action in ("memory.bundle_download", "view_as.read"):
        (read,), _ = audit_repo().query(action=action, limit=1)
        assert read["user_id"] == INITIATOR, action
        assert read["params"]["viewed_as"] == PERSONA and read["params"]["brain_score_attempt"] == "att1"

    monkeypatch.setattr(v2_quota, "_quota_singleton", None, raising=False)
    table_registry_repo().register(
        id="bq.finance.ue", name="ue", source_type="bigquery", bucket="finance", source_table="ue", query_mode="remote"
    )
    data_packages_repo().add_table(data_packages_repo().get_by_slug("orders-pkg")["id"], "bq.finance.ue", added_by="t")
    tracker = v2_quota._build_quota_tracker()
    tracker.record_bytes(BRAIN_SCORE_RUNNER_USER_EMAIL, tracker._max_daily_bytes + 1)
    capped = client.post("/api/query", headers=scoring_world.chat_headers(), json={"sql": "SELECT count(*) FROM ue"})
    assert capped.status_code == 429, capped.text
    monkeypatch.setattr(v2_quota, "_quota_singleton", None, raising=False)
    tracker = v2_quota._build_quota_tracker()
    tracker.record_bytes("analyst@test.com", tracker._max_daily_bytes + 1)
    uncapped = client.post("/api/query", headers=scoring_world.chat_headers(), json={"sql": "SELECT count(*) FROM ue"})
    assert uncapped.status_code != 429, uncapped.text


@pytest.fixture
def tail_world(scoring_world, super_admin_on):
    from src.repositories import (
        chat_session_repo,
        resource_grants_repo,
        user_group_members_repo,
        user_groups_repo,
        users_repo,
    )

    scoring_world.client.app.state.chat_repo = chat_session_repo()

    super_admin_on(["admin@test.com", "analyst@test.com"])
    users_repo().create(id="admin2", email="admin2@test.com", name="Admin Two")
    user_group_members_repo().add_member("admin2", _admin_group_id(), source="system_seed")
    group = user_groups_repo().create(name="compliance", description="t", created_by="t")
    user_group_members_repo().add_member("admin2", group["id"], source="admin", added_by="t")
    resource_grants_repo().create(group["id"], "transcript_access", "transcript_access", "t")

    def headers(user_id: str, email: str) -> dict:
        return {"Authorization": f"Bearer {create_access_token(user_id, email)}"}

    scoring_world.tail_headers = {
        "admin1": headers("admin1", "admin@test.com"),
        "admin2": headers("admin2", "admin2@test.com"),
    }
    return scoring_world


def test_tail_ticket_and_socket_refuse_an_admin_who_may_not_view_as_a_protected_persona(tail_world):
    from starlette.websockets import WebSocketDisconnect

    from app.api.admin_chat import _issue_admin_ticket

    path = f"/admin/chat/{tail_world.session_id}"
    refused = tail_world.client.post(f"{path}/tail-ticket", headers=tail_world.tail_headers["admin2"])
    assert refused.status_code == 403 and refused.json()["detail"] == "transcript_withheld"
    assert tail_world.client.post(f"{path}/tail-ticket", headers=tail_world.tail_headers["admin1"]).status_code == 200
    with pytest.raises(WebSocketDisconnect) as closed:
        with tail_world.client.websocket_connect(f"{path}/tail?ticket={_issue_admin_ticket('admin2')}") as ws:
            ws.receive_json()
    assert closed.value.code == 4403


def test_tail_refuses_a_runner_session_without_a_binding(tail_world):
    from app.auth.system_users import BRAIN_SCORE_RUNNER_USER_EMAIL
    from app.chat.types import Surface
    from src.repositories import chat_session_repo

    unbound = chat_session_repo().create_session(user_email=BRAIN_SCORE_RUNNER_USER_EMAIL, surface=Surface.API).id
    response = tail_world.client.post(f"/admin/chat/{unbound}/tail-ticket", headers=tail_world.tail_headers["admin1"])
    assert response.status_code == 403


def test_an_admin_cannot_view_as_the_runner(scoring_world, monkeypatch):
    from app.auth import view_as
    from app.auth.dependencies import _maybe_view_as
    from app.web.server_routes import _begin_view_as

    monkeypatch.setattr(view_as, "binding_is_possible", lambda token: True)
    monkeypatch.setattr("app.auth.dependencies.non_interactive_credential_kind", lambda request: None)
    admin = {"id": INITIATOR, "email": "admin@test.com"}
    request = SimpleNamespace(cookies={})
    with pytest.raises(HTTPException) as refused:
        _begin_view_as(request, admin, scoring_world.runner["id"], "/")
    assert refused.value.status_code == 403
    ticket = view_as.sign_ticket(
        viewer_user_id=INITIATOR,
        viewer_email="admin@test.com",
        target_user_id=scoring_world.runner["id"],
        target_email=scoring_world.runner["email"],
    )
    token = view_as.set_active_for_request(view_as.verify_ticket(ticket))
    try:
        assert _maybe_view_as(admin, None) is None
    finally:
        view_as.reset_for_request(token)


def test_owner_routes_answer_404_for_a_scoring_session(scoring_world):
    from src.repositories import agents_repo, chat_session_repo

    scoring_world.client.app.state.chat_repo = chat_session_repo()

    agents_repo().create(id="own", owner_user_id=PERSONA, name="Own", slug="own")
    session_id = scoring_world.bind_second_session(attempt="att-own", agent_id="own")
    for sid in (scoring_world.session_id, session_id):
        for path in (f"/api/chat/sessions/{sid}/messages", f"/api/v1/sessions/{sid}"):
            response = scoring_world.client.get(path, headers=scoring_world.analyst_headers)
            assert response.status_code == 404, path
