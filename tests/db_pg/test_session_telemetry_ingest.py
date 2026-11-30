from __future__ import annotations

import json
from datetime import UTC, datetime

import pytest
import sqlalchemy as sa

from src.repositories.client_sessions_pg import PrivateMark
from src.session_telemetry import ingest as ingest_module
from src.session_telemetry.ingest import ingest
from src.session_telemetry.otlp import UndecodableBatch
from src.session_telemetry.ownership import SessionClaims, resolve_owner
from tests.session_telemetry_fixtures import batches

T0 = datetime(2026, 10, 4, 8, 0, tzinfo=UTC)
PERSON = {"id": "u-anna", "email": "anna@example.com", "kind": "human"}


@pytest.fixture
def repo(pg_engine_with_schema):
    from src.repositories.client_sessions_pg import ClientSessionsPgRepository

    return ClientSessionsPgRepository(pg_engine_with_schema)


@pytest.fixture
def users(pg_engine_with_schema):
    from src.repositories.users_pg import UsersPgRepository

    return UsersPgRepository(pg_engine_with_schema)


@pytest.fixture
def sessions_repo_bound(repo, monkeypatch):
    monkeypatch.setattr(ingest_module, "client_sessions_repo", lambda: repo)


def _all(name, user=PERSON):
    return [ingest(signal, body, token_user=user, token_id="tok-1", received_at=T0) for signal, body in batches(name)]


def test_a_captured_session_is_stored_with_its_raw_batches(repo, pg_engine_with_schema, sessions_repo_bound):
    results = _all("claude_rich")
    assert sum(r.stored for r in results) > 0
    with pg_engine_with_schema.connect() as conn:
        raw = conn.exec_driver_sql("select count(*) from telemetry_batches").scalar()
    assert raw == 5
    sid = next(iter({c for r in results for c in r.changed_sessions}))
    assert repo.get(sid)["owner_user_id"] == "u-anna"


def test_a_second_delivery_stores_nothing_new(repo, sessions_repo_bound):
    _all("codex_multi")
    again = _all("codex_multi")
    assert sum(r.stored for r in again) == 0 and not any(r.changed_sessions for r in again)


def test_metrics_are_discarded(repo, sessions_repo_bound):
    result = ingest("metrics", b"\x0a\x00", token_user=PERSON, token_id=None, received_at=T0)
    assert result.stored == 0 and result.sessions == 0


def test_garbage_is_refused(sessions_repo_bound):
    with pytest.raises(UndecodableBatch):
        ingest("logs", b"\xff\x00not protobuf", token_user=PERSON, token_id=None, received_at=T0)


def test_a_session_owned_by_another_person_is_skipped_not_fatal(repo, sessions_repo_bound):
    other = {"id": "u-jane", "email": "jane@example.com", "kind": "human"}
    first = batches("codex_basic")[:2]
    for signal, body in first:
        ingest(signal, body, token_user=other, token_id=None, received_at=T0)
    results = [ingest(s, b, token_user=PERSON, token_id=None, received_at=T0) for s, b in batches("codex_basic")]
    assert sum(r.conflicts for r in results) >= 1


@pytest.mark.parametrize(
    "kind, active, resolves",
    [("human", True, True), ("service", True, False), ("system", True, False), ("human", False, False)],
)
def test_only_active_human_accounts_resolve_by_email(users, pg_engine_with_schema, kind, active, resolves):
    users.create(id="u-x", email="Claimed@Example.com", name="X")
    with pg_engine_with_schema.begin() as conn:
        conn.execute(sa.text("update users set kind = :k, active = :a where id = 'u-x'"), {"k": kind, "a": active})
    claims = SessionClaims("claude_code", "s-x", None, "claimed@example.com", None)
    owner = resolve_owner(
        SHARED, claims, user_by_email=users.get_by_email_ci, user_by_id=users.get_by_id, assigned_user_id=None
    )
    assert (owner.user_id == "u-x") is resolves


def test_one_request_with_a_conflicting_and_a_valid_session_stores_only_the_valid_one(
    repo, pg_engine_with_schema, sessions_repo_bound
):
    jane = {"id": "u-jane", "email": "jane@example.com", "kind": "human"}
    codex_body = batches("codex_basic")[1][1]
    claude_body = batches("claude_rich")[0][1]
    ingest("logs", codex_body, token_user=jane, token_id=None, received_at=T0)
    codex_session = repo.find("codex", "01a102ce-f1b0-7c61-ac9f-134cd38b388c")
    assert codex_session["owner_user_id"] == "u-jane"

    def raw_count():
        with pg_engine_with_schema.connect() as conn:
            return conn.exec_driver_sql("select count(*) from telemetry_batches").scalar()

    before = raw_count()
    result = ingest("logs", codex_body + claude_body, token_user=PERSON, token_id=None, received_at=T0)

    assert result.conflicts == 1 and result.sessions == 2
    claude_session = repo.find("claude_code", "e0b1b5cf-3f52-45a2-afc8-28a82d5fd4d7")
    assert claude_session["owner_user_id"] == "u-anna"
    assert result.changed_sessions == (claude_session["id"],)
    assert raw_count() == before + 1
    after = repo.find("codex", "01a102ce-f1b0-7c61-ac9f-134cd38b388c")
    assert after["owner_user_id"] == "u-jane" and after["events"] == codex_session["events"]

    assert repo.mark_private("01a102ce-f1b0-7c61-ac9f-134cd38b388c", "u-jane") is not None
    private = ingest("logs", codex_body + claude_body, token_user=PERSON, token_id=None, received_at=T0)
    assert private.conflicts == 1 and private.private == 1 and raw_count() == before + 1


