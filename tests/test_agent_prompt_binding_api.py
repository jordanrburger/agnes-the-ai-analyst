"""Admin routes for binding an agent's system prompt to an IWT repo file."""

from __future__ import annotations

import pytest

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
        monkeypatch.setattr(prompts, "_agent_is_bindable", lambda aid: False)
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
        monkeypatch.setattr(prompts, "_agent_is_bindable", lambda aid: True)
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
        monkeypatch.setattr(prompts, "_agent_is_bindable", lambda aid: True)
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


class TestUnchangedPromptIsNotAnEdit:
    """The /agents builder serialises every field on every save, so a
    presence check would 409 an owner who changed only the tone."""

    def _bind(self, monkeypatch, agent_id, git_path="agents/a.md"):
        import app.api.agents_admin as admin

        monkeypatch.setattr(
            admin,
            "_prompt_binding_git_path",
            lambda aid: git_path if aid == agent_id else None,
        )

    def test_round_tripping_the_same_prompt_is_allowed(self, seeded_app, monkeypatch):
        agent = _create_agent(seeded_app, "noop-1", system_prompt="unchanged text")
        self._bind(monkeypatch, agent["id"])
        resp = seeded_app["client"].put(
            f"/api/v1/agents/{agent['id']}",
            json={"instructions": "unchanged text", "description": "new description"},
            headers=_auth(seeded_app["analyst_token"]),
        )
        assert resp.status_code == 200, resp.text

    def test_an_actual_prompt_change_is_still_refused(self, seeded_app, monkeypatch):
        agent = _create_agent(seeded_app, "noop-2", system_prompt="unchanged text")
        self._bind(monkeypatch, agent["id"])
        resp = seeded_app["client"].put(
            f"/api/v1/agents/{agent['id']}",
            json={"instructions": "different text"},
            headers=_auth(seeded_app["analyst_token"]),
        )
        assert resp.status_code == 409, resp.text
        assert resp.json()["detail"]["code"] == "source_owned"


class TestBindingStateOnTheAgentRead:
    """The builder needs binding state to render the field read-only instead
    of offering a textarea whose save would 409."""

    def test_unbound_agent_reports_null_binding(self, seeded_app, monkeypatch):
        import app.api.agents_admin as admin

        monkeypatch.setattr(admin, "_prompt_binding_git_path", lambda aid: None)
        monkeypatch.setattr(admin, "_all_prompt_bindings", dict)
        agent = _create_agent(seeded_app, "bindstate-1")
        got = seeded_app["client"].get(
            f"/api/v1/agents/{agent['id']}", headers=_auth(seeded_app["analyst_token"])
        )
        assert got.status_code == 200, got.text
        assert got.json()["prompt_binding"] is None

    def test_bound_agent_reports_its_path(self, seeded_app, monkeypatch):
        import app.api.agents_admin as admin

        agent = _create_agent(seeded_app, "bindstate-2")
        monkeypatch.setattr(
            admin, "_prompt_binding_git_path", lambda aid: "agents/revenue.md" if aid == agent["id"] else None
        )
        got = seeded_app["client"].get(
            f"/api/v1/agents/{agent['id']}", headers=_auth(seeded_app["analyst_token"])
        )
        assert got.json()["prompt_binding"] == {"source_mode": "git", "git_path": "agents/revenue.md"}

    def test_listing_uses_one_batched_binding_read(self, seeded_app, monkeypatch):
        """Guards the N+1: the listing must consult the batched map, never
        the per-agent lookup."""
        import app.api.agents_admin as admin

        _create_agent(seeded_app, "batch-1")
        _create_agent(seeded_app, "batch-2")

        calls = []
        monkeypatch.setattr(admin, "_all_prompt_bindings", lambda: (calls.append("batched") or {}))
        monkeypatch.setattr(
            admin,
            "_prompt_binding_git_path",
            lambda aid: pytest.fail("listing must not do a per-row binding lookup"),
        )
        resp = seeded_app["client"].get("/api/v1/agents", headers=_auth(seeded_app["analyst_token"]))
        assert resp.status_code == 200, resp.text
        assert calls == ["batched"]


