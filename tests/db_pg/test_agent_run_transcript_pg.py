from __future__ import annotations

import contextlib
import hashlib
import json
import uuid
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
import sqlalchemy as sa

_SLUG = "researcher"
USD = 1_000_000
ADDR = "0x" + "ab" * 20
ASSET = "0x036CbD53842c5426634e7929541eC2318f3dCF7e"
FORBIDDEN = "run_transcript_forbidden"


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def pg_env(seeded_app_both):
    return seeded_app_both


@pytest.fixture
def world(pg_env):
    from app.auth.jwt import create_access_token
    from src.repositories import (
        agents_repo,
        resource_grants_repo,
        user_group_members_repo,
        user_groups_repo,
        users_repo,
    )

    users = {
        "owner1": "owner@test.com",
        "grantee1": "grantee@test.com",
        "grantee2": "grantee2@test.com",
    }
    for uid, email in users.items():
        users_repo().create(id=uid, email=email, name=uid)
    everyone = next(g for g in user_groups_repo().list_all() if g["name"] == "Everyone")
    for uid in (*users, "admin1"):
        with contextlib.suppress(Exception):
            user_group_members_repo().add_member(uid, everyone["id"], source="system_seed")
    with contextlib.suppress(Exception):
        resource_grants_repo().create(everyone["id"], "chat", "chat", assigned_by="test")
    agent_id = str(uuid.uuid4())
    agents_repo().create(id=agent_id, owner_user_id="owner1", name="Researcher", slug=_SLUG)
    shared = user_groups_repo().create(name=f"share-{uuid.uuid4().hex[:6]}", created_by="admin1")
    for uid in ("grantee1", "grantee2"):
        user_group_members_repo().add_member(uid, shared["id"], source="admin", added_by="admin1")
    resource_grants_repo().create(shared["id"], "agent", agent_id, assigned_by="admin1")
    tokens = {uid: create_access_token(uid, email) for uid, email in users.items()}
    tokens["admin1"] = pg_env["admin_token"]
    return SimpleNamespace(client=pg_env["client"], agent_id=agent_id, tokens=tokens, emails=users)


def _session(email: str, *, surface: str = "api", agent_id: str | None = None) -> str:
    from app.chat.types import Surface
    from src.repositories import chat_session_repo

    return chat_session_repo().create_session(user_email=email, surface=Surface(surface), agent_id=agent_id).id


def _run(
    w,
    *,
    kind: str = "manual",
    starter: str | None = "owner1",
    session_id: str | None = None,
    turn_id: str | None = "t1",
    status: str = "succeeded",
    prompt: str = "Find the cheapest flight to Lisbon.",
    summary: str = "Booked TAP 1234.",
    agent_id: str | None = None,
    trigger_ref: str | None = None,
) -> str:
    from src.repositories import agent_runs_repo

    run_id = f"run_{uuid.uuid4().hex[:12]}"
    agent_runs_repo().open_run(
        id=run_id,
        agent_id=agent_id or w.agent_id,
        owner_user_id="owner1",
        trigger_kind=kind,
        trigger_ref=trigger_ref,
        prompt=prompt,
        status="running",
        triggered_by_user_id=starter,
        session_id=session_id,
        turn_id=turn_id,
    )
    if status != "running":
        agent_runs_repo().close_run(run_id, status, summary=summary, session_id=session_id)
    return run_id


def _msg(session_id: str, role: str, content: str, *, turn_id: str | None = "t1", **kw):
    from src.repositories import chat_message_repo

    return chat_message_repo().append_message(session_id=session_id, role=role, content=content, turn_id=turn_id, **kw)


def _url(run_id: str, ref: str = _SLUG) -> str:
    return f"/api/v1/agents/{ref}/runs/{run_id}/transcript"


def _get(w, run_id: str, who: str, ref: str | None = None, **params):
    if ref is None:
        ref = _SLUG if who == "owner1" else w.agent_id
    return w.client.get(_url(run_id, ref), params=params, headers=_auth(w.tokens[who]))


def _owner_run(w, **kw) -> tuple[str, str]:
    session_id = _session(w.emails["owner1"])
    _msg(session_id, "user", "Find the cheapest flight to Lisbon.")
    _msg(session_id, "assistant", "Booked TAP 1234.")
    return _run(w, session_id=session_id, **kw), session_id


