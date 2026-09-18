"""Page + nav tests for /admin/session-analysis.

``seeded_app`` is a dict; see tests/conftest.py:1046.
"""


def _auth(token):
    return {"Authorization": f"Bearer {token}"}


def test_page_requires_admin(seeded_app):
    resp = seeded_app["client"].get("/admin/session-analysis", follow_redirects=False)
    assert resp.status_code in (302, 303, 401, 403)


def test_page_renders_for_an_admin(seeded_app):
    resp = seeded_app["client"].get(
        "/admin/session-analysis",
        headers={"Authorization": f"Bearer {seeded_app['admin_token']}"},
    )
    assert resp.status_code == 200
    assert "Session analysis" in resp.text


def test_page_is_reachable_from_the_admin_nav():
    from app.web.admin_nav import ADMIN_NAV_SECTIONS

    hrefs = []
    for section in ADMIN_NAV_SECTIONS:
        for entry in list(section.get("items", [])) + list(section.get("tabs", [])):
            hrefs.append(entry.get("href"))
    assert "/admin/session-analysis" in hrefs


def test_page_lives_in_the_activity_section():
    from app.web.admin_nav import ADMIN_NAV_SECTIONS

    activity = next(s for s in ADMIN_NAV_SECTIONS if s.get("label") == "Activity")
    hrefs = [i["href"] for i in activity.get("items", [])]
    assert "/admin/session-analysis" in hrefs


def test_page_carries_all_three_views(seeded_app):
    """Overview, Conversations and Audit are one page, not three routes.

    They share the window/corpus toolbar, and splitting them would mean an
    operator re-picking the window every time they moved between "what is
    happening" and "can I trust it".
    """
    html = seeded_app["client"].get(
        "/admin/session-analysis", headers=_auth(seeded_app["admin_token"])
    ).text
    for view in ("view-overview", "view-conversations", "view-audit"):
        assert f'id="{view}"' in html, f"{view} missing from the page"
    assert 'role="tablist"' in html


def test_the_drill_through_surfaces_the_facets_the_aggregate_hides(seeded_app):
    """The page's original failing was that `/facets` returned 40+ fields per
    conversation and it rendered none of them — an operator could see that a
    category failed often but never why any one conversation in it did.

    Pinning the field names keeps a future refactor from quietly dropping the
    ones that carry the reasoning: the verdict's provenance and confidence,
    what the model would change, and what the user actually said.
    """
    html = seeded_app["client"].get(
        "/admin/session-analysis", headers=_auth(seeded_app["admin_token"])
    ).text
    for field in (
        "success_signal_source",
        "task_success_confidence",
        "failure_detail",
        "improvement_suggestion",
        "explicit_feedback",
        "abandonment_risk_score",
        "tool_count_by_name",
    ):
        assert field in html, f"detail panel never reads {field}"


def test_the_page_escapes_model_written_text(seeded_app):
    """Every string the detail panel renders is LLM-written — task_label,
    task_summary, failure_detail, improvement_suggestion — so the page must
    build markup through its escaper, never by concatenating raw values.
    """
    html = seeded_app["client"].get(
        "/admin/session-analysis", headers=_auth(seeded_app["admin_token"])
    ).text
    assert "function esc(" in html
    # The detail renderer and the card renderer both go through it.
    assert "esc(r.task_summary" in html
    assert "esc(r.task_label" in html