class TestBrokenBindingIsVisible:
    """A bound file that vanished leaves the agent on its stored prompt —
    which may be empty. We do NOT cache a copy of the prompt (the binding is
    a pointer by design), so the operator's signal is `resolvable`."""

    def test_resolvable_false_when_the_bound_file_is_gone(self, seeded_app, monkeypatch):
        import app.api.prompts as prompts

        monkeypatch.setattr(prompts, "_agent_exists", lambda aid: True)
        monkeypatch.setattr(prompts, "_agent_is_bindable", lambda aid: True)
        monkeypatch.setattr(prompts, "_blob_sha", lambda path: "sha-1")
        monkeypatch.setattr(prompts, "_git_path_exists", lambda kind, path: False)
        monkeypatch.setattr(
            prompts,
            "_agent_bindings",
            lambda: type(
                "_B",
                (),
                {"get": staticmethod(lambda aid: {"source_mode": "git", "git_path": "agents/gone.md", "base_sha": "sha-1"})},
            )(),
        )
        resp = seeded_app["client"].get(
            "/api/admin/agents/a1/prompt-binding", headers=_auth(seeded_app["admin_token"])
        )
        assert resp.status_code == 200, resp.text
        assert resp.json()["resolvable"] is False

    def test_unbound_agent_is_trivially_resolvable(self, seeded_app, monkeypatch):
        import app.api.prompts as prompts

        monkeypatch.setattr(prompts, "_agent_exists", lambda aid: True)
        monkeypatch.setattr(prompts, "_agent_is_bindable", lambda aid: True)
        monkeypatch.setattr(
            prompts,
            "_agent_bindings",
            lambda: type(
                "_B",
                (),
                {"get": staticmethod(lambda aid: {"source_mode": "editor", "git_path": None, "base_sha": None})},
            )(),
        )
        resp = seeded_app["client"].get(
            "/api/admin/agents/a1/prompt-binding", headers=_auth(seeded_app["admin_token"])
        )
        assert resp.json()["resolvable"] is True


class TestAuditIdentifiesTheAdmin:
    def test_bind_audits_the_account_id_not_the_email(self, seeded_app, monkeypatch):
        import app.api.prompts as prompts

        captured = {}
        monkeypatch.setattr(prompts, "_agent_exists", lambda aid: True)
        monkeypatch.setattr(prompts, "_agent_is_bindable", lambda aid: True)
        monkeypatch.setattr(prompts, "_iwt_is_configured", lambda: True)
        monkeypatch.setattr(prompts, "_git_path_exists", lambda kind, path: True)
        monkeypatch.setattr(prompts, "_blob_sha", lambda path: "sha-1")
        monkeypatch.setattr(
            prompts, "_agent_bindings", lambda: type("_B", (), {
                "bind": staticmethod(lambda *a, **k: None),
                "get": staticmethod(lambda aid: {"source_mode": "git", "git_path": "agents/a.md", "base_sha": "sha-1"}),
            })()
        )

        import src.audit_helpers as helpers

        monkeypatch.setattr(helpers, "log_safe", lambda **kw: captured.update(kw))
        seeded_app["client"].put(
            "/api/admin/agents/a1/prompt-binding",
            json={"git_path": "agents/a.md"},
            headers=_auth(seeded_app["admin_token"]),
        )
        assert captured.get("action") == "agent_prompt.bind"
        assert captured.get("user_id") == "admin1", "audit must record the account id, not the email"


