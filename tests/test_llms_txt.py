"""Tests for GET /llms.txt — the public "universal setup prompt" document.

Unauthenticated by design (see ``app/api/llms_txt.py``): the document
carries setup INSTRUCTIONS only, never a credential. The one-time setup
code itself is minted separately by ``POST /api/me/setup-code``
(``tests/test_setup_code.py``) and rides the chat message, not this file.
"""

from __future__ import annotations

import re

# A crude but effective "this looks like a real credential" detector: a JWT
# always starts with the base64url-encoded `{"alg":...` header, which begins
# with `eyJ`. No legitimate part of the setup document should ever contain
# that substring.
_JWT_LOOKING = re.compile(r"eyJ[A-Za-z0-9_-]{10,}")


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


class TestLlmsTxtDefault:
    def test_returns_200_plain_text(self, seeded_app):
        client = seeded_app["client"]
        r = client.get("/llms.txt")
        assert r.status_code == 200
        assert r.headers["content-type"].startswith("text/plain")

    def test_body_contains_onboard_command_with_setup_code_flag(self, seeded_app):
        client = seeded_app["client"]
        r = client.get("/llms.txt")
        body = r.text
        assert "agnes onboard" in body
        assert "--setup-code" in body

    def test_body_contains_request_origin(self, seeded_app):
        client = seeded_app["client"]
        r = client.get("/llms.txt")
        # httpx's TestClient default origin.
        assert "http://testserver" in r.text

    def test_body_has_no_token_looking_strings(self, seeded_app):
        client = seeded_app["client"]
        r = client.get("/llms.txt")
        body = r.text
        assert not _JWT_LOOKING.search(body)
        assert "Bearer " not in body
        assert "Authorization:" not in body

    def test_unauthenticated_access_is_fine(self, seeded_app):
        """No Authorization header, no cookie — still 200."""
        client = seeded_app["client"]
        r = client.get("/llms.txt", headers={})
        assert r.status_code == 200


class TestLlmsTxtAdminOverride:
    def test_admin_override_body_appears(self, seeded_app):
        client = seeded_app["client"]
        marker = "CUSTOM-OVERRIDE-MARKER-9f3c1a"
        put = client.put(
            "/api/admin/prompts/install",
            json={"content": f"{marker} — set up {{{{ instance.name }}}} at {{{{ server.url }}}}."},
            headers=_auth(seeded_app["admin_token"]),
        )
        assert put.status_code == 200, put.text

        r = client.get("/llms.txt")
        assert r.status_code == 200
        assert marker in r.text
        # The override still resolves through the server-url render context.
        assert "http://testserver" in r.text


class TestRenderLlmsTxt:
    def test_pure_renderer_matches_the_route(self, seeded_app):
        from app.web.setup_instructions import render_llms_txt

        served = seeded_app["client"].get("/llms.txt").text
        assert render_llms_txt(server_url="http://testserver", instance_brand=None, override_content=None) == served

    def test_lenient_falls_back_to_the_default_body(self):
        from app.web.setup_instructions import render_llms_txt

        doc = render_llms_txt(server_url="http://x", instance_brand=None, override_content="{% if %}")
        assert "agnes onboard" in doc


def test_the_document_does_not_promise_to_create_a_missing_folder(seeded_app):
    client = seeded_app["client"]
    for params in ({}, {"agent": "codex"}):
        body = client.get("/llms.txt", params=params).text
        assert "missing folder is created" not in body
        assert "Creates the workspace folder" not in body
        assert "a folder that does not exist is refused" in body


class TestLlmsTxtCodexVariant:
    def test_codex_variant_installs_codex_and_never_names_claude(self, seeded_app):
        r = seeded_app["client"].get("/llms.txt", params={"agent": "codex"})
        assert r.status_code == 200
        body = r.text
        assert "--client codex" in body
        assert "Restart Codex" in body
        assert "/hooks" in body
        assert "claude" not in body.lower()
        assert not _JWT_LOOKING.search(body)

    def test_default_and_unknown_agent_are_the_claude_document(self, seeded_app):
        client = seeded_app["client"]
        default = client.get("/llms.txt").text
        assert client.get("/llms.txt", params={"agent": "claude-code"}).text == default
        assert client.get("/llms.txt", params={"agent": "nonsense"}).text == default
        assert "--client codex" not in default
        assert "Claude Code" in default

    def test_both_variants_tell_the_agent_to_create_the_folder_first(self, seeded_app):
        client = seeded_app["client"]
        for params in ({}, {"agent": "codex"}):
            body = client.get("/llms.txt", params=params).text
            assert "mkdir -p <FOLDER>" in body
            assert body.index("mkdir -p <FOLDER>") < body.index("agnes onboard --server-url")


def _grok_bot_switch(enabled: bool) -> None:
    import os
    from pathlib import Path

    import app.instance_config as ic

    path = Path(os.environ["DATA_DIR"]) / "state" / "instance.yaml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"features:\n  grok_bot_skills: {str(enabled).lower()}\n")
    ic.reset_cache()


class TestLlmsTxtGrokBotVariant:
    def test_grok_bot_variant_is_not_served_while_its_switch_is_off(self, seeded_app):
        _grok_bot_switch(False)
        body = seeded_app["client"].get("/llms.txt", params={"agent": "grok-bot"}).text
        assert "(Grok Bot)" not in body and "grok-bot-update.pid" not in body
        _grok_bot_switch(True)
        assert "(Grok Bot)" in seeded_app["client"].get("/llms.txt", params={"agent": "grok-bot"}).text

    def test_grok_bot_variant_installs_inits_updates_and_schedules(self, seeded_app):
        _grok_bot_switch(True)
        body = seeded_app["client"].get("/llms.txt", params={"agent": "grok-bot", "skills": "1"}).text
        assert "(Grok Bot)" in body
        assert "/cli/install.sh | bash" in body
        assert "agnes init --server-url" in body and "--setup-code <CODE>" in body
        assert "agnes onboard --server-url" not in body
        assert "sleep 300" in body and "--profile default update --quiet" in body and "grok-bot-update.pid" in body
        assert "crontab" not in body
        assert "~/agent-data/workflows" in body
        assert body.index("touch ~/.agnes/grok-bot-skills") < body.index("## Step 3")
        assert not _JWT_LOOKING.search(body)

    def test_grok_bot_variant_without_skills_opts_the_bot_out(self, seeded_app):
        _grok_bot_switch(True)
        body = seeded_app["client"].get("/llms.txt", params={"agent": "grok-bot"}).text
        assert "rm -f ~/.agnes/grok-bot-skills" in body and "touch ~/.agnes/grok-bot-skills" not in body