SHARED = {"id": "u-fleet", "email": "fleet@service.local", "kind": "service"}
JANE = {"id": "u-jane", "email": "jane@example.com", "kind": "human"}


def _owner(repo, sid):
    row = repo.find("claude_code", sid)
    return row["owner_user_id"], row["owner_source"], row["identity_id"]


@pytest.mark.parametrize(
    "attrs, resource, source",
    [
        ({"user.id": "install-1"}, {"agnes.user": "Jane@Example.com"}, "management"),
        ({"user.id": "install-1", "user.email": "jane@example.com"}, None, "client"),
    ],
)
def test_a_shared_token_claim_is_kept_until_the_person_s_own_token_verifies_it(
    repo, users, sessions_repo_bound, attrs, resource, source
):
    from tests.session_telemetry_fixtures import claude_prompt_batch

    users.create(id="u-jane", email="jane@example.com", name="Jane")
    shared = claude_prompt_batch("claim-1", "hello", attrs=attrs, resource=resource)
    ingest("logs", shared, token_user=SHARED, token_id="tok-shared", received_at=T0)
    user_id, owner_source, identity_id = _owner(repo, "claim-1")
    assert (user_id, owner_source) == ("u-jane", source) and identity_id is not None

    own = claude_prompt_batch("claim-1", "again", attrs={**attrs, "prompt.id": "claim-1-p2"})
    ingest("logs", own, token_user=JANE, token_id="tok-jane", received_at=T0)
    assert _owner(repo, "claim-1")[:2] == ("u-jane", "token")


def test_assigning_an_identity_does_not_move_a_claimed_session(repo, users, sessions_repo_bound):
    from tests.session_telemetry_fixtures import claude_prompt_batch

    users.create(id="u-jane", email="jane@example.com", name="Jane")
    users.create(id="u-anna", email="anna@example.com", name="Anna")
    body = claude_prompt_batch("claim-2", "hello", attrs={"user.id": "install-2", "user.email": "jane@example.com"})
    ingest("logs", body, token_user=SHARED, token_id=None, received_at=T0)
    identity_id = _owner(repo, "claim-2")[2]
    assert repo.assign_identity(identity_id, "u-anna", "u-admin") == 0
    assert _owner(repo, "claim-2")[:2] == ("u-jane", "client")


def test_an_identity_assigned_to_a_since_deactivated_account_leaves_new_sessions_unassigned(
    repo, users, pg_engine_with_schema, sessions_repo_bound
):
    from tests.session_telemetry_fixtures import claude_prompt_batch

    users.create(id="u-left", email="left@example.com", name="Left")
    ingest(
        "logs",
        claude_prompt_batch("old-1", "hi", attrs={"user.id": "install-3"}),
        token_user=SHARED,
        token_id=None,
        received_at=T0,
    )
    repo.assign_identity(_owner(repo, "old-1")[2], "u-left", "u-admin")
    with pg_engine_with_schema.begin() as conn:
        conn.execute(sa.text("update users set active = false where id = 'u-left'"))
    ingest(
        "logs",
        claude_prompt_batch("new-1", "hi", attrs={"user.id": "install-3"}),
        token_user=SHARED,
        token_id=None,
        received_at=T0,
    )
    assert _owner(repo, "new-1")[:2] == (None, None)


def _raw_batches(engine) -> int:
    with engine.connect() as conn:
        return conn.exec_driver_sql("select count(*) from telemetry_batches").scalar()


def _conversation(repo, session_id) -> list:
    return [e["content"] for e in repo.events(session_id) if e["kind"] in ("prompt", "response") and e["content"]]


def _tools(repo, session_id) -> list:
    return sorted((e["event_key"], e["tool_name"]) for e in repo.events(session_id) if e["kind"].startswith("tool"))


def _tool_payloads(repo, session_id) -> list:
    return [
        (e["tool_name"], e["content"], e["attrs"].get("command"))
        for e in repo.events(session_id)
        if e["kind"].startswith("tool") and (e["content"] or e["attrs"].get("command"))
    ]


