"""Web UI route — the ``/chat`` pre-conversation Dashboard (issue #896).

The rail empty state is the Dashboard: greeting, the real composer, a
"Using N knowledge sources and M capabilities from your Stack" context
line, activity panels, and guided task starters. (Its ancestors —
the standalone ``/ask`` hero, then the ``/chat`` "Ask anything." hero with
the "Operated by Agnes" pill — are retired.) The counts are the caller's
ACTUAL Stack contents, matching the /stack page the line links to:
knowledge sources = ``StackResolver.stack()`` over data packages + memory
domains (``_stack_knowledge_source_count``); capabilities = the
``?tab=my`` plugin roster — subscribed/required curated plugins ∩ RBAC,
plus Store installs (``_stack_capability_count``). NOT everything the
caller could browse or add. These tests render ``/chat``'s rail empty
state and assert that counting + pluralization.

Rendering it needs three things: rail layout, an enabled chat backend,
and CHAT *access* (admin clears it via god-mode; a normal user needs a
``chat`` grant to pass the route's default-deny guard).
"""

from __future__ import annotations

import json

from types import SimpleNamespace


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _grant(
    group_name: str,
    resource_type: str,
    resource_id: str,
    requirement: str = "available",
    users: list[str] | None = None,
) -> None:
    """Add a resource_grants row for the named user-group.

    Mirrors the helper in ``tests/test_web_catalog_unified.py`` — also
    ensures ``users`` are members of the group (seeded_app only puts
    admin1 in the Admin group; everyone else starts with zero memberships).
    """
    import uuid
    from src.db import get_system_db
    from src.repositories.user_group_members import UserGroupMembersRepository

    conn = get_system_db()
    try:
        gid = conn.execute("SELECT id FROM user_groups WHERE name = ?", [group_name]).fetchone()
        if not gid:
            return
        group_id = gid[0]
        if users:
            members = UserGroupMembersRepository(conn)
            for u in users:
                try:
                    members.add_member(u, group_id, source="test")
                except Exception:
                    pass
        conn.execute(
            "INSERT INTO resource_grants(id, group_id, resource_type, resource_id, "
            "requirement, assigned_at, assigned_by) "
            "VALUES (?, ?, ?, ?, ?, CURRENT_TIMESTAMP, 'test')",
            [str(uuid.uuid4()), group_id, resource_type, resource_id, requirement],
        )
    finally:
        conn.close()


def _landing(body: str) -> str:
    """Just the chat surface, without the rail around it.

    The rail is on every page and it is where the landing's two retired cards
    LIVE now — a "Take Agnes to your tools" row and a "Set up Agnes /
    Continue setup" card with the same progress ring. So a body-wide assertion
    that those strings are absent can only ever fail: the point of the redesign
    is that they appear ONCE, in the chrome, instead of twice on one screen.
    """
    return body[body.index('class="cloud-chat-shell"') :]


def _enable_rail_chat(seeded_app, monkeypatch) -> None:
    """Make ``/chat`` render its rail empty-state hero: rail chrome + an
    enabled chat backend. Callers still need CHAT *access* — admin via
    god-mode, or a ``_grant(..., "chat", "chat", ...)`` for a normal user.

    Auto-membership rides along: the Dashboard is a redesign surface and
    these tests pin the redesign experience, where the stack mode is enabled
    together with the chrome (spec 2026-08-07-default-chrome-ux-parity) —
    the seeded ``available`` grants below only count into the context line
    under that mode.

    Also reports the instance as having REGISTERED TABLES. These tests call
    ``/chat`` with the admin token against a seeded instance that has none, and
    in that state the page carries the "no data is registered yet" admin notice
    (see ``admin_notice`` in chat.html) — correct product behaviour, but not the
    state any test in this file is about. Pinning it here keeps every assertion
    in the file talking about the ordinary landing page; the notice's own
    behaviour is covered by ``TestRailDashboard`` in
    tests/test_ui_layout_theme.py."""
    monkeypatch.setenv("AGNES_UI_LAYOUT", "rail")
    monkeypatch.setenv("AGNES_STACK_AUTO_MEMBERSHIP", "1")
    seeded_app["client"].app.state.chat_config = SimpleNamespace(enabled=True)

    import app.services.admin_dashboard as admin_dashboard
    import app.web.router as web_router

    # TWO signals, because the page reads two: the journey's `tables` step and
    # the count of NON-INTERNAL registry rows. The second exists because the
    # first counts Agnes's own `agnes_*` telemetry, which a fresh instance
    # registers at boot — so the journey reports "tables done" on an instance
    # with no company data and the admin's empty-instance state was unreachable
    # in production (see TestWhatCountsAsAnEmptyInstance below).
    class _HasCompanyTables:
        def count_non_internal(self):
            return 3

        def list_all(self):
            return [{"id": "orders", "source_type": "keboola", "query_mode": "local"}]

    monkeypatch.setattr(web_router, "table_registry_repo", lambda: _HasCompanyTables())
    monkeypatch.setattr(
        admin_dashboard,
        "resolve_journey",
        lambda: {
            "setup": {
                "steps": [{"key": "tables", "done": True, "failed": False, "cta": "x", "href": "/x"}],
                "complete": False,
                "done_count": 1,
                "total": 6,
                "summary": "",
            }
        },
    )


