"""Plain-language store errors on the /skills builder (AGT-1).

`app/api/store.py` rejects a duplicate name with a *bare string* detail
(``HTTPException(status_code=409, detail="conflict_owner_name")``) — a pinned
contract, see ``tests/test_store_api.py``. The sibling authoring surfaces
(`store_upload.html`, `store_edit.html`) map those machine codes to sentences;
`skills.html` was the one template that did not, so the builder showed the raw
`conflict_owner_name` token to the user.

These tests lock the mapping in place and keep the wording aligned across the
three templates — the same rejection must not grow three different phrasings.
"""

from __future__ import annotations


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _skills_page(seeded_app) -> str:
    resp = seeded_app["client"].get("/skills", headers=_auth(seeded_app["analyst_token"]))
    assert resp.status_code == 200, resp.text
    return resp.text


class TestSkillsBuilderErrorMessages:
    def test_conflict_owner_name_has_a_plain_language_message(self, seeded_app):
        text = _skills_page(seeded_app)
        assert "ERROR_MESSAGES" in text, "skills.html needs the shared code→sentence map"
        # The code is the map KEY; a human sentence must sit next to it.
        assert "conflict_owner_name:" in text or "conflict_owner_name'" in text
        assert "already have" in text.lower()

    def test_covers_the_same_codes_as_the_sibling_templates(self, seeded_app):
        """Same rejection, same vocabulary across the three authoring surfaces."""
        text = _skills_page(seeded_app)
        for code in (
            "conflict_owner_name",
            "conflict_global_suffix",
            "invalid_name_format",
            "title_required",
            "title_too_long",
            "tagline_too_long",
        ):
            assert code in text, f"{code} has no plain-language mapping in skills.html"

    def test_bare_string_details_are_humanized_not_echoed(self, seeded_app):
        """`errMessage` must consult the map before falling back to the raw token.

        The 409 arrives as a bare string, which used to hit the
        `typeof detail === 'string'` branch and get returned verbatim.
        """
        text = _skills_page(seeded_app)
        assert "humanizeError" in text
        # The raw-echo shortcut must be gone: a string detail is looked up first.
        assert "if (typeof detail === 'string') return detail;" not in text


class TestSkillsBuilderZipRouting:
    def test_bundle_rejections_have_plain_language_messages(self, seeded_app):
        text = _skills_page(seeded_app)
        table = text.split("var ERROR_MESSAGES = {", 1)[1].split("};", 1)[0]
        for code in (
            "zip_invalid",
            "zip_unsafe_path",
            "zip_missing_claude_plugin_json",
            "zip_multiple_plugins",
            "plugin_json_invalid",
        ):
            assert code + ":" in table, f"{code} has no plain-language mapping in skills.html"

    def test_missing_plugin_json_points_a_skill_folder_at_the_upload_page(self, seeded_app):
        text = _skills_page(seeded_app)
        table = text.split("var ERROR_MESSAGES = {", 1)[1].split("};", 1)[0]
        message = table.split("zip_missing_claude_plugin_json:", 1)[1].split("zip_multiple_plugins:", 1)[0]
        assert "SKILL.md" in message
        assert "/store/new" in message

    def test_a_zip_on_the_skill_type_is_not_sent_to_the_plugin_flow(self, seeded_app):
        text = _skills_page(seeded_app)
        assert "SKILL_ZIP_HINT" in text
        hint = text.split("var SKILL_ZIP_HINT =", 1)[1].split(";", 1)[0]
        assert "/store/new" in hint
        assert "Skill" in hint
        assert text.count("toast(SKILL_ZIP_HINT") == 2

    def test_skill_upload_panel_links_the_zip_upload_page(self, seeded_app):
        text = _skills_page(seeded_app)
        assert 'href="/store/new?type=skill"' in text


class TestUploadWizardMissingPluginJson:
    def test_message_names_the_skill_type_for_a_skill_folder(self, seeded_app):
        resp = seeded_app["client"].get("/_legacy/store/new", headers=_auth(seeded_app["analyst_token"]))
        assert resp.status_code == 200, resp.text
        table = resp.text.split("const ERROR_MESSAGES = {", 1)[1].split("};", 1)[0]
        message = table.split("zip_missing_claude_plugin_json:", 1)[1].split("zip_multiple_plugins:", 1)[0]
        assert "SKILL.md" in message
        assert "Skill" in message
