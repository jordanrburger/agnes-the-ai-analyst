from __future__ import annotations

import pytest

from src.repositories import chat_admin_changes_repo
from tests.db_pg import _chat_admin_change_world
from tests.db_pg._chat_admin_change_world import ADMIN_EMAIL, age_request, decide_as, held_request

admin_change_world = _chat_admin_change_world.admin_change_world

pytestmark = pytest.mark.pg_only

DOMAIN_PATH = "/api/admin/memory-domains"


def _ask_knowledge(world, slug: str = "churn") -> dict:
    world.set_policy("knowledge", "ask")
    return {"method": "POST", "path": DOMAIN_PATH, "body": {"name": slug.title(), "slug": slug}}


def _create_domain(world, slug: str):
    return world.client.post(DOMAIN_PATH, headers=world.chat_headers(), json={"name": slug.title(), "slug": slug})


def _transfer(world, email: str):
    return world.client.post(
        f"/api/admin/agents/{world.agent_id}/transfer-ownership",
        headers=world.foundation_headers(),
        json={"new_owner_user_id": "analyst1", "new_owner_email": email},
    )


def _clear(world, headers=None, session_id: str | None = None):
    return world.client.post(
        f"/api/chat/sessions/{session_id or world.session_id}/outside-content/clear",
        headers=headers if headers is not None else world.browser_headers(),
        json={},
    )


def _pat_headers() -> dict:
    import hashlib
    import uuid

    from app.auth.jwt import create_access_token
    from src.repositories import access_token_repo

    token_id = str(uuid.uuid4())
    token = create_access_token(user_id="admin1", email="admin@test.com", token_id=token_id, typ="pat")
    access_token_repo().create(
        id=token_id,
        user_id="admin1",
        name="t",
        token_hash=hashlib.sha256(token.encode()).hexdigest(),
        prefix=token_id.replace("-", "")[:8],
        surface="full",
    )
    return {"Authorization": f"Bearer {token}"}


def _person_route(world, route: str, who: str):
    headers = {
        "chat": world.chat_headers(),
        "foundation": world.foundation_headers(),
        "pat": _pat_headers(),
        "other_person": world.browser_headers("analyst1"),
    }[who]
    if route == "clear":
        return _clear(world, headers)
    change_id, digest = held_request(world, **_ask_knowledge(world, f"route-{who}"))
    return decide_as(world, change_id, "run", digest, headers)


def _remove_from_admin_group(user_id: str) -> None:
    from src.db import SYSTEM_ADMIN_GROUP
    from src.repositories import user_group_members_repo, user_groups_repo

    group = user_groups_repo().get_by_name(SYSTEM_ADMIN_GROUP)
    user_group_members_repo().remove_member(user_id, group["id"])


def test_an_ownership_transfer_from_a_tool_waits_for_the_card_then_runs(admin_change_world):
    w = admin_change_world
    held = _transfer(w, "analyst@test.com")
    assert held.status_code == 202
    change_id = held.json()["request_id"]
    digest = chat_admin_changes_repo().get(change_id)["request_digest"]
    assert decide_as(w, change_id, "run", digest).status_code == 202
    got = w.client.get(f"/api/chat/admin-changes/{change_id}?wait=5", headers=w.chat_headers())
    assert got.status_code == 200, got.text


def test_clearing_restores_an_allowed_change_after_outside_content(admin_change_world):
    w = admin_change_world
    assert _create_domain(w, "a1").status_code == 201
    w.taint("web", "example.com")
    assert _create_domain(w, "a2").status_code == 202
    assert _clear(w).status_code == 200
    assert _create_domain(w, "a3").status_code == 201


def test_an_outside_email_goes_to_the_card_after_clearing_unless_the_person_typed_it(admin_change_world):
    from src.repositories import chat_message_repo

    w = admin_change_world
    w.set_policy("ownership_transfers", "allow")
    w.taint("web", "example.com")
    w.record_value("email", "dana@outside.example")
    assert _clear(w).status_code == 200
    assert _transfer(w, "dana@outside.example").status_code == 202
    chat_message_repo().append_message(
        session_id=w.session_id, role="user", content="use dana@outside.example", sender_email=ADMIN_EMAIL
    )
    assert _transfer(w, "dana@outside.example").status_code != 202


@pytest.mark.parametrize("route", ["decision", "clear"])
@pytest.mark.parametrize("who,status", [("chat", 403), ("foundation", 403), ("pat", 403), ("other_person", 404)])
def test_only_the_persons_browser_decides_or_clears(admin_change_world, route, who, status):
    assert _person_route(admin_change_world, route, who).status_code == status


def test_a_foreign_origin_is_refused(admin_change_world):
    w = admin_change_world
    change_id, digest = held_request(w, **_ask_knowledge(w))
    headers = {**w.browser_headers(), "Origin": "https://evil.example"}
    response = decide_as(w, change_id, "run", digest, headers)
    assert response.status_code == 403 and response.json()["detail"]["code"] == "admin_change_origin"
    assert _clear(w, headers).status_code == 403


def test_a_wrong_digest_runs_nothing(admin_change_world):
    w = admin_change_world
    change_id, _ = held_request(w, **_ask_knowledge(w))
    assert decide_as(w, change_id, "run", "sha256:0").status_code == 409
    assert chat_admin_changes_repo().get(change_id)["state"] == "pending"


def test_a_second_run_click_is_refused_and_nothing_runs_twice(admin_change_world):
    w = admin_change_world
    change_id, digest = held_request(w, **_ask_knowledge(w))
    first = decide_as(w, change_id, "run", digest).status_code
    second = decide_as(w, change_id, "run", digest).status_code
    assert (first, second) == (202, 409)


