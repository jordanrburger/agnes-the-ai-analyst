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
