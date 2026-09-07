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
