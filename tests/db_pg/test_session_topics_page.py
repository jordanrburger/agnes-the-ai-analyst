"""seeded_app_both for the same reason as the API test — see its docstring."""

import pytest


@pytest.fixture
def client(seeded_app_both):
    return seeded_app_both["client"]


@pytest.fixture
def tokens(seeded_app_both):
    return seeded_app_both


def test_page_renders_a_topics_section(client, tokens):
    r = client.get("/admin/session-analysis", headers={"Authorization": f"Bearer {tokens['admin_token']}"})
    assert r.status_code == 200
    assert 'id="topics"' in r.text


def test_provisional_names_are_escaped_not_raw(client, tokens):
    """Provisional names are LLM-derived from untrusted transcripts and now
    render in HTML. Autoescape covers them; nothing may opt out with |safe."""
    from pathlib import Path

    template = Path("app/web/templates/admin_session_analysis.html").read_text()
    topics_block = template[template.index('id="topics"') :]
    assert "|safe" not in topics_block
    assert "innerHTML" not in topics_block


def test_no_new_nav_entry_is_required(client, tokens):
    """The section lives on an existing page, so nav reachability is unchanged."""
    from app.web.admin_nav import ADMIN_NAV_SECTIONS

    hrefs = []
    for section in ADMIN_NAV_SECTIONS:
        if "href" in section:
            hrefs.append(section["href"])
        for entry in section.get("tabs") or section.get("items") or []:
            hrefs.append(entry["href"])

    assert "/admin/session-analysis" in hrefs
    assert not any(h.startswith("/admin/session-topics") for h in hrefs)