def _forbidden(resp) -> None:
    assert resp.status_code == 403, resp.text
    assert resp.json()["detail"]["code"] == FORBIDDEN


@pytest.fixture
def wallet(world):
    from src.repositories import wallet_repo

    repo = wallet_repo()
    wallet_row = repo.create_wallet(ADDR, "base-sepolia", ASSET)
    merchant, _ = repo.upsert_merchant("https://m.example", "0x" + "cd" * 20, "base-sepolia", world.agent_id)
    repo.upsert_allowance("owner1", 100 * USD, 1000 * USD, False, "admin1")
    mandate = repo.create_mandate(
        wallet_id=wallet_row["id"],
        funding_user_id="owner1",
        agent_id=world.agent_id,
        session_id=None,
        task="research",
        amount_atomic=500 * USD,
        period="none",
        per_purchase_cap_atomic=None,
        expires_at=datetime.now(UTC) + timedelta(days=30),
    )
    return SimpleNamespace(repo=repo, wallet=wallet_row, merchant=merchant, mandate=mandate)


def _buy(wallet, world, session_id: str | None, turn_id: str | None, amount: int = USD) -> str:
    from src.wallet.limits import ReservationSettings

    row, _ = wallet.repo.reserve_purchase(
        wallet_id=wallet.wallet["id"],
        mandate_id=wallet.mandate["id"],
        merchant_id=wallet.merchant["id"],
        funding_user_id="owner1",
        idempotency_key=uuid.uuid4().hex,
        amount=amount,
        expected_mandate_revision=None,
        fields={
            "method": "GET",
            "url": "https://m.example/data?key=SECRET",
            "request_sha256": uuid.uuid4().hex,
            "purpose": "p",
            "agent_id": world.agent_id,
            "session_id": session_id,
            "turn_id": turn_id,
        },
        now=datetime.now(UTC),
        settings=ReservationSettings(duplicate_window_s=0, max_purchase_atomic=10 * USD, reserved_lease_s=60),
    )
    now = datetime.now(UTC)
    wallet.repo.mark_signed(
        row["id"], ADDR, {"sig": "0x00"}, "0x" + uuid.uuid4().hex, now + timedelta(minutes=5), now=now
    )
    wallet.repo.mark_settled(row["id"], uuid.uuid4().hex, "0x" + uuid.uuid4().hex, 100)
    return row["id"]


def _mint_agent_pat(user_id: str, email: str, agent_id: str) -> str:
    from app.auth.jwt import create_access_token
    from src.repositories import access_token_repo

    token_id = str(uuid.uuid4())
    jwt_token = create_access_token(
        user_id=user_id, email=email, token_id=token_id, typ="agent_pat", extra_claims={"agent_id": agent_id}
    )
    access_token_repo().create(
        id=token_id,
        user_id=user_id,
        name="test-agent-pat",
        token_hash=hashlib.sha256(jwt_token.encode()).hexdigest(),
        prefix=token_id.replace("-", "")[:8],
        agent_id=agent_id,
    )
    return jwt_token


def _texts(body: dict) -> list[str]:
    return [p["text"] for m in body["messages"] for p in m["parts"] if p["type"] == "text"]


def _audit_rows(action: str) -> list[dict]:
    from src.db_pg import get_engine

    with get_engine().connect() as conn:
        rows = conn.execute(
            sa.text("SELECT user_id, params FROM audit_log WHERE action = :a ORDER BY timestamp"), {"a": action}
        ).mappings()
        return [dict(r) for r in rows]