def test_run_after_the_person_lost_admin_is_refused(admin_change_world):
    w = admin_change_world
    change_id, digest = held_request(w, **_ask_knowledge(w))
    _remove_from_admin_group("admin1")
    assert decide_as(w, change_id, "run", digest).status_code == 409


def test_an_expired_ask_cannot_be_run(admin_change_world):
    w = admin_change_world
    change_id, digest = held_request(w, **_ask_knowledge(w))
    age_request(change_id, 301)
    assert decide_as(w, change_id, "run", digest).status_code == 410
    assert chat_admin_changes_repo().get(change_id)["state"] == "expired"


def test_the_sweep_expires_an_unanswered_ask(admin_change_world):
    from app.chat.admin_change_execute import sweep

    w = admin_change_world
    change_id, _ = held_request(w, **_ask_knowledge(w))
    age_request(change_id, 301)
    assert sweep()["expired"] == 1
    assert chat_admin_changes_repo().get(change_id)["state"] == "expired"


def test_a_declined_change_answers_403_and_other_people_see_nothing(admin_change_world):
    w = admin_change_world
    change_id, digest = held_request(w, **_ask_knowledge(w))
    assert decide_as(w, change_id, "decline", digest).status_code == 200
    answer = w.client.get(f"/api/chat/admin-changes/{change_id}", headers=w.chat_headers())
    assert answer.status_code == 403 and answer.json()["detail"]["code"] == "admin_change_declined"
    assert (
        w.client.get(f"/api/chat/admin-changes/{change_id}", headers=w.browser_headers("analyst1")).status_code == 404
    )


def test_the_lists_and_the_outside_content_state_are_the_persons_own(admin_change_world):
    w = admin_change_world
    change_id, _ = held_request(w, **_ask_knowledge(w))
    mine = w.client.get(f"/api/chat/sessions/{w.session_id}/admin-changes", headers=w.browser_headers())
    assert [c["request_id"] for c in mine.json()["changes"]] == [change_id]
    overall = w.client.get("/api/me/admin-changes", headers=w.browser_headers())
    assert [c["request_id"] for c in overall.json()["changes"]] == [change_id]
    other = w.client.get(f"/api/chat/sessions/{w.session_id}/admin-changes", headers=w.browser_headers("analyst1"))
    assert other.json()["changes"] == []
    w.taint("web", "example.com")
    state = w.client.get(f"/api/chat/sessions/{w.session_id}/outside-content", headers=w.browser_headers())
    assert state.json()["tainted"] is True and state.json()["sources"][0]["label"] == "example.com"
    foreign = w.client.get(f"/api/chat/sessions/{w.session_id}/outside-content", headers=w.browser_headers("analyst1"))
    assert foreign.status_code == 404


def test_a_chat_credential_lists_only_its_own_session_and_never_the_persons_overall_list(admin_change_world):
    from src.repositories import chat_session_repo

    from app.chat.types import Surface

    w = admin_change_world
    held_request(w, **_ask_knowledge(w))
    own = w.client.get(f"/api/chat/sessions/{w.session_id}/admin-changes", headers=w.chat_headers())
    assert own.status_code == 200 and len(own.json()["changes"]) == 1
    sibling = chat_session_repo().create_session(user_email=ADMIN_EMAIL, surface=Surface.WEB)
    assert w.client.get(f"/api/chat/sessions/{sibling.id}/admin-changes", headers=w.chat_headers()).status_code == 404
    assert (
        w.client.get(f"/api/chat/sessions/{w.session_id}/outside-content", headers=w.chat_headers()).status_code == 200
    )
    assert w.client.get(f"/api/chat/sessions/{sibling.id}/outside-content", headers=w.chat_headers()).status_code == 404
    assert w.client.get("/api/me/admin-changes", headers=w.chat_headers()).status_code == 403
    assert w.client.get("/api/me/admin-changes", headers=_pat_headers()).status_code == 200
    assert w.client.get(f"/api/chat/sessions/{sibling.id}/admin-changes", headers=_pat_headers()).status_code == 200


def test_waiters_over_the_cap_get_the_pending_answer_at_once(admin_change_world):
    import time

    from app.api import chat_admin_changes

    w = admin_change_world
    change_id, _ = held_request(w, **_ask_knowledge(w))
    chat_admin_changes._waiters[change_id] = chat_admin_changes.MAX_WAITERS_PER_CHANGE
    try:
        started = time.monotonic()
        answer = w.client.get(f"/api/chat/admin-changes/{change_id}?wait=25", headers=w.chat_headers())
    finally:
        chat_admin_changes._waiters.pop(change_id, None)
    assert answer.status_code == 202 and answer.json()["status"] == "admin_change_pending"
    assert time.monotonic() - started < 10


def test_the_next_message_says_what_happened_to_cards_the_agent_waited_on(admin_change_world):
    from app.chat.admin_change_outcomes import outcomes_turn
    from tests.db_pg._chat_admin_change_world import ADMIN_ID

    w = admin_change_world
    ran, ran_digest = held_request(w, **_ask_knowledge(w, "ran"))
    declined, declined_digest = held_request(w, **_ask_knowledge(w, "declined"))
    waiting, _ = held_request(w, **_ask_knowledge(w, "waiting"))
    assert decide_as(w, ran, "run", ran_digest).status_code == 202
    assert w.client.get(f"/api/chat/admin-changes/{ran}?wait=5", headers=w.chat_headers()).status_code == 201
    assert decide_as(w, declined, "decline", declined_digest).status_code == 200

    told, note = outcomes_turn(w.session_id, ADMIN_ID, {})
    assert told == {ran: "executed", declined: "declined"} and waiting not in note
    assert "the change was made (HTTP 201)" in note and "nothing changed" in note
    assert outcomes_turn(w.session_id, ADMIN_ID, told) == ({}, "")
