"""Admin routes for binding an agent's system prompt to an IWT repo file."""

from __future__ import annotations

BASE = "/api/admin/agents/{aid}/prompt-binding"


def _auth(token):
    return {"Authorization": f"Bearer {token}"}


def _create_agent(seeded_app, slug: str, *, system_prompt: str = "original") -> dict:
    resp = seeded_app["client"].post(
        "/api/v1/agents",
        json={"name": slug, "slug": slug, "system_prompt": system_prompt},
        headers=_auth(seeded_app["analyst_token"]),
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


class TestAuth:
    def test_get_requires_auth(self, seeded_app):
        resp = seeded_app["client"].get(BASE.format(aid="a1"))
        assert resp.status_code == 401

    def test_get_requires_admin(self, seeded_app):
        resp = seeded_app["client"].get(BASE.format(aid="a1"), headers=_auth(seeded_app["analyst_token"]))
        assert resp.status_code == 403

    def test_put_requires_admin(self, seeded_app):
        resp = seeded_app["client"].put(
            BASE.format(aid="a1"),
            json={"git_path": "agents/a.md"},
            headers=_auth(seeded_app["analyst_token"]),
        )
        assert resp.status_code == 403

    def test_delete_requires_admin(self, seeded_app):
        resp = seeded_app["client"].delete(BASE.format(aid="a1"), headers=_auth(seeded_app["analyst_token"]))
        assert resp.status_code == 403


class TestBindValidation:
    def test_unknown_agent_404s(self, seeded_app, monkeypatch):
        import app.api.prompts as prompts

        monkeypatch.setattr(prompts, "_agent_exists", lambda aid: False)
        resp = seeded_app["client"].put(
            BASE.format(aid="nope"),
            json={"git_path": "agents/a.md"},
            headers=_auth(seeded_app["admin_token"]),
        )
        assert resp.status_code == 404
        assert resp.json()["detail"]["code"] == "agent_not_found"

    def test_bind_without_iwt_registered_409s(self, seeded_app, monkeypatch):
        import app.api.prompts as prompts

        monkeypatch.setattr(prompts, "_agent_exists", lambda aid: True)
        monkeypatch.setattr(prompts, "_iwt_is_configured", lambda: False)
        resp = seeded_app["client"].put(
            BASE.format(aid="a1"),
            json={"git_path": "agents/a.md"},
            headers=_auth(seeded_app["admin_token"]),
        )
        assert resp.status_code == 409
        assert resp.json()["detail"]["code"] == "iwt_not_configured"

    def test_bind_to_absent_path_400s(self, seeded_app, monkeypatch):
        import app.api.prompts as prompts

        monkeypatch.setattr(prompts, "_agent_exists", lambda aid: True)
        monkeypatch.setattr(prompts, "_iwt_is_configured", lambda: True)
        monkeypatch.setattr(prompts, "_git_path_exists", lambda kind, path: False)
        resp = seeded_app["client"].put(
            BASE.format(aid="a1"),
            json={"git_path": "agents/ghost.md"},
            headers=_auth(seeded_app["admin_token"]),
        )
        assert resp.status_code == 400
        assert resp.json()["detail"]["code"] == "git_path_not_in_iwt"


class TestLockout:
    """A git-bound prompt is repo-owned: the owner's own update route refuses
    to write it, while every other field stays editable."""

    def _bind(self, monkeypatch, agent_id, git_path="agents/a.md"):
        import app.api.agents_admin as admin

        monkeypatch.setattr(
            admin,
            "_prompt_binding_git_path",
            lambda aid: git_path if aid == agent_id else None,
        )

    def test_prompt_write_on_bound_agent_409s(self, seeded_app, monkeypatch):
        agent = _create_agent(seeded_app, "lockout-1")
        self._bind(monkeypatch, agent["id"])
        resp = seeded_app["client"].put(
            f"/api/v1/agents/{agent['id']}",
            json={"instructions": "rewritten"},
            headers=_auth(seeded_app["analyst_token"]),
        )
        assert resp.status_code == 409, resp.text
        assert resp.json()["detail"]["code"] == "source_owned"
        assert "agents/a.md" in resp.json()["detail"]["message"]

    def test_system_prompt_field_is_refused_too(self, seeded_app, monkeypatch):
        """``instructions`` and ``system_prompt`` are two names for one column
        — the lockout must not be bypassable by choosing the other name."""
        agent = _create_agent(seeded_app, "lockout-2")
        self._bind(monkeypatch, agent["id"])
        resp = seeded_app["client"].put(
            f"/api/v1/agents/{agent['id']}",
            json={"system_prompt": "rewritten"},
            headers=_auth(seeded_app["analyst_token"]),
        )
        assert resp.status_code == 409, resp.text

    def test_other_fields_stay_editable_on_a_bound_agent(self, seeded_app, monkeypatch):
        agent = _create_agent(seeded_app, "lockout-3")
        self._bind(monkeypatch, agent["id"])
        resp = seeded_app["client"].put(
            f"/api/v1/agents/{agent['id']}",
            json={"description": "still editable"},
            headers=_auth(seeded_app["analyst_token"]),
        )
        assert resp.status_code == 200, resp.text

    def test_prompt_write_on_an_unbound_agent_succeeds(self, seeded_app, monkeypatch):
        agent = _create_agent(seeded_app, "lockout-4")
        self._bind(monkeypatch, "some-other-agent")
        resp = seeded_app["client"].put(
            f"/api/v1/agents/{agent['id']}",
            json={"instructions": "rewritten"},
            headers=_auth(seeded_app["analyst_token"]),
        )
        assert resp.status_code == 200, resp.text


class TestSyncDrift:
    def test_a_moved_agent_file_is_reported_as_diverged(self, monkeypatch):
        """The probe must name the agent whose bound file moved."""
        import app.api.initial_workspace as iw_api

        monkeypatch.setattr(
            iw_api,
            "_bound_agent_prompts",
            lambda: [{"agent_id": "a1", "git_path": "agents/a.md", "base_sha": "old"}],
        )
        monkeypatch.setattr(iw_api, "blob_sha", lambda path: "new")

        assert "agent:a1" in iw_api._compute_diverged_prompts()

    def test_an_unmoved_agent_file_is_not_reported(self, monkeypatch):
        import app.api.initial_workspace as iw_api

        monkeypatch.setattr(
            iw_api,
            "_bound_agent_prompts",
            lambda: [{"agent_id": "a1", "git_path": "agents/a.md", "base_sha": "same"}],
        )
        monkeypatch.setattr(iw_api, "blob_sha", lambda path: "same")

        assert "agent:a1" not in iw_api._compute_diverged_prompts()

    def test_a_binding_lookup_failure_never_blocks_the_sync(self, monkeypatch):
        """Enumerating bindings is a query; the two fixed repo reads were not.
        The probe's best-effort contract has to survive that."""
        import app.api.initial_workspace as iw_api

        def _boom():
            raise RuntimeError("database is down")

        monkeypatch.setattr(iw_api, "_bound_agent_prompts", _boom)
        assert iw_api._compute_diverged_prompts() == []


class TestDeleteCleanup:
    def test_deleting_an_agent_removes_its_binding(self, seeded_app, monkeypatch):
        calls = []
        import app.api.agents_admin as admin

        monkeypatch.setattr(admin, "_unbind_agent_prompt", lambda aid: calls.append(aid))
        agent = _create_agent(seeded_app, "delete-me")
        resp = seeded_app["client"].delete(
            f"/api/v1/agents/{agent['id']}", headers=_auth(seeded_app["analyst_token"])
        )
        assert resp.status_code == 204, resp.text
        assert calls == [agent["id"]]


class TestLockFailsClosed:
    """A lock that cannot read its own state must not silently unlock."""

    def test_a_binding_repo_outage_does_not_let_the_prompt_through(self, seeded_app, monkeypatch):
        import pytest
        import src.repositories as repos

        agent = _create_agent(seeded_app, "failclosed-1")

        def _boom():
            raise RuntimeError("postgres is unreachable")

        monkeypatch.setattr(repos, "agent_prompt_bindings_repo", _boom)

        # The error propagates (TestClient re-raises) instead of being
        # swallowed into "unbound" — the update never reaches agents_repo().
        with pytest.raises(RuntimeError, match="postgres is unreachable"):
            seeded_app["client"].put(
                f"/api/v1/agents/{agent['id']}",
                json={"instructions": "rewritten"},
                headers=_auth(seeded_app["analyst_token"]),
            )

    def test_duckdb_backend_still_means_unbound(self, seeded_app, monkeypatch):
        """The ONE error that legitimately means 'no binding here'."""
        import src.repositories as repos
        from src.repository_errors import RequiresPostgresBackend

        agent = _create_agent(seeded_app, "failclosed-2")

        def _pg_only():
            raise RequiresPostgresBackend("agent_prompt_bindings")

        monkeypatch.setattr(repos, "agent_prompt_bindings_repo", _pg_only)

        resp = seeded_app["client"].put(
            f"/api/v1/agents/{agent['id']}",
            json={"instructions": "rewritten"},
            headers=_auth(seeded_app["analyst_token"]),
        )
        assert resp.status_code == 200, resp.text