class TestWhoMayRead:
    @pytest.mark.pg_only
    def test_owner_reads_a_run_they_started(self, world):
        run_id, _ = _owner_run(world)
        resp = _get(world, run_id, "owner1")
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["run_id"] == run_id
        assert body["scope"] == "turn"
        assert body["history"] == "exact"
        assert _texts(body) == ["Find the cheapest flight to Lisbon.", "Booked TAP 1234."]

    @pytest.mark.pg_only
    @pytest.mark.parametrize("kind", ["schedule", "webhook"])
    def test_owner_reads_an_unattended_run_that_ran_as_the_owner(self, world, kind):
        run_id, _ = _owner_run(world, kind=kind, starter=None)
        assert _get(world, run_id, "owner1").status_code == 200

    @pytest.mark.pg_only
    def test_workflow_principal_reads_a_run_a_workflow_step_launched(self, world):
        session_id = _session(world.emails["grantee1"])
        _msg(session_id, "user", "step prompt")
        run_id = _run(world, kind="event", starter=None, session_id=session_id, trigger_ref="workflow:wfr_1")
        resp = _get(world, run_id, "grantee1")
        assert resp.status_code == 200, resp.text
        assert resp.json()["history"] == "exact"
        _forbidden(_get(world, run_id, "grantee2"))
        _forbidden(_get(world, run_id, "owner1"))
        assert _get(world, run_id, "admin1", ref=world.agent_id).status_code == 200

    @pytest.mark.pg_only
    def test_a_workflow_run_someone_else_started_is_read_by_its_principal_not_its_starter(self, world):
        session_id = _session(world.emails["grantee1"])
        _msg(session_id, "user", "step prompt")
        run_id = _run(world, kind="event", starter="grantee2", session_id=session_id, trigger_ref="workflow:wfr_2")
        assert _get(world, run_id, "grantee1").status_code == 200
        _forbidden(_get(world, run_id, "grantee2"))

    @pytest.mark.pg_only
    def test_an_event_run_that_no_workflow_launched_stays_closed_to_its_principal(self, world):
        session_id = _session(world.emails["grantee1"])
        _msg(session_id, "user", "q")
        run_id = _run(world, kind="event", starter=None, session_id=session_id, trigger_ref="other:wfr_1")
        _forbidden(_get(world, run_id, "grantee1"))

    @pytest.mark.pg_only
    def test_owner_cannot_read_a_run_a_grantee_started(self, world):
        session_id = _session(world.emails["grantee1"])
        _msg(session_id, "user", "my private question")
        run_id = _run(world, starter="grantee1", session_id=session_id)
        _forbidden(_get(world, run_id, "owner1"))

    @pytest.mark.pg_only
    def test_the_grantee_who_started_it_reads_it_and_no_other_grantee_does(self, world):
        session_id = _session(world.emails["grantee1"])
        _msg(session_id, "user", "my private question")
        run_id = _run(world, starter="grantee1", session_id=session_id)
        mine = _get(world, run_id, "grantee1")
        assert mine.status_code == 200, mine.text
        assert _texts(mine.json()) == ["my private question"]
        _forbidden(_get(world, run_id, "grantee2"))

    @pytest.mark.pg_only
    def test_an_admin_without_a_run_grant_reads_by_agent_id_but_not_by_a_foreign_slug(self, world):
        session_id = _session(world.emails["grantee1"])
        _msg(session_id, "user", "q")
        run_id = _run(world, starter="grantee1", session_id=session_id)
        assert _get(world, run_id, "admin1", ref=world.agent_id).status_code == 200
        resp = _get(world, run_id, "admin1", ref=_SLUG)
        assert resp.status_code == 404, resp.text

    @pytest.mark.pg_only
    @pytest.mark.parametrize(
        "case", ["session_gone", "no_starter_on_manual", "no_starter_on_chat", "starter_not_session"]
    )
    def test_ambiguous_history_is_admin_only(self, world, case):
        session_id = _session(world.emails["owner1"])
        _msg(session_id, "user", "q")
        kw: dict = {"session_id": session_id}
        if case == "session_gone":
            kw = {"session_id": "sess_gone", "starter": "owner1"}
        elif case == "no_starter_on_manual":
            kw["starter"] = None
        elif case == "no_starter_on_chat":
            kw.update(starter=None, kind="chat")
        else:
            kw["starter"] = "grantee1"
        run_id = _run(world, **kw)
        _forbidden(_get(world, run_id, "owner1"))
        _forbidden(_get(world, run_id, "grantee1"))
        admin = _get(world, run_id, "admin1")
        assert admin.status_code == 200, admin.text
        assert admin.json()["history"] != "exact"

    @pytest.mark.pg_only
    def test_an_agent_pat_for_another_agent_is_refused(self, world):
        from src.repositories import agents_repo

        other_id = str(uuid.uuid4())
        agents_repo().create(id=other_id, owner_user_id="owner1", name="Other", slug="other")
        run_id, _ = _owner_run(world)
        token = _mint_agent_pat("owner1", world.emails["owner1"], other_id)
        resp = world.client.get(_url(run_id), headers=_auth(token))
        assert resp.status_code == 403, resp.text
        assert resp.json()["detail"]["code"] == "agent_pat_wrong_agent"

    @pytest.mark.pg_only
    def test_a_caller_without_chat_access_is_refused(self, world, monkeypatch):
        run_id, _ = _owner_run(world)
        monkeypatch.setattr("app.api.agent_runtime.can_access", lambda *a, **k: False)
        resp = _get(world, run_id, "owner1")
        assert resp.status_code == 403, resp.text
        assert resp.json()["detail"]["code"] == "chat_access_denied"

    @pytest.mark.pg_only
    def test_a_run_of_another_agent_is_a_404(self, world):
        from src.repositories import agents_repo

        other_id = str(uuid.uuid4())
        agents_repo().create(id=other_id, owner_user_id="owner1", name="Other", slug="other")
        session_id = _session(world.emails["owner1"])
        run_id = _run(world, session_id=session_id, agent_id=other_id)
        resp = _get(world, run_id, "owner1")
        assert resp.status_code == 404, resp.text
        assert resp.json()["detail"]["code"] == "run_not_found"

    @pytest.mark.pg_only
    def test_reads_and_refusals_are_audited_without_content(self, world):
        run_id, session_id = _owner_run(world)
        assert _get(world, run_id, "owner1").status_code == 200
        _forbidden(_get(world, run_id, "grantee1"))
        views = _audit_rows("agent_run.transcript_view")
        assert views and views[-1]["user_id"] == "owner1"
        params = views[-1]["params"]
        params = json.loads(params) if isinstance(params, str) else params
        assert params == {
            "agent_id": world.agent_id,
            "run_id": run_id,
            "session_id": session_id,
            "basis": "starter",
            "scope": "turn",
        }
        denied = _audit_rows("agent_run.transcript_denied")
        assert denied and denied[-1]["user_id"] == "grantee1"
        assert "Lisbon" not in json.dumps(views + denied, default=str)


