"""Unattended tool approvals — the owner-facing API and its repository.

§B of docs/superpowers/specs/2026-09-23-autonomous-coding-agents-design.md.
``agent_tool_approvals`` is Postgres-only (A3), so the behaviour runs on PG
and the DuckDB half pins the typed 501 — never a raw 500.

What is pinned:

- the set round-trips and a PUT REPLACES it (audited, without content);
- only keys that mean something are accepted — a passthrough tool the agent
  can actually reach, a registered source, a foundation tool that asks;
- ``available`` offers exactly what the agent can reach, and never an
  admin-only or read-only foundation tool;
- who may read (owner, admin) and who may write (the owner, on a session
  token — never a PAT);
- approvals die with the agent.
"""

from __future__ import annotations

from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]


def _h(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _create_agent(client, token, name="Ticket Fixer") -> str:
    r = client.post("/api/v1/agents", json={"name": name}, headers=_h(token))
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _url(agent_id: str) -> str:
    return f"/api/v1/agents/{agent_id}/tool-approvals"


def _seed_passthrough_tool(
    *,
    granted_to_user: str | None,
    tool_id="t_gh_pr",
    source_id="src_gh",
    original_name="create_pull_request",
    url="https://mcp.example/mcp",
    scope="shared",
) -> None:
    """One passthrough tool on one MCP source, optionally granted to a
    group ``granted_to_user`` belongs to."""
    from src.repositories import (
        mcp_sources_repo,
        tool_registry_repo,
        user_group_members_repo,
        user_groups_repo,
    )

    if mcp_sources_repo().get(source_id) is None:
        mcp_sources_repo().upsert(
            id=source_id,
            name=source_id.replace("src_", ""),
            transport="http",
            url=url,
            auth_method="bearer",
            scope=scope,
        )
    tool_registry_repo().upsert(
        tool_id=tool_id,
        source_id=source_id,
        original_name=original_name,
        exposed_name=f"{tool_id}_exposed",
        mode="passthrough",
        mutating=True,
    )
    if granted_to_user:
        group = user_groups_repo().create(name=f"g-{tool_id}", created_by="admin1")
        user_group_members_repo().add_member(granted_to_user, group["id"], source="admin", added_by="admin1")
        tool_registry_repo().add_grant(tool_id, group["id"], allow_mutating=True)


def _scope_connection(client, token, agent_id: str, source_id: str) -> None:
    r = client.put(
        f"/api/v1/agents/{agent_id}/scope",
        json={"items": [{"item_type": "connection", "item_id": source_id}]},
        headers=_h(token),
    )
    assert r.status_code == 200, r.text


@pytest.fixture
def pg(seeded_app_both):
    return seeded_app_both


class TestDuckDbFailsClean:
    def test_both_routes_answer_the_typed_501(self, seeded_app_both):
        if seeded_app_both["backend"] != "duckdb":
            pytest.skip("DuckDB half")
        c, token = seeded_app_both["client"], seeded_app_both["analyst_token"]
        agent_id = _create_agent(c, token)
        for resp in (
            c.get(_url(agent_id), headers=_h(token)),
            c.put(_url(agent_id), json={"approvals": []}, headers=_h(token)),
        ):
            assert resp.status_code == 501, resp.text
            assert resp.json()["error"] == "requires_postgres_backend"

    def test_deleting_an_agent_still_works_on_duckdb(self, seeded_app_both):
        if seeded_app_both["backend"] != "duckdb":
            pytest.skip("DuckDB half")
        c, token = seeded_app_both["client"], seeded_app_both["analyst_token"]
        agent_id = _create_agent(c, token)
        assert c.delete(f"/api/v1/agents/{agent_id}", headers=_h(token)).status_code == 204


class TestRoundTrip:
    @pytest.mark.pg_only
    def test_an_agent_starts_with_no_approvals_and_offers_approvable_agnes_tools(self, pg):
        c, token = pg["client"], pg["analyst_token"]
        agent_id = _create_agent(c, token)
        r = c.get(_url(agent_id), headers=_h(token))
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["approvals"] == []
        keys = {item["key"] for item in body["available"]}
        assert "agnes:report_issue" in keys
        # Read-only tools never ask, admin tools are never reachable by an agent.
        assert "agnes:catalog" not in keys
        assert not any(k.startswith("agnes:admin_") for k in keys)
        item = next(i for i in body["available"] if i["key"] == "agnes:report_issue")
        assert item == {
            "key": "agnes:report_issue",
            "label": "report_issue",
            "source": "agnes",
            "mutating": True,
            "kind": "agnes",
            "run_names": [],
        }

    @pytest.mark.pg_only
    def test_put_replaces_the_set_and_is_audited_without_content(self, pg):
        from src.repositories import audit_repo

        c, token = pg["client"], pg["analyst_token"]
        agent_id = _create_agent(c, token)
        r = c.put(_url(agent_id), json={"approvals": ["agnes:report_issue", "agnes:issue_comment"]}, headers=_h(token))
        assert r.status_code == 200, r.text
        assert r.json()["approvals"] == ["agnes:issue_comment", "agnes:report_issue"]

        r = c.put(_url(agent_id), json={"approvals": ["agnes:issue_comment"]}, headers=_h(token))
        assert r.status_code == 200, r.text
        assert c.get(_url(agent_id), headers=_h(token)).json()["approvals"] == ["agnes:issue_comment"]

        rows, _ = audit_repo().query(action="agent.tool_approvals.update", limit=50)
        assert len(rows) == 2
        # Newest first: the second PUT removed report_issue.
        params = rows[0]["params"]
        if isinstance(params, str):
            import json

            params = json.loads(params)
        assert params["agent_id"] == agent_id
        assert params["removed"] == ["agnes:report_issue"]

    @pytest.mark.pg_only
    def test_replace_refuses_a_stale_set_after_another_save_revokes_an_approval(self, pg):
        from src.repositories import agent_tool_approvals_repo
        from src.repositories.agent_tool_approvals_pg import AgentToolApprovalsChanged

        c, token = pg["client"], pg["analyst_token"]
        agent_id = _create_agent(c, token)
        repo = agent_tool_approvals_repo()
        repo.replace(agent_id, ["agnes:report_issue"], actor_id="analyst1")
        previously_validated = set(repo.list_keys(agent_id))
        revoked = c.put(_url(agent_id), json={"approvals": []}, headers=_h(token))
        assert revoked.status_code == 200 and revoked.json()["approvals"] == []

        with pytest.raises(AgentToolApprovalsChanged):
            repo.replace(
                agent_id,
                ["agnes:report_issue", "agnes:issue_comment"],
                actor_id="analyst1",
                expected_keys=previously_validated,
            )

        assert repo.list_keys(agent_id) == []

    @pytest.mark.pg_only
    def test_duplicates_collapse(self, pg):
        c, token = pg["client"], pg["analyst_token"]
        agent_id = _create_agent(c, token)
        r = c.put(_url(agent_id), json={"approvals": ["agnes:report_issue"] * 3}, headers=_h(token))
        assert r.json()["approvals"] == ["agnes:report_issue"]

    @pytest.mark.pg_only
    def test_an_empty_put_clears_the_set(self, pg):
        c, token = pg["client"], pg["analyst_token"]
        agent_id = _create_agent(c, token)
        c.put(_url(agent_id), json={"approvals": ["agnes:report_issue"]}, headers=_h(token))
        r = c.put(_url(agent_id), json={"approvals": []}, headers=_h(token))
        assert r.status_code == 200 and r.json()["approvals"] == []


class TestValidation:
    @pytest.mark.pg_only
    @pytest.mark.parametrize(
        "key",
        [
            "report_issue",  # no kind
            "grant:report_issue",  # unknown kind
            "agnes:catalog",  # read-only — never asks, so an approval means nothing
            "agnes:no_such_tool",
            # Admin-only: an agent never holds the admin short-circuit.
            "agnes:admin_config_surface",
            # Hidden on this instance (data apps are off by default): a stored
            # grant would auto-allow it the moment an operator enabled it.
            "agnes:data_app_deploy",
            "tool:no_such_tool",
            "source:no_such_source",
        ],
    )
    def test_a_meaningless_key_is_refused(self, pg, key):
        c, token = pg["client"], pg["analyst_token"]
        agent_id = _create_agent(c, token)
        r = c.put(_url(agent_id), json={"approvals": [key]}, headers=_h(token))
        assert r.status_code == 400, r.text
        assert r.json()["detail"]["code"] == "invalid_grant_key"

    @pytest.mark.pg_only
    def test_a_reachable_passthrough_tool_is_offered_and_approvable(self, pg):
        c, token = pg["client"], pg["analyst_token"]
        _seed_passthrough_tool(granted_to_user="analyst1")
        agent_id = _create_agent(c, token)
        _scope_connection(c, token, agent_id, "src_gh")

        available = c.get(_url(agent_id), headers=_h(token)).json()["available"]
        item = next(i for i in available if i["key"] == "tool:t_gh_pr")
        assert item == {
            "key": "tool:t_gh_pr",
            "label": "t_gh_pr_exposed",
            "source": "gh",
            "mutating": True,
            "kind": "passthrough",
            "run_names": ["gh.t_gh_pr_exposed", "gh_t_gh_pr_exposed"],
        }
        _seed_passthrough_tool(granted_to_user=None, tool_id="gh_pr", source_id="src_gh_t")
        available = c.get(_url(agent_id), headers=_h(token)).json()["available"]
        item = next(i for i in available if i["key"] == "tool:t_gh_pr")
        assert item["run_names"] == ["gh.t_gh_pr_exposed"]
        r = c.put(_url(agent_id), json={"approvals": ["tool:t_gh_pr", "source:src_gh"]}, headers=_h(token))
        assert r.status_code == 200, r.text
        assert r.json()["approvals"] == ["source:src_gh", "tool:t_gh_pr"]

    @pytest.mark.pg_only
    def test_slack_post_cannot_be_preapproved_without_affecting_other_source_tools(self, pg, monkeypatch):
        from cryptography.fernet import Fernet

        from src.repositories import per_user_secrets_repo, resource_grants_repo, user_groups_repo

        monkeypatch.setenv("AGNES_VAULT_KEY", Fernet.generate_key().decode())
        c, token = pg["client"], pg["analyst_token"]
        _seed_passthrough_tool(
            granted_to_user="analyst1",
            tool_id="t_slack_send",
            source_id="src_slack",
            original_name="slack_send_message",
            url="https://mcp.slack.com/mcp",
            scope="per_user",
        )
        _seed_passthrough_tool(
            granted_to_user="analyst1",
            tool_id="t_slack_other",
            source_id="src_slack",
            original_name="slack_update_canvas",
        )
        agent_id = _create_agent(c, token)
        _scope_connection(c, token, agent_id, "src_slack")

        response = c.put(
            _url(agent_id), json={"approvals": ["source:src_slack", "tool:t_slack_other"]}, headers=_h(token)
        )
        assert response.status_code == 200, response.text
        assert response.json()["approvals"] == ["source:src_slack", "tool:t_slack_other"]
        keys = {item["key"] for item in response.json()["available"]}
        assert "tool:t_slack_other" in keys and "tool:t_slack_send" not in keys
        response = c.put(_url(agent_id), json={"approvals": ["tool:t_slack_send"]}, headers=_h(token))
        assert response.status_code == 400, response.text
        assert response.json()["detail"]["code"] == "invalid_grant_key"
        assert "fresh approval" in response.json()["detail"]["message"]

        credential = c.put(
            f"/api/v1/agents/{agent_id}/credentials/mcp_source/src_slack",
            json={"value": "agent-owned-test-token"},
            headers=_h(token),
        )
        assert credential.status_code == 204, credential.text
        group = user_groups_repo().get_by_name("g-t_slack_send")
        resource_grants_repo().create(group["id"], "chat", "chat", assigned_by="admin1")
        agent_path = f"/api/v1/agents/{agent_id}/tools"
        api = c.get(f"{agent_path}?surface=api", headers=_h(token))
        assert api.status_code == 200, api.text
        api_tools = {tool["tool_id"]: tool for tool in api.json()["tools"]}
        assert api_tools["t_slack_send"]["status"] == "limited"
        assert api_tools["t_slack_send"]["code"] == "interactive_approval_required"
        assert api_tools["t_slack_other"]["status"] == "available"
        interactive = c.get(f"{agent_path}?surface=interactive", headers=_h(token))
        assert interactive.status_code == 200, interactive.text
        interactive_tools = {tool["tool_id"]: tool for tool in interactive.json()["tools"]}
        assert interactive_tools["t_slack_send"]["code"] == "credential_missing"
        assert interactive_tools["t_slack_other"]["status"] == "available"
        per_user_secrets_repo().upsert("src_slack", "analyst1", "personal-test-token")
        interactive = c.get(f"{agent_path}?surface=interactive", headers=_h(token))
        slack_send = next(tool for tool in interactive.json()["tools"] if tool["tool_id"] == "t_slack_send")
        assert (slack_send["status"], slack_send["asks_approval"]) == ("available", True)

    @pytest.mark.pg_only
    def test_a_tool_outside_the_agents_scope_is_refused(self, pg):
        c, token = pg["client"], pg["analyst_token"]
        _seed_passthrough_tool(granted_to_user="analyst1")
        agent_id = _create_agent(c, token)  # connections_mode='selected', nothing selected
        keys = {i["key"] for i in c.get(_url(agent_id), headers=_h(token)).json()["available"]}
        assert "tool:t_gh_pr" not in keys
        r = c.put(_url(agent_id), json={"approvals": ["tool:t_gh_pr"]}, headers=_h(token))
        assert r.status_code == 400, r.text

    @pytest.mark.pg_only
    def test_a_tool_the_owner_holds_no_grant_for_is_refused(self, pg):
        """The source is in the agent's scope, but this one tool on it was
        never granted to any group the owner is in."""
        c, token = pg["client"], pg["analyst_token"]
        _seed_passthrough_tool(granted_to_user="analyst1")
        _seed_passthrough_tool(granted_to_user=None, tool_id="t_gh_ungranted")
        agent_id = _create_agent(c, token)
        _scope_connection(c, token, agent_id, "src_gh")
        keys = {i["key"] for i in c.get(_url(agent_id), headers=_h(token)).json()["available"]}
        assert "tool:t_gh_pr" in keys and "tool:t_gh_ungranted" not in keys
        r = c.put(_url(agent_id), json={"approvals": ["tool:t_gh_ungranted"]}, headers=_h(token))
        assert r.status_code == 400, r.text

    @pytest.mark.pg_only
    def test_a_held_key_that_no_longer_validates_is_kept_not_blocking(self, pg):
        """The tool left the agent's reach after it was approved. Saving any
        other change must still work; the stale key is inert (an approval
        never widens reach) and can always be removed."""
        from src.repositories import agent_tool_approvals_repo

        c, token = pg["client"], pg["analyst_token"]
        agent_id = _create_agent(c, token)
        agent_tool_approvals_repo().replace(agent_id, ["tool:gone"], actor_id="analyst1")
        r = c.put(_url(agent_id), json={"approvals": ["tool:gone", "agnes:report_issue"]}, headers=_h(token))
        assert r.status_code == 200, r.text
        r = c.put(_url(agent_id), json={"approvals": ["agnes:report_issue"]}, headers=_h(token))
        assert r.json()["approvals"] == ["agnes:report_issue"]


class TestAuthorization:
    @pytest.mark.pg_only
    def test_an_admin_may_read_but_not_write_someone_elses_agent(self, pg):
        c = pg["client"]
        agent_id = _create_agent(c, pg["analyst_token"])
        assert c.get(_url(agent_id), headers=_h(pg["admin_token"])).status_code == 200
        r = c.put(_url(agent_id), json={"approvals": ["agnes:report_issue"]}, headers=_h(pg["admin_token"]))
        assert r.status_code == 403, r.text

    @pytest.mark.pg_only
    def test_another_user_sees_nothing(self, pg):
        from app.auth.jwt import create_access_token
        from src.repositories import users_repo

        c = pg["client"]
        agent_id = _create_agent(c, pg["analyst_token"])
        users_repo().create(id="other1", email="other@test.com", name="Other")
        other = create_access_token("other1", "other@test.com")
        assert c.get(_url(agent_id), headers=_h(other)).status_code == 404
        assert c.put(_url(agent_id), json={"approvals": []}, headers=_h(other)).status_code == 404

    @pytest.mark.pg_only
    def test_a_pat_cannot_write_approvals(self, pg):
        c, token = pg["client"], pg["analyst_token"]
        agent_id = _create_agent(c, token)
        r = c.post("/auth/tokens", json={"name": "cli"}, headers=_h(token))
        assert r.status_code in (200, 201), r.text
        pat = r.json()["token"]
        assert c.get(_url(agent_id), headers=_h(pat)).status_code == 200
        r = c.put(_url(agent_id), json={"approvals": ["agnes:report_issue"]}, headers=_h(pat))
        assert r.status_code in (401, 403), r.text


class TestLifecycle:
    @pytest.mark.pg_only
    def test_approvals_die_with_the_agent(self, pg):
        from src.repositories import agent_tool_approvals_repo

        c, token = pg["client"], pg["analyst_token"]
        agent_id = _create_agent(c, token)
        c.put(_url(agent_id), json={"approvals": ["agnes:report_issue"]}, headers=_h(token))
        assert c.delete(f"/api/v1/agents/{agent_id}", headers=_h(token)).status_code == 204
        assert agent_tool_approvals_repo().list_keys(agent_id) == []

    @pytest.mark.pg_only
    def test_replace_keeps_who_approved_a_key_that_stays(self, pg):
        from src.repositories import agent_tool_approvals_repo

        agent_id = _create_agent(pg["client"], pg["analyst_token"])
        repo = agent_tool_approvals_repo()
        repo.replace(agent_id, ["agnes:report_issue"], actor_id="first")
        repo.replace(agent_id, ["agnes:report_issue", "agnes:issue_comment"], actor_id="second")
        rows = {r["grant_key"]: r for r in repo.list_for_agent(agent_id)}
        assert rows["agnes:report_issue"]["created_by"] == "first"
        assert rows["agnes:issue_comment"]["created_by"] == "second"
        assert repo.delete_for_agent(agent_id) == 2
        assert repo.list_keys(agent_id) == []


class TestRuntimeFrameNames:
    @pytest.fixture
    def approved(self, pg):
        from src.repositories import agent_tool_approvals_repo, mcp_sources_repo, tool_registry_repo

        mcp_sources_repo().upsert(
            id="src_a_id",
            name="src_a",
            transport="http",
            url="https://mcp.example/mcp",
            auth_method="bearer",
            scope="shared",
        )
        tool_registry_repo().upsert(
            tool_id="t_search_items",
            source_id="src_a_id",
            original_name="searchItems",
            exposed_name="search_items",
            mode="passthrough",
            mutating=False,
            admin_read_only=True,
        )
        agent_id = _create_agent(pg["client"], pg["analyst_token"])
        agent_tool_approvals_repo().replace(agent_id, ["tool:t_search_items"], actor_id="analyst1")
        return agent_id

    @pytest.mark.pg_only
    @pytest.mark.parametrize("frame", ["mcp__agnes__src_a_search_items", "mcp__agnes__src_a.search_items"])
    def test_a_per_tool_approval_covers_the_name_the_runtime_sends(self, approved, frame):
        from app.chat.tool_approvals import approved_grant_key_for_frame, read_only_tool_for_frame

        assert approved_grant_key_for_frame(frame, approved) == "tool:t_search_items"
        assert read_only_tool_for_frame(frame) == "t_search_items"

    @pytest.mark.pg_only
    def test_a_connection_approval_covers_the_same_name(self, approved):
        from app.chat.tool_approvals import approved_grant_key_for_frame
        from src.repositories import agent_tool_approvals_repo

        agent_tool_approvals_repo().replace(approved, ["source:src_a_id"], actor_id="analyst1")
        assert approved_grant_key_for_frame("mcp__agnes__src_a_search_items", approved) == "source:src_a_id"