class TestAdminBindingInventory:
    """`GET /api/admin/agents/prompt-bindings` — the admin card's data source."""

    URL = "/api/admin/agents/prompt-bindings"

    def test_requires_auth(self, seeded_app):
        assert seeded_app["client"].get(self.URL).status_code == 401

    def test_requires_admin(self, seeded_app):
        resp = seeded_app["client"].get(self.URL, headers=_auth(seeded_app["analyst_token"]))
        assert resp.status_code == 403

    def test_lists_every_agent_with_its_binding_state(self, seeded_app, monkeypatch):
        import app.api.prompts as prompts

        agent = _create_agent(seeded_app, "inventory-1")
        monkeypatch.setattr(prompts, "_iwt_is_configured", lambda: True)
        monkeypatch.setattr(prompts, "_git_path_exists", lambda kind, path: True)
        monkeypatch.setattr(prompts, "_blob_sha", lambda path: "sha-1")
        monkeypatch.setattr(
            prompts,
            "_agent_bindings",
            lambda: type("_B", (), {"list_bound": staticmethod(lambda: [
                {"agent_id": agent["id"], "git_path": "agents/a.md", "base_sha": "sha-1"}
            ])})(),
        )

        resp = seeded_app["client"].get(self.URL, headers=_auth(seeded_app["admin_token"]))
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["iwt_configured"] is True
        row = next(r for r in body["agents"] if r["agent_id"] == agent["id"])
        assert row["source_mode"] == "git"
        assert row["git_path"] == "agents/a.md"
        assert row["drifted"] is False
        assert row["resolvable"] is True
        assert row["owner_email"] == "analyst@test.com"

    def test_unbound_agents_report_editor_mode(self, seeded_app, monkeypatch):
        import app.api.prompts as prompts

        agent = _create_agent(seeded_app, "inventory-2")
        monkeypatch.setattr(prompts, "_iwt_is_configured", lambda: False)
        monkeypatch.setattr(
            prompts, "_agent_bindings", lambda: type("_B", (), {"list_bound": staticmethod(list)})()
        )

        body = seeded_app["client"].get(self.URL, headers=_auth(seeded_app["admin_token"])).json()
        row = next(r for r in body["agents"] if r["agent_id"] == agent["id"])
        assert row["source_mode"] == "editor"
        assert row["git_path"] is None
        assert body["iwt_configured"] is False

    def test_owner_emails_are_read_in_one_query(self, seeded_app, monkeypatch):
        """Guards the N+1: ONE `get_by_ids` carrying every owner id.

        Deliberately does not assert `get_by_id` is never called — the auth
        layer resolves the requesting admin through it on every request, so
        a zero assertion would be testing the framework, not this endpoint.
        """
        import src.repositories as repos

        _create_agent(seeded_app, "inventory-3")
        _create_agent(seeded_app, "inventory-4")

        import app.api.prompts as prompts

        monkeypatch.setattr(
            prompts, "_agent_bindings", lambda: type("_B", (), {"list_bound": staticmethod(list)})()
        )

        real_users_repo = repos.users_repo
        calls = {"by_ids": 0, "by_id": 0}
        batched_ids: list[list[str]] = []

        class _CountingUsers:
            def __init__(self, inner):
                self._inner = inner

            def get_by_ids(self, ids):
                calls["by_ids"] += 1
                batched_ids.append(list(ids))
                return self._inner.get_by_ids(ids)

            def get_by_id(self, uid):
                calls["by_id"] += 1
                return self._inner.get_by_id(uid)

            def __getattr__(self, item):
                return getattr(self._inner, item)

        monkeypatch.setattr(repos, "users_repo", lambda: _CountingUsers(real_users_repo()))

        resp = seeded_app["client"].get(self.URL, headers=_auth(seeded_app["admin_token"]))
        assert resp.status_code == 200, resp.text
        assert calls["by_ids"] == 1, "owner emails must be ONE batched read"
        # ...and that one call carried every distinct owner, rather than being
        # a batched call made once per agent.
        assert len(batched_ids) == 1
        owners = {r["owner_email"] for r in resp.json()["agents"]}
        assert len(batched_ids[0]) >= len(owners - {None})