class TestScoping:
    @pytest.mark.pg_only
    def test_two_chat_runs_in_one_session_are_disjoint(self, world, wallet):
        session_id = _session(world.emails["owner1"], surface="web", agent_id=world.agent_id)
        _msg(session_id, "user", "first question", turn_id="ta")
        _msg(session_id, "assistant", "first answer", turn_id="ta")
        _msg(session_id, "user", "second question", turn_id="tb")
        first_buy = _buy(wallet, world, session_id, "ta")
        second_buy = _buy(wallet, world, session_id, "tb")
        run_a = _run(world, kind="chat", session_id=session_id, turn_id="ta")
        run_b = _run(world, kind="chat", session_id=session_id, turn_id="tb")
        a = _get(world, run_a, "owner1").json()
        b = _get(world, run_b, "owner1").json()
        assert _texts(a) == ["first question", "first answer"]
        assert _texts(b) == ["second question"]
        assert [p["id"] for p in a["purchases"]] == [first_buy]
        assert [p["id"] for p in b["purchases"]] == [second_buy]

    @pytest.mark.pg_only
    def test_a_legacy_chat_row_without_a_turn_is_unavailable(self, world, wallet):
        session_id = _session(world.emails["owner1"], surface="web")
        _msg(session_id, "user", "old question", turn_id=None)
        _buy(wallet, world, session_id, None)
        run_id = _run(world, kind="chat", session_id=session_id, turn_id=None)
        body = _get(world, run_id, "owner1").json()
        assert (body["scope"], body["history"], body["messages"], body["purchases"]) == (
            "unavailable",
            "ambiguous",
            [],
            [],
        )

    @pytest.mark.pg_only
    def test_a_legacy_one_shot_whose_session_was_continued_shows_nothing_of_the_continuation(self, world, wallet):
        session_id = _session(world.emails["owner1"])
        _msg(session_id, "user", "q", turn_id=None)
        _msg(session_id, "assistant", "a", turn_id=None)
        run_id = _run(world, session_id=session_id, turn_id=None)
        _msg(session_id, "user", "a later follow-up", turn_id="t-later")
        _buy(wallet, world, session_id, "t-later")
        _buy(wallet, world, session_id, None)
        body = _get(world, run_id, "owner1").json()
        assert (body["scope"], body["history"]) == ("unavailable", "ambiguous")
        assert body["messages"] == []
        assert body["purchases"] == []
        assert "a later follow-up" not in json.dumps(body)

    @pytest.mark.pg_only
    def test_a_shared_session_without_a_turn_is_unavailable(self, world):
        session_id = _session(world.emails["owner1"])
        _msg(session_id, "user", "q", turn_id=None)
        run_id = _run(world, session_id=session_id, turn_id=None)
        _run(world, session_id=session_id, turn_id=None)
        assert _get(world, run_id, "owner1").json()["scope"] == "unavailable"

    @pytest.mark.pg_only
    def test_turn_scope_counts_unattributed_purchases_without_listing_them(self, world, wallet):
        run_id, session_id = _owner_run(world)
        attributed = _buy(wallet, world, session_id, "t1")
        _buy(wallet, world, session_id, None)
        body = _get(world, run_id, "owner1").json()
        assert [p["id"] for p in body["purchases"]] == [attributed]
        assert body["unattributed_purchases"] == 1

    @pytest.mark.pg_only
    def test_a_purchase_in_another_session_during_the_run_is_not_included(self, world, wallet):
        run_id, _ = _owner_run(world)
        _buy(wallet, world, _session(world.emails["owner1"]), "t1")
        assert _get(world, run_id, "owner1").json()["purchases"] == []

    @pytest.mark.pg_only
    def test_purchases_carry_no_url_headers_or_bodies(self, world, wallet):
        run_id, session_id = _owner_run(world)
        _buy(wallet, world, session_id, "t1", amount=1_500_000)
        (purchase,) = _get(world, run_id, "owner1").json()["purchases"]
        assert set(purchase) == {
            "id",
            "state",
            "amount_atomic",
            "amount_usd",
            "network",
            "merchant_origin",
            "reserved_at",
            "resolved_at",
            "refusal",
        }
        assert purchase["amount_usd"] == "1.5"
        assert purchase["merchant_origin"] == "https://m.example"
        assert "SECRET" not in json.dumps(purchase)