class TestWhatCountsAsAnEmptyInstance:
    """The admin's empty-instance treatment, and the reason it never rendered.

    `_nothing_registered` read the setup journey's `tables` step, and that step
    counts EVERY row in the registry. A brand-new instance registers three of
    its own at first boot — `agnes_audit`, `agnes_sessions`, `agnes_telemetry`,
    all `source_type='internal'` — so the step reports done before anybody has
    connected anything, and the whole state was unreachable outside the
    local-dev preview switch. Verified on a fresh DATA_DIR before the fix:
    `tables done=True` with exactly those three rows.

    Agnes's own telemetry cannot answer a question about the company.
    """

    def test_an_instance_holding_only_agnes_own_tables_is_empty(self, seeded_app, monkeypatch):
        _enable_rail_chat(seeded_app, monkeypatch)
        import app.web.router as web_router

        class _OnlyInternal:
            def count_non_internal(self):
                return 0

            def list_all(self):
                return [
                    {"id": "agnes_audit", "source_type": "internal", "query_mode": "internal"},
                    {"id": "agnes_sessions", "source_type": "internal", "query_mode": "internal"},
                ]

        monkeypatch.setattr(web_router, "table_registry_repo", lambda: _OnlyInternal())
        body = seeded_app["client"].get("/chat", headers=_auth(seeded_app["admin_token"])).text
        assert 'data-landing-state="setup"' in body, (
            "the journey says its tables step is done, and the only tables are "
            "Agnes's own — this is the state the page exists to show"
        )
        assert "for your team" in body, "the setup heading did not render"

    def test_one_company_table_is_not_an_empty_instance(self, seeded_app, monkeypatch):
        """The gate is "no company data", not "no data" — one registered table
        ends the state even while the journey has five steps left."""
        _enable_rail_chat(seeded_app, monkeypatch)
        import app.web.router as web_router

        class _HasOne:
            def count_non_internal(self):
                return 1

            def list_all(self):
                return [{"id": "orders", "source_type": "keboola", "query_mode": "local"}]

        monkeypatch.setattr(web_router, "table_registry_repo", lambda: _HasOne())
        body = seeded_app["client"].get("/chat", headers=_auth(seeded_app["admin_token"])).text
        assert 'data-landing-state="setup"' not in body

    def test_a_count_that_cannot_be_read_asserts_nothing(self, seeded_app, monkeypatch):
        """Same direction as every other failed read on this page: a registry
        that cannot answer must not turn a working instance into an empty one."""
        _enable_rail_chat(seeded_app, monkeypatch)
        import app.web.router as web_router

        class _Broken:
            def count_non_internal(self):
                raise RuntimeError("registry down")

            def list_all(self):
                raise RuntimeError("registry down")

        monkeypatch.setattr(web_router, "table_registry_repo", lambda: _Broken())
        resp = seeded_app["client"].get("/chat", headers=_auth(seeded_app["admin_token"]))
        assert resp.status_code == 200
        assert 'data-landing-state="setup"' not in resp.text