class TestBrokenFileDoesNotBreakStatus:
    """`resolve_seed_file` READS the file and propagates decode errors by
    design. That must not escape the status projection — it would 500 the
    very page an operator opens to discover the broken binding."""

    def test_undecodable_bound_file_reports_unresolvable_not_500(self, seeded_app, monkeypatch, tmp_path):
        import app.api.prompts as prompts
        import src.initial_workspace as iw

        root = tmp_path / "iwt"
        (root / "agents").mkdir(parents=True)
        (root / "agents" / "bad.md").write_bytes(b"\xff\xfe\x00binary")
        monkeypatch.setattr(iw, "_iwt_snapshot", lambda: root)
        monkeypatch.setattr(prompts, "_agent_exists", lambda aid: True)
        monkeypatch.setattr(prompts, "_agent_is_bindable", lambda aid: True)
        monkeypatch.setattr(prompts, "_blob_sha", lambda path: "sha-1")
        monkeypatch.setattr(
            prompts,
            "_agent_bindings",
            lambda: type("_B", (), {"get": staticmethod(lambda aid: {
                "source_mode": "git", "git_path": "agents/bad.md", "base_sha": "sha-1"
            })})(),
        )

        resp = seeded_app["client"].get(
            "/api/admin/agents/a1/prompt-binding", headers=_auth(seeded_app["admin_token"])
        )
        assert resp.status_code == 200, resp.text
        assert resp.json()["resolvable"] is False

    def test_the_listing_survives_it_too(self, seeded_app, monkeypatch, tmp_path):
        import app.api.prompts as prompts
        import src.initial_workspace as iw

        agent = _create_agent(seeded_app, "broken-file")
        root = tmp_path / "iwt"
        (root / "agents").mkdir(parents=True)
        (root / "agents" / "bad.md").write_bytes(b"\xff\xfe\x00binary")
        monkeypatch.setattr(iw, "_iwt_snapshot", lambda: root)
        monkeypatch.setattr(prompts, "_blob_sha", lambda path: "sha-1")
        monkeypatch.setattr(
            prompts,
            "_agent_bindings",
            lambda: type("_B", (), {"list_bound": staticmethod(lambda: [
                {"agent_id": agent["id"], "git_path": "agents/bad.md", "base_sha": "sha-1"}
            ])})(),
        )

        resp = seeded_app["client"].get(
            "/api/admin/agents/prompt-bindings", headers=_auth(seeded_app["admin_token"])
        )
        assert resp.status_code == 200, resp.text
        row = next(r for r in resp.json()["agents"] if r["agent_id"] == agent["id"])
        assert row["resolvable"] is False


class TestBindingRaceIsAccepted:
    """A bind landing between the lock and the write is a KNOWN, accepted
    race — pinned here so nobody "fixes" it back.

    A compensating re-check used to revert the prompt and raise 409. It was
    removed: the raise returned before `_sync_builder_scope`, so a save that
    also changed knowledge/plugins left the JSON columns updated and the
    enforced `agent_scope` rows stale — reads and enforcement disagreeing,
    which is a correctness problem where the race is only a cosmetic one.
    While bound, `agents.system_prompt` is the FALLBACK, never the effective
    prompt, so behaviour is right throughout; the value only surfaces on a
    later unbind, and what it holds is the owner's own latest edit.
    """

    def test_a_bind_after_the_check_lets_the_edit_land(self, seeded_app, monkeypatch):
        import app.api.agents_admin as admin

        agent = _create_agent(seeded_app, "race-1", system_prompt="original")

        # Unbound at check time; a bind lands immediately afterwards.
        calls = {"n": 0}

        def _binding(aid):
            calls["n"] += 1
            return None if calls["n"] == 1 else "agents/a.md"

        monkeypatch.setattr(admin, "_prompt_binding_git_path", _binding)

        resp = seeded_app["client"].put(
            f"/api/v1/agents/{agent['id']}",
            json={"instructions": "owner edit", "description": "also changed"},
            headers=_auth(seeded_app["analyst_token"]),
        )
        assert resp.status_code == 200, resp.text

        got = seeded_app["client"].get(
            f"/api/v1/agents/{agent['id']}", headers=_auth(seeded_app["analyst_token"])
        ).json()
        # Both applied — the request is all-or-nothing, never half.
        assert got["instructions"] == "owner edit"
        assert got["description"] == "also changed"

    def test_a_bind_before_the_check_still_blocks_the_edit(self, seeded_app, monkeypatch):
        """The lock itself is untouched by the revert."""
        import app.api.agents_admin as admin

        agent = _create_agent(seeded_app, "race-2", system_prompt="original")
        monkeypatch.setattr(admin, "_prompt_binding_git_path", lambda aid: "agents/a.md")

        resp = seeded_app["client"].put(
            f"/api/v1/agents/{agent['id']}",
            json={"instructions": "owner edit"},
            headers=_auth(seeded_app["analyst_token"]),
        )
        assert resp.status_code == 409, resp.text
        assert resp.json()["detail"]["code"] == "source_owned"