class TestContent:
    @pytest.mark.pg_only
    def test_tool_results_from_parts_are_returned_masked(self, world):
        session_id = _session(world.emails["owner1"])
        _msg(session_id, "user", "buy it")
        parts = [
            {"type": "text", "text": "Buying."},
            {
                "type": "tool",
                "tool_use_id": "tu1",
                "tool": "wallet_purchase",
                "args": {"url": "https://m.example", "headers": {"X-PAYMENT": "pay-secret"}, "token": "visible"},
                "state": "output-error",
                "is_error": True,
                "result": json.dumps({"response_headers": {"Set-Cookie": "sid=1"}, "status": 402}),
            },
            {"type": "text", "text": "It failed."},
        ]
        _msg(session_id, "assistant", "Buying. It failed.", parts=parts)
        run_id = _run(world, session_id=session_id)
        body = _get(world, run_id, "owner1").json()
        assistant = body["messages"][1]
        assert [p["type"] for p in assistant["parts"]] == ["text", "tool", "text"]
        tool = assistant["parts"][1]
        assert (tool["state"], tool["is_error"]) == ("output-error", True)
        assert tool["args"]["token"] == "visible"
        assert "pay-secret" not in json.dumps(body)
        assert "sid=1" not in json.dumps(body)
        assert "402" in tool["result"]

    @pytest.mark.pg_only
    def test_a_legacy_assistant_row_has_text_and_args_only_tools(self, world):
        session_id = _session(world.emails["owner1"])
        _msg(session_id, "assistant", "Done.", tool_calls=[{"tool": "Bash", "args": {"command": "ls"}}])
        run_id = _run(world, session_id=session_id)
        (message,) = _get(world, run_id, "owner1").json()["messages"]
        assert message["parts"] == [
            {"type": "text", "text": "Done."},
            {
                "type": "tool",
                "tool_use_id": None,
                "tool": "Bash",
                "state": "input-available",
                "args": {"command": "ls"},
            },
        ]

    @pytest.mark.pg_only
    def test_oversized_text_carries_a_marker(self, world):
        from src import transcript_parts

        session_id = _session(world.emails["owner1"])
        _msg(session_id, "assistant", "z" * (transcript_parts.TEXT_PART_MAX_CHARS + 3))
        run_id = _run(world, session_id=session_id)
        (part,) = _get(world, run_id, "owner1").json()["messages"][0]["parts"]
        assert part["truncated"] is True
        assert part["original_chars"] == transcript_parts.TEXT_PART_MAX_CHARS + 3


