from __future__ import annotations

import re

import pytest

pytestmark = pytest.mark.pg_only

AGENT_PARAMS = {"slug": "borrowed-guard", "agent_slug": "borrowed-guard", "agent_id": "bw-guard"}


def _routes(app):
    for route in app.routes:
        path = getattr(route, "path", None)
        methods = getattr(route, "methods", None)
        if not path or not methods or "agent" not in path or not path.startswith("/api/"):
            continue
        names = re.findall(r"{(\w+)(?::\w+)?}", path)
        if not any(name in AGENT_PARAMS for name in names):
            continue
        url = re.sub(r"{(\w+)(?::\w+)?}", lambda m: AGENT_PARAMS.get(m.group(1), "x"), path)
        for method in sorted(methods - {"HEAD", "OPTIONS"}):
            yield method, path, url


def test_no_agent_route_resolves_a_managed_copy(state_backend, seeded_app_both):
    from src.repositories import agents_repo

    client = seeded_app_both["client"]
    agents_repo().create(id="bw-guard", owner_user_id="analyst1", name="copy", slug="borrowed-guard", status="ready")
    leaks: list[tuple[str, str, int, str]] = []
    for method, path, url in _routes(client.app):
        for token in (seeded_app_both["analyst_token"], seeded_app_both["admin_token"]):
            response = client.request(
                method,
                url,
                headers={"Authorization": f"Bearer {token}"},
                json=None if method == "GET" else {},
            )
            if response.status_code < 300:
                leaks.append((method, path, response.status_code, response.text[:120]))
    if leaks:
        pytest.fail("managed copy reachable:\n" + "\n".join(f"{m} {p} {c} {b}" for m, p, c, b in sorted(set(leaks))))


def test_every_agent_reader_hides_a_managed_copy_unless_asked(state_backend, seeded_app_both):
    from src.repositories import agents_repo

    repo = agents_repo()
    repo.create(id="bw-reader", owner_user_id="analyst1", name="copy", slug="borrowed-reader", status="ready")
    assert repo.get_by_id("bw-reader") is None and repo.get_by_id("bw-reader", include_managed=True)
    assert repo.get_by_ids(["bw-reader"]) == {}
    assert repo.get_by_slug("analyst1", "borrowed-reader") is None
    assert repo.get_by_slug("analyst1", "borrowed-reader", include_managed=True)
    assert repo.get_runnable_by_slug("analyst1", "borrowed-reader") is None
    assert repo.get_runnable_by_slug("analyst1", "bw-reader") is None
    for rows in (repo.list_for_user("analyst1"), repo.list(), repo.list_for_admin()):
        assert "bw-reader" not in [r["id"] for r in rows]
    assert "bw-reader" in [r["id"] for r in repo.list_for_user("analyst1", include_managed=True)]


def test_no_claimless_job_or_session_can_run_a_managed_copy(state_backend, seeded_app_both):
    from app.worker import kinds
    from src.repositories import agents_repo, jobs_repo
    from src.workflows.agent_claims import ManagedSessionRefused, assert_managed_session_allowed

    client = seeded_app_both["client"]
    agents_repo().create(
        id="bw-claimless", owner_user_id="analyst1", name="copy", slug="borrowed-claimless", status="ready"
    )
    before = len(jobs_repo().list_by_idempotency_prefix(""))
    response = client.post(
        "/api/jobs",
        headers={"Authorization": f"Bearer {seeded_app_both['admin_token']}"},
        json={
            "kind": "agent_response",
            "payload": {"agent_id": "bw-claimless", "run_id": "bogus", "prompt": "x", "mode": "fresh"},
        },
    )
    assert response.status_code == 400 and "managed" in response.text
    assert len(jobs_repo().list_by_idempotency_prefix("")) == before

    with pytest.raises(ManagedSessionRefused):
        assert_managed_session_allowed("bw-claimless", None)
    with pytest.raises(ManagedSessionRefused):
        assert_managed_session_allowed("bw-claimless", {"agent_id": "bw-other", "workflow_step": {}})
    with pytest.raises(ManagedSessionRefused):
        kinds._run_agent_response({"agent_id": "bw-claimless", "prompt": "x", "mode": "fresh"})
    assert_managed_session_allowed("an-ordinary-agent", None)


def test_an_existing_claimless_session_of_a_managed_copy_gets_no_turn_ticket_or_continue_job(
    state_backend, seeded_app_both, monkeypatch
):
    from types import SimpleNamespace

    from app.chat.manager import ChatManager
    from app.worker import kinds
    from src.workflows.agent_claims import ManagedSessionRefused, ticket_refusal

    claimless = SimpleNamespace(id="s-claimless", agent_id="bw-existing", profile=None, profile_context=None)
    ordinary = SimpleNamespace(id="s-ordinary", agent_id="an-ordinary-agent", profile=None, profile_context=None)

    assert ticket_refusal({"session_id": "s-claimless", "scope": "main", "_session": claimless}) is not None
    assert ticket_refusal({"session_id": "s-ordinary", "scope": "main", "_session": ordinary}) is None

    manager = ChatManager.__new__(ChatManager)
    with pytest.raises(ManagedSessionRefused):
        manager._load_agent_row("bw-existing", claimless)

    monkeypatch.setattr(
        "src.repositories.chat_session_repo", lambda: SimpleNamespace(get_session=lambda chat_id: claimless)
    )
    with pytest.raises(ManagedSessionRefused):
        kinds._run_agent_response({"mode": "continue", "chat_id": "s-claimless", "agent_id": "an-ordinary-agent"})
