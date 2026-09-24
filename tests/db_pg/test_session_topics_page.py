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


def test_the_refit_button_is_gated_on_the_servers_fit_answer(client, tokens):
    """A template-level guard, in the same grep style as the one above.

    There is no JS runner here, so this pins the shape rather than the
    behaviour: the topics block must consult `refit_available` and must not
    carry an unconditional `disable the refit button` line. A read and a fit
    have different requirements — the fit clusters vectors that are already
    stored — so inferring the button's state from `available` disabled the
    one control that still worked on a degraded worker (Devin review
    PR #2746).
    """
    from pathlib import Path

    template = Path("app/web/templates/admin_session_analysis.html").read_text()
    topics_block = template[template.index('id="topics"') :]

    assert "refit_available" in topics_block, "the button must read the server's fit-side answer"
    assert "$('tp-refit').disabled = true;" not in topics_block, (
        "an unconditional disable is exactly the bug: it cannot distinguish a read that "
        "cannot render from a fit that cannot run"
    )


def test_a_failed_refit_request_replaces_the_progress_note(client, tokens):
    """A rejected fetch reaches neither response branch, only `finally`.

    Without a `catch` the note stays on 'Requesting a refit…' indefinitely —
    the api process restarts under the click, the button comes back, and the
    page still claims the request is in flight (Devin review PR #2746). Shape
    guard, in the same grep style as the others: there is no JS runner here.
    """
    from pathlib import Path

    template = Path("app/web/templates/admin_session_analysis.html").read_text()
    refit = template[template.index("async function refitNow()") :]
    handler = refit[: refit.index("\n  }")]

    assert "} catch (err) {" in handler, "a rejected fetch must be handled, not only `finally`"
    assert "Requesting a refit" in handler
    assert "Could not reach the server" in handler, (
        "the catch must REPLACE the progress note, not merely swallow the rejection"
    )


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
