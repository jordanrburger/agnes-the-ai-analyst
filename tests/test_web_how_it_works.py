"""``/how-it-works`` — the consolidated orientation page.

One page, one scroll, one sticky table of contents. It absorbed:

  * /home's product story ("Four places, one workspace", the first-session
    narrative, the explore grid) — /home stays as the CLI install wizard it
    actually is;
  * the whole standalone AI Connector page (`me_cowork.html`, now
    `how_it_works.html`) — connector URL, six per-tool tabs, the CLI install,
    troubleshooting, and the personalized tools/skills/packages inventories.

The connector content is not *summarized* here, it LIVES here. That is the
point: two pages both explaining "how do I connect" had already drifted
("Four places" vs. six tool tabs), and a summary drifts by construction.

The nine section anchors are a PUBLIC CONTRACT. Four surfaces point into
#connect under ONE label — "Take {brand} to your tools": the chat landing's
door, the rail's foot row, the onboarding checklist's step and the tour's
closing button (first person there, "to my tools"). The Library connect banner
and /home use the same phrase on their CTAs, and every redirected
/me/ai-connector bookmark lands here too.
"""

from __future__ import annotations

import pytest


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture()
def page(seeded_app):
    """The rendered page for a plain (non-admin) analyst."""
    resp = seeded_app["client"].get("/how-it-works", headers=_auth(seeded_app["analyst_token"]))
    assert resp.status_code == 200
    return resp.text


# ── Route + structure ────────────────────────────────────────────────


def test_page_loads_for_non_admin(page):
    """Nothing on the page is admin-gated — it is the orientation surface."""
    assert "One knowledge layer" in page


def test_page_requires_auth(seeded_app):
    resp = seeded_app["client"].get("/how-it-works", follow_redirects=False)
    assert resp.status_code in (302, 401, 403)


# ── No information was lost in the consolidation ─────────────────────


def test_connector_url_box_migrated(page):
    assert "/api/mcp/http" in page
    assert "Connector URL" in page


def test_claude_code_instructions_intact(page):
    assert "claude mcp add --scope user --transport http agnes" in page
    assert "--transport sse agnes" in page  # SSE fallback recipe
    assert "only appears after restarting Claude Code" in page


def test_troubleshooting_and_reference_migrated(page):
    assert "Having trouble?" in page
    assert "Advanced &amp; reference" in page


def test_cli_tab_deep_link_opens_its_tab(page):
    """`#cli` starts hidden, so the anchor only works if the script opens
    the tab for it — inbound bookmarks and the #surfaces card both land
    there."""
    assert "function modeForHash" in page
    assert "window.addEventListener('hashchange', syncModeToHash)" in page


# ── The new orientation content ──────────────────────────────────────


#: Pages with no nav entry under the rail chrome — superseded by /library, or
#: legacy CLI/VS-Code guides. This page was the last thing in the product
#: linking several of them, which is exactly how a retired surface comes back
#: from the dead: one "helpful" cross-link at a time.
RETIRED_PAGES = [
    "/catalog",
    "/marketplace",
    "/corporate-memory",
    "/news",
    "/setup-advanced",
    "/workspace",
]


def _content(page: str) -> str:
    """The page's OWN markup, without the surrounding chrome.

    Scoped deliberately: the default chrome is the legacy topnav, whose nav and
    account menu still link /catalog, /marketplace and /corporate-memory. A
    whole-document scan would therefore fail on markup this page doesn't own —
    retiring those links from the topnav is a separate decision, not this
    change's job.
    """
    body = page.split('class="hiw-shell"', 1)[1]
    return body.split('id="aic-admin-msg"', 1)[0]


@pytest.mark.parametrize("path", RETIRED_PAGES)
def test_no_links_to_retired_surfaces(page, path):
    """No `href` in this page's own content may point at a retired surface.

    Matches the path as a whole segment so genuine API endpoints that merely
    share a prefix — `/marketplace/cowork/<plugin>.zip`, the real per-plugin
    download the Reference section builds — are not caught.
    """
    import re

    hrefs = re.findall(r'href="([^"]+)"', _content(page))
    offenders = [h for h in hrefs if re.match(rf"^{re.escape(path)}(?:[#?]|$)", h)]
    assert not offenders, f"links to retired {path}: {offenders}"


def test_terminal_first_session_is_demoted_not_deleted(page):
    """The five-beat CLI narrative is accurate for CLI users and misleading
    for everyone else: kept, but as one collapsed row rather than the page's
    biggest block."""
    assert "five-beat CLI session" in page
    assert "What your first session looks like" in page


# ── First-read consumability ─────────────────────────────────────────
# Consolidating everything onto one page made it complete and also made it
# ~4,300px of uniform density: nine sections all shaped alike, so nothing
# distinguished essential from reference and "what do I do now?" was two
# screens down. The assertions below pin the three fixes — they are the kind
# of decision a well-meaning later edit reverses without noticing.