class TestChatEmptyStatePill:
    def test_renders_the_dashboard(self, seeded_app, monkeypatch):
        """Rail ``/chat`` empty state renders the landing — greeting, heading,
        the guided task starters and the composer, and NOT the two permanent
        cards that used to close it.

        It used to assert a "Using N … from your Stack" line here too. That line
        is retired: it reported a count the reader could not act on, in the one
        row between the composer and its suggestions."""
        _enable_rail_chat(seeded_app, monkeypatch)
        c = seeded_app["client"]
        resp = c.get("/chat", headers=_auth(seeded_app["admin_token"]))
        assert resp.status_code == 200, resp.text
        body = resp.text
        # The page introduces itself in TEXT, not in a banner: greeting, then
        # the orb and the name of whoever is answering. The Knowledge Layer
        # hero that used to lead here is retired — it asserted a category
        # rather than a capability, and its "Connect your tools" CTA read as
        # sending data INTO Agnes.
        #
        # The heading is the AGENT's name, not "Ask Agnes anything". That
        # phrase survived here only inside the hidden empty-suggestions panel,
        # which is deleted: it was a generic invitation competing with the
        # specific identity directly above it.
        assert 'class="cld-greet"' in body
        assert 'class="cld-identity"' in body
        assert "Ask Agnes anything" not in body
        # The two permanent CARDS are gone — element, class family and all. Each
        # restated a row the rail carries on every page: "Set up Agnes" down to
        # the same progress ring and the same fraction (and the rail's retires
        # itself at 5/5, where the card carried on forever as "Admin
        # overview"), "Take Agnes to your tools" down to the same label. A
        # landing whose whole point is the composer cannot spend its lower half
        # re-advertising two controls that are on screen anyway.
        #
        # Prefix guards, not a list of the classes anyone happened to think of:
        # `.cld-door*` and `.cld-ring*` are deleted from style-custom.css, so
        # the shape of a regression is "a door came back", not "this one class
        # did".
        assert "cld-door" not in body, "the retired landing cards are back"
        assert "cld-ring" not in body, "the setup card's progress ring is back"
        assert "Take Agnes to your tools" not in _landing(body), (
            "the tools card is back on the landing — the rail carries that row"
        )
        # The hero's whole `.klb-*` class family is deleted, not merely uncalled
        # (macros/_knowledge_layer.html and its ~230 lines of CSS are gone), so
        # the guard is the prefix rather than a list of the classes anyone
        # happened to think of.
        assert "klb" not in body, "the retired hero's markup is back"
        for retired in ("Agnes is your knowledge layer.", "Connect your tools"):
            assert retired not in body, f"the retired hero's copy is back: {retired}"
        assert 'id="rdb-actions"' in body
        # The suggestions are a labelled group BELOW the composer. The label was
        # briefly hidden, on the argument that four question-shaped buttons
        # directly above a question field need no header — an argument that
        # belonged to the old position. Past the page's one section break, four
        # unlabelled boxes float attached to nothing, and the label is also what
        # lets a returning reader skip the block in one word.
        # NAMED for a screen reader, not headed for a sighted one. Four
        # question-shaped cards directly under a question field do not need a
        # word telling the reader they are questions; the aria-label gives a
        # non-visual reader the name the shape gives everyone else.
        assert 'aria-label="Starter questions"' in body
        assert 'class="rdb-actions-hd"' not in body
        # The composer FOCUSES itself on load (chat.js), so its own helpers
        # cannot sit above it: a page that puts the cursor in a field and stacks
        # that field's suggestions before it is pointing two ways at once. Moved
        # in the MARKUP, not just in flex `order`, so reading and focus order
        # follow the visual order (WCAG 2.4.3).
        assert body.index('id="chat-form"') < body.index('id="rdb-actions-list"'), (
            "the suggestions belong below the composer they feed"
        )
        assert body.index('id="chat-agent-select"') < body.index('id="rdb-actions-list"'), (
            "…and below the selector, which belongs to the field above it"
        )
        # No Stack count line, and no row under the composer to hold one.
        assert 'class="rdb-context"' not in body
        assert "cloud-chat-composer-foot" not in body
        # The retired hero copy must be gone.
        assert "Ask anything." not in body
        assert "Operated by" not in body
        assert "Suggested questions" not in body

    def test_the_introduction_is_for_a_FIRST_visit_only(self, seeded_app, monkeypatch):
        """The lede and the trust line are the page's introduction, and an
        introduction is worth the page's second-best space exactly once.

        `first_asked` on the caller's own `user_journey_state` row is the gate —
        the product's own record of "this person has asked something", set from
        the first message of any conversation on any surface. Before this, the
        landing rendered the same introduction on visit 1 and visit 500, which
        is the definition of onboarding a reader cannot escape.

        Self-healing by construction: an account that predates the column looks
        like a newcomer until its next message sets the flag, so the failure
        direction is one extra sentence for someone who did not need it — never
        a withheld introduction for someone who did.
        """
        _enable_rail_chat(seeded_app, monkeypatch)
        c = seeded_app["client"]
        import src.repositories as repos

        _uid = None

        class _Journey:
            def get(self, user_id):
                nonlocal _uid
                _uid = user_id
                return dict(_state)

        _state = {"first_asked": False, "use_anywhere": True}
        monkeypatch.setattr(repos, "user_journey_repo", lambda: _Journey())

        first = c.get("/chat", headers=_auth(seeded_app["admin_token"])).text
        # The lede is RENDERED on a first visit but starts hidden: it belongs
        # under a named agent's description (which is about the agent) and not
        # under the default one's (which is already the product sentence), and
        # which agent is selected changes without a page load. chat.js owns
        # the toggle.
        assert 'class="cld-lede" id="chat-lede" hidden' in first
        assert "shows you where each answer came from" in first
        # ONE specific claim, no link. "Secure. Private. Always in sync." went
        # because the third adjective is a promise this product cannot keep —
        # the rail's own conversation list carried "Why did Tuesday's sync
        # fail?" on the same screen — and the "See how Agnes works" link went
        # because arriving at /how-it-works sets `use_anywhere`, which retires
        # the tools offer below: a curious first-time reader burned an offer
        # they had not yet qualified to see.
        # The trust line is gone entirely. "Your data and these conversations
        # stay inside your own Agnes" was the fourth text block in a row on
        # the state that can least afford one, and it asked the reader to take
        # an infrastructure claim on faith at the moment they can least check
        # it. A self-hosted product demonstrates that by being self-hosted.
        assert "stay inside your own Agnes" not in first
        assert "Always in sync" not in first
        assert _uid, "the landing must read the CALLER's journey row, not a global"

        _state = {"first_asked": True, "use_anywhere": True}
        again = c.get("/chat", headers=_auth(seeded_app["admin_token"])).text
        assert 'class="cld-lede"' not in again, (
            "a returning reader is shown the introduction again"
        )
        # …and the identity and greeting stay. The page gets quieter, not blank.
        #
        # This used to assert "Ask Agnes anything" was still present, and it
        # passed for the wrong reason: that phrase lived only inside the
        # hidden "No suggested actions yet" panel, so the test was reading
        # dead-end copy for a member and calling it the page's heading. There
        # is no ask-heading in this state by design — the hero's h1 says which
        # agent is answering, which is the more specific version of the same
        # thing.
        assert 'class="cld-identity"' in again
        assert 'class="cld-greet"' in again

    def test_the_tools_offer_is_one_line_shown_once(self, seeded_app, monkeypatch):
        """"Take Agnes to your tools" is not a permanent card any more. It is one
        line, under the composer, for one reader, once.

        The two halves of its lifecycle are both real per-user server state:

          • It needs `first_asked` — before anyone has asked anything, "this
            same knowledge" names a thing the reader has no referent for. That
            was the weakest half of the retired card pair: a permanent claim
            about something a first-time reader could not yet understand.
          • It ends on `use_anywhere`, which is set by ARRIVING at
            /how-it-works (see that route). So following the link retires the
            offer server-side, per user, for good — there is no dismiss button
            to build and nothing in localStorage to lose. You do not hide it,
            you outgrow it.
        """
        _enable_rail_chat(seeded_app, monkeypatch)
        c = seeded_app["client"]
        import src.repositories as repos

        _state: dict = {}

        class _Journey:
            def get(self, user_id):
                return dict(_state)

        monkeypatch.setattr(repos, "user_journey_repo", lambda: _Journey())

        _state = {"first_asked": False, "use_anywhere": False}
        assert "cld-offer" not in c.get("/chat", headers=_auth(seeded_app["admin_token"])).text, (
            "the offer is premature before the reader has asked anything"
        )

        _state = {"first_asked": True, "use_anywhere": False}
        earned = c.get("/chat", headers=_auth(seeded_app["admin_token"])).text
        assert 'class="cld-offer"' in earned
        assert 'href="/how-it-works#connect"' in earned, (
            "the offer must point at the same door the rail's row does"
        )
        # A line, not a card: it navigates AWAY from the composer, so it may be
        # discoverable and must not be prominent.
        offer = earned[earned.index('class="cld-offer"') :]
        offer = offer[: offer.index("</a>")]
        assert "btn btn-primary" not in offer, "the offer rendered as a button"

        _state = {"first_asked": True, "use_anywhere": True}
        assert "cld-offer" not in c.get("/chat", headers=_auth(seeded_app["admin_token"])).text, (
            "the offer came back after the reader had already opened the connect page"
        )

    def test_the_span_from_the_heading_to_the_input_is_nothing_else(self, seeded_app, monkeypatch):
        """The introduction runs straight into the composer — no onboarding, no
        marketing, no documentation link, and no suggestions between them.

        The rule protects the INTENT ZONE, and it is older than this redesign;
        what changed is where the zone runs. It used to be measured from the
        suggested questions down to `</form>`, because the chips led the ask
        region. They close it now (the composer focuses itself, so its helpers
        cannot sit above it — see the ordering test), which makes the span the
        stronger one: from the page's own heading to the field, with nothing in
        it at all.
        """
        _enable_rail_chat(seeded_app, monkeypatch)
        resp = seeded_app["client"].get("/chat", headers=_auth(seeded_app["admin_token"]))
        assert resp.status_code == 200, resp.text
        body = _landing(resp.text)
        zone = body[body.index('id="chat-capabilities"') : body.index("</form>")]
        # The agent panel is inside this span and legitimately carries a
        # "Manage agents" link — it is a popover, closed, not a standing route.
        zone = zone.replace(
            zone[zone.index('id="chat-agent-select-menu"') : zone.index("Manage agents") + 20], ""
        )
        for retired in (
            "rdb-orient",
            "New here?",
            'href="/how-it-works"',
            'class="rdb-context"',
            'id="rdb-actions"',
        ):
            assert retired not in zone, f"heading-to-input span is not clean: {retired}"
        # No agent control INSIDE the composer. Choosing an agent starts a NEW
        # session, so a control inside the input promised to adjust the message
        # being composed while actually abandoning it — the choice lives below
        # the composer (#chat-agent-select).
        composer = body[body.index('class="cloud-chat-composer"') : body.index("</form>")]
        assert 'id="chat-agent-btn"' not in composer
        # The identity sits in the HERO now, above the composer — it is the
        # page's title as well as its switcher (see test_chat_session_as_agent).
        # What must stay out of the pill is any agent control, and it is.
        assert 'id="chat-agent-select"' in body[: body.index('id="chat-form"')]

    def test_nothing_below_the_composer_but_the_one_contextual_line(self, seeded_app, monkeypatch):
        """Everything past the composer is the agent selector, the one
        contextual offer, and the footer — for admin and member alike.

        This test used to pin WHERE the two permanent cards sat and which of
        two mutually-exclusive slots emitted them, because the row moved above
        the composer on an instance with nothing registered and back below it
        otherwise: one layout that depended on instance state, and a row that
        visibly moved the first time a table landed. With the cards deleted
        there is one slot order in every state, which is the stronger property
        to guard.

        The member's variant of the lead card ("See what Agnes knows → Browse
        the library") went with the pair for the same reason the other two did:
        the rail's Library row is the second item in its bottom zone, on every
        page.
        """
        _enable_rail_chat(seeded_app, monkeypatch)
        c = seeded_app["client"]
        import src.repositories as repos

        # A reader who has asked something and not yet opened the connect page,
        # so the ONE contextual line is on screen and its slot can be placed.
        class _Earned:
            def get(self, user_id):
                return {"first_asked": True, "use_anywhere": False}

        monkeypatch.setattr(repos, "user_journey_repo", lambda: _Earned())

        admin = c.get("/chat", headers=_auth(seeded_app["admin_token"])).text
        _grant("Everyone", "chat", "chat", users=["analyst1"])
        member = c.get("/chat", headers=_auth(seeded_app["analyst_token"])).text

        for who, body in (("admin", admin), ("member", member)):
            landing = _landing(body)
            assert "cld-door" not in landing, f"{who}: a landing card is back"
            assert "See what Agnes knows" not in landing, (
                f"{who}: the member's Library card is back — the rail carries that row"
            )
            # One slot order, every state: hero (orb → identity → description
            # → reach) → composer → suggestions → the contextual slot → footer.
            assert landing.index('id="chat-hero"') < landing.index('id="chat-agent-select"')
            assert landing.index('id="chat-agent-select"') < landing.index('id="chat-agent-desc"')
            assert landing.index('id="chat-agent-desc"') < landing.index('id="chat-form"')
            assert landing.index('id="chat-form"') < landing.index('id="rdb-actions"')
            if 'id="chat-empty-extras"' in landing:
                assert landing.index('id="rdb-actions"') < landing.index('id="chat-empty-extras"')
                assert landing.index('id="chat-empty-extras"') < landing.index("cloud-chat-empty-foot")
            else:
                # The offer is WITHHELD from a reader with nothing shared with
                # them — "use this same knowledge in your editor" names nothing
                # they have, and it sat directly under the sentence saying so.
                # This seeded member reaches no tables, so its absence here is
                # the state matrix holding, not a missing slot: the admin half
                # of this loop still places it.
                assert 'data-landing-state="no_reach"' in landing, (
                    f"{who}: the contextual slot is missing in a state that should offer it"
                )
                assert landing.index('id="rdb-actions"') < landing.index("cloud-chat-empty-foot")
            # And the dead hero slot is gone with them — an empty <div> at
            # order 0 carrying a 12px margin above the page's own introduction,
            # which no state could ever fill and nothing referenced.
            assert "chat-empty-banner" not in landing, f"{who}: the dead hero slot is back"

        # With nothing to offer, the slot is not an EMPTY element either. It
        # held a Jinja `{% if %}` and therefore whitespace, so both `:empty`
        # and `:not(:empty)` matched it and its block top margin was 26px of
        # dead space under the suggestions in every such state.
        class _Done:
            def get(self, user_id):
                return {"first_asked": True, "use_anywhere": True}

        monkeypatch.setattr(repos, "user_journey_repo", lambda: _Done())
        quiet = _landing(c.get("/chat", headers=_auth(seeded_app["admin_token"])).text)
        assert "chat-empty-extras" not in quiet, (
            "the contextual slot must not render at all when there is nothing in it"
        )

    def test_the_zero_state_offers_ONE_action_not_a_card(self, seeded_app, monkeypatch):
        """An admin on an instance with nothing registered is the one reader for
        whom a move outranks the composer — and they get one button inside the
        introduction, not a card above the input.

        The heading and lede already invert in this state (they name the job
        instead of inviting a question), so the card was the same message a
        third time, in a second page layout gated on the same condition.
        """
        _enable_rail_chat(seeded_app, monkeypatch)
        c = seeded_app["client"]
        import app.services.admin_dashboard as admin_dashboard

        monkeypatch.setattr(
            admin_dashboard,
            "resolve_journey",
            lambda: {
                "setup": {
                    "steps": [
                        {
                            "key": "tables",
                            "done": False,
                            "failed": False,
                            "cta": "Invite people",
                            "href": "/admin/users",
                        }
                    ],
                    "complete": False,
                    "done_count": 0,
                    "total": 6,
                    "summary": "",
                }
            },
        )
        body = c.get("/chat", headers=_auth(seeded_app["admin_token"])).text
        assert "Set up Agnes for your team" in body
        assert 'class="cld-act"' in body
        # Filled, because it IS the action (design-system rule 5), and a real
        # `.btn` so it takes the same 9px radius as every other labelled button.
        act = body[body.index('class="cld-act"') :]
        act = act[: act.index("</p>")]
        assert "btn btn-primary" in act
        # NOT `admin_notice.cta`: that names the journey's current step, and
        # "nothing is registered yet → Invite people" is incoherent. The first
        # thing to do about no data is add data.
        assert "Invite people" not in act
        # Still no card, and the tools offer stays away — an admin whose
        # instance cannot answer from company data has one job, and it is not
        # installing a CLI.
        landing = _landing(body)
        assert "cld-door" not in landing
        assert "cld-offer" not in landing

    def test_the_orientation_ROUTES_left_the_page_for_the_chrome(self, seeded_app, monkeypatch):
        """The landing carries no standing routes any more — not the setup card,
        not the tools card, not the "See how Agnes works" foot link on a
        returning visit. All three are rail rows, on every page.

        What is left is one route, and only when it is earned: the contextual
        tools offer (its own test above). The trust line's link rides with the
        introduction, so a first-time reader still meets /how-it-works here.
        """
        _enable_rail_chat(seeded_app, monkeypatch)
        c = seeded_app["client"]
        import src.repositories as repos

        class _Returning:
            def get(self, user_id):
                return {"first_asked": True, "use_anywhere": True}

        monkeypatch.setattr(repos, "user_journey_repo", lambda: _Returning())
        body = c.get("/chat", headers=_auth(seeded_app["admin_token"])).text
        landing = _landing(body)

        # Between the introduction and the end of the composer there is nothing
        # that navigates away. This is the INTENT ZONE and the rule is older
        # than this redesign; what changed is that it now runs the whole length
        # of the landing rather than stopping where the cards began.
        zone = landing[landing.index('id="chat-capabilities"') : landing.index("</form>")]
        for route in ('href="/how-it-works', 'href="/admin', 'href="/library'):
            assert route not in zone, f"a way out is back inside the ask region: {route}"
        # Nothing on a returning reader's landing points at setup or at the
        # tools page — both are rail rows, which is exactly where they still
        # are (hence `_landing`, not the whole body).
        assert "Continue setup" not in landing
        assert "Take Agnes to your tools" not in landing
        assert "See how Agnes works" not in landing

    def test_the_hero_is_the_page_and_the_orb_is_its_focal_point(self, seeded_app, monkeypatch):
        """One focal point, one identity, then the input.

        The composition before this hung nine elements off a single left edge
        with nothing anchoring the column, which reads as unstyled rather than
        as design — a centred axis only works when something SHAPED sits on it.
        The orb is that thing, and it is the brand mark rather than a decoration
        invented for this page (`macros/_agnes_orb.html`, the same mark the rail
        logo renders).
        """
        _enable_rail_chat(seeded_app, monkeypatch)
        body = _landing(seeded_app["client"].get("/chat", headers=_auth(seeded_app["admin_token"])).text)
        assert 'id="chat-hero"' in body
        assert "cld-orb-img" in body, "the hero has no focal mark"
        # Order inside the hero: mark, then who, then what they answer, then
        # what they can reach.
        assert body.index("cld-orb-img") < body.index('id="chat-agent-select"')
        assert body.index('id="chat-agent-select"') < body.index('id="chat-agent-desc"')
        assert body.index('id="chat-agent-desc"') < body.index('id="chat-agent-reach"')
        # …and the whole hero above the input it introduces.
        assert body.index('id="chat-hero"') < body.index('id="chat-form"')

    def test_the_agent_DESCRIPTION_is_for_everyone_not_just_newcomers(self, seeded_app, monkeypatch):
        """A returning reader had nothing on this page to orient against.

        The introduction is first-visit-only and should be — but WHO IS
        ANSWERING is not onboarding, it is a fact that changes per agent, and
        hiding it from the people who use the product most was the wrong fix
        for "don't repeat onboarding at me". Both audiences get the
        description; only the newcomer gets the extra context about what Agnes
        is for.
        """
        _enable_rail_chat(seeded_app, monkeypatch)
        c = seeded_app["client"]
        import src.repositories as repos

        _state: dict = {}

        class _Journey:
            def get(self, user_id):
                return dict(_state)

        monkeypatch.setattr(repos, "user_journey_repo", lambda: _Journey())

        _state = {"first_asked": False, "use_anywhere": True}
        first = _landing(c.get("/chat", headers=_auth(seeded_app["admin_token"])).text)
        _state = {"first_asked": True, "use_anywhere": True}
        again = _landing(c.get("/chat", headers=_auth(seeded_app["admin_token"])).text)

        for who, body in (("newcomer", first), ("returning", again)):
            assert 'id="chat-agent-desc"' in body, f"{who}: no description of who is answering"
            assert "shows you where each answer came from" in body, f"{who}: the slot is empty"
        # The EXTRA first-visit context is the only difference.
        assert 'class="cld-lede"' in first
        assert 'class="cld-lede"' not in again, "the returning reader gets onboarding again"

    def test_an_agents_scope_and_starters_are_embedded_not_fetched(self, seeded_app, monkeypatch):
        """Switching agents recomposes the landing, and a round-trip per switch
        is exactly the blink the recompose exists to avoid.

        The blob is keyed by slug and carries what the agent REACHES plus the
        starters that follow from it — the `example_questions` of the data
        packages in its scope. A slug missing from it (an agent created since
        the page loaded) falls back to the deployment-wide set.
        """
        _enable_rail_chat(seeded_app, monkeypatch)
        body = seeded_app["client"].get("/chat", headers=_auth(seeded_app["admin_token"])).text
        assert 'id="chat-agent-reach-data"' in body
        blob = body.split('id="chat-agent-reach-data"', 1)[1].split("</script>", 1)[0]
        payload = json.loads(blob[blob.index(">") + 1 :])
        assert isinstance(payload, dict), "the reach blob must be keyed by slug"
        for entry in payload.values():
            # One shape per block, the reserved `__default__` key included —
            # the client reads every one the same way, and `state` is which of
            # the several empties this is when `starters` is empty.
            assert set(entry) == {"reach", "skills", "starters", "scoped", "state", "blocked", "reach_more", "skills_more"}, entry
            assert isinstance(entry["state"], str) and entry["state"], entry

    def test_a_registry_read_failure_leaves_the_landing_standing(self, seeded_app, monkeypatch):
        """A landing page must not fail because one repo read did.

        `_chat_agent_reach` walks three registries per knowledge id; any of them
        can blip. The page renders with no per-agent scope rather than a 500 —
        the agents still switch, they just fall back to the generic starters.
        """
        _enable_rail_chat(seeded_app, monkeypatch)
        import src.repositories as repos

        def _boom():
            raise RuntimeError("registry down")

        monkeypatch.setattr(repos, "agents_repo", _boom)
        resp = seeded_app["client"].get("/chat", headers=_auth(seeded_app["admin_token"]))
        assert resp.status_code == 200, resp.text
        assert 'id="chat-agent-reach-data"' in resp.text
        assert 'id="chat-form"' in resp.text

    def test_the_plain_chats_starters_come_from_reachable_packages(self, seeded_app, monkeypatch):
        """The default agent's questions are authored, not generated, and can
        never name data the caller cannot see.

        The four that stood here were categories, identical on every
        deployment. These are the `example_questions` an admin wrote on each
        data package, filtered to the packages in this caller's accessible set
        — so the RBAC constraint is met by the SOURCE of the content rather
        than by remembering to check it.
        """
        _enable_rail_chat(seeded_app, monkeypatch)
        body = seeded_app["client"].get("/chat", headers=_auth(seeded_app["admin_token"])).text
        blob = body.split('id="chat-agent-reach-data"', 1)[1].split("</script>", 1)[0]
        payload = json.loads(blob[blob.index(">") + 1 :])
        assert "__default__" in payload, (
            "the plain chat has no entry, so it falls back to the generic set"
        )
        entry = payload["__default__"]
        assert set(entry) == {"reach", "skills", "starters", "scoped", "state", "blocked", "reach_more", "skills_more"}, entry
        # Whatever is offered, each question names the package it came from —
        # that is the reader's cue for whether to trust the answer — and
        # declares the capability its kind implies, which is what the offer
        # rule is checked against.
        for starter in entry["starters"]:
            assert starter["text"].strip(), starter
            assert starter["source"]["name"], starter
            assert starter["requires"], starter

    def test_a_reachable_package_the_caller_LOSES_stops_being_suggested(self, seeded_app, monkeypatch):
        """Access changes between renders, and a question about a package the
        reader can no longer open is worse than no question at all.

        Nothing caches: the set is recomputed from `get_accessible_ids` on
        every render, so revoking a grant removes its questions on the next
        page load without anything having to notice.
        """
        _enable_rail_chat(seeded_app, monkeypatch)
        c = seeded_app["client"]
        import src.rbac as rbac

        def _load():
            body = c.get("/chat", headers=_auth(seeded_app["admin_token"])).text
            blob = body.split('id="chat-agent-reach-data"', 1)[1].split("</script>", 1)[0]
            return json.loads(blob[blob.index(">") + 1 :])["__default__"]

        # Reaching nothing must yield nothing from packages — never a generic
        # set standing in for one.
        monkeypatch.setattr(rbac, "get_accessible_ids", lambda *a, **k: frozenset())
        narrowed = _load()
        assert all(s["source"]["kind"] != "data_package" for s in narrowed["starters"]), (
            "a package question survived the caller losing access to every package"
        )
        # Not `all(... == "source_unreadable")`: with no grants the list is
        # empty and that assertion is vacuously true — it would pass if the
        # block named every package on the instance. Assert the emptiness.
        assert narrowed["reach"] == [], (
            "a reader who can reach nothing was told which of their sources is down"
        )
        assert narrowed["blocked"] == 0

    def test_the_route_hands_the_grant_gate_a_user_and_a_connection(self, seeded_app, monkeypatch):
        """The wiring, not the logic — because a permissive fake cannot see it.

        The test above monkeypatches `get_accessible_ids` with a
        `lambda *a, **k: frozenset()`, which answers the same whatever it is
        handed. So when the route called the resolver with its two arguments
        SWAPPED (`(user, conn)` into a `(conn, user)` signature), that test
        still passed: the fake returned an empty set either way. The real
        function raises on a connection where it wants a user, the resolver
        answers `None`, and `None` is god mode — so gate 2 was silently off
        for every reader and a revoked package's questions came back.

        A fake that CHECKS what it was handed is the only thing that catches
        it, and the assertion has to be outside the call (the route swallows
        resolver failures on purpose, so an assert inside the fake would be
        caught and turn into a silent pass).
        """
        _enable_rail_chat(seeded_app, monkeypatch)
        import src.rbac as rbac
        from app.resource_types import ResourceType

        seen: list = []

        def _strict(user, resource_type, conn=None):
            if isinstance(user, dict) and user.get("id") and isinstance(resource_type, str):
                seen.append(resource_type)
            return frozenset()

        monkeypatch.setattr(rbac, "get_accessible_ids", _strict)
        resp = seeded_app["client"].get("/chat", headers=_auth(seeded_app["admin_token"]))
        assert resp.status_code == 200
        assert ResourceType.DATA_PACKAGE.value in seen, (
            "the accessible-package gate never ran with a user and a resource type — "
            "check the resolver's argument order"
        )

    def test_requires_login(self, seeded_app):
        """Same auth gate as every other authenticated page — unauthenticated
        requests redirect to /login rather than rendering (TestClient
        follows redirects by default, so assert on the pre-redirect hop)."""
        c = seeded_app["client"]
        resp = c.get("/chat", follow_redirects=False)
        assert resp.status_code == 302
        assert resp.headers["location"].startswith("/login")

    def test_rail_empty_state_has_no_semantic_layer_detour(self, seeded_app, monkeypatch):
        """The empty state offers NO browse link to /catalog/semantics.

        It carried one (#1108) directly above the composer. Retired: the empty
        state is the moment of intent — the reader came to ask something — so a
        control whose only function is to navigate away from the composer,
        offered before they have an answer to check, is a detour. The semantic
        layer is reached from the rail's Definitions nav row, the Library's
        Definitions band, and search.

        Asserted on the button's own wrapper class rather than the bare
        `/catalog/semantics` URL: the rail chrome carries a Definitions nav row
        on every page, this one included, so the URL is legitimately in the
        markup. What must not come back is the in-page control.
        """
        _enable_rail_chat(seeded_app, monkeypatch)
        c = seeded_app["client"]
        resp = c.get("/chat", headers=_auth(seeded_app["admin_token"]))
        assert resp.status_code == 200
        assert "rdb-semantic-links" not in resp.text
        assert "Browse metrics" not in resp.text