class TestPaging:
    @pytest.mark.pg_only
    def test_the_page_budget_cuts_and_the_cursor_walk_returns_every_message_once(self, world, monkeypatch):
        from src import transcript_parts

        session_id = _session(world.emails["owner1"])
        for i in range(6):
            _msg(session_id, "user" if i % 2 == 0 else "assistant", f"m{i}-" + "x" * 300)
        run_id = _run(world, session_id=session_id)
        monkeypatch.setattr(transcript_parts, "PAGE_CHAR_BUDGET", 900)
        seen: list[str] = []
        cursor = None
        pages = 0
        while True:
            params = {"cursor": cursor} if cursor else {}
            body = _get(world, run_id, "owner1", **params).json()
            pages += 1
            seen.extend(m["id"] for m in body["messages"])
            if pages == 1:
                assert body["messages_truncated"] is True
            if not body["next_cursor"]:
                break
            assert "purchases" not in body or body["purchases"] == []
            cursor = body["next_cursor"]
        assert pages > 1
        assert len(seen) == 6 == len(set(seen))

    @pytest.mark.pg_only
    def test_limit_pages_and_purchases_come_on_the_first_page_only(self, world, wallet):
        run_id, session_id = _owner_run(world)
        _buy(wallet, world, session_id, "t1")
        first = _get(world, run_id, "owner1", limit=1).json()
        assert len(first["messages"]) == 1 and first["next_cursor"]
        assert len(first["purchases"]) == 1
        second = _get(world, run_id, "owner1", limit=1, cursor=first["next_cursor"]).json()
        assert len(second["messages"]) == 1
        assert second["purchases"] == []
        assert second["next_cursor"] is None

    @pytest.mark.pg_only
    def test_purchases_past_the_cap_are_flagged(self, world, wallet, monkeypatch):
        from src import transcript_parts

        monkeypatch.setattr(transcript_parts, "MAX_PURCHASES", 2)
        run_id, session_id = _owner_run(world)
        for _ in range(3):
            _buy(wallet, world, session_id, "t1")
        body = _get(world, run_id, "owner1").json()
        assert len(body["purchases"]) == 2
        assert body["purchases_truncated"] is True

    @pytest.mark.pg_only
    def test_a_cursor_naming_a_message_of_another_turn_is_refused(self, world):
        from app.cursor import encode_id_cursor

        session_id = _session(world.emails["owner1"], surface="web", agent_id=world.agent_id)
        _msg(session_id, "user", "first", turn_id="ta")
        other_turn = _msg(session_id, "user", "second", turn_id="tb")
        run_id = _run(world, kind="chat", session_id=session_id, turn_id="ta")
        resp = _get(world, run_id, "owner1", cursor=encode_id_cursor(other_turn.id, scope=run_id))
        assert resp.status_code == 400, resp.text
        assert resp.json()["detail"]["error"] == "invalid_cursor"

    @pytest.mark.pg_only
    def test_a_limit_over_the_ceiling_and_a_foreign_cursor_are_typed_400s(self, world):
        run_id, _ = _owner_run(world)
        other_id, _ = _owner_run(world)
        assert _get(world, run_id, "owner1", limit=100000).json()["detail"]["error"] == "invalid_query"
        cursor = _get(world, other_id, "owner1", limit=1).json()["next_cursor"]
        resp = _get(world, run_id, "owner1", cursor=cursor)
        assert resp.status_code == 400
        assert resp.json()["detail"]["error"] == "invalid_cursor"

    @pytest.mark.pg_only
    @pytest.mark.parametrize(("status", "complete"), [("running", False), ("succeeded", True), ("failed", True)])
    def test_complete_follows_the_run_status(self, world, status, complete):
        run_id, _ = _owner_run(world, status=status)
        assert _get(world, run_id, "owner1").json()["complete"] is complete


class TestChatRunTurnId:
    @pytest.mark.pg_only
    def test_open_chat_run_records_the_turn(self, world):
        from app.chat.agent_run_chat import open_chat_run
        from src.repositories import agent_runs_repo

        session_id = _session(world.emails["owner1"], surface="web", agent_id=world.agent_id)
        run = open_chat_run(
            agent_id=world.agent_id, session_id=session_id, prompt="hi", triggered_by_user_id="owner1", turn_id="t-9"
        )
        assert run is not None
        assert agent_runs_repo().get(run.run_id)["turn_id"] == "t-9"