class TestDeleteRacingTheBind:
    """The existence check and the binding write are separate transactions,
    and the key has no FK to `agents` — a delete in between would run its
    cleanup before the row existed."""

    def test_an_agent_deleted_mid_bind_leaves_no_orphan(self, seeded_app, monkeypatch):
        import app.api.prompts as prompts

        calls = {"bind": 0, "delete": []}

        class _Bindings:
            def bind(self, agent_id, **kw):
                calls["bind"] += 1

            def delete(self, agent_id):
                calls["delete"].append(agent_id)

            def get(self, agent_id):
                return {"source_mode": "editor", "git_path": None, "base_sha": None}

        # Alive at the pre-write check, gone by the post-write re-check.
        seen = {"n": 0}

        def _exists(aid):
            seen["n"] += 1
            return seen["n"] == 1

        monkeypatch.setattr(prompts, "_agent_exists", _exists)
        monkeypatch.setattr(prompts, "_agent_is_bindable", _exists)
        monkeypatch.setattr(prompts, "_iwt_is_configured", lambda: True)
        monkeypatch.setattr(prompts, "_git_path_exists", lambda kind, path: True)
        monkeypatch.setattr(prompts, "_blob_sha", lambda path: "sha-1")
        monkeypatch.setattr(prompts, "_agent_bindings", lambda: _Bindings())

        resp = seeded_app["client"].put(
            "/api/admin/agents/doomed/prompt-binding",
            json={"git_path": "agents/a.md"},
            headers=_auth(seeded_app["admin_token"]),
        )
        assert resp.status_code == 404, resp.text
        assert resp.json()["detail"]["code"] == "agent_not_found"
        assert calls["bind"] == 1
        assert calls["delete"] == ["doomed"], "the orphaned pointer must be removed"

    def test_an_agent_turned_scratch_mid_bind_is_also_compensated(self, seeded_app, monkeypatch):
        """The post-write check asks the SAME predicate as the precondition.
        A weaker "does it still exist" would let a mid-write flip to scratch
        through, leaving a binding the admin inventory never shows."""
        import app.api.prompts as prompts

        calls = {"delete": []}

        class _Bindings:
            def bind(self, agent_id, **kw):
                pass

            def delete(self, agent_id):
                calls["delete"].append(agent_id)

            def get(self, agent_id):
                return {"source_mode": "editor", "git_path": None, "base_sha": None}

        # Bindable at the precondition, scratch by the post-write re-check.
        seen = {"n": 0}

        def _bindable(aid):
            seen["n"] += 1
            return seen["n"] == 1

        monkeypatch.setattr(prompts, "_agent_is_bindable", _bindable)
        monkeypatch.setattr(prompts, "_agent_exists", lambda aid: True)
        monkeypatch.setattr(prompts, "_iwt_is_configured", lambda: True)
        monkeypatch.setattr(prompts, "_path_resolves", lambda path: True)
        monkeypatch.setattr(prompts, "_blob_sha", lambda path: "sha-1")
        monkeypatch.setattr(prompts, "_agent_bindings", lambda: _Bindings())

        resp = seeded_app["client"].put(
            "/api/admin/agents/turned-scratch/prompt-binding",
            json={"git_path": "agents/a.md"},
            headers=_auth(seeded_app["admin_token"]),
        )
        assert resp.status_code == 404, resp.text
        assert calls["delete"] == ["turned-scratch"], "the stranded pointer must be removed"

    def test_a_live_agent_is_not_deleted_by_the_recheck(self, seeded_app, monkeypatch):
        import app.api.prompts as prompts

        calls = {"delete": []}

        class _Bindings:
            def bind(self, agent_id, **kw):
                pass

            def delete(self, agent_id):
                calls["delete"].append(agent_id)

            def get(self, agent_id):
                return {"source_mode": "git", "git_path": "agents/a.md", "base_sha": "sha-1"}

        monkeypatch.setattr(prompts, "_agent_exists", lambda aid: True)
        monkeypatch.setattr(prompts, "_agent_is_bindable", lambda aid: True)
        monkeypatch.setattr(prompts, "_iwt_is_configured", lambda: True)
        monkeypatch.setattr(prompts, "_git_path_exists", lambda kind, path: True)
        monkeypatch.setattr(prompts, "_blob_sha", lambda path: "sha-1")
        monkeypatch.setattr(prompts, "_agent_bindings", lambda: _Bindings())

        resp = seeded_app["client"].put(
            "/api/admin/agents/alive/prompt-binding",
            json={"git_path": "agents/a.md"},
            headers=_auth(seeded_app["admin_token"]),
        )
        assert resp.status_code == 200, resp.text
        assert calls["delete"] == []