def test_hero_carries_no_action_buttons(page):
    """The hero states the model; it does not sell.

    This page is the *read* half of onboarding — the rail's "Continue setup"
    card is the *do* half — and the two actions a reader could want are already
    reachable twice over without a CTA pair in the hero (below), so a pair here
    only made an orientation page look like a landing page.
    """
    hero = page.split('id="overview"', 1)[1].split("</section>", 1)[0]
    assert "hiw-cta-primary" not in hero
    assert "hiw-cta-secondary" not in hero
    assert "hiw-hero-cta" not in hero


#: Every section that carries a body — one collapsed `<details class="hiw-fold">`
#: each, so the page opens as a stack of readable rows rather than ~4,000px of
#: uniform density. The hero (`#overview`) and the "Keep going" pill row
#: (`#next`) are deliberately NOT folds: the hero is the page's first
#: impression, and a three-pill hand-off row has nothing to hide.
COLLAPSED_SECTIONS = ["knowledge", "surfaces", "connect", "first-run", "privacy", "reference"]


@pytest.mark.parametrize("section_id", COLLAPSED_SECTIONS)
def test_every_section_is_collapsible(page, section_id):
    """One disclosure per section, closed on arrival.

    The reader picks what to read; nothing sits expanded in the path of someone
    who came for one of the other five.
    """
    section = page.split(f'id="{section_id}"', 1)[1].split("</section>", 1)[0]
    assert 'class="hiw-fold"' in section, f"#{section_id} should collapse its body"
    # Collapsed, not summarised — and never collapsed-but-open, which would make
    # the disclosure decorative.
    assert 'class="hiw-fold" open' not in section


def test_hash_opens_the_owning_fold(page):
    """A closed `<details>` cannot be scrolled into, so arriving at
    `/how-it-works#connect` — the chat landing's tools door, the rail row, the
    onboarding checklist, the tour, every redirected `/me/ai-connector`
    bookmark — has to open that section before the jump."""
    assert "function foldForHash" in page
    assert "function syncFoldToHash" in page
    assert "window.addEventListener('hashchange', syncFoldToHash)" in page
    # Resolved through the element, so `#cli` (a tab panel deep inside #connect)
    # finds the #connect fold without anything hard-coding the relationship.
    assert "closest('.hiw-fold')" in page


def test_the_setup_offer_is_not_restated_a_third_time(page):
    """The hero, the #surfaces cards (whose CTAs link down into #connect) and
    the mode tabs themselves already make the connector-or-CLI offer. #connect's
    lede used to make it again in prose, immediately above the tabs that make it
    a fourth time as their own labels — and working out whether a re-statement
    is a new choice or the same one is most of what made this page feel heavy.
    """
    assert "Two ways in, one knowledge layer behind both" not in page
    # The lede now carries only what is new: that setup is optional…
    #
    # The "chat above already works" half is CONDITIONAL on chat being
    # reachable — on an instance with it off that clause told the reader a
    # route was live that the page itself cannot open (see
    # test_web_chat_cta_gating.py). What this test is about is the lede not
    # restating the connector-or-CLI offer a third time, and the part that
    # carries that meaning unconditionally is the word "Optional" plus the
    # end-to-end check; the chat clause is asserted on its own below.
    assert "Optional" in page


def test_setup_pre_resolves_the_choices_it_can(page):
    """Setup asked up to three questions (mode → tool → OS) before showing one
    instruction. Two of them the page can answer itself.

    The OS default mattered most: it was `unix`, and the failure is silent —
    a `curl … | bash` line pasted into PowerShell simply does not work.
    """
    assert "function detectOs" in page
    assert "navigator.userAgentData" in page
    # The six-way tool choice survives a reload rather than being re-picked.
    assert "agnes.hiw." in page
    assert "function showTool" in page


# ── Rail nav placement ───────────────────────────────────────────────


# The chat dashboard's own first-run orientation link ("See how Agnes works",
# in the trust line at the foot of the empty state) is guarded in
# tests/test_web_chat_empty_state.py, which has the rail + chat-backend +
# chat-grant fixture that rendering /chat needs.


def test_page_uses_brand_short_not_a_hardcoded_name(page):
    """Vendor-agnostic: the repo is the public distribution, so no instance's
    name may be baked into the template. `instance_brand[_short]` is
    operator-configured, and the seeded default is "Agnes"."""
    assert "{{ instance_brand" not in page  # rendered, not leaked as source


def test_the_optional_lede_credits_chat_only_where_chat_exists(seeded_app):
    """The other half of the lede assertion above, on an instance with chat."""
    monkey = "app.web.router._compute_can_chat"
    import unittest.mock as m

    with m.patch(monkey, lambda request, user: True):
        r = seeded_app["client"].get("/how-it-works", headers=_auth(seeded_app["analyst_token"]))
    assert r.status_code == 200
    assert "chat above already works" in r.text