class TestRunListPrivacy:
    def _two_grantee_runs(self, w):
        own_session = _session(w.emails["grantee1"])
        own = _run(w, starter="grantee1", session_id=own_session, prompt="grantee1 prompt", summary="grantee1 summary")
        other_session = _session(w.emails["grantee2"])
        other = _run(w, starter="grantee2", session_id=other_session, prompt="grantee2 prompt", summary="g2 summary")
        return own, other

    @pytest.mark.pg_only
    def test_a_grantee_sees_content_only_for_runs_they_started(self, world):
        own, other = self._two_grantee_runs(world)
        resp = world.client.get(f"/api/v1/agents/{world.agent_id}/runs", headers=_auth(world.tokens["grantee1"]))
        assert resp.status_code == 200, resp.text
        rows = {r["id"]: r for r in resp.json()["data"]}
        assert rows[own]["summary"] == "grantee1 summary"
        assert rows[own]["content_withheld"] is False
        withheld = rows[other]
        assert withheld["content_withheld"] is True
        assert withheld["status"] == "succeeded"
        assert withheld["started_at"] and withheld["finished_at"]
        for field in ("summary", "session_id", "job_id", "error_message", "attention_reason", "triggered_by_user_id"):
            assert withheld[field] is None, field
        assert "g2 summary" not in resp.text

    @pytest.mark.pg_only
    def test_the_detail_withholds_another_grantees_prompt(self, world):
        own, other = self._two_grantee_runs(world)
        headers = _auth(world.tokens["grantee1"])
        mine = world.client.get(f"/api/v1/agents/{world.agent_id}/runs/{own}", headers=headers).json()
        assert mine["prompt"] == "grantee1 prompt"
        theirs = world.client.get(f"/api/v1/agents/{world.agent_id}/runs/{other}", headers=headers).json()
        assert theirs["content_withheld"] is True
        assert theirs["started_by"] == "someone"
        assert mine["started_by"] == "you"
        assert theirs["prompt"] is None
        assert theirs["summary"] is None
        assert theirs["outcome"] is None

    @pytest.mark.pg_only
    def test_a_grantee_run_on_someone_elses_session_is_withheld_from_them(self, world):
        session_id = _session(world.emails["owner1"])
        run_id = _run(world, starter="grantee1", session_id=session_id, summary="owner-session summary")
        resp = world.client.get(
            f"/api/v1/agents/{world.agent_id}/runs/{run_id}", headers=_auth(world.tokens["grantee1"])
        )
        assert resp.json()["content_withheld"] is True

    @pytest.mark.pg_only
    def test_an_admin_outside_an_unrated_chat_gets_the_run_without_its_text(self, world, monkeypatch):
        from app import instance_config
        from src.repositories import resource_grants_repo, user_group_members_repo, user_groups_repo
        from src.session_sensitivity.policy import SensitivityConfig

        group = user_groups_repo().create(name=f"admins-{uuid.uuid4().hex[:6]}", created_by="admin1")
        user_group_members_repo().add_member("admin1", group["id"], source="admin", added_by="admin1")
        resource_grants_repo().create(group["id"], "agent", world.agent_id, assigned_by="admin1")
        monkeypatch.setattr(instance_config, "get_session_sensitivity_config", lambda: SensitivityConfig())
        session_id = _session(world.emails["grantee1"])
        run_id = _run(world, starter="grantee1", session_id=session_id, prompt="secret ask", summary="secret answer")
        url = f"/api/v1/agents/{world.agent_id}/runs"
        detail = world.client.get(f"{url}/{run_id}", headers=_auth(world.tokens["admin1"])).json()
        listed = world.client.get(url, headers=_auth(world.tokens["admin1"])).json()["data"]
        owner = world.client.get(f"{url}/{run_id}", headers=_auth(world.tokens["owner1"])).json()
        assert (detail["prompt"], detail["summary"], detail["content_withheld"]) == (None, None, True)
        assert detail["status"] == "succeeded" and detail["session_id"] == session_id
        assert "secret" not in str(listed)
        assert (owner["prompt"], owner["summary"]) == ("secret ask", "secret answer")

    @pytest.mark.pg_only
    def test_the_owner_still_sees_every_run(self, world):
        own, other = self._two_grantee_runs(world)
        rows = {
            r["id"]: r
            for r in world.client.get(f"/api/v1/agents/{_SLUG}/runs", headers=_auth(world.tokens["owner1"])).json()[
                "data"
            ]
        }
        assert rows[own]["summary"] == "grantee1 summary"
        assert rows[other]["summary"] == "g2 summary"
        assert not rows[other]["content_withheld"]

    @pytest.mark.pg_only
    def test_a_grantee_sees_who_started_each_run_without_its_content(self, world):
        own, other = self._two_grantee_runs(world)
        scheduled = _run(world, kind="schedule", starter=None, status="failed", summary="schedule secret")
        owner_chat = _run(world, kind="chat", starter="owner1", summary="owner chat secret")

        body = world.client.get(f"/api/v1/agents/{world.agent_id}/runs", headers=_auth(world.tokens["grantee1"])).json()

        rows = {r["id"]: r for r in body["data"]}
        assert body["owner_name"] == "owner1"
        assert rows[scheduled]["trigger_kind"] == "schedule"
        assert rows[scheduled]["started_by"] == "owner"
        assert rows[scheduled]["content_withheld"] is True
        assert rows[owner_chat]["trigger_kind"] == "chat"
        assert rows[owner_chat]["started_by"] == "someone"
        assert rows[own]["started_by"] == "you"
        assert rows[other]["started_by"] == "someone"
        assert rows[other]["triggered_by_user_id"] is None
        assert "schedule secret" not in str(body)
        assert "owner chat secret" not in str(body)

    @pytest.mark.pg_only
    def test_mine_lists_only_the_callers_own_runs(self, world):
        own, other = self._two_grantee_runs(world)
        _run(world, kind="schedule", starter=None)

        body = world.client.get(
            f"/api/v1/agents/{world.agent_id}/runs", params={"mine": "true"}, headers=_auth(world.tokens["grantee1"])
        ).json()

        assert [r["id"] for r in body["data"]] == [own]
        assert body["data"][0]["content_withheld"] is False
        assert body["has_more"] is False

    @pytest.mark.pg_only
    def test_mine_pages_through_the_callers_runs(self, world):
        session = _session(world.emails["grantee1"])
        ids = [_run(world, starter="grantee1", session_id=session) for _ in range(3)]
        _run(world, starter="grantee2")
        headers = _auth(world.tokens["grantee1"])
        url = f"/api/v1/agents/{world.agent_id}/runs"

        first = world.client.get(url, params={"mine": "true", "limit": 2}, headers=headers).json()
        second = world.client.get(
            url, params={"mine": "true", "limit": 2, "cursor": first["next_cursor"]}, headers=headers
        ).json()

        assert first["has_more"] is True
        assert second["has_more"] is False
        assert sorted(r["id"] for r in first["data"] + second["data"]) == sorted(ids)

    @pytest.mark.pg_only
    def test_the_owner_gets_no_owner_name(self, world):
        _run(world, kind="schedule", starter=None)

        body = world.client.get(f"/api/v1/agents/{_SLUG}/runs", headers=_auth(world.tokens["owner1"])).json()

        assert body["owner_name"] is None
        assert body["data"][0]["started_by"] == "owner"