class TestNotEveryLiveRowIsBindable:
    """`_agent_exists` and the admin inventory must agree on what an agent
    is. A `scratch` preview row is live, but binding one would be invisible
    in the card (the inventory excludes them) and would override the draft
    body the preview writes."""

    def _scratch_agent(self, seeded_app) -> str:
        from src.repositories import agents_repo

        agent = _create_agent(seeded_app, "scratchy")
        agents_repo().update(agent["id"], status="scratch")
        return agent["id"]

    def test_a_scratch_agent_cannot_be_bound(self, seeded_app, monkeypatch):
        import app.api.prompts as prompts

        monkeypatch.setattr(prompts, "_iwt_is_configured", lambda: True)
        monkeypatch.setattr(prompts, "_path_resolves", lambda path: True)
        monkeypatch.setattr(prompts, "_blob_sha", lambda path: "sha-1")

        resp = seeded_app["client"].put(
            f"/api/admin/agents/{self._scratch_agent(seeded_app)}/prompt-binding",
            json={"git_path": "agents/a.md"},
            headers=_auth(seeded_app["admin_token"]),
        )
        assert resp.status_code == 404, resp.text
        assert resp.json()["detail"]["code"] == "agent_not_found"

    def test_a_scratch_agent_can_still_be_inspected_and_unbound(self, seeded_app, monkeypatch):
        """Creation is gated; REPAIR never is. An agent that became scratch
        while bound must stay reachable, or its binding — which the resolver
        still applies — could never be removed."""
        import app.api.prompts as prompts

        monkeypatch.setattr(
            prompts,
            "_agent_bindings",
            lambda: type("_B", (), {
                "get": staticmethod(lambda aid: {
                    "source_mode": "git", "git_path": "agents/a.md", "base_sha": "sha-1"
                }),
                "unbind": staticmethod(lambda *a, **k: None),
            })(),
        )
        monkeypatch.setattr(prompts, "_blob_sha", lambda path: "sha-1")
        monkeypatch.setattr(prompts, "_path_resolves", lambda path: True)
        agent_id = self._scratch_agent(seeded_app)

        got = seeded_app["client"].get(
            f"/api/admin/agents/{agent_id}/prompt-binding", headers=_auth(seeded_app["admin_token"])
        )
        assert got.status_code == 200, got.text
        assert got.json()["git_path"] == "agents/a.md"

        gone = seeded_app["client"].delete(
            f"/api/admin/agents/{agent_id}/prompt-binding", headers=_auth(seeded_app["admin_token"])
        )
        assert gone.status_code == 204, gone.text

    def test_an_ordinary_live_agent_still_binds(self, seeded_app, monkeypatch):
        import app.api.prompts as prompts

        monkeypatch.setattr(prompts, "_iwt_is_configured", lambda: True)
        monkeypatch.setattr(prompts, "_path_resolves", lambda path: True)
        monkeypatch.setattr(prompts, "_blob_sha", lambda path: "sha-1")
        monkeypatch.setattr(
            prompts,
            "_agent_bindings",
            lambda: type("_B", (), {
                "bind": staticmethod(lambda *a, **k: None),
                "get": staticmethod(lambda aid: {
                    "source_mode": "git", "git_path": "agents/a.md", "base_sha": "sha-1"
                }),
            })(),
        )
        agent = _create_agent(seeded_app, "ordinary")
        resp = seeded_app["client"].put(
            f"/api/admin/agents/{agent['id']}/prompt-binding",
            json={"git_path": "agents/a.md"},
            headers=_auth(seeded_app["admin_token"]),
        )
        assert resp.status_code == 200, resp.text