class TestTheFocalMarkOnAWhiteLabelledInstance:
    """Whose mark sits at the centre of the screen every user opens first.

    The rail has honoured `instance.logo_svg` for a while; the hero did not,
    so an operator who had replaced the nav logo with their own still met
    Agnes's orb at 76px in the middle of the page. These pin the three
    outcomes, including the one that mirrors the rail's own fallback: a
    lockup with no mark renders the same derived initial the rail's
    collapsed strip already shows for that case (`.rail-logo-mono` in
    `_app_rail.html` / `rail.css`), at hero scale, instead of the vendor orb.

    Driven through the env vars rather than by patching the resolvers, because
    that is the path an operator actually uses (`AGNES_INSTANCE_LOGO_*` >
    `instance.yaml` > empty) and it exercises the same `config` proxy the
    template reads.
    """

    LOCKUP = '<svg id="op-lockup" viewBox="0 0 120 24"><path d="M0 0h10v10H0z"/></svg>'
    MARK = '<svg id="op-mark" viewBox="0 0 32 32"><circle cx="16" cy="16" r="15"/></svg>'

    def _hero(self, seeded_app, monkeypatch) -> str:
        _enable_rail_chat(seeded_app, monkeypatch)
        body = seeded_app["client"].get("/chat", headers=_auth(seeded_app["admin_token"])).text
        landing = _landing(body)
        return landing[landing.index('id="chat-hero"') : landing.index('id="chat-agent-select"')]

    def test_an_unbranded_instance_keeps_the_orb_and_its_halo(self, seeded_app, monkeypatch):
        monkeypatch.delenv("AGNES_INSTANCE_LOGO_SVG", raising=False)
        monkeypatch.delenv("AGNES_INSTANCE_LOGO_MARK_SVG", raising=False)
        hero = self._hero(seeded_app, monkeypatch)
        assert "cld-orb-img" in hero
        assert "is-brand" not in hero, "the halo was dropped on an instance that has no mark"

    def test_their_mark_replaces_the_orb_and_takes_no_halo(self, seeded_app, monkeypatch):
        monkeypatch.setenv("AGNES_INSTANCE_LOGO_SVG", self.LOCKUP)
        monkeypatch.setenv("AGNES_INSTANCE_LOGO_MARK_SVG", self.MARK)
        hero = self._hero(seeded_app, monkeypatch)
        assert 'id="op-mark"' in hero, "the operator's own mark never reached the hero"
        assert "cld-orb-img" not in hero, "both marks rendered — two brands, one slot"
        # `is-brand` is the whole of "no halo, no drop shadow in our accent"
        # (style-custom.css). Asserted here because the alternative is a
        # screenshot diff, and the failure mode is our gradient tinting
        # somebody else's logo.
        assert "cld-orb is-brand" in hero

    def test_their_lockup_is_not_stretched_across_the_hero(self, seeded_app, monkeypatch):
        """A lockup is a wordmark; centred above the heading it reads as a
        second header. Only the MARK is eligible for this slot."""
        monkeypatch.setenv("AGNES_INSTANCE_LOGO_SVG", self.LOCKUP)
        monkeypatch.setenv("AGNES_INSTANCE_LOGO_MARK_SVG", self.MARK)
        hero = self._hero(seeded_app, monkeypatch)
        assert 'id="op-lockup"' not in hero

    def test_a_lockup_with_no_mark_shows_the_derived_initial(self, seeded_app, monkeypatch):
        """A white-labelled instance keeps its own identity in the slot even
        without a monogram: the rail's derived-initial fallback
        (`.rail-logo-mono`), reused here as `.cld-brand-mono` at hero scale,
        rather than falling through to the vendor orb."""
        monkeypatch.setenv("AGNES_INSTANCE_LOGO_SVG", self.LOCKUP)
        monkeypatch.delenv("AGNES_INSTANCE_LOGO_MARK_SVG", raising=False)
        hero = self._hero(seeded_app, monkeypatch)
        assert "cld-orb-img" not in hero
        assert "cld-brand-mono" in hero
        assert "cld-orb is-brand" in hero, "no halo on a derived mark either — it isn't our orb"