def _tokens(repo, session_id) -> int:
    return sum((e["input_tokens"] or 0) + (e["output_tokens"] or 0) for e in repo.events(session_id))


def test_a_private_session_keeps_its_usage_and_tool_names_and_loses_its_content(
    repo, pg_engine_with_schema, sessions_repo_bound
):
    results = _all("claude_rich")
    session = repo.get(next(iter({c for r in results for c in r.changed_sessions})))
    tokens, tools = _tokens(repo, session["id"]), _tools(repo, session["id"])
    assert tokens > 0 and _conversation(repo, session["id"]) and len(_tool_payloads(repo, session["id"])) > 2

    mark = repo.mark_private(session["client_session_id"], "u-anna")

    assert mark is not None and mark.sessions == 1 and mark.events > 0 and mark.batches_since is not None
    assert repo.purge_private_batches(session["client_session_id"], "u-anna", mark.batches_since) == 5
    again_mark = repo.mark_private(session["client_session_id"], "u-anna")
    assert repo.purge_private_batches(session["client_session_id"], "u-anna", again_mark.batches_since) == 0
    assert repo.get(session["id"])["events"] == session["events"] and _tokens(repo, session["id"]) == tokens
    assert _conversation(repo, session["id"]) == [] and _tools(repo, session["id"]) == tools
    left = _tool_payloads(repo, session["id"])
    assert left and all(name in ("Task", "Agent", "Skill") and command is None for name, _, command in left)
    assert all(set(json.loads(content)) <= {"skill", "name", "subagent_type"} for _, content, _ in left)
    assert _raw_batches(pg_engine_with_schema) == 0
    again = _all("claude_rich")
    assert sum(r.private for r in again) > 0 and _conversation(repo, session["id"]) == []
    assert _tool_payloads(repo, session["id"]) == left
    assert _raw_batches(pg_engine_with_schema) == 0


def test_marking_a_short_session_id_private_deletes_only_that_session_s_batches(
    repo, pg_engine_with_schema, sessions_repo_bound
):
    from tests.session_telemetry_fixtures import claude_prompt_batch

    _all("claude_rich", user=JANE)
    with pg_engine_with_schema.begin() as conn:
        conn.exec_driver_sql(
            "update telemetry_batches set session_refs = null where id = (select min(id) from telemetry_batches)"
        )
    jane_batches = _raw_batches(pg_engine_with_schema)
    ingest("logs", claude_prompt_batch("e", "hi"), token_user=PERSON, token_id=None, received_at=T0)

    mark = repo.mark_private("e", "u-anna")

    assert mark is not None and mark.sessions == 1
    assert repo.purge_private_batches("e", "u-anna", mark.batches_since) == 1
    assert _raw_batches(pg_engine_with_schema) == jane_batches


def test_a_session_marked_before_it_arrives_is_stored_without_its_conversation(
    repo, pg_engine_with_schema, sessions_repo_bound
):
    probe = _all("codex_basic")
    session = repo.get(next(iter({c for r in probe for c in r.changed_sessions})))
    with pg_engine_with_schema.begin() as conn:
        conn.exec_driver_sql("truncate client_sessions, client_session_events, telemetry_batches cascade")
    assert repo.mark_private(session["client_session_id"], "u-anna") == PrivateMark(0, 0)

    _all("codex_basic")

    stored = repo.find(session["client"], session["client_session_id"])
    assert stored is not None and stored["events"] == session["events"]
    assert _conversation(repo, stored["id"]) == [] and _raw_batches(pg_engine_with_schema) == 0


def test_a_private_session_sent_under_another_account_keeps_no_raw_batch(
    repo, pg_engine_with_schema, sessions_repo_bound
):
    results = _all("codex_basic")
    session = repo.get(next(iter({c for r in results for c in r.changed_sessions})))
    mark = repo.mark_private(session["client_session_id"], "u-anna")
    assert repo.purge_private_batches(session["client_session_id"], "u-anna", mark.batches_since) > 0

    jane = {"id": "u-jane", "email": "jane@example.com", "kind": "human"}
    again = [ingest(s, b, token_user=jane, token_id=None, received_at=T0) for s, b in batches("codex_basic")]

    assert sum(r.conflicts for r in again) >= 1 and _raw_batches(pg_engine_with_schema) == 0