class TestBindingAnUnreadableFileIsRejected:
    """The picker lists every regular file in the clone, so a binary is
    selectable. `resolve_seed_file` reads as UTF-8 and propagates — that must
    become a 400, never a 500."""

    def test_a_binary_file_is_a_400_not_a_500(self, seeded_app, monkeypatch, tmp_path):
        import app.api.prompts as prompts
        import src.initial_workspace as iw

        root = tmp_path / "iwt"
        (root / "assets").mkdir(parents=True)
        (root / "assets" / "logo.png").write_bytes(b"\x89PNG\r\n\x1a\n\x00binary")
        monkeypatch.setattr(iw, "_iwt_snapshot", lambda: root)
        monkeypatch.setattr(prompts, "_agent_exists", lambda aid: True)
        monkeypatch.setattr(prompts, "_agent_is_bindable", lambda aid: True)
        monkeypatch.setattr(prompts, "_iwt_is_configured", lambda: True)

        resp = seeded_app["client"].put(
            "/api/admin/agents/a1/prompt-binding",
            json={"git_path": "assets/logo.png"},
            headers=_auth(seeded_app["admin_token"]),
        )
        assert resp.status_code == 400, resp.text
        assert resp.json()["detail"]["code"] == "git_path_not_in_iwt"

    def test_a_readable_markdown_file_is_accepted(self, seeded_app, monkeypatch, tmp_path):
        import app.api.prompts as prompts
        import src.initial_workspace as iw

        root = tmp_path / "iwt"
        (root / "agents").mkdir(parents=True)
        (root / "agents" / "a.md").write_text("PERSONA", encoding="utf-8")
        monkeypatch.setattr(iw, "_iwt_snapshot", lambda: root)
        monkeypatch.setattr(prompts, "_agent_exists", lambda aid: True)
        monkeypatch.setattr(prompts, "_agent_is_bindable", lambda aid: True)
        monkeypatch.setattr(prompts, "_iwt_is_configured", lambda: True)
        monkeypatch.setattr(prompts, "_blob_sha", lambda path: "sha-1")
        monkeypatch.setattr(
            prompts,
            "_agent_bindings",
            lambda: type("_B", (), {
                "bind": staticmethod(lambda *a, **k: None),
                "get": staticmethod(lambda aid: {
                    "source_mode": "git", "git_path": "agents/a.md", "base_sha": "sha-1"
                }),
            })(),
        )

        resp = seeded_app["client"].put(
            "/api/admin/agents/a1/prompt-binding",
            json={"git_path": "agents/a.md"},
            headers=_auth(seeded_app["admin_token"]),
        )
        assert resp.status_code == 200, resp.text
