from __future__ import annotations

import re

import pytest


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _slug(heading: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", heading.lower()).strip("-")


@pytest.fixture
def guide(seeded_app) -> dict:
    resp = seeded_app["client"].get("/api/setup-advanced", headers=_auth(seeded_app["analyst_token"]))
    assert resp.status_code == 200
    return resp.json()


def test_canonical_path_serves_the_spa_shell_and_no_legacy_twin_exists(seeded_app):
    client = seeded_app["client"]
    token = seeded_app["analyst_token"]
    spa = client.get("/setup-advanced", headers=_auth(token))
    legacy = client.get("/_legacy/setup-advanced", headers=_auth(token))
    assert spa.status_code == 200
    assert 'id="agnes-spa"' in spa.text and 'id="agnes-bootstrap"' in spa.text
    assert legacy.status_code == 404


def test_an_anonymous_visitor_is_sent_to_sign_in(seeded_app):
    client = seeded_app["client"]
    client.cookies.clear()
    page = client.get("/setup-advanced", follow_redirects=False)
    api = client.get("/api/setup-advanced")
    assert page.status_code in (302, 303, 401)
    assert 'id="agnes-spa"' not in page.text
    assert api.status_code == 401


def test_the_guide_keeps_the_anchors_other_pages_link_to(guide):
    headings = re.findall(r"^#{2,3} (.+)$", guide["markdown"], flags=re.MULTILINE)
    slugs = [_slug(h) for h in headings]
    for anchor in (
        "vscode",
        "workspace",
        "projects",
        "plugins",
        "second-opinions",
        "skills-rules-hooks",
        "first-task",
        "tips",
        "yolo",
        "claude-plan",
    ):
        assert anchor in slugs, f"missing anchor: {anchor}"
    assert len(slugs) == len(set(slugs))


def test_the_guide_lists_the_plugin_tiers(guide):
    markdown = guide["markdown"]
    for plugin in ("superpowers", "context7", "github", "playwright", "atlassian"):
        assert plugin in markdown
    assert "](/marketplace?tab=flea)" in markdown


def test_each_plugin_install_command_has_its_own_copyable_block(guide):
    blocks = re.findall(r"```\n(.*?)```", guide["markdown"], flags=re.DOTALL)
    install_blocks = [b for b in blocks if b.startswith("/plugin install")]
    assert len(install_blocks) == 9
    for block in install_blocks:
        assert block.count("/plugin install") == 1


def test_the_guide_includes_multi_model_review(guide):
    markdown = guide["markdown"]
    assert "@openai/codex" in markdown
    assert "@google/gemini-cli" in markdown
    assert "review-panel" in markdown
    assert "second-opinion" in markdown


def test_the_guide_fills_in_the_instance_values(guide):
    from app.instance_config import get_instance_brand, get_workspace_dir_name

    markdown = guide["markdown"]
    assert guide["workspace_dir"] == get_workspace_dir_name()
    assert get_workspace_dir_name() in markdown
    assert get_instance_brand() in markdown
    assert "{{" not in markdown


def test_render_guide_substitutes_every_placeholder():
    from app.api.setup_advanced import render_guide

    markdown = render_guide(brand="Example Analyst", workspace_dir="example-workspace")
    assert "Example Analyst" in markdown
    assert "example-workspace" in markdown
    assert "{{" not in markdown