def test_duckdb_answers_the_typed_501(seeded_app_both):
    env = seeded_app_both
    if env["backend"] != "duckdb":
        pytest.skip("the DuckDB half of the contract")
    from src.repositories import agents_repo, resource_grants_repo, user_group_members_repo, user_groups_repo

    agents_repo().create(id=str(uuid.uuid4()), owner_user_id="analyst1", name="R", slug=_SLUG)
    with contextlib.suppress(Exception):
        everyone = next(g for g in user_groups_repo().list_all() if g["name"] == "Everyone")
        user_group_members_repo().add_member("analyst1", everyone["id"], source="system_seed")
        resource_grants_repo().create(everyone["id"], "chat", "chat", assigned_by="test")
    resp = env["client"].get(_url("run_x"), headers=_auth(env["analyst_token"]))
    assert resp.status_code == 501, resp.text
    assert resp.json()["error"] == "requires_postgres_backend"


@pytest.mark.pg_only
def test_run_console_names_the_agent_of_each_agent_step(world):
    from src.workflows.engine.console import _agent_runs

    run_id = _run(world, kind="event", starter=None, trigger_ref="workflow:wfr_1")
    steps = [
        {"id": "step_a", "agent_run_id": run_id},
        {"id": "step_b", "agent_run_id": None},
        {"id": "step_c", "agent_run_id": "run_gone"},
    ]
    assert _agent_runs(steps) == {
        "step_a": {
            "agent_run_id": run_id,
            "agent_id": world.agent_id,
            "agent_slug": _SLUG,
            "agent_name": "Researcher",
        }
    }