def test_another_account_cannot_mark_a_session_private(repo, pg_engine_with_schema, sessions_repo_bound):
    results = _all("codex_multi")
    session = repo.get(next(iter({c for r in results for c in r.changed_sessions})))
    before = _conversation(repo, session["id"])

    assert repo.mark_private(session["client_session_id"], "u-jane") is None
    assert before and _conversation(repo, session["id"]) == before

    with pg_engine_with_schema.begin() as conn:
        conn.exec_driver_sql("truncate client_sessions, client_session_events, telemetry_batches cascade")
    assert repo.mark_private(session["client_session_id"], "u-jane") == PrivateMark(0, 0)
    _all("codex_multi")
    stored = repo.find(session["client"], session["client_session_id"])
    assert _conversation(repo, stored["id"]) == before
    assert repo.mark_private(session["client_session_id"], "u-anna") is not None
    assert _conversation(repo, stored["id"]) == []


def test_the_client_s_operating_system_is_kept_from_the_first_batch_that_names_it(repo, sessions_repo_bound):
    from tests.session_telemetry_fixtures import claude_prompt_batch

    unnamed = claude_prompt_batch("os-1", "hello", attrs={"user.id": "install-9"})
    ingest("logs", unnamed, token_user=PERSON, token_id="tok-1", received_at=T0)
    assert repo.find("claude_code", "os-1")["os_type"] is None

    named = claude_prompt_batch(
        "os-1", "again", attrs={"user.id": "install-9", "prompt.id": "os-1-p2"}, resource={"os.type": "Windows"}
    )
    ingest("logs", named, token_user=PERSON, token_id="tok-1", received_at=T0)
    assert repo.find("claude_code", "os-1")["os_type"] == "windows"

    renamed = claude_prompt_batch(
        "os-1", "more", attrs={"user.id": "install-9", "prompt.id": "os-1-p3"}, resource={"os.type": "linux"}
    )
    ingest("logs", renamed, token_user=PERSON, token_id="tok-1", received_at=T0)
    assert repo.find("claude_code", "os-1")["os_type"] == "windows"


def test_the_claude_account_is_kept_from_the_first_batch_that_names_an_organization(repo, sessions_repo_bound):
    from src.session_telemetry.account import account_kind
    from tests.session_telemetry_fixtures import claude_prompt_batch

    def send(prompt_id: str, **attrs) -> dict:
        batch = claude_prompt_batch("org-1", "hi", attrs={"user.id": "install-9", "prompt.id": prompt_id, **attrs})
        ingest("logs", batch, token_user=PERSON, token_id="tok-1", received_at=T0)
        return repo.find("claude_code", "org-1")

    assert send("p1")["organization_id"] == ""
    assert send("p2", **{"organization.id": "org-ent"})["organization_id"] == "org-ent"
    assert send("p3", **{"organization.id": "org-other"})["organization_id"] == "org-ent"
    assert send("p4")["organization_id"] == "org-ent"
    batch = claude_prompt_batch("org-2", "hi", attrs={"user.account_uuid": "acct-1", "prompt.id": "p5"})
    ingest("logs", batch, token_user=PERSON, token_id="tok-1", received_at=T0)
    assert repo.find("claude_code", "org-2")["organization_id"] is None
    assert account_kind({"organization_id": ""}) == "no_account"
    assert account_kind({"organization_id": None}) is None


@pytest.mark.parametrize("enabled", [True, False])
def test_a_cowork_export_is_a_cowork_session_only_while_the_switch_is_on(
    repo, users, pg_engine_with_schema, sessions_repo_bound, monkeypatch, enabled
):
    from src.session_telemetry import cowork
    from tests.session_telemetry_fixtures import cowork_batch

    monkeypatch.setattr(cowork, "enabled", lambda: enabled)
    users.create(id="u-jane", email="jane@example.com", name="Jane")
    body = cowork_batch("cw-1", resource={"agnes.user": "jane@example.com"}, user={"user.email": "anna@example.com"})
    result = ingest("logs", body, token_user=SHARED, token_id="tok-cowork", received_at=T0)
    with pg_engine_with_schema.connect() as conn:
        raw = conn.exec_driver_sql("select count(*) from telemetry_batches").scalar()
    row = repo.find("cowork", "cw-1")
    if not enabled:
        assert result.stored == 0 and row is None and raw == 0
        return
    assert (row["owner_user_id"], row["owner_source"]) == ("u-jane", "management") and raw == 1
    events = repo.events(row["id"])
    by_kind = {}
    for e in events:
        by_kind.setdefault(e["kind"], []).append(e)
    assert [e["content"] for e in by_kind["prompt"]] == ["Which table holds orders?"]
    assert [e["content"] for e in by_kind["response"]] == ["Orders are in the orders table."]
    assert [(e["input_tokens"], e["output_tokens"]) for e in by_kind["usage"]] == [(1200, 300)]
    calls = {e["ref"]: e for e in by_kind["tool_call"]}
    assert set(calls) == {"toolu_1", "toolu_2"} and calls["toolu_1"]["content"] == '{"sql": "select 1"}'
    assert [e["ref"] for e in by_kind["tool_result"] if e["is_error"]] == ["toolu_2"]
    assert repo.find("claude_code", "cw-1") is None
