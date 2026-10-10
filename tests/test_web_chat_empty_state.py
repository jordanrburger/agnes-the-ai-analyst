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


class TestChatEmptyStatePill:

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
