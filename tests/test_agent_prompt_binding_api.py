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
